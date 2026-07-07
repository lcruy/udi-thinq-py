# LG ThinQ Node Server for UDI eisy / Polyglot v3 (Python)

A Polyglot v3 (PG3x) node server for integrating LG ThinQ smart appliances and
LG webOS TVs with the Universal Devices eisy / ISY home automation platform.

This is the **Python port** of the Node.js `udi-lg-thinq-poly` v2.6.6. It is
functionally identical: same node definitions, same ISY profile, same Custom
Parameter names, same cache and key file locations — so it can replace the
Node.js version in place without re-pairing TVs or re-provisioning the MQTT
push certificate.

## Supported Devices

| Device Type | Node | Status | Control |
|---|---|---|---|
| Air Conditioner | `LG_AC` / `LG_AC_COOLONLY` | Power, current temp, setpoints, mode, fan speed, energy | On/Off, Set Temp, Set Mode, Set Fan Speed |
| Washer | `LG_WASHER` | Power, run state, time remaining, energy | On/Off, Start, Pause, Stop |
| Dryer | `LG_DRYER` | Power, run state, time remaining, energy | On/Off |
| Refrigerator | `LG_FRIDGE` | Fridge temp, freezer temp, door open, energy | Set Fridge Temp, Set Freezer Temp |
| Dishwasher | `LG_DISHWASHER` | Power, run state, time remaining, energy | On/Off |
| Air Purifier | `LG_AIRPURIFIER` | Power, PM1, PM2.5, PM10, energy | On/Off |
| webOS TV | `LG_TV` | Power, volume, mute, input, current app | On (WoL), Off, Volume, Mute, Input, Channel, App Launch, Media |
| Cooktop / Microwave / Oven / Styler / Other | `LG_GENERIC` | Power, energy | On/Off |

---

# Getting Started

## 1. Requirements

- UDI eisy or Polisy running PG3x
- ISY firmware 5.3.0 or later
- Python 3.9 or later (already available on eisy)
- LG ThinQ account with your appliances registered in the LG ThinQ mobile app
- An LG ThinQ **Personal Access Token (PAT)** — created in step 3 below
- For TV control: LG webOS TV on the same LAN as the eisy, with a known IP
  address (a DHCP reservation is strongly recommended)

## 2. Install the plugin

### From the PG3x Plugin Store (recommended)

1. Open the PG3x UI on your eisy (`https://<eisy-ip>:3000`)
2. Go to **Plugins → Add**
3. Search for **LG ThinQ** and install it into a free slot

### Developer / Manual installation

1. Copy the node server files to the eisy:
   ```bash
   scp -r udi-lg-thinq-python admin@<eisy-ip>:/home/admin/plugins/udi-lg-thinq
   ```
2. SSH into the eisy and install the Python dependencies:
   ```bash
   cd /home/admin/plugins/udi-lg-thinq
   ./install.sh          # or: pip3 install --user -r requirements.txt
   ```
3. In the PG3x UI, go to **Plugins → Local Plugins (Store → Local)** and add
   the plugin from that directory.

## 3. Create an LG ThinQ Personal Access Token (PAT)

The PAT authenticates the plugin with the LG ThinQ cloud API.

1. Go to [https://connect-pat.lgthinq.com](https://connect-pat.lgthinq.com)
   and sign in with the **same LG account** used in the LG ThinQ mobile app
2. Click **Create Token**
3. Give it a name (e.g. `eisy`) and enable the following scopes:
   - ✅ Device List Retrieval
   - ✅ Device Status Inquiry
   - ✅ Device Control
   - ✅ Device Event Subscription
   - ✅ Device Push Notification Subscription
   - ✅ Device Energy Consumption Inquiry
4. Click **Create** and **copy the token immediately** — it is only shown once

## 4. Configure the plugin

In the PG3x UI, open the LG ThinQ plugin page and set these
**Custom Parameters**:

| Parameter | Required | Description | Example |
|---|---|---|---|
| `accessToken` | ✅ | Your LG ThinQ PAT from step 3 | `thinqpat_abc123...` |
| `clientId` | ✅ | Any unique string identifying this client — pick one and **don't change it** | `75460947-deaa-4cf9-a77d-2654424a259c` |
| `countryCode` | ✅ | Two-letter ISO country code of your LG account | `US` |
| `enablePush` | optional | `true` (default) = real-time MQTT push updates; `false` = polling only | `true` |
| `LG_TV_1_IP` | optional | IP address of your first LG webOS TV | `10.100.100.70` |
| `LG_TV_1_MAC` | optional | MAC address of that TV (needed for power-on via Wake-on-LAN) | `00:09:b0:ee:a7:5c` |
| `LG_TV_1_NAME` | optional | Friendly name for that TV | `Living Room TV` |
| `LG_TV_1_BROADCAST` | optional | Subnet broadcast address for WoL, if auto-derivation fails | `10.100.100.255` |

For a second TV use `LG_TV_2_IP`, `LG_TV_2_MAC`, etc. The legacy
`tv_<id>_ip` / `tv_<id>_mac` format from older versions is still accepted.

The **status poll interval** is set in the standard PG3 short-poll setting on
the plugin's configuration page (60s is a good default; the long poll drives
re-discovery and push-subscription renewal — 300s is typical).

> ⚠️ **Keep `clientId` stable.** The MQTT push certificate is issued to your
> `clientId` and cached on disk. Changing it forces re-registration, and LG
> warns that excessive client creation can get your PAT blocked.

Save the parameters. The plugin validates the token, discovers all devices on
your LG account, and adds them to the ISY automatically.

## 5. Load the profile in the Admin Console

After first install (or any update):

1. In the PG3x UI, click **Load Profile** on the LG ThinQ plugin page
2. **Completely close** the ISY Java Admin Console
3. Reopen the Admin Console — node labels, statuses, and commands will now
   display correctly

## 6. Pair your TV (first TV command only)

The first time the plugin connects to a webOS TV, the TV shows an on-screen
**pairing prompt**. Accept it with the TV remote. The pairing key is saved to
`~/.pg3/ns/lg-thinq/keys/` so you'll never be asked again (even across
restarts or the Node.js → Python migration).

For **power-on** to work, enable the TV's network wake setting
(*Settings → General → Devices/Network → "Turn on via Wi-Fi" / "LG Connect
Apps"* — naming varies by model year) and provide `LG_TV_1_MAC`.

## 7. Verify

- The **LG ThinQ** controller node in the ISY should show your device count
  and Error = 0
- Each appliance appears as its own node under the controller
- Check the plugin **Log** in PG3x: you should see
  `LG ThinQ credentials OK`, `Found N device(s)`, and — if push is working —
  `Push: connected to AWS IoT Core`. If push can't connect, the plugin logs a
  warning and continues on polling; nothing breaks.

---

## How updates flow (push vs polling)

- With `enablePush=true` (default), the plugin provisions an mTLS certificate
  with LG, connects to LG's AWS IoT Core MQTT broker, and receives appliance
  state changes in near-real-time. While push is connected, appliance status
  polling is suppressed to avoid hammering the cloud.
- TVs are always polled locally over WebSocket (no cloud involvement).
- Energy usage is never pushed, so it's fetched on a throttled schedule
  (~hourly, plus on day rollover) regardless of push state.
- If push drops, the long poll reconnects it and renews the per-device event
  subscriptions (they expire after ~186 days on LG's side).

## Files and caches

| Path | Purpose |
|---|---|
| `~/.pg3/ns/lg-thinq/keys/thinq_mqtt_<clientId>.key/.crt` | MQTT push certificate (reused across restarts) |
| `~/.pg3/ns/lg-thinq/keys/tv_<ip>.key` | webOS TV pairing keys |
| `~/.pg3/ns/lg-thinq/energy-cache.json` | Which devices support energy reporting |
| `~/.pg3/ns/lg-thinq/ac-caps-cache.json` | Which ACs support heating (LG_AC vs LG_AC_COOLONLY) |

Deleting a cache file is safe — it will be rebuilt on the next discovery.

## Dependencies

Installed by `install.sh` / `requirements.txt`:

| Package | Used for |
|---|---|
| `udi_interface` | PG3 Python interface |
| `requests` | LG ThinQ REST API |
| `paho-mqtt` (<2.0) | MQTT push from AWS IoT Core |
| `cryptography` | RSA keypair + CSR for the push certificate |
| `websocket-client` | webOS TV SSAP control |

Wake-on-LAN uses the Python standard library only.

## Troubleshooting

**Devices not discovered on first install**
Save the Custom Parameters again to re-trigger discovery, or run the
controller's **Discover** command from the Admin Console.

**`accessToken and clientId are required` in the log / Notice in PG3**
One of the two required parameters is empty. Paste the PAT with no leading or
trailing spaces.

**HTTP 401 on discovery**
The PAT is wrong, expired, or missing scopes — create a new one (step 3) with
all six scopes enabled.

**Device shows error code 1222 "Not connected device"**
The appliance is offline or off Wi-Fi. Check it in the LG ThinQ mobile app —
this is not a plugin error.

**Push never connects ("Push unavailable — continuing with polling")**
Everything still works via polling. Common causes: PAT missing the *Event
Subscription* / *Push Notification* scopes, or outbound port 8883 blocked by a
firewall. Delete `~/.pg3/ns/lg-thinq/keys/thinq_mqtt_*` to force fresh
certificate provisioning on the next restart.

**TV won't power on**
Confirm the TV's network-wake setting is enabled, `LG_TV_1_MAC` is correct,
and the eisy is on the same subnet. If the TV is on a different subnet or
VLAN, set `LG_TV_1_BROADCAST` to that subnet's broadcast address.

**TV pairing prompt appears every time**
The key directory isn't writable. Check permissions on
`~/.pg3/ns/lg-thinq/keys/`.

**Labels show as raw driver names (GV1, GV2...) in the Admin Console**
Profile not loaded — repeat step 5, including fully closing the Admin Console.

## API

This plugin uses the
[LG ThinQ Connect API](https://smartsolution.developer.lge.com/en/apiManage/thinq_connect):

| Endpoint | Usage |
|---|---|
| `GET /devices` | Discover all registered devices |
| `GET /devices/{id}/profile` | Device capabilities (e.g. AC heat support) |
| `GET /devices/{id}/state` | Current device status |
| `POST /devices/{id}/control` | Control commands |
| `GET /devices/energy/{id}/usage` | Energy consumption |
| `GET /route`, `POST /client`, `POST /client/certificate` | MQTT push provisioning |
| `POST /event/{id}/subscribe`, `POST /push/{id}/subscribe` | Event streams |

## Project layout

| File | Purpose |
|---|---|
| `lg_thinq.py` | Entry point |
| `lib/lg_thinq_client.py` | REST client for the LG ThinQ Connect PAT API |
| `lib/lg_thinq_events.py` | MQTT push (AWS IoT Core, mTLS cert provisioning) |
| `lib/lg_webos_client.py` | Local webOS SSAP WebSocket client + Wake-on-LAN |
| `nodes/lg_thinq_controller.py` | Controller: params, discovery, polling, push |
| `nodes/lg_appliance_base.py` | Shared appliance base incl. energy reporting |
| `nodes/lg_air_conditioner.py` | LG_AC + LG_AC_COOLONLY |
| `nodes/lg_appliances.py` | Washer, Dryer, Dishwasher, Fridge, Air Purifier, Generic |
| `nodes/lg_tv_node.py` | webOS TV node |
| `profile/` | ISY node definitions (unchanged from the Node.js version) |

## Migrating from the Node.js version

1. Stop and remove the Node.js plugin in PG3x (keep the slot if you want the
   same node addresses — they're derived from device IDs, so they'll match
   either way)
2. Install this plugin and set the **same** `accessToken`, `clientId`, and TV
   parameters
3. Because cache/key paths are unchanged, the MQTT certificate and TV pairing
   keys are reused — no TV pairing prompt, no new LG client registration

## License

MIT
