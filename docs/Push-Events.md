# MQTT Push / Event Subscription (real-time updates)

As of 2.6.0 the node server can receive **push events** from LG's cloud over
MQTT (AWS IoT Core) instead of polling each appliance on every short poll.
When push is connected, appliance status changes arrive in near real time and
the short poll stops querying appliance status — it only keeps the (throttled,
~hourly) energy fetch and the local TV refresh.

This is **Option A: embedded** — the node server itself holds the LG AWS IoT
Core connection. No external broker is required.

## How it works

1. `GET /route` → LG returns the AWS IoT Core MQTT endpoint.
2. `POST /client` + `POST /client/certificate` (with a generated CSR) → LG
   returns a signed client certificate. The key + cert are cached under the
   keys dir so the client is **not** re-registered on every restart (LG blocks
   PATs that create too many clients).
3. The node server connects to AWS IoT Core over mutual TLS.
4. `POST /event/{deviceId}` (and `POST /push/{deviceId}`) subscribes each
   appliance. Event subscriptions expire, so they are renewed on every long poll.
5. Incoming event reports are merged into the matching node.

If **any** step fails, the node server logs it and falls back to normal polling —
push is never a hard dependency.

## Configuration (Custom Parameters)

| Param            | Default | Purpose                                                        |
|------------------|---------|----------------------------------------------------------------|
| `enablePush`     | `true`  | Set `false` to disable MQTT and use polling only.              |
| `mqttBrokerUrl`  | (unset) | **Future option.** If set (e.g. `mqtt://10.0.0.5:1883`), events are also republished to your own broker. Inert until set. |
| `mqttBrokerUser` | (unset) | Username for the local broker, if used.                        |
| `mqttBrokerPass` | (unset) | Password for the local broker, if used.                        |

Because push delivers changes in real time, you can safely **raise your PG3
short-poll interval** (e.g. to 5–10 minutes); it then only serves as a safety
net and to drive energy + subscription renewal.

## Dependencies

Adds `mqtt` and `node-forge` (installed by `install.sh` / `npm install`).
TVs are unaffected — they continue to use the local webOS WebSocket.

## Verified against the official LG SDK

The REST endpoints, request bodies and response envelope are aligned to LG's
official `thinqconnect` SDK (`thinq_api.py`, `mqtt_client.py`):

- `GET /route` → `response.mqttServer` (`mqtts://host:port`)
- `POST /client` body `{type:"MQTT","service-code":"SVC202","device-type":"607",allowExist:true}`
- `POST /client/certificate` body `{"service-code":"SVC202","csr":<base64-only>}`
  → `response.result.certificatePem` + `response.result.subscriptions`
- `POST /event/{id}/subscribe` body `{"expire":{"unit":"HOUR","timer":4464}}`
  (≈186 days), `DELETE /event/{id}/unsubscribe`
- `POST /push/{id}/subscribe`, `DELETE /push/{id}/unsubscribe`
- All requests send `x-service-phase: OP`.

The only intentional difference from the SDK: it uses `awsiot/awscrt` for the
mTLS MQTT client; this node server uses MQTT.js (`mqtts://`) with the same
cert/key and `clean_session=false`. If anything in the handshake fails, the node
server logs it and falls back to polling.
