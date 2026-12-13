# Intercepting a cloud pet feeder's MQTT traffic and moving it onto a local broker

*Draft.*

The device is a Petlibro `PLAF103` automatic pet feeder. It has no local API. Everything —
manual feeds, the feeding schedule, the indicator light, the button lock — goes through the
vendor's cloud. I wanted local control from Home Assistant, so I intercepted the traffic,
documented the protocol, and eventually replaced the vendor's broker with my own.

Summary of what I found: the feeder speaks **unencrypted MQTT 3.1 on port 1883** to
`mqtt.us.petlibro.com`, which is AWS IoT Core fronted by AWS Global Accelerator. Payloads are
plain JSON. Authentication is a static username/password pair burned into the firmware, and
the device only cares that a message arrives on the topic it subscribed to. Redirecting the
hostname with a DNS rewrite is enough to take over the device completely.

Identifiers below are redacted: `<SERIAL>` stands in for the device serial (also its MQTT
client ID), `<MAC>`, `<SSID>`, `<USERNAME>` and `<PASSWORD>` for the device's MAC address,
WiFi network and firmware MQTT credentials, and LAN addresses are examples.

- `192.168.1.10` — my laptop, running the proxy and capture
- `192.168.1.20` — the feeder
- `192.168.1.13` — the local MQTT broker that Home Assistant uses

## 1. Finding the endpoints

Watching DNS queries from the feeder's IP on the router turned up two hostnames:

- `mqtt.us.petlibro.com` — persistent MQTT connection, port 1883
- `api.us.petlibro.com` — HTTPS REST API used by the phone app

`mqtt.us.petlibro.com` resolves to a dozen A records that all reverse to AWS Global
Accelerator:

```console
$ dig +short mqtt.us.petlibro.com
3.33.223.76
75.2.33.39
15.197.217.24
13.248.195.45
76.223.39.112
166.117.191.71
...

$ dig +short -x 13.248.188.54
a991768a1b6ff103b.awsglobalaccelerator.com.
```

Global Accelerator anycasts those IPs to a regional endpoint — in this case AWS IoT Core in
`us-east-1`. The relevant detail for interception is port 1883, not 8883: that is the
plaintext MQTT port. IoT Core's own endpoints require TLS and mutual certificate auth on 8883,
so this is a self-managed broker (or a bridge in front of IoT Core), not a direct IoT Core
connection.

The phone app's HTTPS API is out of scope here. It is only used for account and device
management; every actual device command travels over MQTT.

## 2. DNS rewrite plus a socat relay

The router (OPNsense/Unbound; AdGuard Home, Pi-hole or any dnsmasq-based router works the
same) supports host overrides. I added one:

```
mqtt.us.petlibro.com  ->  192.168.1.10
```

The feeder re-resolves on reconnect, so power-cycling it is enough to make it connect to my
laptop instead. Nothing on the device or in the app had to change.

The laptop then needs to answer on 1883 and forward upstream, so the feeder keeps working
normally while the traffic is visible. `socat` does both:

```console
$ socat -v -d -d \
    TCP-LISTEN:1883,fork,reuseaddr \
    TCP:mqtt.us.petlibro.com:1883
```

Two notes on this:

- `-v` dumps both directions to stderr as they pass, with `>` / `<` direction markers. This is
  enough to confirm the traffic is plaintext before setting up anything heavier.
- The upstream `TCP:` target resolves through the *same* DNS the laptop uses, which now points
  back at the laptop. That produces a loop. Either point socat at a literal upstream IP, or
  give the laptop a resolver that doesn't have the rewrite:

  ```console
  $ socat -v TCP-LISTEN:1883,fork,reuseaddr TCP:13.248.188.54:1883
  ```

For anything past a first look, capture properly with `tcpdump` and open it in Wireshark:

```console
$ sudo tcpdump -i en0 -s 0 -w mqtt_capture.pcap \
    'host 192.168.1.20 and port 1883'
```

In Wireshark, MQTT on 1883 is dissected automatically. Useful display filters:

```
mqtt                                    # all MQTT
mqtt.msgtype == 3                       # PUBLISH only
mqtt.topic contains "service/sub"       # commands to the device
mqtt.msgtype == 1                       # CONNECT, to read credentials
```

"Follow → TCP Stream" on the feeder's connection gives the whole session as reassembled text,
which is the fastest way to read the JSON.

The captures here were taken with the relay in place, so each file contains both halves: the
feeder ↔ laptop leg on the LAN, and the laptop ↔ AWS leg going out.

## 3. What the CONNECT packet gives away

The first packet from the feeder:

```json
{
  "type": "CONNECT",
  "proto": "MQIsdp",
  "ver": 3,
  "connflags": "0xc0",
  "keepalive": 90,
  "clientid": "<SERIAL>",
  "user": "<USERNAME>",   // redacted; 16 chars, static
  "pass": "<PASSWORD>"    // redacted; 32 chars, static
}
```

Reading that out:

- **`MQIsdp` / protocol level 3** is MQTT 3.1, the pre-3.1.1 spec (3.1.1 uses the string
  `MQTT` / level 4). Typical of an older embedded MQTT client.
- **Connect flags `0xc0`** = `0x80` (username present) + `0x40` (password present). The clean
  session bit (`0x02`) is *not* set, so the device asks for a persistent session and expects
  queued QoS 1 messages to be redelivered across reconnects.
- **Keepalive 90 s**, so the device sends a PINGREQ at least every 90 seconds when idle.
- **Client ID is the serial number**, which is printed on the device and on the box.
- **Username and password are identical across every capture, every reconnect, and every
  session.** There is no TLS and no client certificate, so they cross the network in cleartext on every connect.

Immediately after CONNECT the device subscribes to two topics at QoS 1:

```json
{"type": "SUBSCRIBE", "pid": 2, "subs": [["dl/PLAF103/<SERIAL>/device/+/sub", 1]]}
{"type": "SUBSCRIBE", "pid": 3, "subs": [["dl/PLAF103/<SERIAL>/device/broadcast/sub", 1]]}
```

The single-level wildcard on `device/+/sub` is what makes local control easy: the device does
not subscribe to a fixed list of topics, it subscribes to *everything one level under its own
namespace* ending in `/sub`. Anything published there is accepted.

One more useful difference between the two legs of the capture. The upstream broker answers
with session-present set:

```json
{"type": "CONNACK", "ack": 1, "rc": 0}   // AWS: session present, resuming
{"type": "CONNACK", "ack": 0, "rc": 0}   // local mosquitto: fresh session
```

`rc: 0` from the vendor broker also confirms that the static credentials were accepted — no
per-device authorisation check failed, even though the connection was being proxied from a
completely different source IP than usual.

## 4. Topic layout

Everything lives under `dl/<model>/<serial>/device/`. Topics ending in `/sub` are inbound to
the device (broker → device); topics ending in `/post` are outbound (device → broker).

| Topic | Direction | Commands observed |
|---|---|---|
| `device/service/sub` | → device | `ATTR_SET_SERVICE`, `MANUAL_FEEDING_SERVICE`, `FEEDING_PLAN_SERVICE`, `DEVICE_CONFIG_SYNC` |
| `device/service/post` | ← device | acks for the above (`code: 0`) |
| `device/event/sub` | → device | acks for device events (`code: 0`) |
| `device/event/post` | ← device | `ATTR_PUSH_EVENT`, `GRAIN_OUTPUT_EVENT`, `DEVICE_START_EVENT`, `GET_FEEDING_PLAN_EVENT`, `DEVICE_LOG_REPORT_EVENT` |
| `device/heart/post` | ← device | `HEARTBEAT` |
| `device/ntp/sub` / `device/ntp/post` | both | `NTP`, `NTP_SYNC` |
| `device/broadcast/sub` | → device | subscribed, nothing observed |

Device → broker publishes are QoS 1. Broker → device publishes are QoS 0. Every message is a
JSON object with a `cmd` field, a `ts` field in epoch milliseconds, and — for anything
request/response shaped — a `msgId` that correlates command, ack, and resulting event.

There are two `msgId` formats, and which one appears tells you who initiated the exchange:

- `4501540033c640179fc13f73a1ff4ad0` — a UUID with dashes stripped. Generated by the cloud;
  appears on commands sent to the device and echoed back in the device's ack and any resulting
  event.
- `<SERIAL>1768045537000` — serial concatenated with a second-resolution epoch timestamp.
  Generated by the device for events it originates (boot, scheduled feed, log upload).

## 5. Command reference

All payloads below are verbatim from the captures, reformatted for readability; the device
emits JSON pretty-printed with tabs, while the cloud emits it minified.

### Heartbeat

Sent by the device roughly every 60 s on `device/heart/post`. Not acked.

```json
{ "cmd": "HEARTBEAT", "count": 2, "rssi": -35, "wifiType": 1, "ts": 1768037644000 }
```

`rssi` is the WiFi signal in dBm; `count` increments per boot session.

### Boot announcement

On `device/event/post` right after connecting. This is the best single source of device
metadata:

```json
{
  "cmd": "DEVICE_START_EVENT",
  "msgId": "<SERIAL>1768045537000",
  "success": true,
  "pid": "PLAF103",
  "mac": "<MAC>",
  "hardwareVersion": "1.0.0",
  "softwareVersion": "1.1.1",
  "channelPlanNum": 38,
  "restartReason": "other",
  "ts": 1768045537000
}
```

The cloud acks on `device/event/sub`:

```json
{"cmd":"DEVICE_START_EVENT","ts":1768045538425,"msgId":"<SERIAL>1768045537000","code":0}
```

The device retries this event until it is acked. That matters for a local broker: if nothing
answers, the device keeps republishing.

### Full attribute state

`ATTR_PUSH_EVENT` on `device/event/post`. On boot it carries the complete state:

```json
{
  "cmd": "ATTR_PUSH_EVENT",
  "msgId": "<SERIAL>1768045537000",
  "powerMode": 1,
  "powerType": 1,
  "electricQuantity": 0,
  "surplusGrain": true,
  "motorState": 2,
  "grainOutletState": true,
  "wifiSsid": "<SSID>",
  "audioUrl": "",
  "enableAudio": false,
  "volume": 50,
  "bowlMode": "DOUBLE_BOWL",
  "enableLight": true,
  "lightSwitch": true,
  "lightAgingType": 1,
  "enableSound": true,
  "soundSwitch": true,
  "soundAgingType": 1,
  "autoChangeMode": true,
  "autoThreshold": 20,
  "disableHardwareButton": true,
  "ts": 1768045537000
}
```

Field notes, as far as I could determine them by toggling things in the app and watching which
key changed:

| Field | Meaning |
|---|---|
| `surplusGrain` | food remaining in the hopper (boolean level sensor, not a percentage) |
| `motorState` | dispensing motor state; `2` observed at idle |
| `grainOutletState` | outlet clear / not jammed |
| `lightSwitch` | indicator light on/off — the writable one |
| `enableLight` | whether the light feature is enabled at all; tracks `lightSwitch` |
| `lightAgingType` | always `1` in app-issued commands; `0` also accepted |
| `soundSwitch` / `soundAgingType` | same pattern for the speaker |
| `disableHardwareButton` | physical button lock (child lock) |
| `bowlMode` | `DOUBLE_BOWL` on this model |
| `autoChangeMode` / `autoThreshold` | automatic bowl switching at 20% |
| `electricQuantity` | battery percentage; `0` because it runs on mains (`powerType: 1`) |

After a set operation, `ATTR_PUSH_EVENT` is emitted again but contains **only the changed
keys**, carrying the `msgId` of the command that caused it:

```json
{ "cmd": "ATTR_PUSH_EVENT", "msgId": "4e589b2ef412437190541ddaa60b3925",
  "lightSwitch": false, "lightAgingType": 1, "ts": 1768045577000 }
```

So a client has to treat these as partial updates and merge them into cached state rather than
replacing it.

### Setting attributes

`ATTR_SET_SERVICE` on `device/service/sub`. Captured while toggling the light off in the app:

```json
{"cmd":"ATTR_SET_SERVICE","ts":1768045577469,"msgId":"4e589b2ef412437190541ddaa60b3925",
 "lightSwitch":false,"lightAgingType":1,"filterLedSwitch":true}
```

The device acks on `device/service/post`, then pushes the resulting state:

```json
{ "cmd": "ATTR_SET_SERVICE", "msgId": "4e589b2ef412437190541ddaa60b3925",
  "code": 0, "ts": 1768045576000 }
```

`filterLedSwitch` is sent on essentially every `ATTR_SET_SERVICE` the app produces, including
ones that change nothing else:

```json
{"cmd":"ATTR_SET_SERVICE","ts":1768045578307,"msgId":"85ecb9b459ce4622a02556a9deebb41a",
 "filterLedSwitch":true}
```

It appears to be a flag on the set operation rather than a device attribute — it never comes
back in `ATTR_PUSH_EVENT`. I kept sending it to match the app's behaviour rather than risk
finding out what omitting it does.

The detail that matters, and that I got wrong the first time round: **`filterLedSwitch` is
`true` in every `ATTR_SET_SERVICE` in every capture**, including the ones that turn something
*off*, and including the bare `{"filterLedSwitch": true}` messages that change nothing else. It
is not a mirror of the value being set. I had assumed it tracked the switch and sent `false`
when turning things off, which is a payload shape the firmware has never been sent by its own
app. See [§7](#7-home-assistant-integration).

Payloads confirmed on the wire:

```json
// indicator light
{"lightSwitch": true,  "lightAgingType": 1, "filterLedSwitch": true}
{"lightSwitch": false, "lightAgingType": 1, "filterLedSwitch": true}

// no-op, sent by the app after nearly every change
{"filterLedSwitch": true}
```

Payloads inferred by analogy, **not** observed — `disableHardwareButton` and `soundSwitch`
appear in `ATTR_PUSH_EVENT` in every capture, but I never caught the app writing either one:

```json
// speaker
{"soundSwitch": true,  "soundAgingType": 1, "filterLedSwitch": true}
{"soundSwitch": false, "soundAgingType": 1, "filterLedSwitch": true}

// physical button lock
{"disableHardwareButton": true,  "filterLedSwitch": true}
{"disableHardwareButton": false, "filterLedSwitch": true}
```

### Manual feeding

`MANUAL_FEEDING_SERVICE` on `device/service/sub`. `grainNum` is portions:

```json
{"cmd":"MANUAL_FEEDING_SERVICE","ts":1768047981885,
 "msgId":"39e15827da6f4073839dcd95ade7834e","grainNum":1}
```

Ack on `device/service/post`, then two `GRAIN_OUTPUT_EVENT` messages on `device/event/post`
bracketing the dispense, sharing the command's `msgId`:

```json
{ "cmd": "GRAIN_OUTPUT_EVENT", "msgId": "39e15827da6f4073839dcd95ade7834e",
  "finished": false, "type": 2, "actualGrainNum": 0, "expectGrainNum": 1,
  "execTime": 1768047981000, "execStep": "GRAIN_START", "ts": 1768047981000 }

{ "cmd": "GRAIN_OUTPUT_EVENT", "msgId": "39e15827da6f4073839dcd95ade7834e",
  "finished": true, "type": 2, "actualGrainNum": 1, "expectGrainNum": 1,
  "execTime": 1768047991000, "execStep": "GRAIN_END", "ts": 1768047991000 }
```

`type: 2` is a manual feed. A scheduled feed is `type: 1` and additionally carries the
`planId` and a `retried` counter:

```json
{ "cmd": "GRAIN_OUTPUT_EVENT", "msgId": "<SERIAL>1768053600001",
  "finished": true, "planId": 4177373, "retried": 0, "type": 1,
  "actualGrainNum": 3, "expectGrainNum": 3,
  "execTime": 1768053653000, "execStep": "GRAIN_END", "ts": 1768053653000 }
```

`actualGrainNum` vs `expectGrainNum` on the `GRAIN_END` message is the interesting pair — a
mismatch means the hopper jammed or ran out. That is real state the vendor app doesn't
surface well.

Note the ten-second gap between `GRAIN_START` and `GRAIN_END` for a single portion. The device
does not report progress in between.

### Feeding schedule

I don’t care about schedules on the device. So I didn’t investigate further on this end. Home Assistant handles the feeding via the manual feeding event.

### Configuration push

The clearest confirmation that this is plaintext by design. On connect, the broker tells the
device where to connect:

```json
{"cmd":"DEVICE_CONFIG_SYNC","ts":1768045538438,"msgId":"9c57446d98c14a9aa29ffbd97e4fcad4",
 "mqttAddr":[{"host":"mqtt.us.petlibro.com","port":1883}],
 "httpsAddr":"api.us.petlibro.com"}
```

Port 1883, from the vendor's own backend. It also means a broker in the path can permanently
repoint the device at a different host by answering this itself — no DNS rewrite needed after
the first one.

### Time sync

The device asks for the time on `device/ntp/post` and will not stop asking until something
answers on `device/ntp/sub`:

```json
{"cmd": "NTP", "ts": 1768037842000}                                     // device
{"cmd":"NTP","ts":1768045537899,"code":0,"calibrationTag":true,"timezone":1}   // broker
```

The `ts` in the reply is the broker's current time in epoch milliseconds — that is what the
device sets its clock from. `timezone` is a whole-hour UTC offset (`1` for Europe/Berlin in
January). The request's own `ts` is the device's stale clock, which is how far off it was: in
the capture above, two hours behind.

### Device logs

When the device fails to reach the broker it buffers the failures and uploads them on the next
successful connect, as a `DEVICE_LOG_REPORT_EVENT` on `device/event/post`. My first few broken
interception attempts showed up in the vendor's logs as:

```json
{ "cmd": "DEVICE_LOG_REPORT_EVENT", "msgId": "<SERIAL>1768045551000",
  "logs": [
    {"type":"NET_CONNECT_ERR","content":{"type":"MQTT_NETWORK_ERR","reason":-1},
     "time":1768040689000},
    {"type":"NET_CONNECT_ERR","content":{"type":"MQTT_NETWORK_ERR","reason":-1},
     "time":1768040690000},
    ...
  ],
  "ts": 1768045551000 }
```

One entry per second per failed attempt, ~30 entries in a 4 KB message. Useful as a debugging
signal locally, and worth knowing about if you'd rather not leave a trail: once the device
reconnects to the vendor, it reports every second it couldn't.

### Commands I did not capture

`ATTR_GET_SERVICE` — publishing `{"cmd":"ATTR_GET_SERVICE","ts":...,"msgId":...}` to
`device/service/sub` makes the device reply with a full `ATTR_PUSH_EVENT`. This doesn't appear
in the kept captures (the app seems to rely on cloud-side cached state rather than polling),
but it works, and the Home Assistant integration below uses it to seed initial state.

`DEVICE_REBOOT` is in my integration but was never observed on the wire — the name follows the
convention of the other commands and I have not confirmed the device honours it.

## 6. Replaying commands

Before writing anything for Home Assistant, a one-file CLI to publish arbitrary commands and
confirm the device accepts them from a broker that is not the vendor's:

```python
import argparse, json, sys, time, uuid
from paho.mqtt import client as mqtt

BROKER_HOST = "192.168.1.13"
BROKER_PORT = 1883
BROKER_USER = "mqtt"
BROKER_PASS = "..."          # redacted
TOPIC = "dl/PLAF103/<SERIAL>/device/service/sub"


def main():
    parser = argparse.ArgumentParser(description="MQTT Bridge CLI")
    parser.add_argument("cmd")
    parser.add_argument("--payload", type=str)
    args = parser.parse_args()

    payload = {"cmd": args.cmd}
    if args.payload:
        payload.update(json.loads(args.payload))

    payload["ts"] = int(time.time() * 1000)
    payload["msgId"] = uuid.uuid4().hex     # the cloud strips the dashes

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(BROKER_USER, BROKER_PASS)
    client.connect(BROKER_HOST, BROKER_PORT)
    client.loop_start()
    client.publish(TOPIC, json.dumps(payload), qos=0, retain=False)
    time.sleep(0.5)
    client.loop_stop()
    client.disconnect()


if __name__ == "__main__":
    main()
```

```console
$ ./cli.py MANUAL_FEEDING_SERVICE --payload '{"grainNum": 1}'
$ ./cli.py ATTR_SET_SERVICE --payload '{"lightSwitch": false, "lightAgingType": 1, "filterLedSwitch": false}'
$ ./cli.py ATTR_GET_SERVICE
```

Watch the responses in another terminal:

```console
$ mosquitto_sub -h 192.168.1.13 -u mqtt -P ... -v -t 'dl/PLAF103/#'
```

This confirmed the important property: the device performs no validation on the publisher. It
does not check the `msgId` against anything it issued, does not verify `ts` against its own
clock, and does not authenticate the sender beyond the broker connection it already made. Any
client that can publish to `device/service/sub` controls the feeder.

## 7. Home Assistant integration

With the protocol documented, I had Claude Code build a custom integration (`petlibro_local`)
on top of Home Assistant's built-in MQTT integration, so it reuses HA's existing broker
connection rather than opening its own.

`manifest.json`:

```json
{
  "domain": "petlibro_local",
  "name": "Petlibro Local",
  "config_flow": true,
  "dependencies": ["mqtt"],
  "iot_class": "local_push",
  "integration_type": "device",
  "requirements": [],
  "version": "0.1.0"
}
```

`dependencies: ["mqtt"]` makes HA load the MQTT integration first and lets this one call
`mqtt.async_subscribe` / `mqtt.async_publish` directly. `requirements` is empty — there is no
device library, the protocol is entirely in this repo.

Topics are derived from the model and serial collected in the config flow:

```python
TOPIC_BASE = "dl/{model}/{serial}/device"

def get_topics(model: str, serial: str) -> dict[str, str]:
    base = TOPIC_BASE.format(model=model, serial=serial)
    return {
        "command":   base + "/service/sub",
        "event":     base + "/event/post",
        "heartbeat": base + "/heart/post",
    }
```

Every outbound command goes through one helper that adds the two fields the device expects:

```python
async def publish_command(hass, topic: str, cmd: str, **kwargs) -> None:
    payload = {
        "cmd": cmd,
        **kwargs,
        "ts": int(time.time() * 1000),
        "msgId": uuid.uuid4().hex,      # dashless, like the cloud's
    }
    try:
        await mqtt.async_publish(hass, topic, json.dumps(payload), qos=0, retain=False)
    except Exception as err:
        raise PetlibroCommandError(f"Failed to send command {cmd} to device: {err}") from err
```

A coordinator holds the subscriptions and fans parsed payloads out to entities, so subscribing
and JSON-parsing happens once per message instead of once per entity. It subscribes to all
four of the device's outbound topics — `event/post`, `heart/post`, `ntp/post` and
`service/post` — because each one needs something from the broker side:

```python
class PetlibroCoordinator:
    async def async_setup(self) -> None:
        @callback
        def event_received(msg: mqtt.ReceiveMessage) -> None:
            try:
                payload = json.loads(msg.payload)
                self._device_state.update(payload)     # partial pushes merge
                for listener in self._event_listeners:
                    listener(payload)
            except json.JSONDecodeError:
                _LOGGER.warning("Invalid JSON in MQTT event message: %s", msg.payload)

        @callback
        def heartbeat_received(msg: mqtt.ReceiveMessage) -> None:
            payload = json.loads(msg.payload)
            if payload.get("cmd") == CMD_HEARTBEAT:
                if not self._state_requested:          # first heartbeat after HA start
                    self._state_requested = True
                    self.hass.async_create_task(self.async_request_state())
                for listener in self._heartbeat_listeners:
                    listener(payload)

        self._unsubscribe_event = await mqtt.async_subscribe(
            self.hass, self.topics["event"], event_received, qos=0)
        self._unsubscribe_heartbeat = await mqtt.async_subscribe(
            self.hass, self.topics["heartbeat"], heartbeat_received, qos=0)

        await self.async_request_state()
```

**This is the version that has to answer the device, and the first one I wrote did not.** A
read-only subscriber looks like it works — every entity updates, every command lands — but the
feeder publishes at QoS 1 and treats silence as failure. It retried every `DEVICE_START_EVENT`,
every `ATTR_PUSH_EVENT`, every `GET_FEEDING_PLAN_EVENT` and both halves of every
`GRAIN_OUTPUT_EVENT`, forever, and re-asked for the time on `device/ntp/post` forever, because
nothing on the LAN was playing the part of the cloud. Three answers fix it:

```python
@callback
def _event_received(self, msg: mqtt.ReceiveMessage) -> None:
    payload = self._parse(msg)
    ...
    cmd, msg_id = payload.get("cmd"), payload.get("msgId")
    if cmd and msg_id:
        # Always ack, retransmissions included -- a repeat means the
        # device did not get the first one.
        self.hass.async_create_task(self._async_ack_event(cmd, payload))

    key = (cmd, msg_id, payload.get("execStep"))
    if msg_id and key in self._seen_events:      # bounded deque
        return                                    # ... but dispatch once
    self._seen_events.append(key)
```

1. **`device/event/sub`** gets `{"cmd": <same>, "ts": <now>, "msgId": <same>, "code": 0}`, with
   `execStep` echoed back for `GRAIN_OUTPUT_EVENT`, exactly as the vendor did it.
2. **`device/ntp/sub`** gets the NTP reply from §5. Without it the device's clock stays wrong,
   which matters because its own event timestamps come from that clock.
3. **`device/service/post`** — the device's acks for *our* commands — resolves a future keyed by
   `msgId`, which is what turns a silently dropped command into a visible error.

Acking unconditionally but dispatching once is the part worth being deliberate about. The two
requirements pull in opposite directions: a retransmission must be acked again, or the device
never stops, and must *not* reach the entities again, or a retried `GRAIN_OUTPUT_EVENT` gets
counted as a second feed. A small `deque` of `(cmd, msgId, execStep)` tuples separates them.
The tuple needs all three fields: `DEVICE_START_EVENT`, `ATTR_PUSH_EVENT` and
`GET_FEEDING_PLAN_EVENT` all share one `msgId` on boot, and the two `GRAIN_OUTPUT_EVENT`
messages of a single dispense differ only in `execStep`.

`GET_FEEDING_PLAN_EVENT` is the one ack that needs a decision rather than a rule. The device is
asking what its schedule should be, and the cloud answered with a `plans` array — so answering
`{"plans": []}` is not a neutral acknowledgement, it wipes the schedule stored on the device.
That is what you want if Home Assistant owns all feeding, and emphatically not what you want to
discover by accident, so it is a config option and the default is a bare `code: 0`.

The device's availability falls out of this for free: it heartbeats every ~60 s, so a timer
restarted on every inbound message and fired after 210 s of silence is a much better
availability signal than the `return True` I had. HA may also start before the feeder connects,
so the `ATTR_GET_SERVICE` at setup goes nowhere if it is offline; re-requesting state on the
unavailable→available transition and on `DEVICE_START_EVENT` covers both that and reboots,
and replaces the one-shot "first heartbeat" latch I had, which never retried if its single
request was lost.

Entities map onto the discovered attributes. The switches share a base class parameterised by
the JSON key they read and the payload they write:

```python
class PetlibroBaseSwitch(PetlibroBaseEntity, SwitchEntity):
    _state_key: str

    @callback
    def _handle_event(self, payload: dict[str, Any]) -> None:
        cmd = payload.get("cmd")
        if cmd in (CMD_ATTR_GET, CMD_ATTR_PUSH) and self._state_key in payload:
            self._is_on = payload[self._state_key]
            self.async_write_ha_state()

    @abstractmethod
    def _get_command_payload(self, state: bool) -> dict[str, Any]: ...

    async def _send_command(self, state: bool) -> None:
        await publish_command(self.hass, self._command_topic, CMD_ATTR_SET,
                              **self._get_command_payload(state))

    async def async_turn_on(self, **kwargs): await self._send_command(True)
    async def async_turn_off(self, **kwargs): await self._send_command(False)


class PetlibroChildLockSwitch(PetlibroBaseSwitch):
    _attr_name = "Hardware Button Lock"
    _state_key = "disableHardwareButton"

    def _get_command_payload(self, state: bool) -> dict[str, Any]:
        return {"disableHardwareButton": state, "filterLedSwitch": True}
```

The `self._state_key in payload` guard is the important line — because `ATTR_PUSH_EVENT`
carries only changed keys, an entity that blindly read `payload.get(key)` would reset itself
to `None` on every unrelated update.

Note the `filterLedSwitch: True`. It used to be `state`, mirroring the switch, which is how the
button lock stopped working: `false` is a value the app has never been captured sending for that
field (§5), and unlocking was the case that sent it. The light had the same bug on its
`async_turn_off` path.

The deeper problem was that nothing *told* me. The first version had no optimistic state at all
— `async_turn_on` published and returned, and the entity only moved when the resulting
`ATTR_PUSH_EVENT` arrived — which reads as a nice design until a command stops working, at
which point the toggle springs back with no error, no log line and nothing to distinguish "the
device refused it" from "the device is not on this broker". It never subscribed to
`device/service/post`, so the one message that carries the device's own verdict was going
straight past:

```json
{"cmd": "ATTR_SET_SERVICE", "msgId": "4e58...3925", "code": 0, "ts": 1768045576000}
```

So commands now go through the coordinator, which waits for that ack and raises a
`HomeAssistantError` on a non-zero `code` or on an 8 s timeout, then writes optimistic state:

```python
await self._coordinator.async_send_command(CMD_ATTR_SET, **self._get_command_payload(state))
self._is_on = state          # the device acked; the push will confirm
self.async_write_ha_state()
```

`DEVICE_REBOOT` is the exception and passes `expect_ack=False` — a rebooting device is in no
position to answer.

Entities in the current version:

| Entity | Platform | Mechanism |
|---|---|---|
| `Indicator Lights` | `light` | `ATTR_SET_SERVICE` / `lightSwitch`, `ColorMode.ONOFF` |
| `Hardware Button Lock` | `switch` | `ATTR_SET_SERVICE` / `disableHardwareButton` |
| `Sound` | `switch` | `ATTR_SET_SERVICE` / `soundSwitch` |
| `Feed` | `button` | `MANUAL_FEEDING_SERVICE`, `grainNum: 1` |
| `Reboot` | `button` | `DEVICE_REBOOT` (unverified) |
| `Grain Dispensed` | `event` | fires on `GRAIN_OUTPUT_EVENT` / `GRAIN_END` |
| `Last cleaned` | `sensor` | HA-side timestamp, `RestoreEntity` |
| `Last refill` | `sensor` | HA-side timestamp, `RestoreEntity` |
| `Mark cleaned` / `Mark refilled` | `button` | stamps the matching sensor with now |

The last four are bookkeeping rather than protocol. The feeder reports nothing about when it
was last washed out or topped up, and those are exactly the two things worth being nagged
about. They are read-only `SensorEntity`s with `SensorDeviceClass.TIMESTAMP`, written only by
their button — the device-class is what gets the frontend to render "3 days ago", which is the
form the question actually takes. They hold their value across restarts via `RestoreEntity`
and, unlike everything else on the device, stay available while the feeder is offline —
cleaning it is the sort of thing you do *with the power off*.

One Home Assistant detail worth writing down, because it cost me a round trip: a **custom**
integration loads `translations/en.json` at runtime and never reads `strings.json`. Core
integrations get `translations/` generated from `strings.json` at build time; custom ones do
not, and there is no warning. With `_attr_has_entity_name = True` and a `_attr_translation_key`
that resolves to nothing, the entity name becomes empty and the frontend falls back to showing
the device name alone — so every row in the device page reads "Futterautomat Katzen" and
nothing else. The one entity that looked right was the reboot button, which gets its name from
`ButtonDeviceClass.RESTART` rather than from my translation key, and that inconsistency is the
tell.

`GRAIN_OUTPUT_EVENT` maps to an `event` entity rather than a sensor, since it is a discrete
occurrence rather than a level. That makes it directly usable as an automation trigger:

```python
if cmd == CMD_GRAIN_OUTPUT and payload.get("execStep") == GRAIN_STEP_END:
    actual = payload.get("actualGrainNum", 0)
    expected = payload.get("expectGrainNum")
    self._last_grain_num = actual
    self._total_dispensed += actual
    self._trigger_event("grain_dispensed", {
        "portions": actual,
        "expected_portions": expected,
        "short_fed": expected is not None and actual < expected,
        "feed_type": payload.get("type"),
        "timestamp": payload.get("ts"),
        "message_id": payload.get("msgId"),
    })
```

Two things to get right here, both of which I had wrong. The event reports `actualGrainNum`
and `expectGrainNum`; there is no `grainNum` key — that is the field on the outbound
`MANUAL_FEEDING_SERVICE` command. And the event arrives *twice* per dispense, so gating on
`GRAIN_END` is what makes it one automation trigger per feed rather than two, the first of
which always reports zero.

Two services cover everything not wrapped in an entity — `petlibro_local.feed` for a feed with
a portion count, and `petlibro_local.send_command` as a raw escape hatch onto the command
topic:

```yaml
action: petlibro_local.send_command
target:
  device_id: <device>
data:
  cmd: ATTR_SET_SERVICE
  payload:
    soundSwitch: false
    soundAgingType: 1
```

Having the raw service meant the remaining protocol work could be done from the HA developer
tools rather than by editing Python.

## 8. Permanent local broker

The final setup drops the relay to AWS entirely.

A broker on the LAN — during testing a scratch Mosquitto in Docker, mapped to a spare port so
it wouldn't collide with the real one:

```yaml
services:
  mosquitto:
    image: eclipse-mosquitto:2
    container_name: mqtt_bridge
    ports:
      - "1884:1883"
    volumes:
      - ./mosquitto.conf:/mosquitto/config/mosquitto.conf:ro
    restart: unless-stopped
```

```conf
listener 1883
allow_anonymous true
log_type all
```

`log_type all` is worth keeping while bringing this up: Mosquitto logs every CONNECT,
SUBSCRIBE and PUBLISH, which is a faster feedback loop than re-running Wireshark.

For the permanent setup the device points at the broker Home Assistant already uses, which
**must** listen on 1883 — the port is fixed on the device side and there is no way to change it
short of answering `DEVICE_CONFIG_SYNC` yourself. The router DNS rewrite stays, now pointing at
the broker host permanently:

```
mqtt.us.petlibro.com  ->  192.168.1.13
```

Three things the local broker side has to handle that the vendor's did, and that are easy to
miss because nothing visibly breaks when you skip them:

1. **Ack device events on `device/event/sub` with `{"cmd": <same>, "msgId": <same>, "code": 0}`.**
   Unacked events get retried indefinitely. In my case the retries went to Home Assistant, which
   subscribed to them and answered nothing, so the feeder kept republishing every event it had
   ever generated.
2. **Answer `NTP` on `device/ntp/sub`.** Same deal, and the device's clock depends on it.
3. **Decide what `GET_FEEDING_PLAN_EVENT` gets told.** An empty `plans` array is an answer, not
   an acknowledgement: it clears the on-device schedule.

Whether the ack comes from the broker itself or from a subscriber is immaterial to the device.
Mosquitto has no idea what any of these messages mean, so in this setup the integration does
it.

The feeder still resolves and connects to `mqtt.us.petlibro.com` by name. The traffic just
never leaves the LAN.

## Status and remaining work

Working: manual feeding, light, sound, button lock, dispense events, state sync, event and NTP
acks, command confirmation, device availability, and HA-side cleaning/refill timestamps.

Not done yet:

- `surplusGrain`, `motorState`, `grainOutletState` and `autoThreshold` are captured in the
  coordinator's state cache but not exposed as entities. `surplusGrain` going false→true is
  probably a good enough refill signal to stamp `Last refill` automatically; I have not
  confirmed how it behaves on a partial top-up.
- `volume`, `bowlMode` and `autoChangeMode` are writable in the app and unexposed here.
- The `device/broadcast/sub` topic is subscribed by the device but I never saw traffic on it.
- `FEEDING_PLAN_SERVICE` is understood well enough to read but the integration never writes it,
  so on-device schedules can only be cleared, not edited.
- `DEVICE_CONFIG_SYNC` would let the broker repoint the device without the DNS rewrite. I have
  not tried answering it, and getting it wrong means a feeder that connects somewhere I do not
  control.

## Notes on scope

This was done against a device I own, on my own network, to make it work locally. The static
credentials, the plaintext transport and the absence of any per-device authorisation are
properties of the shipped firmware; I have redacted the credentials here and have not tested
anything against Petlibro's infrastructure beyond observing my own device's traffic to it.
