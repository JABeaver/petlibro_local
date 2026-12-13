mqtt.us.petlibro.com -> AWS elastic load balancer -> AWS elastic IOT Core
api.us.petlibro.com

1. overwrite dns for mqtt.us.petlibro.com to point to 192.168.11.27
2. run socat on 192.168.11.27 to forward tcp:1883 to the actual mqtt broker on mqtt.us.petlibro.com
3. run tcpdump on 192.168.11.27 to capture the traffic and view in Wireshark

# known commands

## heartbeat

- source: device
- topic: `dl/PLAF103/<SERIAL>/device/heart/post`
- command: `HEARTBEAT`

```json
{
  "cmd": "HEARTBEAT",
  "count": 2,
  "rssi": -36,
  "wifiType": 1,
  "ts": 1768047948000
}
```

## get device info (attributes, hardware, config)

- source: server
- topic: `dl/PLAF103/<SERIAL>/device/service/sub`
- command: `ATTR_GET_SERVICE`

```json
{
  "cmd": "ATTR_GET_SERVICE",
  "ts": 17680548443,
  "msgId": "4501540033c640179fd13f33a1ff4ad3"
}
```

## set device config

source: server
topic: `dl/PLAF103/<SERIAL>/device/service/sub`
command: `ATTR_SET_SERVICE`

```json
{
  "cmd": "ATTR_SET_SERVICE",
  "ts": 17680548443,
  "msgId": "4501540033c640179fd13f33a1ff4ad3"
  // options here
}
```

<!--


## control payloads

disable indicator lights: `{"lightSwitch": false, "lightAgingType": 0, "filterLedSwitch":false}`
enable indicator lights: `{"lightSwitch": true, "lightAgingType": 0, "filterLedSwitch":true}`

enable child lock: `{"filterLedSwitch":true,"disableHardwareButton":true}`
disable child lock: `{"filterLedSwitch":false,"disableHardwareButton":false}`
