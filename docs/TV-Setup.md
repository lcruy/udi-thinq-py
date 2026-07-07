# LG webOS TV Setup Guide

LG webOS TVs are controlled locally over your home network using the **SSAP (Simple Service Access Protocol)** WebSocket protocol — not through the LG ThinQ cloud API. This means:

- The TV must be on the **same local network** as your eisy
- The TV must be **powered on** (or reachable via Wake-on-LAN) for the connection to succeed
- No LG ThinQ cloud account is needed for TV control — only for other appliances
- Each TV requires its **local IP address** to be configured manually

---

## Step 1 — Find Your TV's IP Address

You need the local IP address of each LG TV you want to control.

### Option A: From the TV itself
1. On your LG TV, press the **Settings** (gear) button on the remote
2. Go to **All Settings → General → Network → Wired/Wi-Fi Connection → Advanced Settings**
3. The IP address is listed there (e.g. `10.100.100.70`)

### Option B: From your router
1. Log into your router's admin page (typically `192.168.1.1` or `192.168.0.1`)
2. Look for the **DHCP Client List** or **Connected Devices** section
3. Find your LG TV by hostname or MAC address

### Option C: From the LG ThinQ app
1. Open the LG ThinQ app on your phone
2. Tap on your TV → **Settings** → **Device Info**
3. The IP address may be listed here

> **Tip:** Assign a **static/reserved IP** to each TV in your router's DHCP settings so the IP address never changes. This prevents the TV node from losing its connection after a router reboot.

---

## Step 2 — Find Your TV's MAC Address (for Wake-on-LAN)

The MAC address is only needed if you want to **turn the TV on** from the ISY using the **Turn On (WoL)** command. If you don't need to power on the TV remotely, you can skip this step.

### From the TV
1. Go to **Settings → All Settings → General → About This TV**
2. Look for **Wi-Fi MAC Address** or **Wired MAC Address** depending on how the TV connects

### From your router
The MAC address appears alongside the IP address in the router's DHCP client list.

MAC address format: `00:09:b0:ee:a7:5c`

> **Note:** Wake-on-LAN only works over a **wired** Ethernet connection on most LG TVs, even if the TV normally uses Wi-Fi. Some newer LG TVs support WoL over Wi-Fi if the setting is enabled under **Settings → General → Mobile TV On**.

---

## Step 4 — Add the TV to Custom Parameters

In the PG3x UI, go to the **LG ThinQ plugin page** and add the following Custom Parameters for each TV.

### Preferred format (numbered)

Use `LG_TV_IP_N`, `LG_TV_MAC_N`, and `LG_TV_NAME_N` where `N` is a number starting at 1:

| Parameter Key | Value | Required |
|---|---|---|
| `LG_TV_IP_N` | The TV's local IP address | ✅ Required |
| `LG_TV_MAC_N` | The TV's MAC address | Optional (Wake-on-LAN only) |
| `LG_TV_NAME_N` | A friendly name for the TV | Optional (defaults to `LG TV N`) |

#### Single TV example

| Key | Value |
|---|---|
| `LG_TV_IP_1` | `10.100.100.70` |
| `LG_TV_MAC_1` | `00:09:b0:ee:a7:5c` |
| `LG_TV_NAME_1` | `familyRoomTV` |

#### Multiple TVs example

| Key | Value |
|---|---|
| `LG_TV_IP_1` | `10.100.100.70` |
| `LG_TV_MAC_1` | `00:09:b0:ee:a7:5c` |
| `LG_TV_NAME_1` | `familyRoomTV` |
| `LG_TV_IP_2` | `10.100.100.71` |
| `LG_TV_MAC_2` | `00:09:b0:ee:a7:5d` |
| `LG_TV_NAME_2` | `bedroomTV` |
| `LG_TV_IP_3` | `10.100.100.72` |
| `LG_TV_NAME_3` | `garageTV` |

> **Note:** `LG_TV_NAME_N` is used as both the ISY node name and to generate the internal node address. Keep it short (14 characters or fewer) and alphanumeric. If omitted the node will be named `LG TV N`.

### Legacy format (still supported)

The older `tv_<id>_ip` / `tv_<id>_mac` format is still accepted if you have an existing configuration:

| Key | Value |
|---|---|
| `tv_living_ip` | `10.100.100.70` |
| `tv_living_mac` | `00:09:b0:ee:a7:5c` |

Both formats can coexist in the same configuration.

---

## Step 5 — First-Time Pairing

When the plugin connects to a TV for the first time, the TV will display a **pairing dialog** asking you to allow the connection.

1. Make sure the TV is **powered on**
2. Save your Custom Parameters in PG3x — the plugin will attempt to connect automatically
3. On the TV screen, a dialog will appear: **"Allow access to LG ThinQ Node Server?"**
4. Using the TV remote, select **Allow**
5. The plugin saves a **client key** so future connections are automatic — the pairing dialog will not appear again

> **If the dialog does not appear:** The TV may have gone to sleep. Press any button on the TV remote to wake it, then restart the node server in PG3x to retry the connection.

> **Client keys are stored** in `~/.pg3/ns/lg-thinq/keys/` on the eisy. If you need to re-pair a TV (e.g. after a factory reset), delete the corresponding `.key` file and restart the node server.

---

## Step 6 — Verify the TV Node

After saving Custom Parameters and the plugin discovers devices:

1. Open the **ISY Admin Console**
2. Expand **Polyglot → LG ThinQ** in the left panel
3. You should see a node named **LG TV \<id\>** for each TV you configured
4. Click the TV node — its drivers should show:

| Driver | Description | Expected |
|---|---|---|
| Power | Whether the TV is on | `On` if TV is on, `Off` if off or unreachable |
| Volume | Current volume level | 0–100 |
| Muted | Whether audio is muted | `On` / `Off` |
| Input | Current input source | HDMI 1, HDMI 2, Live TV, etc. |
| App | Currently running app | YouTube, Netflix, Live TV, etc. |

---

## Available Commands

| Command | Description | Notes |
|---|---|---|
| **Turn On (WoL)** | Wake the TV via Wake-on-LAN | Requires `tv_<id>_mac` to be set |
| **Turn Off** | Power off the TV | TV must be reachable on the network |
| **Volume Up** | Increase volume by one step | |
| **Volume Down** | Decrease volume by one step | |
| **Toggle Mute** | Toggle mute on/off | |
| **Set Volume** | Set volume to a specific level (0–100) | |
| **Set Input** | Switch to a specific input | Select from HDMI 1–4, Live TV, AV, USB |
| **Channel Up** | Go to next channel | Only works in Live TV mode |
| **Channel Down** | Go to previous channel | Only works in Live TV mode |
| **Play** | Media play | |
| **Pause** | Media pause | |
| **Stop** | Media stop | |
| **Launch App** | Open an app by its webOS app ID | See App IDs below |
| **Query** | Refresh all TV status drivers | |

---

## Common webOS App IDs

Use these with the **Launch App** command:

| App | App ID |
|---|---|
| Live TV | `com.webos.app.livetv` |
| YouTube | `youtube.leanback.v4` |
| Netflix | `netflix` |
| Prime Video | `amazon` |
| Disney+ | `com.disney.disneyplus-prod` |
| Hulu | `hulu` |
| Apple TV | `com.apple.appletv` |
| HDMI 1 | `com.webos.app.hdmi1` |
| HDMI 2 | `com.webos.app.hdmi2` |
| HDMI 3 | `com.webos.app.hdmi3` |
| HDMI 4 | `com.webos.app.hdmi4` |

---

## Troubleshooting

**TV node added but Power shows Off even though TV is on**
The plugin could not connect to the TV during discovery. Check that:
- The IP address in `tv_<id>_ip` is correct
- The TV is on and connected to the network
- Port 3000 is not blocked between the eisy and the TV
- Use the **Query** command on the TV node to retry

**Pairing dialog never appears on TV**
- Make sure the TV is fully powered on (not in standby)
- Check that the IP address is correct
- Restart the node server in PG3x to force a reconnect attempt

**"Turn On (WoL)" doesn't work**
- Verify `tv_<id>_mac` is set correctly (format: `00:09:b0:ee:a7:5c`)
- Enable **Mobile TV On** on the TV: Settings → General → Mobile TV On
- WoL works most reliably over a wired Ethernet connection
- Your network must allow UDP broadcast packets on port 9

**TV was working, now shows disconnected**
- The TV's IP address may have changed. Assign a static IP in your router
- The client key may have been invalidated (e.g. after a TV firmware update or factory reset). Delete the `.key` file in `~/.pg3/ns/lg-thinq/keys/` and restart the node server to re-pair

**Commands work sometimes but fail other times**
- The WebSocket connection may be dropping. The plugin will reconnect automatically on the next poll cycle (every 60 seconds by default)
- Reduce interference on your Wi-Fi network, or connect the TV via Ethernet for a more stable connection
