# Drayton Wiser Monitor

A local web dashboard for a Drayton Wiser Heat Hub. It reads the Heat Hub over the local `/data/v2` API and shows live status, raw device data, device health, room data, hot-water data, and optional heating controls.

The app does **not** create its own temperature history. It only shows data returned by the Heat Hub and attached Wiser devices.

## What You Need

- A Drayton Wiser Heat Hub already connected to your home Wi-Fi.
- A computer on the same home Wi-Fi or wired network as the Heat Hub.
- Python 3.11 or newer.
- The Heat Hub secret. The steps below explain how to get it.

## Quick Setup

Open PowerShell in this project folder and run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Find your Heat Hub on your local network:

```powershell
python -m app.discovery
```

If it works, it prints something like:

```text
Likely Wiser Heat Hub found:
  - 192.168.0.118 (WiserHeat044F39.lan)
    WISER_HOST=192.168.0.118
```

Keep that `WISER_HOST` value. It is the normal home-network address given to the Heat Hub by your router.

If discovery does not find it, try scanning your router subnet directly:

```powershell
python -m app.discovery --network 192.168.0.0/24
```

Change `192.168.0.0/24` to match your home network if your devices use a different range, for example `192.168.1.0/24`.

## Get The Heat Hub Secret

The Heat Hub secret is the key that lets this monitor read the local Wiser API. Keep it private.

1. Go to your Heat Hub.
2. Press the setup button so the setup light starts flashing.
3. On your computer, open the Wi-Fi list.
4. Connect to the temporary Wi-Fi network named something like `WiserHeat...`.
5. Open this address in a browser:

```text
http://192.168.8.1/secret/
```

You can also run this in PowerShell:

```powershell
Invoke-RestMethod -Method Get -UseBasicParsing -Uri http://192.168.8.1/secret/
```

6. Copy the secret that is shown.
7. Reconnect your computer to your normal home Wi-Fi.
8. Press the Heat Hub setup button again if needed so it returns to normal operation.

Important: `192.168.8.1` is only used while connected to the Heat Hub setup Wi-Fi. The monitor itself uses the home-network `WISER_HOST` found by the discovery command.

## Start The Monitor

Start the local web server:

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open:

```text
http://127.0.0.1:8000
```

The setup form asks for:

- **Hub address**: paste the `WISER_HOST` value from discovery, for example `192.168.0.118`.
- **Secret**: paste the Heat Hub secret.
- **Enable heating controls**: leave unticked if you only want monitoring.

Click **Save And Test**. The app saves these values to a local `.env` file on your machine.

## Manual `.env` Setup

You can also create `.env` yourself:

```powershell
Copy-Item .env.example .env
notepad .env
```

Example:

```text
WISER_HOST=192.168.0.118
WISER_SECRET=your_heat_hub_secret
WISER_POLL_INTERVAL_SECONDS=60
WISER_ENABLE_CONTROL=false
APP_HOST=127.0.0.1
APP_PORT=8000
```

## Controls

Controls are disabled by default. To enable room setpoint, boost, cancel override, cancel all overrides, and hot-water commands, set:

```text
WISER_ENABLE_CONTROL=true
```

Only enable controls on a trusted local machine. A Heat Hub secret allows direct heating control on your local network.

For more detail, read [SECURITY.md](SECURITY.md).

## Deep Dive

The **Deep Dive** section queries `/api/deep-dive`. It shows:

- normalized device values
- raw Wiser `Device`, `Room`, `RoomStat`, `SmartValve`, `HotWater`, and system records
- room, heating channel, and schedule relationships
- raw JSON from `domain`, `network`, `schedules`, and `opentherm`

## API References

The local Wiser API is community documented. This project follows the v2 endpoint and command shapes used by:

- `wiserHeatAPIv2`: `http://<hub>/data/v2/domain/` with the `SECRET` header: https://github.com/msp1974/wiserHeatAPIv2
- `wiserheatingapi`: secret retrieval and local Heat Hub setup flow: https://github.com/asantaga/wiserheatingapi
