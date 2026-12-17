<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/j4n-e4t/petlibro_local/main/brands/custom_integrations/petlibro_local/icon-monochrome-alt.png">
  <img src="https://raw.githubusercontent.com/j4n-e4t/petlibro_local/main/brands/custom_integrations/petlibro_local/icon.png" alt="Petlibro Local logo" width="128" height="128">
</picture>

# Petlibro Local

Local control of Petlibro pet feeders in Home Assistant. No cloud, no account, no app.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Home Assistant 2024.7+](https://img.shields.io/badge/Home%20Assistant-2024.7%2B-41BDF5.svg)](https://www.home-assistant.io/)
[![Validate](https://github.com/j4n-e4t/petlibro_local/actions/workflows/validate.yml/badge.svg)](https://github.com/j4n-e4t/petlibro_local/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/j4n-e4t/petlibro_local/blob/main/LICENSE)

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=j4n-e4t&repository=petlibro_local&category=integration)

<img src="https://raw.githubusercontent.com/j4n-e4t/petlibro_local/main/docs/images/device-page.png" alt="The feeder's device page in Home Assistant" width="800">
<img src="https://raw.githubusercontent.com/j4n-e4t/petlibro_local/main/docs/images/dashboard_card.png" alt="The Home Assistant dashbaord card preview" width="800">

</div>

Controls a Petlibro `PLAF103` feeder through your own MQTT broker, so feeding and status keep
working without Petlibro's cloud or the internet.

> Not affiliated with or endorsed by Petlibro.

> [!IMPORTANT]
> **AI disclosure.** The feeder's protocol was worked out primarily by AI, from MQTT traffic captured on my own device, and this integration's code is written entirely by AI. Read the code and the [protocol notes](https://github.com/j4n-e4t/petlibro_local/blob/main/CONTRIBUTING.md#protocol) with that in mind, and report anything that looks wrong.

## How it works

The feeder talks to `mqtt.us.petlibro.com` over plaintext MQTT on port 1883. A DNS rewrite
sends it to your broker instead, and this integration answers it in place of the cloud, using
Home Assistant's existing MQTT connection.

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

Only tested on one `PLAF103`; other models and firmware may differ. How the protocol was worked
out is documented in [`research/`](https://github.com/j4n-e4t/petlibro_local/tree/main/research).

## Setup

You need Home Assistant 2024.7+ with the **MQTT integration** set up, a broker listening on
**port 1883** (fixed in the firmware), and the feeder's serial number (on the device and box).

1. **Redirect the feeder.** Add a DNS rewrite for `mqtt.us.petlibro.com` pointing at your
   broker (AdGuard Home, Pi-hole, OpenWrt and most routers can), then power-cycle the feeder.
2. **Install.** Use the button above, or in HACS add this repository as a custom repository
   (category **Integration**), install **Petlibro Local** and restart Home Assistant.
   Manually: copy `custom_components/petlibro_local` into `config/custom_components/`.
3. **Add the device.** Settings → Devices & Services → Add Integration → **Petlibro Local**,
   then enter the model and serial number. One entry per feeder.

**Option: answer to feeding schedule requests.** On boot the feeder asks for its schedule.
*Acknowledge only* (default) leaves the on-device schedule alone. *Clear the device schedule*
erases it, so only Home Assistant feeds.

## Features

| Entity | What it does |
| --- | --- |
| Feed | Dispenses one portion |
| Indicator Lights, Sound, Hardware Button Lock | Device settings |
| Grain Dispensed (event) | Fires per dispense, with `portions`, `expected_portions` and `short_fed` (jammed or empty hopper) |
| Last cleaned / Last refill | Timestamps kept by Home Assistant, set with the Mark cleaned / Mark refilled buttons |
| Reboot | Restarts the feeder (unverified) |

Dispense several portions with an action:

```yaml
action: petlibro_local.feed
target:
  device_id: <device>
data:
  portions: 2
```

## Troubleshooting

Entities go **unavailable** after 210 seconds without a message from the feeder. Check the DNS
rewrite and port 1883, then power-cycle the feeder. To see what is happening, watch
`mosquitto_sub -h <broker> -v -t 'dl/PLAF103/#'` and enable debug logging:

```yaml
logger:
  logs:
    custom_components.petlibro_local: debug
```

## Contributing

Issues and pull requests are welcome. See
[CONTRIBUTING.md](https://github.com/j4n-e4t/petlibro_local/blob/main/CONTRIBUTING.md) for the
code structure, protocol notes and development setup.

## License

MIT
