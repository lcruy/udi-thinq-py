# udi-lg-thinq-python

LG ThinQ smart appliances + webOS TV node server for UDI eisy / Polyglot v3 —
**Python port** of the Node.js `udi-lg-thinq-poly` v2.6.6.

## What's here

| File | Purpose |
|---|---|
| `lg_thinq.py` | Entry point (was `index.js`) |
| `lib/lg_thinq_client.py` | REST client for the LG ThinQ Connect PAT API |
| `lib/lg_thinq_events.py` | MQTT push (AWS IoT Core, mTLS cert provisioning) |
| `lib/lg_webos_client.py` | Local webOS SSAP WebSocket client + Wake-on-LAN |
| `nodes/lg_thinq_controller.py` | Controller: params, discovery, polling, push |
| `nodes/lg_appliance_base.py` | Shared appliance base incl. energy reporting |
| `nodes/lg_air_conditioner.py` | LG_AC + LG_AC_COOLONLY |
| `nodes/lg_appliances.py` | Washer, Dryer, Dishwasher, Fridge, Air Purifier, Generic |
| `nodes/lg_tv_node.py` | webOS TV node |
| `profile/` | Unchanged from the Node.js version (same nodedefs/editors/NLS) |

## Dependencies (requirements.txt)

- `udi_interface` — PG3 Python interface (replaces polyinterface-v3)
- `requests` — HTTP (replaces Node https)
- `paho-mqtt` (<2.0) — MQTT push (replaces MQTT.js)
- `cryptography` — RSA keypair + CSR generation (replaces node-forge)
- `websocket-client` — webOS SSAP (replaces ws)

Wake-on-LAN uses the Python stdlib `socket` module (replaces dgram).

## Configuration (unchanged)

Custom Parameters are identical to the Node.js version:

- `accessToken` — Personal Access Token from https://connect-pat.lgthinq.com
- `clientId` — any unique string for this client
- `countryCode` — e.g. `US` (default `US`)
- `enablePush` — `true`/`false` (default `true`)
- TVs: `LG_TV_1_IP`, `LG_TV_1_MAC`, `LG_TV_1_NAME`, `LG_TV_1_BROADCAST`
  (or legacy `tv_<id>_ip` / `tv_<id>_mac`)
- Optional future broker bridge: `mqttBrokerUrl`, `mqttBrokerUser`, `mqttBrokerPass`

Cached state lives in the same locations as before:
`~/.pg3/ns/lg-thinq/keys/` (MQTT cert/key, TV pairing keys),
`~/.pg3/ns/lg-thinq/energy-cache.json`, `~/.pg3/ns/lg-thinq/ac-caps-cache.json` —
so an in-place migration keeps your MQTT client certificate and TV pairings
(no new pairing prompt on the TV).

## Behavioral parity notes

- Push is best-effort exactly as before: any failure in route/cert/MQTT falls
  back to polling; long poll renews event subscriptions and reconnects MQTT.
- When push is connected, appliance status polling is suppressed; the
  throttled (~hourly) energy fetch still runs (energy is never pushed).
- AC heat capability is pre-checked at discovery to select `LG_AC` vs
  `LG_AC_COOLONLY`, cached in `ac-caps-cache.json`.
- webOS connect tries `wss://:3001` first, falls back to `ws://:3000`;
  pairing key persisted per TV IP; WoL magic packets go to subnet broadcast,
  255.255.255.255, and the TV IP on ports 9 and 7.
- Temperature handling prefers the pre-converted `F` entry in
  `temperatureInUnits`, otherwise converts C→F; setpoints are sent in C.

## Differences from the Node.js version

- `udi_interface` handles command dispatch via class-level `commands` dicts
  and node registration by class `id`; lifecycle events (CUSTOMPARAMS, POLL,
  STOP) are subscribed in the controller's constructor.
- Version bumped to 3.0.0 and `server.json` `type` is `python3`.
- Everything is synchronous (udi_interface is thread-based, not asyncio);
  MQTT runs in paho's network thread and the webOS socket has its own reader
  thread, so behavior under PG3 matches the Node event-loop model.
