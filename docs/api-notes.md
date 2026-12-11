# Official API Notes

Source material:

- Official ASP.NET Help page: `https://broadair.remotcon.mobi/Help`
- Official Android package `jmg.comcom.yuanda.yuanda` version 6.7
- Live verification with a real BROAD AIR account on 2026-05-13

## Base URL

The official endpoints observed in the Android package (`AFNUtils.js`) and ASP.NET Help page resolve to the same backend host:

- Active default endpoint (verified live on 2026-12-11):

```text
https://broadair.remotcon.mobi:8101
```

  Login, device list (`Equipment/GetEquipmentsList`), and realtime status (`Equipment/GetFreshAirStatus` and `SetFreshAir` `sjx=1`) all succeed on port `8101`. The DigiCert DV TLS certificate matches `broadair.remotcon.mobi`, so SSL verification is enabled by default (`DEFAULT_VERIFY_SSL = True`) while remaining configurable in options for older endpoints.

- Legacy Android app endpoint:

```text
https://broadcleanair.net:8103
```

  Previously used by Android APK 6.7 (`AFNUtils.js`), but began returning HTTP `404` for `/api/*` endpoints on 2026-12-10.

- Public Help page endpoint:

```text
https://broadair.remotcon.mobi
```

  Hosts the public ASP.NET `/Help` page and accepts login/device-list requests, but `Equipment/GetFreshAirStatus` returned `获取失败` (`Code: 500`) during 2026-12-11 verification.

## Login

Endpoint:

```text
POST /api/Account/Login
```

Payload:

```json
{
  "user_id": "<phone-or-user-id>",
  "pass_word": "<password>",
  "token": "8q7l82AxXB8Qo99vesUUvy1ED5tIuPT31NoIL6ZE5THH7clkfN",
  "nonce": "<six digits>",
  "timestamp": "<unix seconds>",
  "sign": "md5(token + nonce + timestamp)"
}
```

The returned `Body.Data.token` is the session token used as a `token` request header for subsequent calls.

The server rejects login signatures when the timestamp drifts too far from its clock. The integration reads the API server `Date` header before signing login requests and falls back to local time only if that probe fails.

## Fresh Air Device List

Endpoint:

```text
POST /api/Equipment/GetEquipmentsList
```

Headers:

```text
token: <session-token>
```

Payload:

```json
{
  "user_id": "<user-id>",
  "eqType": "02",
  "pageIndex": "1",
  "pageSize": "10"
}
```

`eqType` values observed in the app:

- `01`: air quality monitor
- `02`: fresh air unit
- `03`: portable fresh lung device

The response wraps `Body.Data` as a JSON-encoded string.

## Fresh Air Status

Endpoint:

```text
POST /api/Equipment/GetFreshAirStatus
```

Headers:

```text
token: <session-token>
```

Payload:

```json
{
  "user_id": "<user-id>",
  "eq_guid": "<device-guid>",
  "eq_name": "",
  "city": "",
  "pageIndex": "1",
  "pageSize": "10",
  "codeinfo": "",
  "time": "<unix-ms>"
}
```

The response wraps `Body.Data` as a JSON-encoded object. Useful fields observed during live verification include:

- `TEMP_INDOOR1`
- `TEMP_INDOOR2`
- `TEMP_OUTDOOR`
- `TEMP_FAIR`
- `TEMP_EXHAUST`
- `SUPPLY_AIR_TEMP`
- `INDOOR_HUMIDITY`
- `SUPPLY_AIR_HUMIDITY`
- `CO2_CONCENTRATION`
- `OUT_PM2.5`
- `PATICLE_CCT_2_5`
- `RT_VOLUME`
- `FREQUENCY_RUN`
- `FREQUENCY_SET`
- `POWER_USED_RT`
- `RT_HOT_RECOVERY`
- `FAULT`

Observed status cleanup in the Home Assistant integration:

- `TEMP_INDOOR2=-25` and `SUPPLY_AIR_TEMP=-45` behave like missing-sensor
  placeholders on the verified SQ260 device, so they are exposed as unknown.
- `INDOOR_HUMIDITY=0` and `SUPPLY_AIR_HUMIDITY=0` are treated as missing
  humidity readings rather than real 0% humidity.
- `OUT_PM2.5=140000` appears to be scaled by 1000, so it is exposed as
  `140.0 ug/m3`.
- The device list can report `online=0` and `GetFreshAirStatus` can return a
  days-old cached snapshot even while the unit is online. The Home Assistant
  coordinator therefore treats `SetFreshAir` (`sjx=1`) as the live hardware
  probe and merges its telemetry with outdoor fields (`OUT_PM2.5`,
  `OUTAREANAME`, `OUTPM03L`) from `GetFreshAirStatus`, marking the `online`
  binary sensor `off` when the realtime hardware probe fails.
- Error codes `600`, `700`, and `800` indicate auth/session expiry (with `500`
  treated as auth only when the message references `token`); non-token `500`
  device/API errors raise `BroadAirApiError` without clearing the session token.
- Secondary indoor temperature, supply air temperature, humidity sensors,
  indoor PM2.5, set frequency, and realtime heat recovery are disabled by
  default for this model because they are placeholders, duplicate controls, or
  niche diagnostics in current live data.

## Control API For Phase 2

Endpoint:

```text
POST /api/Equipment/SetFreshAir
```

Payload:

```json
{
  "eq_guid": "<device-guid>",
  "sjx": "<operation>",
  "cs": "<value>"
}
```

Operations observed in the official app:

- `1`: get realtime data; `cs` is the current timestamp in milliseconds
- `2`: power off
- `3`: power on
- `4`: set frequency / manual mode
- `20`: update automatic tuning configuration
- `23`: enable automatic CO2/freshness tuning path

The realtime operation can return a fresh status payload in the same wrapped
response shape as normal status reads. The Home Assistant integration applies
that payload directly to the coordinator cache after control commands and uses
the same realtime operation for delayed post-command refreshes, while retaining
normal status polling as the fallback path.

## Frequency Range Capability

`GetFreshAirStatus` did not expose frequency min/max fields on the verified
`SQ260` device, and `GetEqModelList` only returned available product model
names. The integration still checks common API field names such as
`FREQUENCY_MIN` and `FREQUENCY_MAX` first in case other devices or future API
versions expose them.

Resolution order:

1. Options override (`frequency_min` and `frequency_max`) when both are valid.
2. API status fields when a valid min/max pair exists.
3. Known model table, currently `SQ260` and `SQ260-C1` as `20-50 Hz`.
4. Default fallback `0-100 Hz`.

Control is intentionally deferred because it changes device state and needs more guardrails and live review.

Phase 2 now wraps the low-risk control surface in explicit Home Assistant services. Live mutation of real hardware should still be reviewed deliberately before adding direct switch or number entities.

### Transport failures and retry policy

API requests have a 10-second connection budget within a 30-second total
timeout (15 seconds for realtime `SetFreshAir` `sjx=1` hardware probes). Transient connection-establishment failures can retry once after two
seconds. Device-list and status reads also retry once on timeouts, server
disconnects, or HTTP 502/503/504. The control endpoint is eligible for transport
retry only when the connection could not be established. A timeout while
waiting for headers or reading the body can leave the command's outcome
unknown. HTTP redirects are rejected to keep retries attributable to a single
endpoint.

Diagnostics report the operation, failure stage, attempt and elapsed time
without logging credentials, payloads or device identifiers. The
`request_or_response_headers` stage can include waiting for the server after
sending the request. A transport retry can recover a failed connection but
does not replay a command whose outcome is unknown.
