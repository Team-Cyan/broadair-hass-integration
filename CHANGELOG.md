# Changelog

## 0.2.7 - 2026-12-11

- Poll realtime device telemetry (`SetFreshAir` `sjx=1`) on every coordinator
  refresh and merge outdoor weather fields from `GetFreshAirStatus` so sensors
  do not get stuck on stale cloud database snapshots.
- Drive the `online` binary sensor from live hardware probe reachability instead
  of hardcoding `True`, preserving the last live telemetry snapshot while offline.
- Treat `600`/`700`/`800` (and token-related `500` responses) as auth errors
  without resetting the session token on generic `500` device/API failures, and
  raise `ConfigEntryAuthFailed` when credentials expire.
- Use a 15-second timeout for realtime probes, auto-reload the integration when
  options change, enable `DEFAULT_VERIFY_SSL = True` for `broadair.remotcon.mobi:8101`,
  and migrate deprecated concentration unit constants to `UnitOfDensity` /
  `UnitOfRatio`.

## 0.2.6 - 2026-12-11

- Switch the default BROAD AIR API base URL from `https://broadcleanair.net:8103`
  (returning HTTP 404 since 2026-12-10) to the active official endpoint
  `https://broadair.remotcon.mobi:8101`.
- Update API notes and Chinese/English READMEs to document the active endpoint.

## 0.2.5 - 2026-11-19

- Log cloud request stages, elapsed time, and retry decisions.
- Retry transient connection failures and read-only requests within a fixed budget.
- Publish stable tags as GitHub Releases with a Home Assistant installation ZIP.

## 0.2.4 - 2026-06-26

- Apply realtime refresh payloads directly to the coordinator state cache after
  control commands.
- Use the realtime refresh endpoint for delayed post-command refreshes so power,
  running, airflow, and realtime power entities recover faster from cached
  status responses.

## 0.2.3 - 2026-05-17

- Disable placeholder or low-value SQ260 sensors by default while keeping them
  available for manual opt-in from Home Assistant entity settings.

## 0.2.2 - 2026-05-15

- Resolve target frequency ranges per device from options, API status fields,
  known model capabilities, or a default fallback.
- Add options for manual frequency range overrides when the cloud API does not
  expose min/max metadata.

## 0.2.1 - 2026-05-15

- Reauthenticate and retry once when the BROAD AIR cloud invalidates a session
  token.
- Remove the realtime refresh button; polling and post-command refreshes now
  keep state current automatically.
- Serialize rapid control commands instead of raising a cooldown error.
- Resolve target frequency ranges from options, API status fields when
  available, known model capabilities, or a conservative default.
- Filter placeholder temperature values and scale the outdoor PM2.5 field.
- Treat impossible 0% humidity readings as unknown and report online when
  coordinator status polling succeeds.

## 0.2.0 - 2026-05-15

- Add Home Assistant UI controls for power, target frequency, and realtime refresh.
- Add diagnostics with sensitive fields redacted.
- Add reauthentication flow for expired or changed BROAD AIR credentials.
- Document HACS custom repository installation.
- Add CI checks for linting, tests, and Python bytecode compilation.

## 0.1.0

- Add initial BROAD AIR cloud login, device discovery, polling sensors, binary
  sensors, and service-level control actions.
