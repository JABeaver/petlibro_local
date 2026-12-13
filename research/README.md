# Research

How the feeder's protocol was worked out. None of this is needed to use the integration.

| Path | Contents |
|---|---|
| [`WRITEUP.md`](WRITEUP.md) | Full write-up: intercepting the traffic, the topic layout, every observed command, and how the integration answers the device |
| [`NOTES.md`](NOTES.md) | Early working notes on the first commands found |
| [`cli/`](cli/) | Small script to publish raw commands to the feeder (`uv run main.py <CMD> --payload '<json>'`) |
| [`local-broker/`](local-broker/) | Scratch Mosquitto in Docker used during testing |

Device identifiers, the firmware's MQTT credentials and local broker credentials are replaced
with placeholders such as `<SERIAL>`, `<MAC>`, `<USERNAME>` and `<PASSWORD>`. Fill in your own
before running anything. The packet captures themselves are not published, since they contain
those values in full.

The analysis was done with AI assistance; see the disclosure in the main
[README](../README.md).
