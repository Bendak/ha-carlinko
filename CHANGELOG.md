# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.23] - 2026-12-25

### Fixed

- Remote-control commands no longer fail with `0x44 No operation permission` on a shared (non-owner) CarLinko account. Such an account has an authorisation window (`beginTime`/`endTime` on `/user/vehicle`) and the T-Box refuses every `74xx` command until the app tells it how long that window still runs: a `7801` frame carrying `00` + the seconds left in `endTime` (UTC, 4 bytes big-endian), encrypted exactly like a `74xx` frame. On `0x44` the integration now sends that `7801` handshake, and on its `<deviceSn>__780100` ack resends the refused command once (behaviour captured from the official app 1.14.10); a refused handshake, an owner account or a missing/expired `endTime` leave the original `0x44`, which then still goes through the existing re-login-and-retry path

## [0.1.22] - 2026-12-21

### Added

- `data_age` diagnostic sensor (min): minutes since the car last sent a status frame whose content changed, so a silent T-Box reads as stale data instead of a frozen last value

### Fixed

- The `Online` binary sensor now follows `GET /user/vehicle/isOnline/{id}` — the same answer behind the official app's "device network" error: it goes off when the cloud says the T-Box is offline instead of staying on from the last frame. It is polled at startup too (not only every 15 min), the entity no longer goes unavailable while stale, and a status frame whose content changed is what turns it back on: the cloud replays its cached blob on every `action:6`/REST call, so an identical replay no longer counts as the car talking (nor resets `data_age`)
- Location is no longer taken from junk coordinates: a T-Box without a GPS fix answers `/maps/deviceLocate` with `0000` and out-of-range values (e.g. lat 104.33, lng 217.26). Anything outside ±90/±180 or 0,0 is discarded, stored junk coordinates are purged and the map entity is only created once a valid fix has been received — a T-Box that never reports a real position no longer gets a fake `device_tracker` writing a point per minute to the recorder

## [0.1.21] - 2026-12-19

### Added

- `regen_power` diagnostic sensor (kW): braking power fed back to the pack, read from the bidirectional charge-power field (blob bytes 62–63) while the T-Box reports an idle `charge_state` and no connector (`charge_mode` 0) — the state the value was verified in on an Omoda E5. A charging session reads 0 kW; other or unknown `charge_state` values stay unknown instead of a made-up 0. Models whose idle frames keep the pair at 0 (J5 dataset) read a flat 0. `charge_power` is unchanged (charging sessions only)

## [0.1.20] - 2026-12-16

### Fixed

- A control command refused with `50006` retries once after a fresh login and then reports a command error, instead of the cloud code being treated as a stale-token/password failure

## [0.1.14] - 2026-12-16

### Fixed

- Home Assistant 2026.12 compatibility: climate entities use the `native_*` temperature API (`native_target_temperature`, `_attr_native_temperature_unit`; deprecated names removed in HA 2027.11) while still exposing the legacy names on cores below HA 2026.11 (down to the supported HA 2026.8 minimum)
- Device registry lookups and removals are now scoped to the integration's config entry, matching HA 2026.8 single-config-entry devices (`async_get_device_by_identifier`, `async_remove_device`; the legacy `async_get_device` and `remove_config_entry_id` calls are removed in HA 2027.8)
- Encode the A/C target temperature (`7411`) from the vehicle's A/C caps (`TemperatureStepValue`): `step >= 1` (whole-degree T-Box, e.g. Jaecoo 7) sends the raw °C byte — live-tested on Jaecoo 7 (the offset byte is refused with `result=01`); `step < 1` or a missing/unusable step keeps the 0.1.13 `0x80 + 2 × °C` byte (half-degree T-Box, e.g. Jaecoo J5). Status-blob decoding is unchanged and caps-unaware (raw 15 °C / 31 °C decode as `None` / `15.5 °C`)
- `climate.set_temperature` honours the `hvac_mode` kwarg: unsupported modes are rejected, `hvac_mode: off` sends `741000` and skips the setpoint (a setpoint would turn the A/C back on), and a cooling request sends only the setpoint (the T-Box powers the A/C on when it receives one — verified live on Jaecoo 7, unverified on other T-Box generations); non-finite temperatures and out-of-range encodings are rejected

## [0.1.13] - 2026-12-14

### Fixed

- Encrypt `74xxxx` remote-control payloads with AES-128-ECB (`66` + nonce + ciphertext of zero-padded opcode, VIN, and CarLinko user id) for updated T-Box firmware, parse T-Box replies into structured verdicts, fall back automatically on `__7404` encoding mismatch, and refresh the session once on `0x44` permission refusal
- Encode A/C target temperature (`7411`) using the app's half-degree format (`0x80 + 2 × °C`, supporting 0.5 °C steps and `15.5–30.5 °C` caps) and decode half-degree status byte 24 (`(b24 & 0x7F) / 2`) while preserving raw `16–30 °C` decoding

## [0.1.12] - 2026-09-07

### Added

- **Windshield heat** and **Steering wheel heat** options let users follow the CarLinko app, show those switches on cars whose dashboard has the feature, or hide them

## [0.1.11] - 2026-09-07

### Added

- **Rear seat heat** and **Rear seat vent** options let users follow the CarLinko app, show both rear controls on dashboard-capable cars, or hide them
- Windshield heat and steering wheel heat switches, including live on/off state

### Changed

- Rear seat heat and vent controls now show their current Off, Low, Medium, or High state

## [0.1.10] - 2026-09-06

### Changed

- Device tracker no longer uses the deprecated `location_name` property (removed in Home Assistant 2027.7). Reverse-geocoded address is now the `address` attribute; tracker state follows GPS zones (`home` / `not_home` / named zone)

### Fixed

- Rear seat heat/vent selects follow `RearHeater` / `RearVent` (and their level lists) from `vehicleControlConfig`. Driver caps are no longer copied onto rear when those flags are false; a missing level list still means L1–L3. Cars that only gained rear selects from the v0.1.9 workaround lose those entities after reload

## [0.1.9] - 2026-09-05

### Changed

- When driver seat heat/vent caps are present but cloud `RearHeater` / `RearVent` flags are false, mirror driver levels onto rear L/R selects (interim until the app’s rear mapping is confirmed)

## [0.1.8] - 2026-09-04

### Added

- **Front** image entity: caches the vehicle Front CDN render from `/user/vehicle` (`vehicleImgConfig`) once in the integration store and exposes it as an HA `image` entity
- **Side** and **Top** image entities from the same `vehicleImgConfig` (download-once cache per angle)

## [0.1.7] - 2026-09-02

### Added

- Last REST **query** snapshots in RAM for diagnostics (`METHOD /path` → `request` / `response`, including failures). Login and `remoteControl` are not stored (logs only). `POST /maps/deviceLocate` is recorded as a search.

### Changed

- Diagnostics payload is `entry` (HA data + options), `store` (persist file, vehicle-filtered on device dump), `entities` (per vehicle), `account` / `vehicles` (`details` + `api`)
- Stop persisting the full `/user/vehicle` row as `api_row`; leftover rows are stripped on the next store save
- `ApiClient._get` supports `signed=False` for `GET /pub/timestamp`; `login` uses `_post` (HMAC, no token) instead of a raw `session.post`

## [0.1.6] - 2026-09-01

### Added

- **API contract fidelity:** signed requests send `version`; login / remoteControl JSON bodies include `timestamp`; `isOnline` signs path id as `id`
- **Server clock skew** via `GET /pub/timestamp` (applied to signed timestamps)
- **WS URL discovery** via `GET /netty/getConnect/2/{deviceSn}` (`http→ws` rewrite; region template fallback)
- **REST telemetry fallback** `GET /user/vehicle/state/{vehicleId}` when a vehicle’s WebSocket is disconnected
- Persist full `/user/vehicle` row as `api_row` for diagnostics (`api_profile`, VIN redacted)
- Global notice variants (omit `vehicleId`) on `ApiClient` and optional `vehicle_id` on `carlinko.get_notices`

### Changed

- **ApiClient** HTTP layer refactored: shared private `_get` / `_post` and auth-retry helpers replace nested per-endpoint request closures; public API unchanged
- **Multi-vehicle IDs:** removed global `ApiClient.vehicle_id` / `device_sn` and store top-level mirrors; `vehicles[<id>].device_sn` is the only source of truth; control / locate / WS require an explicit vehicle
- **SN from fleet list:** read `/user/vehicle`.`deviceId` (not `deviceSn`); empty refresh no longer wipes a stored SN

### Fixed

- Empty `device_sn` in storage when the API returns `deviceId` only (broke locate / remoteControl / firmware for those accounts)
- `getConnect` URLs returned as `http://…:4002` were dropped; now rewritten to `ws://` before connect

## [0.1.5] - 2026-08-31

### Added

- **Device tracker** (`location`) via `POST /maps/deviceLocate`: capability probed once at setup (`50049` = unsupported; `50052` = supported but no fix yet), then refreshed every 15 minutes when online; upgrades pick up the entity after reload
- **Operational notices** (types vehicle/control): poll every 5 minutes, `notice_unread` sensor, `carlinko_notice` bus event for new rows, and `carlinko.get_notices` service (marketing/CMS inboxes ignored)
- **Service history**: summary sensors (last/next service date and odometer, last project) refreshed every 12 hours; `carlinko.get_maintain_history` / `carlinko.get_maintain_details` for on-demand lists
- **Firmware status** (read-only): check at startup and every 24 hours plus `carlinko.check_firmware`; exposes update-available / offered version / upgrading — does not download or start OTA

## [0.1.4] - 2026-08-31

### Changed

- Removed the **Updated** timestamp sensor; last refresh time remains in vehicle state (`updated`, `updated_ts`) and in diagnostics export (`last_update_ts`, `live_state`) without a dedicated entity that updated every telemetry frame
- Logging overhauled to match [docs/logging.md](docs/logging.md): config-flow and reauth failures log at **warning**; setup, reload, unload, fleet, and capability changes log **info** milestones; auth failures include **source** and **starting reauth flow** at **error**; remote control and local cost-number actions log at the entity layer. Recommended day-to-day: `custom_components.carlinko: info`; use **debug** for path tracing or **warning** for problems-only tails
- **Reconfigure** removed from the integration menu; update credentials via **Re-authenticate** when prompted. **Region** is set only when adding the integration (not in Configure options)
- Non-English UI copy in all **15** locale files was reviewed and rewritten (**LLM-assisted**, automotive / Home Assistant context) to replace the initial bulk machine translation; [`scripts/generate_translations.py`](scripts/generate_translations.py) still only fills **missing** keys and does not overwrite existing strings
- Seat heat and vent select labels use **Off / Low / Medium / High** (and equivalent strings in all 15 UI locales) instead of numbered levels; automation state values remain `off`, `l1`, `l2`, `l3`
- Dropped the redundant **Engine on** binary sensor (use the **Engine** switch). Defrost and front seat heat/vent binaries remain only when the matching remote control is unavailable; with control caps they are replaced by the Defog switch / seat selects

## [0.1.3] - 2026-08-28

### Changed

- Charging tariff and petrol price number entities use **0.01** step (was whole numbers)

## [0.1.2] - 2026-08-28

### Added

- Diagnostics export includes redacted live vehicle state, resolved entity values, and registered Home Assistant entities (`entity_id`, state, attributes) per vehicle

### Changed

- Diagnostic sensors (12V, HV state, tyre temps, charge details, consumption, last updated, and related) are enabled by default on new installs; they remain under the Diagnostic entity category

### Fixed

- Cost configuration numbers (charging tariff, petrol price, petrol economy) default to **0** when unset instead of hard-coded regional sample values

## [0.1.1] - 2026-08-28

### Added

- UI translations for 15 Home Assistant locales (`en` plus `ar`, `es`, `fa`, `fr`, `he`, `id`, `kk`, `ms`, `pt`, `ru`, `th`, `vi`, `zh-Hans`, `zh-Hant`), aligned with CarLinko app languages (Simplified and Traditional Chinese as separate HA files)
- Translation key-parity tests (`tests/test_translations.py`, `tests/test_generate_translations.py`)
- Scripts to machine-fill missing locale strings from `en.json` (`scripts/generate_translations.py`, `scripts/fix_translation_placeholders.py`); default run preserves existing non-empty strings; `--force` re-translates all
- README language table and CONTRIBUTING translation workflow; `deep-translator` in `requirements-dev.txt`
- Broader debug/info/warning logging for setup, REST, WebSocket, coordinator lifecycle, entity fleet changes, and config flow; shared `partial_id()` for redacted IDs in logs; README notes on optional sub-loggers

### Fixed

- WebSocket connect uses aiohttp `ClientWSTimeout` (removes deprecation warnings under pytest)
- CI workflow uses current GitHub Actions (`checkout@v7`, `setup-python@v7`, inline pre-commit) for Node 24 runner compatibility

## [0.1.0] - 2026-08-28

### Added

- Native Home Assistant custom integration under `custom_components/carlinko/`
- Config flow (email / password / region) with reauthentication when the session or password is invalid
- WebSocket push coordinator (`cloud_push`) and spec-driven entities
- Diagnostics download (redacted)
- Protocol package shared with the optional `engine/` CLI harness

### Changed

- Product surface is the HA integration; `engine/` remains a dev-only harness
