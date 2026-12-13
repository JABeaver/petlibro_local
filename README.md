<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/j4n-e4t/petlibro_local/main/brands/custom_integrations/petlibro_local/[EMAIL]">
  <img src="https://raw.githubusercontent.com/j4n-e4t/petlibro_local/main/brands/custom_integrations/petlibro_local/icon.png" alt="Petlibro Local logo" width="128" height="128">
</picture>

# Petlibro Local

Local control of Petlibro pet feeders in Home Assistant. No cloud, no account, no app.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Home Assistant 2024.7+](https://img.shields.io/badge/Home%20Assistant-2024.7%2B-41BDF5.svg)](https://www.home-assistant.io/)
[![Validate](https://github.com/j4n-e4t/petlibro_local/actions/workflows/validate.yml/badge.svg)](https://github.com/j4n-e4t/petlibro_local/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

</div>

A Home Assistant integration that controls a Petlibro `PLAF103` pet feeder entirely on your
own network, through your own MQTT broker. No Petlibro account, no vendor cloud, no app.

> Not affiliated with or endorsed by Petlibro.

> [!IMPORTANT]
> **AI disclosure.** The feeder's protocol was worked out primarily by AI, from MQTT
> traffic captured on the maintainer's own device, and this integration's code is written
> entirely by AI. A human maintainer directs the work, supplies the captures and checks the
> result against a real feeder. Read the code and the [protocol caveats](#protocol-caveats)
> with that in mind, and report anything that looks wrong.

## Contents

- [Why](#why)
- [How it works](#how-it-works)
- [Setup](#setup)
- [Using it](#using-it)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)

## Why

Out of the box the feeder only works through Petlibro's cloud. If that service is down,
changes or goes away, the feeder stops being controllable, and every feed and status update
leaves your network.

The feeder turns out to talk to that cloud over plain MQTT, so you can point it at a broker
you run and let Home Assistant take the cloud's place. You get local, instant control and
automations that keep working without the internet.

## How it works

The feeder connects to `mqtt.us.petlibro.com` on port 1883 using plaintext MQTT 3.1 with
static credentials and no per-device authorisation. A DNS rewrite on your router sends that
hostname to your own broker instead, and the feeder never knows the difference.

```mermaid
flowchart LR
    feeder["PLAF103 feeder"]
    dns["Router DNS<br/>mqtt.us.petlibro.com → broker"]
    cloud["Petlibro cloud"]
    broker["Your MQTT broker<br/>port 1883"]

    subgraph ha["Home Assistant"]
        mqtt["MQTT integration"]
        local["Petlibro Local"]
    end

    feeder -- "resolves hostname" --> dns
    feeder -. "no longer used" .-x cloud
    feeder <-- "MQTT 3.1, plaintext" --> broker
    broker <--> mqtt
    mqtt <--> local
```

This integration does not open its own broker connection. It sits on top of Home Assistant's
built-in MQTT integration and plays the part the vendor cloud used to play. All topics are
derived from the model and serial number:

```
dl/<model>/<serial>/device/service/sub     commands out
dl/<model>/<serial>/device/service/post    command acks in
dl/<model>/<serial>/device/event/post      events in
dl/<model>/<serial>/device/event/sub       event acks out
dl/<model>/<serial>/device/heart/post      heartbeat in
dl/<model>/<serial>/device/ntp/post        time requests in
dl/<model>/<serial>/device/ntp/sub         time replies out
```

The feeder publishes at QoS 1 and **retries every event until something acknowledges it**,
and keeps asking for the time until something answers. A broker that only listens makes it
republish forever. So the integration:

- acks every event on `device/event/sub` with `code: 0`, retransmissions included
- does **not** ack the device's answer to `ATTR_GET_SERVICE` (which also arrives on
  `device/event/post`): the device reads that ack as a new request and answers again, in a
  loop about twice a second
- answers `NTP` requests with the current time and your Home Assistant time zone's UTC offset
- answers the boot-time `GET_FEEDING_PLAN_EVENT` (see [Options](#options))
- requests the full device state on start-up and whenever the feeder reboots
- watches `device/service/post` for the device's verdict on each command, so a command that
  does not land raises an error instead of silently doing nothing

### Protocol caveats

Everything here comes from observed traffic of one `PLAF103`. Other models and firmware
versions may differ. `DEVICE_REBOOT` has never been observed on the wire and is unverified.
A fuller write-up of the capture setup and every observed command, including which payloads
are confirmed versus inferred, lives in `WRITEUP.md` in the separate `mqtt_bridge` research
repository alongside the packet captures.

## Setup

### Requirements

- Home Assistant 2024.7 or newer, with the **MQTT integration** already set up
- An MQTT broker on your LAN **listening on port 1883**. The port is fixed in the feeder's
  firmware
- A router or DNS server that can rewrite `mqtt.us.petlibro.com` to your broker's IP
- The feeder's serial number, printed on the device and on the box (it is also the MQTT
  client ID)

### 1. Point the feeder at your broker

1. Add a DNS rewrite for `mqtt.us.petlibro.com` pointing at your broker
   (AdGuard Home, Pi-hole, Unbound, OpenWrt and most router firmwares can do this).
2. Make sure the broker accepts the feeder's connection on port 1883.
3. Power-cycle the feeder so it resolves the hostname again.
4. Optionally confirm it arrived: `mosquitto_sub -h <broker> -v -t 'dl/PLAF103/#'` should
   show a heartbeat about once a minute.

### 2. Install the integration

**HACS (custom repository)**

1. HACS → ⋮ → **Custom repositories**
2. Repository: `https://github.com/j4n-e4t/petlibro_local`, category: **Integration**
3. Install **Petlibro Local**, then restart Home Assistant

**Manual**

Copy `custom_components/petlibro_local` into your Home Assistant `config/custom_components/`
directory and restart.

### 3. Add the device

**Settings → Devices & Services → Add Integration → Petlibro Local**, then enter the model
(`PLAF103`), the serial number and an optional name. Add one entry per feeder.

### Options

**Answer to feeding schedule requests.** On boot the feeder asks what its schedule should be
(`GET_FEEDING_PLAN_EVENT`) and keeps asking until answered. An empty `plans` array is an
_answer_, not an acknowledgement: it erases the schedule stored on the device.

- _Acknowledge only_ (default): answers with a bare `code: 0` and leaves the on-device
  schedule alone.
- _Clear the device schedule_: sends `plans: []`, so only Home Assistant ever feeds. Choose
  this if you drive feeding from automations and do not want the feeder dispensing on its own.

## Using it

### Entities

| Entity                       | Platform | What it does                                                      |
| ---------------------------- | -------- | ----------------------------------------------------------------- |
| Feed                         | `button` | Dispenses one portion                                             |
| Indicator Lights             | `light`  | The feeder's status lights                                        |
| Hardware Button Lock         | `switch` | Disables the physical feed button                                 |
| Sound                        | `switch` | Device sounds on or off                                           |
| Reboot                       | `button` | Reboots the feeder (unverified, see [caveats](#protocol-caveats)) |
| Grain Dispensed              | `event`  | Fires once per dispense                                           |
| Last cleaned / Last refill   | `sensor` | Timestamps kept by Home Assistant                                 |
| Mark cleaned / Mark refilled | `button` | Stamps the matching sensor with now                               |

Device entities go **unavailable** after 210 seconds without any message from the feeder,
rather than showing a stale state you cannot change.

**Grain Dispensed** carries `portions`, `expected_portions`, `short_fed` (the dispense fell
short, so the hopper jammed or ran empty), `feed_type` (`1` scheduled, `2` manual) and
`plan_id`. It is the natural trigger for "the cat was fed" or "the hopper is empty"
automations.

**Last cleaned / Last refill.** The feeder reports nothing about cleaning or refilling, so
these are bookkeeping. The sensors are read-only and only move when you press the matching
button. They survive restarts and stay available while the feeder is offline, since you
clean it with the power off.

### Actions

`petlibro_local.feed` dispenses a number of portions:

```yaml
action: petlibro_local.feed
target:
  device_id: <device>
data:
  portions: 2
```

`petlibro_local.send_command` is a raw escape hatch onto the command topic, for exploring the
protocol from Developer Tools:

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

## Troubleshooting

**Everything is unavailable.** The feeder is not talking to your broker. Check the DNS
rewrite, that the broker listens on 1883, and power-cycle the feeder so it re-resolves the
hostname.

**A command fails with an error.** The device either rejected it or did not answer within
8 seconds. Debug logging shows the exact payload and reply.

Watch the raw traffic:

```console
$ mosquitto_sub -h <broker> -v -t 'dl/PLAF103/#'
```

Turn on debug logging:

```yaml
logger:
  logs:
    custom_components.petlibro_local: debug
```

When opening an issue, see [what to include](CONTRIBUTING.md#reporting-issues).

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers how the code is
structured, the development loop, translations, CI and what a pull request needs.

## License

MIT
