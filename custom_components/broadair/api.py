"""Async client for the official BROAD AIR cloud API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import aiohttp

APP_TOKEN = "8q7l82AxXB8Qo99vesUUvy1ED5tIuPT31NoIL6ZE5THH7clkfN"
_LOGGER = logging.getLogger(__name__)
_REQUEST_ATTEMPTS = 2
_RETRY_DELAY_SECONDS = 2
_DEFAULT_TIMEOUT_SECONDS = 30
_REALTIME_TIMEOUT_SECONDS = 15
_RETRYABLE_READ_STATUSES = {502, 503, 504}
_READ_ENDPOINTS = {"Equipment/GetEquipmentsList", "Equipment/GetFreshAirStatus"}

FRESH_AIR_EQ_TYPE = "02"
OPERATION_REFRESH_REALTIME = "1"
OPERATION_TURN_OFF = "2"
OPERATION_TURN_ON = "3"
OPERATION_SET_FREQUENCY = "4"
_CONTROL_OPERATIONS = {
    OPERATION_REFRESH_REALTIME: "refresh_realtime",
    OPERATION_TURN_OFF: "turn_off",
    OPERATION_TURN_ON: "turn_on",
    OPERATION_SET_FREQUENCY: "set_frequency",
}


class BroadAirError(Exception):
    """Base exception for BROAD AIR API failures."""


class BroadAirAuthError(BroadAirError):
    """Raised when authentication fails."""


class BroadAirApiError(BroadAirError):
    """Raised when the API returns an error response."""


class BroadAirConnectionError(BroadAirError):
    """Raised when the API cannot be reached."""


class BroadAirDataError(BroadAirError):
    """Raised when the API returns malformed data."""


@dataclass(slots=True, frozen=True)
class BroadAirDevice:
    """Fresh air device returned by the cloud."""

    guid: str
    name: str
    model: str | None
    product_name: str | None
    online: bool | None
    raw: Mapping[str, Any]


def build_login_signature(
    *,
    app_token: str = APP_TOKEN,
    nonce: str,
    timestamp: str,
) -> str:
    """Build the login signature used by the official app."""

    return hashlib.md5(f"{app_token}{nonce}{timestamp}".encode()).hexdigest()


def parse_wrapped_json(value: Any) -> Any:
    """Parse API fields that wrap JSON as a string."""

    if value in (None, ""):
        return None
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError as err:
        raise BroadAirDataError("API returned invalid JSON in Body.Data") from err


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "online"}:
        return True
    if text in {"0", "false", "no", "offline"}:
        return False
    return None


def _is_auth_error(code: Any, message: str) -> bool:
    """Return whether an API status code indicates invalid or expired auth."""

    return code in {600, 700, 800} or (code == 500 and "token" in message.lower())


class BroadAirApiClient:
    """Small async wrapper around BROAD AIR cloud endpoints."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        username: str,
        password: str,
        base_url: str,
        verify_ssl: bool,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._verify_ssl = verify_ssl
        self._token: str | None = None

    @property
    def token(self) -> str | None:
        """Return the current session token."""

        return self._token

    async def login(self) -> None:
        """Authenticate and cache the returned session token."""

        timestamp = str(await self._server_timestamp())
        nonce = f"{random.randint(0, 999999):06d}"
        payload = {
            "user_id": self._username,
            "pass_word": self._password,
            "token": APP_TOKEN,
            "nonce": nonce,
            "timestamp": timestamp,
            "sign": build_login_signature(nonce=nonce, timestamp=timestamp),
        }
        data = await self._request("Account/Login", payload, include_token=False)
        token = data.get("token") if isinstance(data, dict) else None
        if not token:
            raise BroadAirAuthError("Login succeeded without a session token")
        self._token = str(token)

    async def _server_timestamp(self) -> int:
        """Return server-aligned epoch seconds for the login signature."""

        url = f"{self._base_url}/api/Account/Login"
        try:
            async with self._session.head(
                url,
                ssl=self._verify_ssl,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                date_header = response.headers.get("Date")
        except (TimeoutError, aiohttp.ClientError):
            return int(time.time())
        if not date_header:
            return int(time.time())
        try:
            return int(parsedate_to_datetime(date_header).timestamp())
        except (TypeError, ValueError, AttributeError):
            return int(time.time())

    async def get_fresh_air_devices(self) -> list[BroadAirDevice]:
        """Return fresh air devices bound to the current account."""

        data = await self._request(
            "Equipment/GetEquipmentsList",
            {
                "user_id": self._username,
                "eqType": FRESH_AIR_EQ_TYPE,
                "pageIndex": "1",
                "pageSize": "100",
            },
        )
        parsed = parse_wrapped_json(data)
        if not isinstance(parsed, list):
            raise BroadAirDataError("Device list is not a list")
        devices: list[BroadAirDevice] = []
        for item in parsed:
            if not isinstance(item, dict) or not item.get("eq_guid"):
                continue
            devices.append(
                BroadAirDevice(
                    guid=str(item["eq_guid"]),
                    name=str(
                        item.get("eq_name") or item.get("product_name") or "Fresh Air"
                    ),
                    model=str(item["product_model"])
                    if item.get("product_model")
                    else None,
                    product_name=str(item["product_name"])
                    if item.get("product_name")
                    else None,
                    online=_as_bool(item.get("online")),
                    raw=item,
                )
            )
        return devices

    async def get_fresh_air_status(self, device_guid: str) -> dict[str, Any]:
        """Return realtime status for one fresh air device."""

        data = await self._request(
            "Equipment/GetFreshAirStatus",
            {
                "user_id": self._username,
                "eq_guid": device_guid,
                "eq_name": "",
                "city": "",
                "pageIndex": "1",
                "pageSize": "10",
                "codeinfo": "",
                "time": str(int(time.time() * 1000)),
            },
        )
        parsed = parse_wrapped_json(data)
        if not isinstance(parsed, dict):
            raise BroadAirDataError("Fresh air status is not an object")
        return parsed

    async def refresh_fresh_air_realtime(
        self, device_guid: str
    ) -> dict[str, Any] | None:
        """Ask the device for realtime data through the control endpoint."""

        result = await self.set_fresh_air_control(
            device_guid,
            operation=OPERATION_REFRESH_REALTIME,
            value=str(int(time.time() * 1000)),
        )
        parsed = parse_wrapped_json(result)
        if parsed is None:
            return None
        if not isinstance(parsed, dict):
            raise BroadAirDataError("Realtime refresh did not return an object")
        return parsed

    async def turn_on_fresh_air(self, device_guid: str) -> Any:
        """Turn on a fresh air unit."""

        return await self.set_fresh_air_control(
            device_guid,
            operation=OPERATION_TURN_ON,
            value="",
        )

    async def turn_off_fresh_air(self, device_guid: str) -> Any:
        """Turn off a fresh air unit."""

        return await self.set_fresh_air_control(
            device_guid,
            operation=OPERATION_TURN_OFF,
            value="",
        )

    async def set_fresh_air_frequency(self, device_guid: str, frequency: int) -> Any:
        """Set a fresh air unit frequency."""

        return await self.set_fresh_air_control(
            device_guid,
            operation=OPERATION_SET_FREQUENCY,
            value=str(frequency),
        )

    async def set_fresh_air_control(
        self,
        device_guid: str,
        *,
        operation: str,
        value: str,
    ) -> Any:
        """Send a raw `SetFreshAir` operation."""

        return await self._request(
            "Equipment/SetFreshAir",
            {
                "eq_guid": device_guid,
                "sjx": operation,
                "cs": value,
            },
        )

    async def _request(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        include_token: bool = True,
        retry_auth: bool = True,
    ) -> Any:
        headers = {"Content-Type": "application/json"}
        if include_token:
            if not self._token:
                await self.login()
            headers["token"] = self._token or ""
        envelope = await self._post(path, payload, headers)

        if not isinstance(envelope, dict):
            raise BroadAirDataError("API response is not an object")
        head = envelope.get("Head")
        if not isinstance(head, dict):
            raise BroadAirDataError("API response is missing Head")
        code = head.get("Code")
        if code != 200:
            message = str(head.get("Msg") or "BROAD AIR API error")
            if _is_auth_error(code, message):
                if include_token and retry_auth:
                    self._token = None
                    await self.login()
                    return await self._request(
                        path,
                        payload,
                        include_token=include_token,
                        retry_auth=False,
                    )
                raise BroadAirAuthError(message)
            raise BroadAirApiError(message)
        body = envelope.get("Body")
        if not isinstance(body, dict):
            raise BroadAirDataError("API response is missing Body")
        return body.get("Data")

    async def _post(
        self, path: str, payload: Mapping[str, Any], headers: Mapping[str, str]
    ) -> Any:
        operation = path
        is_realtime_refresh = False
        if path == "Equipment/SetFreshAir":
            sjx = str(payload.get("sjx"))
            operation = _CONTROL_OPERATIONS.get(sjx, "control")
            is_realtime_refresh = sjx == OPERATION_REFRESH_REALTIME
        read_only = path in _READ_ENDPOINTS
        timeout_seconds = (
            _REALTIME_TIMEOUT_SECONDS
            if is_realtime_refresh
            else _DEFAULT_TIMEOUT_SECONDS
        )
        url = f"{self._base_url}/api/{path}"

        for attempt in range(1, _REQUEST_ATTEMPTS + 1):
            started = time.monotonic()
            stage = "request_or_response_headers"
            try:
                async with self._session.post(
                    url,
                    json=dict(payload),
                    headers=headers,
                    ssl=self._verify_ssl,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=timeout_seconds, connect=10),
                ) as response:
                    stage = "http_status"
                    if 300 <= response.status < 400:
                        raise BroadAirApiError("Unexpected BROAD AIR API redirect")
                    response.raise_for_status()
                    stage = "response_body"
                    envelope = await response.json(content_type=None)
            except (TimeoutError, aiohttp.ClientError) as err:
                before_send = isinstance(
                    err, (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError)
                )
                if before_send:
                    stage = "connect"
                retryable = before_send or (
                    read_only
                    and (
                        isinstance(err, (TimeoutError, aiohttp.ServerDisconnectedError))
                        or isinstance(err, aiohttp.ClientResponseError)
                        and err.status in _RETRYABLE_READ_STATUSES
                    )
                )
                retry = (
                    retryable
                    and not isinstance(err, aiohttp.ClientSSLError)
                    and attempt < _REQUEST_ATTEMPTS
                )
                _LOGGER.log(
                    logging.WARNING if retry else logging.DEBUG,
                    "BROAD AIR %s attempt %d/%d failed stage=%s error=%s "
                    "elapsed=%.2fs retry=%s",
                    operation,
                    attempt,
                    _REQUEST_ATTEMPTS,
                    stage,
                    type(err).__name__,
                    time.monotonic() - started,
                    retry,
                )
                if retry:
                    await asyncio.sleep(_RETRY_DELAY_SECONDS)
                    continue
                reason = type(err).__name__
                if isinstance(err, aiohttp.ClientResponseError):
                    reason = f"HTTP {err.status}"
                elif isinstance(err, TimeoutError):
                    reason = f"{reason} (timeout)"
                raise BroadAirConnectionError(
                    f"BROAD AIR {operation} failed at {stage}: {reason} "
                    f"(attempt {attempt}/{_REQUEST_ATTEMPTS}, "
                    f"{time.monotonic() - started:.2f}s)"
                ) from err

            _LOGGER.debug(
                "BROAD AIR %s received response attempt=%d elapsed=%.2fs",
                operation,
                attempt,
                time.monotonic() - started,
            )
            return envelope
