"""Coordinator for BROAD AIR devices."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    BroadAirApiClient,
    BroadAirApiError,
    BroadAirAuthError,
    BroadAirConnectionError,
    BroadAirDataError,
    BroadAirDevice,
    BroadAirError,
)
from .capabilities import FrequencyRange, resolve_frequency_range
from .const import (
    CONF_BASE_URL,
    CONF_FREQUENCY_MAX,
    CONF_FREQUENCY_MIN,
    CONF_VERIFY_SSL,
    DEFAULT_BASE_URL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)
from .state import merge_offline_status_snapshot, merge_status_snapshot

COMMAND_COOLDOWN_SECONDS = 2.0
COMMAND_SETTLE_REFRESH_SECONDS = 5.0


@dataclass(slots=True)
class BroadAirDeviceState:
    """Cached device and status data."""

    device: BroadAirDevice
    status: dict[str, Any]
    online: bool = True


class BroadAirCoordinator(DataUpdateCoordinator[dict[str, BroadAirDeviceState]]):
    """Fetch BROAD AIR device state."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        username: str,
        password: str,
        base_url: str | None,
        verify_ssl: bool | None,
        frequency_min: int | None,
        frequency_max: int | None,
        update_interval,
    ) -> None:
        super().__init__(
            hass,
            logger=__import__("logging").getLogger(__name__),
            name=DOMAIN,
            update_interval=update_interval,
        )
        resolved_verify_ssl = DEFAULT_VERIFY_SSL if verify_ssl is None else verify_ssl
        self.client = BroadAirApiClient(
            async_get_clientsession(hass, verify_ssl=resolved_verify_ssl),
            username=username,
            password=password,
            base_url=base_url or DEFAULT_BASE_URL,
            verify_ssl=resolved_verify_ssl,
        )
        self.devices: list[BroadAirDevice] = []
        self._frequency_min = frequency_min
        self._frequency_max = frequency_max
        self._last_command_at = 0.0
        self._command_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[str, BroadAirDeviceState]:
        try:
            if not self.devices:
                self.devices = await self.client.get_fresh_air_devices()
            result: dict[str, BroadAirDeviceState] = {}
            for device in self.devices:
                cached_status = await self.client.get_fresh_air_status(device.guid)
                previous_state = (self.data or {}).get(device.guid)
                if self._command_lock.locked():
                    status = merge_offline_status_snapshot(
                        previous_state.status if previous_state else None,
                        cached_status,
                    )
                    online = previous_state.online if previous_state else True
                else:
                    try:
                        realtime_status = await self.client.refresh_fresh_air_realtime(
                            device.guid
                        )
                    except BroadAirAuthError:
                        raise
                    except (
                        BroadAirApiError,
                        BroadAirConnectionError,
                        BroadAirDataError,
                    ) as err:
                        self.logger.warning(
                            "Realtime refresh failed for %s (%s); "
                            "marking device offline",
                            device.name,
                            err,
                        )
                        status = merge_offline_status_snapshot(
                            previous_state.status if previous_state else None,
                            cached_status,
                        )
                        online = False
                    else:
                        if isinstance(realtime_status, dict):
                            status = merge_status_snapshot(
                                cached_status, realtime_status
                            )
                            online = True
                        else:
                            status = merge_offline_status_snapshot(
                                previous_state.status if previous_state else None,
                                cached_status,
                            )
                            online = False
                result[device.guid] = BroadAirDeviceState(
                    device=device,
                    status=status,
                    online=online,
                )
            return result
        except BroadAirAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except BroadAirError as err:
            raise UpdateFailed(str(err)) from err

    def resolve_device_guid(self, device_guid: str | None) -> str:
        """Resolve an optional service device GUID."""

        if device_guid:
            if any(device.guid == device_guid for device in self.devices):
                return device_guid
            raise HomeAssistantError(f"Unknown BROAD AIR device: {device_guid}")
        if len(self.devices) == 1:
            return self.devices[0].guid
        raise HomeAssistantError("device_guid is required when multiple devices exist")

    async def async_turn_on(self, device_guid: str | None = None) -> None:
        """Turn on a fresh air unit and refresh state."""

        guid = self.resolve_device_guid(device_guid)
        await self._run_control_command(
            lambda: self.client.turn_on_fresh_air(guid),
            device_guid=guid,
        )

    async def async_turn_off(self, device_guid: str | None = None) -> None:
        """Turn off a fresh air unit and refresh state."""

        guid = self.resolve_device_guid(device_guid)
        await self._run_control_command(
            lambda: self.client.turn_off_fresh_air(guid),
            device_guid=guid,
        )

    async def async_set_frequency(
        self,
        frequency: int,
        device_guid: str | None = None,
    ) -> None:
        """Set fresh air unit frequency and refresh state."""

        guid = self.resolve_device_guid(device_guid)
        frequency_range = self.frequency_range(guid)
        if not frequency_range.minimum <= frequency <= frequency_range.maximum:
            raise HomeAssistantError(
                "BROAD AIR frequency must be between "
                f"{frequency_range.minimum} and {frequency_range.maximum} Hz"
            )
        await self._run_control_command(
            lambda: self.client.set_fresh_air_frequency(guid, frequency),
            device_guid=guid,
        )

    def frequency_range(self, device_guid: str) -> FrequencyRange:
        """Return the resolved frequency range for a device."""

        device = next(device for device in self.devices if device.guid == device_guid)
        state = self.data.get(device_guid) if self.data else None
        return resolve_frequency_range(
            device=device.raw,
            status=state.status if state else None,
            override_min=self._frequency_min,
            override_max=self._frequency_max,
        )

    async def async_refresh_realtime(self, device_guid: str | None = None) -> None:
        """Request realtime data and refresh state."""

        guid = self.resolve_device_guid(device_guid)
        await self._run_control_command(
            lambda: self.client.refresh_fresh_air_realtime(guid),
            device_guid=guid,
        )

    async def _run_control_command(
        self,
        command: Callable[[], Awaitable[Any]],
        *,
        device_guid: str,
    ) -> None:
        """Run a control command serially, then refresh state."""

        async with self._command_lock:
            now = time.monotonic()
            cooldown_remaining = COMMAND_COOLDOWN_SECONDS - (
                now - self._last_command_at
            )
            if cooldown_remaining > 0:
                await asyncio.sleep(cooldown_remaining)
            try:
                result = await command()
                self._last_command_at = time.monotonic()
                if not self._apply_realtime_status(device_guid, result):
                    await self.async_request_refresh()
                self.hass.async_create_task(self._async_delayed_refresh(device_guid))
            except BroadAirError as err:
                raise HomeAssistantError(str(err)) from err

    def _apply_realtime_status(self, device_guid: str, status: Any) -> bool:
        """Apply a realtime status payload to coordinator data."""

        if not isinstance(status, dict):
            return False
        device = next(
            (candidate for candidate in self.devices if candidate.guid == device_guid),
            None,
        )
        if device is None:
            return False
        current_data = dict(self.data or {})
        current_state = current_data.get(device_guid)
        current_data[device_guid] = BroadAirDeviceState(
            device=device,
            status=merge_status_snapshot(
                current_state.status if current_state else None,
                status,
            ),
            online=True,
        )
        self.async_set_updated_data(current_data)
        return True

    async def _async_delayed_refresh(self, device_guid: str) -> None:
        """Refresh again after the cloud/device state has had time to settle."""

        await asyncio.sleep(COMMAND_SETTLE_REFRESH_SECONDS)
        try:
            status = await self.client.refresh_fresh_air_realtime(device_guid)
        except BroadAirError:
            await self.async_request_refresh()
            return
        if not self._apply_realtime_status(device_guid, status):
            await self.async_request_refresh()


def coordinator_from_config_entry(hass: HomeAssistant, entry) -> BroadAirCoordinator:
    """Build a coordinator from a config entry."""

    from datetime import timedelta

    scan_interval = int(
        entry.options.get("scan_interval", entry.data.get("scan_interval", 60))
    )
    return BroadAirCoordinator(
        hass,
        username=entry.data["username"],
        password=entry.data["password"],
        base_url=entry.options.get(CONF_BASE_URL, entry.data.get(CONF_BASE_URL)),
        verify_ssl=entry.options.get(CONF_VERIFY_SSL, entry.data.get(CONF_VERIFY_SSL)),
        frequency_min=int(entry.options.get(CONF_FREQUENCY_MIN, 0)) or None,
        frequency_max=int(entry.options.get(CONF_FREQUENCY_MAX, 0)) or None,
        update_interval=timedelta(seconds=scan_interval),
    )
