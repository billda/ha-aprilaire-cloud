# AprilAire Cloud protocol evidence

This catalog records what the integration knows about the undocumented
`aprilaire.io` protocol and why it enables or disables each behavior. It
supersedes broad protocol claims in the March 2026 local research notes.

Last reviewed: 2026-11-16 (thermostat operating-status compatibility).

## Evidence levels

| Level | Meaning |
| --- | --- |
| `live_confirmed` | A physical device behavior was confirmed through a before/after test or a named community tester report. |
| `captured` | A field is present in a sanitized real payload, but its behavior was not actively exercised. |
| `decompiled` | A fact was found in a named Healthy Air app version and has not been observed live. |
| `inferred` | A conservative interpretation is needed for safe parsing or compatibility. |
| `unknown` | Evidence is insufficient. The integration does not enable a write from this evidence. |

The synthetic fixtures in [`tests/fixtures`](../tests/fixtures) have
machine-readable provenance in
[`tests/fixtures/evidence.json`](../tests/fixtures/evidence.json). Account,
device, location, room, sensor, firmware, and hardware values were replaced.

## Sources and tested matrix

| Source | App version | Model / firmware | What it establishes |
| --- | --- | --- | --- |
| Maintainer capture and device tests | Healthy Air Android 2.23.58 | E100W / firmware replaced | Hierarchy and initial push shapes; standalone dehumidifier status; on/off, `%RH` target, and high-humidity alert writes |
| [Issue 3](https://github.com/billda/ha-aprilaire-cloud/issues/3) | Unknown | E100W external-control configuration / unknown firmware | External-control devices retain useful telemetry and may expose the app's explicit on/off setting, but a humidity target is not applicable |
| [Discussion 22](https://github.com/billda/ha-aprilaire-cloud/discussions/22) | Integration 0.4.1, then 0.4.2 for diagnostics; Home Assistant 2026.11.0; Healthy Air app unknown | E130W controlling from a Z10ODT wireless sensor / firmware 1.2.6 | With the wireless sensor selected as the control source, the official app still changes the `%RH` target and the dehumidifier follows it (reporter description). The reporter read the setup control type `wireless` and scale `%RH` from this integration's 0.4.2 diagnostics. No capture; the target write through this integration is not yet tested in this mode |
| [Discussion 22 beta test](https://github.com/billda/ha-aprilaire-cloud/discussions/22#discussioncomment-20668822) | Integration 0.4.3b1; Home Assistant and Healthy Air app versions not recorded | Two E130W units, each controlling from a Z10ODT wireless sensor, `wireless` control type with `%RH` scale | Reporter live test on both units: the full dehumidifier entity appeared with a 40–80% target; a target set from Home Assistant reached the official app and the unit's own display; a target set in the app reached Home Assistant; no integration errors in the log. The high-humidity alert limit was not tested |
| [Discussion 22 alert settings](https://github.com/billda/ha-aprilaire-cloud/discussions/22#discussioncomment-20888581) | Healthy Air app, version not recorded | The same two E130W units under `wireless` control | Reporter description: with the wireless sensor as the control source the official app offers high and low humidity alerts, set to 60% and 40%, and accepts values from 30% to 90%. Which alert each bound belongs to was not stated. Earlier diagnostics from these units list `alertLimits.highHum`. No alert write was captured or tested |
| [PR 5](https://github.com/billda/ha-aprilaire-cloud/pull/5), inspected as evidence only | Unknown | 8920W / unknown firmware | `tempSensors`, `humSensors`, separate heating/cooling/fan state, zone settings, observed mode/fan/hold values |
| [PR 6](https://github.com/billda/ha-aprilaire-cloud/pull/6), inspected as evidence only | Unknown | 8920W / unknown firmware | `DeviceEvent` offline and rescinded messages |
| [PR 7](https://github.com/billda/ha-aprilaire-cloud/pull/7), inspected as evidence only | Unknown | 8920W with attached humidifier / unknown firmware | Global attached-humidifier settings/status, power/target writes, and water-panel service state |
| [Issue 8](https://github.com/billda/ha-aprilaire-cloud/issues/8) and the reporter's public [`0.4.0b` branch](https://github.com/Paradox52525/ha-aprilaire-cloud/tree/0.4.0b), inspected as evidence only | Home Assistant 2026.7.2; Healthy Air app unknown | 8920W hardware / firmware 3.04.5; raw API model not captured | Native-Celsius thermostat values despite a Fahrenheit display preference, `coolingStatus: stage1`, current/setpoint extraction, and the `circ` circulation token |
| [Issue 8](https://github.com/billda/ha-aprilaire-cloud/issues/8) | Home Assistant 2026.7.2; Healthy Air app unknown | Two single-zone 8920W thermostats with attached humidifiers / firmware 3.04.5 | Attached-humidifier power/target writes, a cloud-enforced 50% maximum, sole-zone humidity context, and delayed write observation that can outlast the synchronous confirmation window |
| [Issue 8 setpoint report](https://github.com/billda/ha-aprilaire-cloud/issues/8#issuecomment-5253984537) and [fan capture](https://github.com/billda/ha-aprilaire-cloud/issues/8#issuecomment-5254035284) | Home Assistant 2026.7.2; Healthy Air app unknown | 8920W hardware / firmware 3.04.5; raw API model not captured | Mixed evidence: the reporter labels the atomic native-Celsius `heat`/`cool` PATCH examples and two-decimal encoding as `fork_code`; the 40–90°F heat and 50–93°F cool app limits, whole-Fahrenheit steps, 3°F deadband, and schedule-to-temporary-hold behavior are live-tested; HTTP 200/empty-body plus later settings-update behavior and string fan `circ` payloads are tester-reported captures |
| [Issue 8 boundary capture](https://github.com/billda/ha-aprilaire-cloud/issues/8#issuecomment-6984874797) | Home Assistant and Healthy Air app versions not recorded | 8920W, Fahrenheit display; raw API model not captured | Live capture in auto mode from a 70/75°F baseline: pairs exactly 3°F apart were applied (72/75°F and 69/72°F), and a 74/75°F pair was ignored with the stored pair unchanged on the next REST read. The thermostat stores Celsius truncated to two decimals (`23.89` written, `23.88` read back). One accepted write was echoed by WebSocket about 5.9 s later, after a REST read that still showed the old pair |
| [Issue 8 released-integration report](https://github.com/billda/ha-aprilaire-cloud/issues/8#issuecomment-7553893048) | Integration 0.4.0b5; Home Assistant and Healthy Air app versions not recorded | The same 8920W hardware; raw API model `8920W_GS` | Diagnostics from the released integration: the 8920W hardware reports the API model `8920W_GS`; mode and fan are writable; setpoints were blocked as `temperature_patch_contract_unconfirmed` (no display unit in device setup, as in issue 11); hold is unavailable. Reporter-confirmed on the device: cooling action, the equipment-status sensor, indoor temperature and humidity sensors, the 50% humidifier maximum with working target writes, and no false write failures |
| [Issue 8 v0.4.0 report](https://github.com/billda/ha-aprilaire-cloud/issues/8#issuecomment-7555565030) | Integration 0.4.0; Home Assistant and Healthy Air app versions not recorded | The same 8920W hardware; raw API model `8920W_GS` | Reporter-confirmed on the device with the released integration: with no unit in device setup, the zone `scale` resolves the display unit to `F` and heat/cool targets are writable; changing one target into the 3°F gap applied the moved companion (heat 73 with cool 75 gave 73/76; cool 72 with heat 70 gave 69/72, checked in the official app); switching the app to Celsius changed the resolved display unit to `C` and made targets read-only, so `scale` follows the app's display setting. The reporter also states that the app's Celsius deadband is 1.5°C with the same companion behavior |
| [Issue 11](https://github.com/billda/ha-aprilaire-cloud/issues/11) and [PR 12](https://github.com/billda/ha-aprilaire-cloud/pull/12) | Home Assistant 2026.3.3; Healthy Air app unknown | Single-zone 8920W_GS / firmware 3.04.5 | Device setup can omit `temperatureUnit`/`tempUnit` entirely while `thermostatPZ1` settings carry a string `scale` field. Presence is confirmed by this integration's diagnostics (value redacted); the `"F"` value was first `captured` from another integration's fixture and is now `live_confirmed` on an 8920W_GS by the issue 8 v0.4.0 report. Whole-°F values sent as two-decimal Celsius with the companion setpoint were reported to stick on this device |
| [Issue 9](https://github.com/billda/ha-aprilaire-cloud/issues/9) | Reporter's own client; Healthy Air app unknown | Two-zone 6003 (`PZ1`, `SZ2`) / hardware B, firmware 2.02.2, GS 4.14; Fahrenheit display | A partial `PATCH` of one zone key (`thermostatSZ2`) changes only that zone, shown by a before/after/restore read of both zones; the written cool value was a whole-°F setpoint as two-decimal Celsius (`26.11` = 79°F); zone status routes take `PZ1`/`SZ2`; `DeviceSettings` frames carry one zone key each; a manual change enters a temporary hold reported as a `hold` object |
| [Issue 23](https://github.com/billda/ha-aprilaire-cloud/issues/23) | Integration 0.4.1 with the reporter's patch; Home Assistant 2026.12.2; Healthy Air iOS app 2.31.39, captured with mitmproxy | Single-zone 8920W_GS (`PZ1`) with a whole-home dehumidifier on the equipment control module / firmware 3.04.5 | Settings carry `dehumidifier.mode` and `dehumidifier.humiditySetpoint`, and setup carries `dehumidifier.setPointLimits` with `minHumiditySetpoint`/`maxHumiditySetpoint` (40 and 90 on this unit). The app sends `PATCH /{deviceId}/settings` with `{"dehumidifier": {"humiditySetpoint": N}}` and `{"dehumidifier": {"mode": "on"}}` or `"off"`; each returned 200 and the thermostat took the value (`captured`). The same writes sent from Home Assistant with the reporter's patch applied without failed write states (reporter-tested) |
| [Issue 23 retest](https://github.com/billda/ha-aprilaire-cloud/issues/23#issuecomment-7709696225) of commit `ff45f71` | Integration `main` at `ff45f71`; Home Assistant and app versions as above | The same 8920W_GS | Target, off, and on writes from the merged entity reached the thermostat with no failed write states (reporter-tested). While the mode is `off` the cloud reports `humiditySetpoint: 0`, and after turning it back on the thermostat reported its minimum (40), not the earlier target. The official app shows the same reset and does not restore the earlier value (reporter-tested in a follow-up comment). The `dehumidifier`, `iaq_dehumidifier`, and `iaq_aircleaning` status payloads carry `service: {needsService, remaining}` and no `filterService` or `serviceRemaining`. Equipment status over ten days was `active` while running, `inactive` while idle, `eq-wait` for about an hour in total, and `off` |
| [Issue 18](https://github.com/billda/ha-aprilaire-cloud/issues/18) | Home Assistant 2026.11.0; Healthy Air app unknown | Multiple S86WMUPR thermostats / firmware 1.8.6 | Reporter-tested with a local patch on integration 0.4.0b5: status `tempSensors` readings are native Celsius even with a Fahrenheit display, and no protocol unit field is reported. No raw capture was posted, and no write behavior was tested |
| [PR 13](https://github.com/billda/ha-aprilaire-cloud/pull/13) and [PR 17](https://github.com/billda/ha-aprilaire-cloud/pull/17) contributor tests | Home Assistant 2026.11.1; Healthy Air app unknown | Two-zone 6003 / firmware 2.02.2, GS 4.14; Celsius display | Contributor-reported live tests through this integration's code: atomic `heat`/`cool` pair writes per zone on `PZ1` and `SZ2`, a 0.5°C setpoint grid, a heat-mode pair only 0.5°C apart accepted (21.5/22.0), and settings echoes arriving 2–7 s after the write. No sanitized raw capture was posted |
| [Issue 9 v0.4.0 report](https://github.com/billda/ha-aprilaire-cloud/issues/9#issuecomment-7559928889) | Integration 0.4.0; Home Assistant 2026.12.1; Healthy Air app unknown | Two-zone 6003 (`PZ1`, `SZ2`) / firmware 2.02.2, GS 4.14; normally Celsius display, switched to Fahrenheit for one run | Contributor live test with the released integration. The display unit comes from each zone's `scale`. Celsius display: 0.5°C pair writes per zone applied, confirmed by WebSocket in 4 s or by the REST fallback in 8 s, with the other zone unchanged. Fahrenheit display: whole-°F pairs as two-decimal Celsius (`23.33`, `22.22`) applied and were confirmed by WebSocket in 2–3 s; a 77°F heat request against a 79°F cool target sent and stored 77/80°F (`25` / `26.66`); a switch to auto with a stored 72/73°F pair was refused locally. No write created a temporary hold. Switching `scale` C→F re-snaps stored targets to whole °F as truncated two-decimal Celsius (22.5 → `22.77`); F→C floors to the 0.5°C grid (`22.77` → 22.5) |
| [Issue 9 Celsius deadband test](https://github.com/billda/ha-aprilaire-cloud/issues/9#issuecomment-7563961898) | Reporter's own client; Healthy Air app not checked | The same 6003 / firmware 2.02.2; Celsius display, `PZ1` in auto | Contributor raw `PATCH` test with REST reads about 12 s and 27 s after each write: `heat: 22, cool: 23.5` (1.5°C apart) was stored and stayed stored; `heat: 22, cool: 23` (1.0°C apart) returned HTTP 200 with an empty body and was ignored, leaving 22/23.5. The Celsius-display deadband is therefore 1.5°C, which is 3°F rounded down to the 0.5°C grid |
| [Issue 24](https://github.com/billda/ha-aprilaire-cloud/issues/24) | Integration 0.4.2; Home Assistant 2026.12.2; Healthy Air app unknown | Single-zone 8920W_GS / firmware 3.04.6 | Reporter-read `mode: "eheat"` in `thermostatPZ1` while the thermostat is in Emergency Heat; read as `emergency-heat` (Home Assistant `heat`), not offered as a write |
| [Issue 24 write test](https://github.com/billda/ha-aprilaire-cloud/issues/24#issuecomment-7898458799) | Reporter's own client; Home Assistant 2026.12.2 showed the echo | Single-zone 8920W_GS / firmware 3.04.6 | `PATCH` of `{"thermostatPZ1": {"mode": "eheat"}}` and `"heat"`: HTTP 200 with an empty body, settings echo `eheat` / `heat` about 4 s later, and the wall unit switched to EM-HEAT and back |
| [Issue 24 switch test](https://github.com/billda/ha-aprilaire-cloud/issues/24#issuecomment-7900329908) of PR 26 at `a7186f2` | Integration PR branch; Home Assistant 2026.12.2 | The same 8920W_GS / firmware 3.04.6 | Reporter live test of the Emergency heat switch: it read `on` at startup with the thermostat already in emergency heat; off set the mode to `heat` and the wall unit showed HEAT; on set `eheat` and the wall unit showed EM-HEAT; no integration errors |
| [PR 27](https://github.com/billda/ha-aprilaire-cloud/pull/27#issuecomment-8163844309) at `66457ce` | Integration PR branch on 0.4.3; Home Assistant and Healthy Air app versions not recorded | 8476W, API model `8476w`, Fahrenheit display / firmware not recorded | Contributor's test on their own thermostat: values arrive in Celsius while the unit displays Fahrenheit; changes made in Home Assistant took effect and showed on the wall unit and in the official app, and changes made on the unit or in the app showed in Home Assistant. Which of mode, fan, and setpoint were exercised was not itemized. The attached diagnostics file could not be retrieved for this record |
| [Issue 21 Celsius-display check](https://github.com/billda/ha-aprilaire-cloud/issues/21#issuecomment-8163857707) | Official app capture; integration setpoint sensors for the stored values; versions not recorded | Single 8920W_GS / firmware 3.04.5, official app set to Celsius, auto mode, no hold | Stored `heat`/`cool` are exact 0.5°C multiples (20.5 and 24.0). The app's lowest heat target stores 4.5°C. A heat change sent `{"thermostatPZ1": {"heat": 20.5, "cool": 24}}` and was answered 200, with whole degrees sent as integers; the settings echo was not captured. In the app the unit kept 2.5°C between the targets, not 1.5°C; no API deadband test. Switching the display unit rewrote the stored targets (°F to °C: 19.44 to 19.5 and 22.78 to 22.5; °C to °F: 21.0 to 21.11 and 23.5 to 23.88) |
| [Issue 21 deadband setting](https://github.com/billda/ha-aprilaire-cloud/issues/21#issuecomment-8165197502) and the public payload in [issue 4](https://github.com/billda/ha-aprilaire-cloud/issues/4) | Official app on a Fahrenheit display; payload app version unknown | The issue 21 8920W_GS; the issue 4 8920W_GS | The gap is the installer DeadBand setting: 2–9°F, default 3°F per the manual. The issue 21 unit is set to 5°F and its app moved cool to 74 for heat at 69. `DeviceSetup` reports it as `thermostat.deadband`, a Celsius difference: `1.66` (3°F) in the issue 4 payload. Diagnostics posted for 8920W_GS and 8476w units and read from a contributor's 6003 list the same key as a float. The issue 21 unit's own reported number was not captured |
| [Issue 21 0.4.4b1 test](https://github.com/billda/ha-aprilaire-cloud/issues/21#issuecomment-8172411462) | Integration 0.4.4b1; Home Assistant and Healthy Air app versions not recorded | The issue 21 8920W_GS / firmware 3.04.5, Fahrenheit display, installer DeadBand 5°F | Reporter live test: diagnostics report `has_deadband: true` and `deadband_fahrenheit: 5`, matching the installer setting. From heat 65 / cool 73, setting heat to 69 in Home Assistant moved cool to 74; the wall unit showed 69 / 74 and the cloud reported 68.99 / 73.994. The official app was not checked for this write. The Celsius-display check was not run |
| [Issue 21 0.4.4b2 test on a 6003](https://github.com/billda/ha-aprilaire-cloud/issues/21#issuecomment-8204904243) | Integration 0.4.4b2; Home Assistant 2026.12.4 in Celsius | The issue 9 6003, Celsius display, installer DeadBand 3°F, auto mode | Contributor live test: diagnostics report `setpoint_grid_unit: "C"`, `has_deadband: true`, `deadband_fahrenheit: 3`. 22/23.5 was stored as sent; raising heat to 22.5 moved cool to 24 and lowering cool to 23.5 moved heat to 22, with the cloud and the thermostat's local connection reporting the same values. A changed pair 1.0°C apart was refused by the integration and the stored pair did not change. Not an 8920W |
| [Issue 11 v0.4.2 report](https://github.com/billda/ha-aprilaire-cloud/issues/11#issuecomment-7895559997) | Integration 0.4.2; Home Assistant 2026.12.2; Healthy Air app unknown | Single-zone 8920W_GS (`PZ1`) / firmware 3.04.6 | Reporter-read diagnostics: `thermostat_setpoints` is `writable` with `display_unit: "F"`, so the zone `scale` fallback gives the display unit on a second 8920W_GS and a newer firmware. Targets, temperature, humidity, fan mode, and HVAC action read correctly. No setpoint write was tested |
| [Issue 23 retest of the fixes](https://github.com/billda/ha-aprilaire-cloud/issues/23#issuecomment-7895611003) | Integration `main` after `962bd78`; versions as in issue 23 | The same 8920W_GS / firmware 3.04.5 | Reporter live test: service remaining and needs-service are filled from the `service` object; the target disappears while off; a target write while off is refused locally; turning on comes back at 40. `eq-wait` did not occur during the test |
| Android APK inspection | Healthy Air Android 2.23.58 | Not device-specific | Cognito configuration, REST/WebSocket route names, and the existence of an account `/login` route |

The listed iOS 2.27.16 release was not decompiled or captured for this work and
is not protocol evidence. No claim here implies support for every device shown
in the mobile app.

## State and event contracts

- REST hierarchy, device setup, device status, device settings, and
  profile-status responses are treated as full snapshots of their section.
- WebSocket `DeviceSettings` and device/profile status messages are treated as
  incremental. Nested dictionaries merge and observed lists replace the prior
  list snapshot.
- `asOf` is parsed per logical section. Older input cannot replace newer
  state; at an equal timestamp a confirmed WebSocket update takes precedence
  over REST.
- For an in-flight write, only a complete settings observation with a valid
  `asOf` that was accepted as authoritative and is strictly newer than the
  pre-write settings version is decisive. A normalized match confirms the
  command. For the evidence-gated setpoint command only, the beta currently
  infers semantic rejection from a mismatch that changes no unrelated setting,
  even when PATCH returned HTTP 200; a direct negative acknowledgment has not
  yet been captured. Other mismatches, plus partial, stale, equal, unrelated,
  and untimestamped observations, remain inconclusive and use bounded
  reconciliation.
- A WebSocket empty JSON array is a valid data batch. Connection,
  subscription acknowledgment, and initial synchronization are separate
  lifecycle states.
- A `DeviceEvent` with `type == "offline"`, `occurred`, and no `rescinded`
  marks that device offline. A newer matching event with `rescinded` restores
  it. Stale events are ignored.
- One WebSocket connection is maintained per location. Fresh REST data can
  keep a device available during a location socket failure; an explicit
  offline event overrides retained values.

These full/incremental rules are conservative compatibility rules. They are not
a claim that the vendor has published a formal schema.

### Additional thermostat operating-status values

[PR 14](https://github.com/billda/ha-aprilaire-cloud/pull/14) extends the explicit
active-status allowlists to recognize `stage2`, `stage3`, and `stage4` in both
split status fields; `cool` in `coolingStatus`; and `heat`, `aux-heat`, and
`emergency-heat` in `heatingStatus`. These additions are **inferred** read-only
compatibility handling. The PR and its linked issue comment provide no raw
capture or device/firmware confirmation for the added values. Their meanings
are inferred from the documented `stage1` behavior and existing aggregate
`equipmentStatus` aliases, not from a newly confirmed vendor contract.

The regression cases in `tests/test_thermostat_status.py` and
`tests/test_entities.py` use synthetic status values. They verify parsing,
precedence, unknown-value handling, and agreement between the climate action
and equipment-status sensor; they do not establish physical-device behavior.
The existing `stage1` fixture and its provenance remain unchanged.

Before these additions, unrecognized active values could produce fan-only
activity, an aggregate equipment-status fallback, or unknown activity. The
documented issue 8 `stage1` case was already addressed in v0.4.0b3. A sanitized
status capture and before/after device check on a current integration version
are still needed to confirm any remaining issue 8 failure involving these
additional values. No command capabilities are enabled by this inference.

## Authentication evidence

The Android 2.23.58 app configuration and existing integration behavior
establish Cognito SRP authentication with in-memory ID, access, and refresh
tokens. The integration:

- reuses a valid ID token;
- renews tokens before expiry under a single-flight lock;
- falls back to a full SRP login when a refresh token is rejected;
- attempts a jittered proactive full login after approximately 25 days;
- retains a successful refresh if that proactive login fails transiently;
- maps only definite account/credential failures to Home Assistant reauth;
- treats network, throttling, service, malformed-response, and unknown failures
  as retryable setup/update failures.

The app contains a `PUT https://account.aprilaire.io/login` route
(`decompiled`). Its current headers, request body, response contract, and
lifetime effect remain `unknown`. Production code does not call it.

## Read and write matrix

All writes additionally require explicit hierarchy `manage` access and the
observed settings key for that device. Missing or unknown access is read-only.

| Device behavior | Evidence | Integration behavior |
| --- | --- | --- |
| E100W on/off | `live_confirmed` maintainer test | Enabled when `mode` is reported |
| E100W internal `%RH` target | `live_confirmed` maintainer test | Enabled only for internal `%RH` control with `humiditySetpoint` |
| E100W high-humidity alert | `live_confirmed` maintainer test | Enabled only when the corresponding nested setting is reported |
| Wireless-sensor high-humidity alert | `inferred`: the cloud reports `alertLimits.highHum` in this mode and the official app offers the setting (discussion 22); no write tested | Enabled with the E100W payload and 40–90% range when setup reports the control type `wireless`, a `%RH` scale, and the nested setting. Offered for hardware testing in a beta; the app's 30% lower bound is not used |
| External/remote dehumidifier telemetry | `live_confirmed` community report for external control | Read sensors whose fields are present |
| External/remote dehumidifier on/off | `live_confirmed` community report for external control | Exposed as an on/off switch only when `mode` is explicitly reported |
| External/remote humidity/dew-point target | `unknown` / inapplicable | Disabled |
| Wireless-sensor `%RH` target | `live_confirmed` by reporter test on two E130W units (discussion 22): control type `wireless` and `%RH` scale read from diagnostics, target writes followed by the official app and the units' displays | Enabled when setup reports the exact control type `wireless`, a `%RH` scale, and `humiditySetpoint`, with the E100W payload and 40–80% range. The high-humidity alert limit is covered by its own row |
| 8920W temperature/humidity and HVAC action | `live_confirmed` issue 8 and reporter branch | Exact `8920W`/`8920W_GS` contracts use native-Celsius values; read from observed sensor arrays and separate heat/cool/fan fields, including `stage1` |
| 8920W mode, fan, and hold | `live_confirmed` community report and reporter branch | Enabled only for exact `8920W`/`8920W_GS` identifiers and the observed key style/value set; captured `circ` is normalized to Home Assistant's `circulate`; the `eheat` mode (issue 24) is normalized to `emergency-heat`; its write (`eheat` on, `heat` off) is reporter-tested on an 8920W_GS, first by raw `PATCH` and then through the switch, and offered as a per-zone switch only on zones with the string `mode` key. The switch is created disabled because the cloud does not report whether a system has emergency heat |
| 8920W heat/cool setpoints | PATCH keys/unit/pair/precision `captured` plus reporter `fork_code`; app limits/deadband/hold behavior `live_confirmed` | Enabled only for exact `8920W`/`8920W_GS`, `manage` access, exactly one reported zone, an explicit display preference, native-Celsius values, exact numeric `heat`/`cool` keys, and Home Assistant configured for that same unit. Requests snap to whole °F (0.5°C on a Celsius display, app write `captured` in issue 21), enforce separate reported limits, and send both values atomically. The gap is the reported installer deadband (3°F when a Fahrenheit-display unit does not report it; a Celsius-display unit that does not report it stays read-only). A single changed target that would break it moves the unchanged companion to exactly that distance; a request that changes both targets into the gap, or would move the companion out of range, is rejected. The inferred 8476W and separately evidenced 6003 contracts are described below |
| 8476W thermostat | Reporter test on hardware ([PR 27](https://github.com/billda/ha-aprilaire-cloud/pull/27#issuecomment-8163844309)); the individual controls exercised were not itemized; regression payloads are synthetic | Exact API model `8476w` (lower case as reported) uses the 8920W native-Celsius readings and the 8920W mode, fan, and setpoint controls with the same gates and limits. Hold writes stay disabled; the test payload shape reports no `holdType`. Emergency heat and attached-dehumidifier control stay limited to the 8920W models because they were not part of the test |
| S86WMUPR temperature | Reporter-tested (issue 18); no capture | The exact `S86WMUPR` identifier uses the native-Celsius read contract so temperatures are exposed. Mode, fan, hold, and setpoint writes stay disabled |
| 6003 temperature and mode/fan control | Contributor live use (PR 13); not separately captured | Exact `6003`/`6003_GS` identifiers use the native-Celsius read contract and the 8920W mode and fan value sets, enabled only when the zone reports the same string keys. Hold stays unavailable unless the zone reports the captured `holdType` key; the 6003's `hold` object is not written |
| 6003 heat/cool setpoints | Per-zone routing and whole-°F wire value `captured` (issue 9); pair writes, both grids, the companion move, single-mode behavior, and delayed echo contributor live-tested with the released integration on both display settings (PR 13/17 and the issue 9 v0.4.0 report); the limits are `inferred` from the 8920W contract | Enabled only for exact `6003`/`6003_GS`, `manage` access, numeric `heat`/`cool` keys in every reported zone, an explicit display preference, and Home Assistant configured for that same unit. Each zone sends only its own pair. The grid follows the display preference: whole °F, or 0.5°C with the limits snapped inward (heat 4.5–32.0°C; cool 10.0–33.5°C). The deadband (the reported setting, or 3°F / 1.5°C on a Celsius display when missing) applies only in auto, where a single changed target moves the companion by exactly that amount; a switch to auto is refused while the stored pair is closer than that; an unmatched echo stays pending rather than rejected |
| Attached central humidifier power/target | `live_confirmed` community report and issue 8 | One thermostat-global entity, enabled only when installation/settings are explicit; target range is 10–50%: the cloud rejects values above 50% (`live_confirmed`), and 10% is the official app's lower limit from the issue 8 report (cloud behavior below it is untested) |
| Attached dehumidifier power/target | PATCH keys and values `captured` from the official app and reporter-tested from Home Assistant, including the merged entity (issue 23); `active`/`inactive` status and the `service` object reporter-read and reporter-tested; `eq-wait` meaning `inferred`, matching the "equipment wait" status that the local AprilAire protocol library [pyaprilaire](https://github.com/chamberlain2007/pyaprilaire) maps to idle | One thermostat-global entity, offered only for exact `8920W`/`8920W_GS` identifiers when settings report an `on`/`off` mode and a setpoint and setup reports valid `setPointLimits`. Targets are whole percents within those reported limits; no limit is assumed. A reported setpoint outside the limits, such as the 0 reported while off, is not shown as a target, and no target is sent while the mode is off. A settings mismatch after a write is inconclusive, not a rejection. Other models keep the read-only status sensors |
| Attached humidifier water panel | `live_confirmed` community report | Remaining/service state exposed only when reported |
| Other thermostat-attached IAQ equipment | Captured/community schema | Read-only status/service entities when installation is explicit |
| Thermostat air sensors | `captured` on an 8920W_GS: `tempSensors` types `outdoor`, `return-air`, and `leaving-air` matched the official app's sensor screen. Reporter-read on a two-zone 6003 (issue 29): both zones repeat the same `outdoor` and `leaving-air` sensors and list no `return-air`. Reporter-tested there through a heating cycle (PR 30): the zones publish at different times, so their readings can differ until both have updated | One read-only sensor per device for each listed type, taken from the zone status with the newest `asOf`, with a value only while an entry is `reporting` and the temperature unit is confirmed. A flat `outdoorTemperature` keeps its existing zone sensor instead |
| Emergency heat and schedule editing | Outside scope | Disabled |

No value-threshold temperature inference is used. Exact `8920W` and
`8920W_GS` protocol identifiers use the community-confirmed native Celsius
read contract even when the device display preference is Fahrenheit. Home
Assistant performs presentation conversion. Exact `6003` and `6003_GS`
identifiers use the same native Celsius read contract, as does the exact
`S86WMUPR` identifier, which is read-only. The exact `8476w` identifier
also uses the 8920W read contract, by reporter test (PR 27). For other models, a
protocol-provided unit is required before numeric temperature state is exposed.
The 8920W setpoint write contract additionally requires exactly one reported
zone, the exact reported keys, an explicit display preference, and a matching
Home Assistant unit system; numeric magnitude alone never enables it. The 8476W
also requires that display preference to be Fahrenheit. The 6003 contract requires an explicit display preference and a matching Home Assistant
unit system, because the display preference selects the setpoint grid. The display
preference is read from device setup; only when setup reports no unit does an
explicit `scale` in every exposed zone's authoritative settings count
(`live_confirmed` on an 8920W_GS). A missing, unknown, or disagreeing `scale` stays read-only,
and a setup unit wins over `scale`, with one exception: a Celsius setup unit
beside a Fahrenheit `scale` keeps an 8920W read-only, because that pairing has
not been seen and the Celsius grid is new. Diagnostics list both units, the
resolved grid, and the deadband setting in whole °F under
`thermostat.setpoints`, so a report can confirm what a unit sends.

## Open evidence gaps

- The issue 8 reporter's 8920W hardware reports the raw API model `8920W_GS`.
  The firmware/app versions for the latest setpoint capture and the exact
  WebSocket `_type`/`asOf` sequence are still needed to bind the live result
  to one timing path.
- Hold control is unavailable on the thermostats reported so far. The issue 8
  8920W_GS reports an empty `hold` object and no `holdType` key, and the
  issue 9 6003 reports `hold` as an object with a `type`. Writing that object
  form is not captured for the 8920W, so it is not attempted.
- The issue 8 boundary capture shows an invalid changed pair (74/75°F) left
  the stored pair unchanged on the next REST read, but no WebSocket settings
  event was recorded for it. Whether a newer settings event echoes the prior
  valid pair is still not captured.
- On a Fahrenheit display the reported deadband is `live_confirmed` for a 5°F
  setting (issue 21, 0.4.4b1): diagnostics showed the setting and a companion
  move kept exactly 5°F on the wall unit. Other non-default settings are
  untested.
- The reported deadband rounds down to the 0.5°C grid on a Celsius display.
  That matches the two units seen in the app (3°F kept 1.5°C, 5°F kept 2.5°C)
  and is `inferred` for the other settings. With the 3°F setting it is
  `live_confirmed` through the integration on a Celsius-display 6003 (issue
  21, 0.4.4b2). No pair inside a setting other than 3°F has been sent over
  the API, a 5°F setting on a Celsius display is untested over the API, and
  Celsius writes have not yet been run through this integration on an 8920W.
- The 8476W test (PR 27) did not itemize which of mode, fan, and setpoint
  were exercised, and its diagnostics file could not be retrieved for this
  record. Hold, emergency heat, attached equipment control, a Celsius
  display, and more than one zone are untested on an 8476W.
- Multi-zone setpoint write routing is captured only for the 6003. Multi-zone
  8920W setpoint writes remain disabled.
- Fahrenheit-display 6003 pair writes have one end-to-end run, on a
  normally-Celsius thermostat switched to Fahrenheit. A run on a thermostat
  that is natively set to Fahrenheit is still welcome.
- The 6003 limits are assumed to match the 8920W app limits, and the
  Celsius-grid limits are those limits snapped inward. Neither is captured.
- A real 6003 reports its display preference as `scale` in each zone's
  settings. Without it, or a unit in device setup, setpoints stay read-only.
- What a 6003 does when switched to auto with a stored pair closer than 3°F is
  unknown, so the integration refuses that mode change.
- 6003 fan writes reuse the 8920W value set and are not separately captured.
- It is not proven that both targets are mandatory in every mode. The beta
  implementation sends both because that is the captured working atomic form.
- The thermostat itself was not observed moving a companion setpoint over the
  API: the capture shows it accepts a 3°F pair and ignores a narrower one. The
  integration therefore computes the companion locally and always sends a
  valid pair. Which side counts as changed is decided on the display grid.
- The 3°F companion move is `live_confirmed` through this integration on an
  8920W_GS. The 3°F move on a Fahrenheit-display 6003 is contributor live-tested
  (issue 9 v0.4.0 report).
- The Celsius-display deadband on a 6003 defaults to 1.5°C. A raw write test stored a
  1.5°C pair and ignored a 1.0°C pair (issue 9), which matches what the issue
  8 reporter saw in the official app on an 8920W. The companion move on the
  Celsius grid uses that 1.5°C. An earlier 2.0°C move was live-tested (PR 17);
  the 1.5°C move itself has not yet been run through this integration on a
  device, though the 1.5°C pair it produces has been stored by one.
- Whether the cloud accepts an attached-humidifier setpoint below the app's
  10% limit is untested, so the integration does not send one. The multi-zone
  humidity source is unknown, and a multi-zone thermostat is not bound to
  the first zone.
- Attached-dehumidifier control is evidenced on one single-zone 8920W_GS
  (issue 23). The plain 8920W is offered the same contract as for the other
  thermostat writes but has no report of its own. Whether the cloud accepts
  a target outside the reported `setPointLimits` or while the mode is off,
  and the behavior on a multi-zone thermostat or a 6003 are unknown. `eq-wait`
  has not been seen through the entity; reading it as idle rests on the local
  protocol's equipment-wait status. The return to the minimum target after off and on is the
  thermostat's own behavior, seen in the official app too, so the integration
  documents it and does not restore a target itself.
- The emergency heat write is evidenced on one single-zone 8920W_GS that has
  emergency heat (issue 24). What the cloud and thermostat do with `eheat` on
  a system without emergency heat, on a multi-zone 8920W, and from modes
  other than `heat` is unknown, which is why the switch is created disabled.
- The current account `/login` request contract and purpose are unknown.
- External/remote/dew-point control behavior beyond the reported sensor and
  explicit mode fields is unknown.
- Wireless-sensor control is evidenced on two E130W units with Z10ODT
  sensors (discussion 22), for the target only. A high-humidity alert limit
  write in that mode, the low-humidity alert limit in any mode, target values
  at the 40% and 80% limits, and other models or sensors in that mode are
  untested.
- Other thermostat and IAQ model families need independent captures; shared
  mobile-app code is not sufficient evidence.

Until those gaps are closed, the corresponding writes remain disabled rather
than being approximated.
