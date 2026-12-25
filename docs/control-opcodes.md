# CarLinko remote-control opcodes — Blutter jump table

Recovered from Dart AOT (`send_vehicle_control_data_utils.dart::assembledSendData`) plus
`vcLoadingMessage` / `VehicleControlActionEnum` labels. These are the `data` values for
`POST /user/vehicle/remoteControl`.

**Live-confirmed on this project:** A/C on `741001` / off `741000` (2026-08). Right rear vent `741E02` / `741E00` (blob 41). Left rear heat `741702` / `741700` (blob 34). Rear right heat dash-confirmed on blob 36 (`7419` not remotely sent). Windshield / wheel heat dash-confirmed on blob 64 / 65 (`7423` / `7424` opcodes still Blutter). Stop charging
`742701` was previously confirmed from an app log string. Other rows are **Blutter-mapped** —
verify on an awake car before trusting them.

**Runtime wiring:** hex for integrated controls lives on
[`EntitySpec.commands`](../custom_components/carlinko/models/entity_specs.py)
(action → opcode). This document is the **complete** named-key catalog (used and unused).

Verify by calling `ApiClient.send_control(hex)` from `engine/` (`python entrypoint.py --seat-test vent-rr`) or `EntityPublisher.log_command(key, action)`.

## Format

```
74 <CMD> <STATE>        (6 hex chars; temp set is 7411 + encoding picked from A/C caps step: raw °C byte when step >= 1, e.g. 22.0 °C = 741116; 0x80 + 2 × °C otherwise (step < 1 or unusable/missing), e.g. 22.0 °C = 7411AC)
  74      = control-command prefix
  <CMD>   = command id
  <STATE> = 00 off/close · 01 on/open · 02/03 extra mode/level
```

Init handshake (no actuation): `2301`, `24`, `77` — sent plaintext (not yet automated in `ApiClient.send_control`).

### Encrypted request body (`74` actuation commands)

Current T-Box firmware rejects plaintext `74` actuation commands. For `74` commands, the `POST /user/vehicle/remoteControl` `data` field is AES-128-ECB encrypted:

```
frame = bytes.fromhex(opcode) + VIN(ascii) + userId(ascii)   # zero-padded to a 16-byte multiple
key   = bytes.fromhex("A0F47CB6677BE6A3" + nonceHex)         # nonceHex = 8 random bytes (16 hex chars)
data  = "66" + nonceHex + AES_128_ECB(key, frame).hex()
```

### T-Box reply format

Even when the cloud returns `code == "0000"`, the T-Box verdict is returned in `data` as `<deviceSn>__<tail>`:

```
<deviceSn>__<OPCODE><RESULT>   # full verdict: 00 = accepted, 44 = no operation permission, other = refusal (e.g. 2A = vehicle in motion)
<deviceSn>__74<RESULT>         # bare 2-byte frame/encoding rejection (e.g. __7404 when plaintext/encrypted mode mismatches firmware)
```

### `7801` — the authorisation-time handshake (0x44 on a shared account)

An account the owner shared the car with (CarLinko sub-permission, `owner: false` with
`beginTime` / `endTime` on `/user/vehicle`, "YYYY-MM-DD HH:MM:SS" UTC) gets `0x44` ("No
operation permission") on every `74xx` command until the app has told the T-Box how long
that window still runs. Captured from the real app (1.14.10, 2026-12-22) and confirmed
live on a Jaecoo 7 PHEV (2026-12-25):

```
A/C on   741001…  → 74100144     refused, nothing actuated
7801…             → 780100       time accepted
A/C on   741001…  → 74100100     done (the same command, sent again)
```

`7801` is built and encrypted exactly like a `74xx` frame (AES-128-ECB, key
`A0F47CB6677BE6A3` + 8 random bytes, `66` + random + ciphertext). Its plaintext is

```
7801 | VIN (17 ASCII) | userId (ASCII) | 00 | seconds left (4 bytes, big-endian)
```

zero-padded to a 16-byte multiple. Seconds left = `endTime` − now (UTC). On `0x44`,
`ApiClient.send_control` sends `7801` first and, on `780100`, resends the refused command
once (0x44 is a full verdict with nothing actuated, so the resend cannot double it). If the
handshake is refused, the account is the owner or `endTime` is unusable, the `0x44` stands
and the existing re-login-and-retry path runs. After one accepted handshake the T-Box
keeps answering the next commands with `00` directly (seen live on the next command).

## Jump-table index → action → opcode

| Index | Action                              | Opcode                        | Confidence                              |
| ----: | ----------------------------------- | ----------------------------- | --------------------------------------- |
|     0 | door lock                           | `740100`                      | blutter                                 |
|     1 | door unlock                         | `740200`                      | blutter                                 |
|     2 | windows close                       | `740500`                      | blutter                                 |
|     3 | windows vent                        | `740E00`                      | blutter                                 |
|     4 | windows open                        | `740600`                      | blutter                                 |
|     5 | trunk/liftgate open                 | `740300`                      | blutter                                 |
|     6 | trunk/liftgate close                | `740A00`                      | blutter                                 |
|     7 | find car                            | `740400`                      | blutter                                 |
|     8 | sunroof close                       | `740F00`                      | blutter                                 |
|     9 | sunroof raise/tilt                  | `740F02`                      | blutter                                 |
|    10 | sunroof open                        | `740F01`                      | blutter                                 |
|    11 | engine on                           | `740700`                      | blutter                                 |
|    12 | engine off                          | `740800`                      | blutter                                 |
|    13 | temp set                            | `7411` + °C / `0x80 + 2 × °C` | **live** (Jaecoo 7 raw; J5 half-degree) |
|    14 | A/C on                              | `741001`                      | **live**                                |
|    15 | A/C off                             | `741000`                      | **live**                                |
| 16–17 | quick heat on/off                   | `741F01` / `741F00`           | blutter                                 |
| 18–19 | quick cool on/off                   | `742001` / `742000`           | blutter                                 |
| 20–21 | air purify on/off                   | `742501` / `742500`           | blutter                                 |
| 22–23 | front defog on/off                  | `741201` / `741200`           | blutter                                 |
| 24–27 | L windshield / steering heat family | `7423xx` / `7424xx`           | dash blob 64/65                         |
| 36–37 | steering heat on/off                | `742401` / `742400`           | dash blob 65                            |
| 46–51 | L seat heat L1–L3 / off             | `741501`–`741503` / `741500`  | blutter                                 |
| 52–57 | L seat vent                         | `741A01`–`741A03` / `741A00`  | blutter                                 |
| 58–63 | L rear heat                         | `741701`–`741703` / `741700`  | **live** (blob 34)                      |
| 64–69 | L rear vent                         | `741C01`–`741C03` / `741C00`  | blutter                                 |
| 70–75 | R seat heat                         | `741601`–`741603` / `741600`  | blutter                                 |
| 76–81 | R seat vent                         | `741B01`–`741B03` / `741B00`  | blutter                                 |
| 82–87 | R rear heat                         | `741901`–`741903` / `741900`  | **live** (blob 36)                      |
| 88–93 | R rear vent                         | `741E01`–`741E03` / `741E00`  | **live** (blob 41)                      |
|    95 | stop charging                       | `742701`                      | **live** (app log)                      |
| 96–97 | gear high / low                     | `742602` / `742600`           | blutter                                 |
| 98–99 | BLE lock / unlock                   | same as 0/1                   | alias                                   |

Indices ~28–35 (generic seat On/Off) are **incomplete in the binary** (some Off cases return
`""` and send nothing). Use the leveled `*1`/`*2`/`*3` / `*Off` commands instead.

## Function-ID cheat sheet

| ID       | Feature                     |
| -------- | --------------------------- |
| 01/02    | lock / unlock               |
| 03/0A    | trunk open / close          |
| 04       | find car                    |
| 05/06/0E | windows close / open / vent |
| 07/08    | engine on / off             |
| 0F       | sunroof                     |
| 10       | A/C                         |
| 11       | temperature                 |
| 12       | front defog                 |
| 15/16    | L/R seat heat               |
| 17/19    | L/R rear heat               |
| 1A/1B    | L/R seat vent               |
| 1C/1E    | L/R rear vent               |
| 1F/20    | quick heat / cool           |
| 23/24    | windshield / steering heat  |
| 25       | air purify                  |
| 26/27    | gear / stop charge          |

## Named keys (complete)

Blutter assembledSendData jump table (2026-08). **Entity spec** = `EntitySpec.key` in
[`entity_specs.py`](../custom_components/carlinko/models/entity_specs.py) when that hex is
wired via `commands`; **—** = doc-only.

| Name              | Opcode   | Entity spec     |
| ----------------- | -------- | --------------- |
| lock              | `740100` | lock            |
| unlock            | `740200` | lock            |
| liftOpen          | `740300` | liftgate        |
| liftClose         | `740A00` | liftgate        |
| find              | `740400` | find            |
| winClose          | `740500` | windows         |
| winOpen           | `740600` | windows         |
| winVent           | `740E00` | windows         |
| roofClose         | `740F00` | sunroof         |
| roofTilt          | `740F02` | sunroof         |
| roofOpen          | `740F01` | sunroof         |
| engineOn          | `740700` | engine          |
| engineOff         | `740800` | engine          |
| acOn              | `741001` | climate         |
| acOff             | `741000` | climate         |
| acQuickHeatOn     | `741F01` | quick_heat      |
| acQuickHeatOff    | `741F00` | —               |
| acQuickCoolOn     | `742001` | quick_cool      |
| acQuickCoolOff    | `742000` | —               |
| acPurifyOn        | `742501` | purify          |
| acPurifyOff       | `742500` | purify          |
| defrostOn         | `741201` | defrost_cmd     |
| defrostOff        | `741200` | defrost_cmd     |
| windshieldHeatOn  | `742301` | windshield_heat |
| windshieldHeatOff | `742300` | windshield_heat |
| steerHeatOn       | `742401` | steer_heat      |
| steerHeatOff      | `742400` | steer_heat      |
| steerHeatLOn      | `742401` | —               |
| steerHeatLOff     | `742400` | —               |
| steerHeatROn      | `742401` | —               |
| steerHeatROff     | `742400` | —               |
| seatHeatLOff      | `741500` | seat_heat_l     |
| seatHeatL1        | `741501` | seat_heat_l     |
| seatHeatL2        | `741502` | seat_heat_l     |
| seatHeatL3        | `741503` | seat_heat_l     |
| seatVentLOff      | `741A00` | seat_vent_l     |
| seatVentL1        | `741A01` | seat_vent_l     |
| seatVentL2        | `741A02` | seat_vent_l     |
| seatVentL3        | `741A03` | seat_vent_l     |
| seatHeatLROff     | `741700` | seat_heat_lr    |
| seatHeatLR1       | `741701` | seat_heat_lr    |
| seatHeatLR2       | `741702` | seat_heat_lr    |
| seatHeatLR3       | `741703` | seat_heat_lr    |
| seatVentLROff     | `741C00` | seat_vent_lr    |
| seatVentLR1       | `741C01` | seat_vent_lr    |
| seatVentLR2       | `741C02` | seat_vent_lr    |
| seatVentLR3       | `741C03` | seat_vent_lr    |
| seatHeatROff      | `741600` | seat_heat_r     |
| seatHeatR1        | `741601` | seat_heat_r     |
| seatHeatR2        | `741602` | seat_heat_r     |
| seatHeatR3        | `741603` | seat_heat_r     |
| seatVentROff      | `741B00` | seat_vent_r     |
| seatVentR1        | `741B01` | seat_vent_r     |
| seatVentR2        | `741B02` | seat_vent_r     |
| seatVentR3        | `741B03` | seat_vent_r     |
| seatHeatRROff     | `741900` | seat_heat_rr    |
| seatHeatRR1       | `741901` | seat_heat_rr    |
| seatHeatRR2       | `741902` | seat_heat_rr    |
| seatHeatRR3       | `741903` | seat_heat_rr    |
| seatVentRROff     | `741E00` | seat_vent_rr    |
| seatVentRR1       | `741E01` | seat_vent_rr    |
| seatVentRR2       | `741E02` | seat_vent_rr    |
| seatVentRR3       | `741E03` | seat_vent_rr    |
| chgStop           | `742701` | charge_stop     |
| gearHigh          | `742602` | gear            |
| gearLow           | `742600` | gear            |

Temp set uses builder `7411` + the byte picked from the vehicle's A/C caps `TemperatureStepValue`: `step >= 1` uses the raw °C byte — live-tested 2026-12-16 on Jaecoo 7, whose T-Box refuses the `0x80 + 2 × °C` byte with `result=01`; `step < 1` or a missing/unusable step keeps the `0x80 + 2 × °C` byte (0.1.13 behaviour; validated upstream on half-degree cars such as Jaecoo J5). The status-blob decoder is unchanged and caps-unaware: raw 16–30 °C round-trips, while raw 15 / 31 decode as `None` / `15.5 °C` (the latter collides with the half-degree byte). BLE lock/unlock reuse `740100` / `740200`.

## Old guess map (removed in v2)

The previous best-effort wiring was **wrong** (e.g. A/C was `742401`, which is steering heat;
`liftOpen` was `741201`, which is front defog). Do not reuse those hex values for the old labels.

## How to re-verify

1. Car awake, cellular online.
2. `opcode_for_entity("lock", "unlock")` or `ApiClient.send_control("740200")` in `engine/`.
3. Optional: compare live telemetry bytes (`b23` A/C, `b26` engine_on candidate, `b5` HV) before and after.
