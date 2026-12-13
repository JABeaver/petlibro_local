import argparse
import json
import sys
import time
import uuid
from datetime import datetime
from paho.mqtt import client as mqtt

LOCAL_BROKER_URL = "192.168.1.13"
LOCAL_BROKER_PORT = 1883
LOCAL_BROKER_USERNAME = "mqtt"
LOCAL_BROKER_PASSWORD = "<BROKER_PASSWORD>"
TOPIC = "dl/PLAF103/<SERIAL>/device/service/sub"


def main():
    parser = argparse.ArgumentParser(description="MQTT Bridge CLI")
    parser.add_argument("cmd",)
    parser.add_argument("--payload", type=str)
    
    args = parser.parse_args()
    payload_dict = {"cmd": args.cmd}

    if args.payload:
        try:
            additional_payload = json.loads(args.payload)
            payload_dict.update(additional_payload)
        except json.JSONDecodeError as e:
            print(f"Error parsing JSON payload: {e}", file=sys.stderr)
            sys.exit(1)

    msgId = str(uuid.uuid4())
    # msgId = "test"
    ts = int(datetime.now().timestamp() * 1000)
    
    final_payload = {
        **payload_dict,
        "ts": ts,
        "msgId": msgId
    }
    
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    try:
        client.username_pw_set(LOCAL_BROKER_USERNAME, LOCAL_BROKER_PASSWORD)
        client.connect(LOCAL_BROKER_URL, LOCAL_BROKER_PORT)
        client.loop_start()
        
        client.publish(TOPIC, json.dumps(final_payload), qos=0, retain=False)
        print(f"Published to {TOPIC}: {json.dumps(final_payload)}")
        
        time.sleep(0.5)
        client.loop_stop()
        client.disconnect()
    except Exception as e:
        print(f"Error connecting to MQTT broker: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
