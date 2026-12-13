# Contributing to Petlibro Local

Issues and pull requests are welcome. This guide covers how the code is laid out, how to work
on it and what a pull request needs. For what the integration does and how to set it up, see
the [README](README.md).

## Reporting issues

Include:

- your feeder model and firmware version (shown on the device page in Home Assistant)
- the Home Assistant and integration versions
- a debug log, and if you can, the matching raw MQTT traffic:

```yaml
logger:
  logs:
    custom_components.petlibro_local: debug
```

```console
$ mosquitto_sub -h <broker> -v -t 'dl/PLAF103/#'
```

Your serial number appears in the MQTT topics, so redact it if you prefer.

## Protocol

The feeder connects to `mqtt.us.petlibro.com:1883` using plaintext MQTT 3.1 with static
credentials and no per-device authorisation. All topics are derived from the model and serial
number:

```
dl/<model>/<serial>/device/service/sub     commands out
dl/<model>/<serial>/device/service/post    command acks in
dl/<model>/<serial>/device/event/post      events in
dl/<model>/<serial>/device/event/sub       event acks out
dl/<model>/<serial>/device/heart/post      heartbeat in
dl/<model>/<serial>/device/ntp/post        time requests in
dl/<model>/<serial>/device/ntp/sub         time replies out
```

The feeder publishes at QoS 1 and **retries every event until something acknowledges it**, and
keeps asking for the time until something answers. A broker that only listens makes it
republish forever. So the integration:

- acks every event on `device/event/sub` with `code: 0`, retransmissions included
- does **not** ack the device's answer to `ATTR_GET_SERVICE` (which also arrives on
  `device/event/post`): the device reads that ack as a new request and answers again, in a
  loop about twice a second
- answers `NTP` requests with the current time and the Home Assistant time zone's UTC offset
- answers the boot-time `GET_FEEDING_PLAN_EVENT`. An empty `plans` array is an *answer*, not an
  acknowledgement: it erases the on-device schedule, so the default reply is a bare `code: 0`
- requests the full device state on start-up and whenever the feeder reboots
- watches `device/service/post` for the device's verdict on each command, so a command that
  does not land raises an error instead of silently doing nothing

`Grain Dispensed` events also carry `feed_type` (`1` scheduled, `2` manual) and `plan_id`.

Everything here comes from observed traffic of one `PLAF103`. `DEVICE_REBOOT` has never been
observed on the wire and is unverified. A fuller write-up of the capture setup and every
observed command, including which payloads are confirmed versus inferred, is in
[`research/WRITEUP.md`](research/WRITEUP.md). See [`research/`](research/) for the notes and
tools used along the way.

### Sending raw commands

`petlibro_local.send_command` publishes onto the command topic, for exploring the protocol from
Developer Tools:

```yaml
action: petlibro_local.send_command
target:
  device_id: <device>
data:
  cmd: ATTR_SET_SERVICE
  payload:
    volume: 30
  wait_for_ack: true
```

`cmd`, `ts` and `msgId` are filled in for you. With `wait_for_ack` on (the default) the action
fails if the device does not acknowledge within 8 seconds. Turn it off for commands the device
does not answer, such as `DEVICE_REBOOT`.

## Code structure

Everything lives in `custom_components/petlibro_local/`:

| File | Role |
|---|---|
| `__init__.py` | Entry setup and unload, registers the `feed` and `send_command` actions |
| `coordinator.py` | One per feeder. Owns the MQTT subscriptions, answers the device (event acks, NTP, feeding plan), tracks availability, caches device state, sends commands and waits for their acks, stores the maintenance timestamps |
| `helpers.py` | Payload building and publishing (`msgId`, `ts`), `PetlibroCommandError` |
| `const.py` | Domain, config keys, topic layout, command names, timeouts |
| `entity.py` | Base classes: `PetlibroBaseEntity` (device info, listener cleanup), `PetlibroDeviceEntity` (follows availability), `PetlibroAttributeEntity` (one key from `ATTR_PUSH_EVENT` / `ATTR_GET_SERVICE`) |
| `button.py`, `light.py`, `switch.py`, `event.py`, `sensor.py` | Entity platforms |
| `config_flow.py` | Setup form and the options flow |
| `services.yaml`, `icons.json` | Action schemas and entity and action icons |
| `strings.json`, `translations/` | UI text, English and German |
| `brand/` | Icon served by HACS |

Data flows one way: the coordinator receives and parses every MQTT message, answers what the
device needs answered, then hands the payload to registered listeners. Entities never
subscribe to MQTT themselves; they register with the coordinator and send commands through
`coordinator.async_send_command`.

Adding a new device setting is usually a small `PetlibroAttributeEntity` subclass: set
`_state_key` to the attribute name the device pushes, and send `ATTR_SET_SERVICE` with that
key to change it. See `light.py` or `switch.py`.

## Development loop

There is no build step and no Python dependencies beyond Home Assistant.

1. Symlink or copy `custom_components/petlibro_local` into a test Home Assistant's
   `config/custom_components/` and restart it.
2. Enable debug logging (above) and keep `mosquitto_sub` running alongside.
3. Use `petlibro_local.send_command` from Developer Tools to try payloads before writing an
   entity for them.

New protocol behaviour should be backed by observed traffic. Say in the pull request whether a
payload was seen on the wire or inferred.

## Translations

A custom integration loads `translations/*.json` at runtime and never reads `strings.json`,
which is only the source. When changing UI text:

1. Edit `strings.json`.
2. Copy it verbatim to `translations/en.json`.
3. Add the same keys to every other language file (currently `de.json`).

CI fails if `strings.json` and `en.json` differ or if any translation has missing or extra
keys. Without this, entity names silently collapse to the bare device name.

New languages are welcome: copy `en.json` to `<language code>.json` and translate the values,
not the keys.

## Icons

HACS serves the integration icon from `custom_components/petlibro_local/brand/`. Home
Assistant core resolves icons from
[home-assistant/brands](https://github.com/home-assistant/brands) instead; the files in
`brands/custom_integrations/petlibro_local/` are sized to that repository's spec and ready for
a PR there. `icon-monochrome-alt.png` is a single-colour variant with better contrast on the
dark theme.

## Continuous integration

`.github/workflows/validate.yml` runs on every push and pull request:

- **hassfest**: Home Assistant's manifest and integration validation
- **translations**: the `strings.json` and translation key checks described above
- **HACS**: HACS repository validation

## Pull requests

- Keep changes focused and follow the style of the surrounding code.
- Make sure CI passes.
- Test protocol changes against a real feeder and say which model and firmware you used.
- Maintainers bump `version` in `manifest.json` when cutting a release.

### AI-assisted contributions

This project was built with AI: the protocol was worked out primarily by AI and the
integration code is written entirely by AI (see the disclosure in the README). AI-assisted
contributions are welcome on the same terms. Say so in the pull request, and make sure you
have read the change and checked it against a real device where it touches the protocol.
