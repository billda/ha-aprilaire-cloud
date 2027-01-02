# AprilAire Cloud

[![Release](https://img.shields.io/github/v/release/billda/ha-aprilaire-cloud?sort=semver)](https://github.com/billda/ha-aprilaire-cloud/releases)
[![Validate](https://github.com/billda/ha-aprilaire-cloud/actions/workflows/validate.yml/badge.svg)](https://github.com/billda/ha-aprilaire-cloud/actions/workflows/validate.yml)
[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=billda&repository=ha-aprilaire-cloud&category=integration)

Home Assistant custom integration for AprilAire Healthy Air cloud-connected
dehumidifiers and evidence-backed beta thermostat support.

This integration connects to the modern `aprilaire.io` platform used by the AprilAire Healthy Air app. It is built as a standard Home Assistant config-entry integration for HACS, with automatic device discovery, WebSocket-first updates, diagnostics support, and dynamic entity creation when new supported devices appear on the account.

## Why This Exists

I built this because I wanted my own AprilAire dehumidifier in Home Assistant and could not find an existing integration for AprilAire cloud-connected dehumidifiers anywhere on GitHub or the wider web.

The `aprilaire.io` API does not appear to be publicly documented. I figured out the routes and message shapes by reverse engineering the Android APK, and I was honestly surprised by how full-featured the cloud API is once you get into it. It has been working well for me in my own Home Assistant instance with an AprilAire E100W, so I cleaned it up and published it in the hope that other AprilAire owners can use it, test it, and help improve it.

This project is unofficial and is not affiliated with AprilAire.

## At A Glance

| Area | Details |
| --- | --- |
| Platform | Home Assistant custom integration via HACS |
| Cloud | `aprilaire.io` |
| Device focus | Capability-matched AprilAire dehumidifiers and beta 8920W, 6003, and 8476W thermostat support |
| Setup style | UI-only config entry |
| Update model | WebSocket-first with bounded REST fallback |
| Multi-device support | Yes, across multiple locations on one account |
| Tested live | E100W by the maintainer; selected 8920W and 6003 behavior by community testers |

## Highlights

- UI-only setup through Home Assistant
- WebSocket-first updates for near real-time state changes
- Automatic discovery of supported dehumidifiers and beta thermostats on the configured account
- Support for multiple devices and multiple locations on one account
- Standard Home Assistant behavior: device registry, config entries, reauth, diagnostics, dynamic entity creation
- Granular capability detection so read-only and partial-control devices retain
  honest, useful entities
- Defensive auth refresh and rate-limit handling for an undocumented API
- Per-device offline handling and privacy-preserving diagnostics

## What This Integration Supports

The integration recognizes a dehumidifier independently of its control mode.
Entities and writes are then selected from fields the device actually reports:

- internal `%RH` control with explicit `mode` and `humiditySetpoint` receives
  the full dehumidifier entity;
- wireless-sensor `%RH` control, where setup reports the control type
  `wireless`, receives the same entity. The target was tested on two E130W
  units with Z10ODT sensors. The high-humidity alert limit is offered in this
  mode but has not been tested on hardware yet;
- external or partial control retains understood sensors and receives an
  on/off switch only when the vendor reports an applicable `mode`;
- read/shared access receives state but no controls;
- dryness/dew-point and non-applicable humidity target writes remain disabled.

This capability model is intentionally more conservative than a model
allowlist. It does not imply that every Healthy Air device is compatible.

### Beta Thermostat Support

Thermostat support is beta. Community testing on 8920W hardware, together with
compatibility captures using exact `8920W` and `8920W_GS` protocol identifiers,
confirms:

- climate entities for zones `PZ1`, `SZ2`, and `SZ3` when those zones are reported
- indoor temperature/humidity from the reported sensor arrays, including
  native-Celsius readings when the thermostat display preference is
  Fahrenheit;
- HVAC action from separate heating, cooling, and fan state, including staged
  cooling values such as `stage1`;
- off, heat, cool, and auto mode writes;
- an emergency heat switch per zone, which writes the vendor `eheat` mode and
  returns to heat when turned off (issue 24). It is created disabled, because
  the integration cannot tell whether a system has emergency heat; enable it
  under the thermostat device's entities if yours does;
- `auto`, `on`, and `circulate` fan writes;
- `none`, `temporary`, `permanent`, and `vacation` hold writes;
- current fan mode and heat/cool setpoints;
- separate indoor-temperature, indoor-humidity, heat-setpoint, and
  cool-setpoint sensors;
- one outdoor, return-air, and leaving-air temperature sensor per thermostat,
  each only when the thermostat lists that sensor (issue 29);
- read-only outdoor, equipment, service, and explicitly installed IAQ state
  when reported.

Setpoint writes are enabled only for an exact `8920W` or `8920W_GS` API model
with `manage` access, exactly one reported zone, an explicit thermostat
display preference (from device setup or, when setup reports no unit, the
zone's `scale` setting), native-Celsius zone values, the captured
`heat`/`cool` settings keys, and Home Assistant configured for that same unit.
On a Fahrenheit display the integration snaps requests to the thermostat's
whole-Fahrenheit grid, sends an atomic heat/cool pair in native Celsius at
two-decimal precision, enforces the reported per-side limits (heat 40–90°F;
cool 50–93°F), and keeps the targets apart by the thermostat's own deadband
setting (installer menu, 2–9°F, default 3°F). When a change to one
target would bring the pair closer than that, the integration keeps the target
you changed and moves the other one, as the thermostat's own controls do. It
rejects the request if both targets changed into the gap or if the other
target would have to leave its range. On a Celsius display it uses a 0.5°C grid
(heat 4.5–32.0°C; cool 10.0–33.5°C) with the deadband rounded down to that
grid: 3°F keeps 1.5°C and 5°F keeps 2.5°C. A Celsius-display 8920W that does not
report its deadband stays read-only.
A setpoint change made while a schedule
is active may cause the thermostat to enter a temporary hold until the next
schedule period.

The exact API model `8476w` uses the same native-Celsius readings and the same
mode, fan, and setpoint controls as the 8920W, with the same setpoint
restrictions, but targets are writable only on a Fahrenheit display. An owner tested these on an 8476W with a Fahrenheit display:
changes made in Home Assistant appeared on the thermostat and in the official
app, and changes made there appeared in Home Assistant. Hold, emergency heat,
and attached-dehumidifier control were not part of that test and are not
offered on an 8476W.

Setpoint writes are also enabled for an exact `6003` or `6003_GS` zone-control
API model with `manage` access, on every reported zone, when the thermostat
display preference is explicit and Home Assistant is configured for that same
unit. Each zone sends only its own atomic `heat`/`cool` pair. The setpoint grid
follows the display preference: a Fahrenheit display uses the whole-Fahrenheit
grid and limits above, and a Celsius display uses a 0.5°C grid with those
limits snapped inward (heat 4.5–32.0°C; cool 10.0–33.5°C). On a 6003 the
separation (the reported deadband) applies only while the zone is
in auto; in heat or cool mode the inactive target is sent back unchanged. The
integration refuses to switch a 6003 zone to auto while its stored pair is
closer than that. A 6003 can report
an accepted change a few seconds late, so an unmatched 6003 setpoint stays
pending instead of being treated as rejected.

A Celsius-display 8476W, a Home Assistant unit system that differs from the
thermostat display unit, legacy setpoint-key aliases, multi-zone 8920W contracts, a 6003 without an explicit display unit, and
unknown models remain read-only. An exact `S86WMUPR` model reports its
temperatures through the same native-Celsius read contract and is otherwise
read-only. The integration does not infer temperature units from numeric
thresholds. Home Assistant performs presentation conversion
for the native-Celsius values.

An explicitly installed thermostat-attached humidifier receives one
thermostat-global humidifier entity rather than being assigned to an arbitrary
zone. Community-confirmed power/target keys are writable with `manage` access;
the target is limited to 10–50%: the cloud-confirmed 50% maximum and the
official app's 10% minimum. Current humidity uses
the humidifier's own reading when reported, or the sole thermostat zone's
reading when there is exactly one zone. Action and water-panel state remain
unknown when not reported.

A whole-home dehumidifier attached to an exact `8920W` or `8920W_GS` receives
one thermostat-global entity with power and target control, limited to the
target range the thermostat itself reports.

Live validation has been performed against a real AprilAire cloud account and a real AprilAire E100W. If your device authenticates successfully but does not show up in Home Assistant, the most likely reason is that it exposes an unsupported capability profile rather than a bad login.

See [AprilAire Cloud protocol evidence](docs/protocol-evidence.md) for the
source, evidence level, and remaining gaps behind every protocol claim.

## Explicitly Out Of Scope

The following are not supported:

- `aprilairestat.com`
- dryness/dew-point target writes
- unreported or inferred control capabilities
- thermostat schedule editing
- thermostat emergency-heat writes
- YAML configuration

Unknown behavior is kept read-only or unavailable rather than approximated.

## Installation

### HACS

Recommended for most users.

1. Open HACS in Home Assistant.
2. Search for `AprilAire Cloud`.
3. Download it.
4. Restart Home Assistant.
5. Go to `Settings > Devices & services`.
6. Click `Add Integration`.
7. Search for `AprilAire Cloud`.
8. Enter the same email address and password you use in the AprilAire Healthy Air app.

You can also use the My Home Assistant button above to open the repository directly in HACS.

#### Opt In To Beta Releases

HACS prereleases are opt-in. Enable the disabled-by-default prerelease switch
for the AprilAire Cloud repository, then use `Redownload` and select the beta
version under `Need a different version?`. Restart Home Assistant after the
download. You can turn the prerelease switch off again to return to stable-only
update notifications.

### Manual

1. Copy `custom_components/aprilaire_cloud` into your Home Assistant `custom_components` directory.
2. Restart Home Assistant.
3. Add the integration from `Settings > Devices & services`.

## Configuration

Setup is entirely UI-driven.

During setup, the integration:

1. Authenticates against AprilAire Cognito.
2. Validates the account through the AprilAire account API.
3. Loads the AprilAire device hierarchy for the account.
4. Creates one Home Assistant config entry for that AprilAire cloud account.
5. Discovers and adds all supported dehumidifiers and beta thermostats under that account.

The account `userId` is used as the config-entry unique ID so the same AprilAire account cannot be added twice.

## Device Discovery And Auto-Add Behavior

One Home Assistant config entry represents one AprilAire cloud account.

All supported dehumidifiers and beta thermostats on that account are created automatically during setup. If you add another supported AprilAire device to the same account later, Home Assistant should surface it automatically without requiring you to remove and re-add the integration.

Discovery happens through:

- the initial hierarchy load during setup
- periodic hierarchy refreshes
- WebSocket-driven refresh events

### Setup Notes

- **Auto-created Home Assistant Areas**: Each discovered device uses its AprilAire room name as `suggested_area`. If that room name does not exactly match an existing Home Assistant area, Home Assistant will create a new area automatically. You can reassign or merge areas under `Settings > Areas, labels & zones`.
- **Decommissioned or unused account devices**: Any device still registered under your AprilAire Cloud account will be discovered. If you have old or offline devices you no longer use, you can disable them in Home Assistant under `Settings > Devices & services > AprilAire Cloud > Devices`.

## Entities

The exact set of entities depends on what each device reports.

| Entity type | Purpose |
| --- | --- |
| `climate` | Thermostat zone control |
| `humidifier` | Full dehumidifier control, an explicitly installed attached humidifier, or an attached dehumidifier on an 8920W |
| `switch` | Honest on/off-only control for a partial-control dehumidifier |
| `sensor` | Humidity, temperature, filter life, and diagnostics |
| `binary_sensor` | Alerts and running-state diagnostics |
| `number` | Writable alert thresholds when supported |

### Primary Control

An internal `%RH` dehumidifier with applicable target and power settings
creates one primary `humidifier` entity. A device with only proven power
control receives a switch instead. A read-only device receives sensors only.

Full dehumidifier controls:

- turn the dehumidifier on
- turn the dehumidifier off
- set target humidity

### Additional Entities

Depending on device payloads, the integration may expose:

- current humidity
- current temperature
- filter life remaining
- filter service needed
- humidity and temperature alerts
- Wi-Fi RSSI
- fan runtime
- raw equipment status
- extra temperature sensors
- writable high humidity alert limit

### Thermostat And Attached-Equipment Controls

Each supported thermostat creates one `climate` entity per reported zone.

For a tested 8920W, 6003, or 8476W contract and `manage` account access:

- set HVAC mode to off, heat, cool, or heat/cool auto
- set fan mode
- set hold/preset mode on an 8920W or 6003 when the zone reports the captured hold key
- on an 8920W, set heat and cool targets when exactly one zone reports the
  native-Celsius `heat`/`cool` contract, the display preference is explicit,
  and Home Assistant is configured for that same unit
- on an 8476W, set heat and cool targets under the same conditions, but only
  with a Fahrenheit display and Home Assistant configured for Fahrenheit
- on a 6003, set heat and cool targets per zone when the display preference is
  explicit and Home Assistant is configured for that same unit

Setpoint changes use the thermostat's display grid (whole-Fahrenheit steps, or
0.5°C steps on a Celsius display), carry forward the latest locally
requested or authoritative companion target, and fail locally if the resulting
pair violates the captured limits. When one changed target would break an
applicable deadband, the other target is moved to keep it by the
thermostat's reported setting (3°F, or 1.5°C on a Celsius display, when it is
not reported). Schedule editing and
emergency-heat writes remain disabled. An
explicitly installed attached humidifier can expose power and humidity-target
controls plus reported water-panel service state.

A whole-home dehumidifier attached to an 8920W or 8920W_GS gets one
thermostat-global entity with power and humidity-target control. It is offered
only when the thermostat reports an on/off mode, a setpoint, and its own
target limits, and targets are kept within those reported limits. This
contract was captured from the official app and tested on an 8920W_GS
(issue 23). On that thermostat, turning the dehumidifier off clears its
target, and turning it back on starts from the minimum target. The official
app behaves the same way, so set the target again after turning it on. No
target is sent while it is off. Other attached IAQ equipment is read-only.

An automation can restore a preferred target whenever the dehumidifier is
turned on. This is an example; replace the entity ID and the target with your
own:

```yaml
automation:
  - alias: Restore the dehumidifier target after turning it on
    triggers:
      - trigger: state
        entity_id: humidifier.thermostat_attached_dehumidifier
        from: "off"
        to: "on"
    actions:
      - action: humidifier.set_humidity
        target:
          entity_id: humidifier.thermostat_attached_dehumidifier
        data:
          humidity: 50
```

## Update Model

This integration is `cloud_push` and uses WebSockets as the primary transport.

The normal flow is:

1. Open one WebSocket connection per AprilAire location.
2. Subscribe to that location using the current ID token.
3. Merge push updates such as status and settings changes into Home Assistant.
4. Use slower REST refreshes only when needed for discovery, reconciliation, or degraded websocket health.

### Writes

Commands such as turning the device on or changing target humidity are sent with REST `PATCH` requests to the AprilAire settings endpoint. The integration then waits for the corresponding WebSocket update and falls back to a targeted REST reconciliation read if a confirming push does not arrive quickly.

The cloud can accept a write before the new value becomes observable. After a
successful PATCH, the integration performs bounded immediate checks and then
continues a short, owned background reconciliation instead of reporting a
false service-call failure. Explicit PATCH errors still fail immediately. A
complete, causally newer settings observation can also be decisive: matching
state confirms the command. For the evidence-gated setpoint contract only, the
beta infers a sanitized rejection from a clean mismatch that changes no
unrelated setting, and removes the optimistic value even when PATCH returned
HTTP 200. Other mismatches remain inconclusive and use bounded reconciliation.

A command that fails for any reason, including a sign-in that cannot be
renewed while the network is down, removes its optimistic value at once, so
entities return to the last state AprilAire reported.

### Authentication

- Credentials are stored in the Home Assistant config entry, not in YAML.
- Access, ID, and refresh tokens are kept in memory only.
- Tokens are refreshed automatically before expiry.
- A rejected refresh token falls back to a full login.
- A jittered proactive full login refreshes the long-lived session before
  normal refresh-token aging becomes user-visible.
- `401 Unauthorized` responses trigger automatic token recovery.
- Only definite credential/account failures start Home Assistant reauth;
  network, service, throttling, and unknown protocol failures remain retryable.
- Once AprilAire rejects the stored password, the integration stops signing in
  with it. The WebSocket connection stops reconnecting, polling and commands
  fail without contacting the sign-in service, and nothing is retried until
  reauthentication supplies new credentials. Repeated logins with a rejected
  password could lock the account.

### Availability

Availability is tracked per device. A confirmed offline `DeviceEvent` makes
only that device unavailable, and a newer rescinded event restores it without
recreating entities. Fresh REST state may keep a device available during a
location WebSocket outage.

### Rate Limiting

AprilAire's public rate limits are not documented, so the integration behaves defensively:

- `429 Too Many Requests` responses are honored
- `Retry-After` is parsed and clamped to a sane range
- nonessential background REST activity backs off automatically
- short user-initiated writes may be retried once if the throttle window is very small
- longer throttle windows fail fast so Home Assistant can show a clear temporary error

## Support

For questions, setup help, compatibility reports, and general discussion:

- [GitHub Discussions](https://github.com/billda/ha-aprilaire-cloud/discussions)

For actionable bugs and regressions:

- [GitHub Issues](https://github.com/billda/ha-aprilaire-cloud/issues)

If you file a bug, please include:

- your AprilAire model
- firmware version if visible in Home Assistant
- Home Assistant version
- whether you have multiple devices or locations
- what action failed
- a diagnostics download from the integration if possible

Default diagnostics omit raw vendor payloads and pseudonymize identifiers
within each export. For a dehumidifier they name its control type and scale
setting, with no readings or setpoints. Still review the file before publishing it. Never post
credentials, tokens, raw API captures, or identifying location/device data.

## Contributing

Contributions are welcome, especially:

- compatibility testing on additional AprilAire dehumidifier models
- fixes for edge cases in auth, WebSocket handling, or writes
- docs improvements
- additional tests

Start with [CONTRIBUTING.md](CONTRIBUTING.md).

If you have a model that is not yet confirmed, please open a compatibility report even if it only partially works. That will help map out what AprilAire is exposing across the product line.
