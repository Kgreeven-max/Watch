# Weret Revival

**Bring your Weret surf watch back to life!**

The [Weret](https://weret.com) is a Swedish-designed, Swiss-made analog smartwatch that displayed real-time surf data via Bluetooth. It relied on Magic Seaweed for surf forecasts, but when Surfline acquired and shut down MSW in 2023, the Weret app died and the watch's smart features were bricked.

This project reverse-engineers the Weret's BLE protocol and replaces the dead Magic Seaweed backend with [Stormglass.io](https://stormglass.io), bringing the watch back to life.

## How It Works

1. The BLE protocol was reverse-engineered by decompiling the original Android APK (`com.weret.app` v1.0.13) using [jadx](https://github.com/skylot/jadx)
2. A Python script connects to the watch via Bluetooth Low Energy
3. Surf data is fetched from Stormglass.io (free tier: 10 requests/day)
4. The data is mapped to watch hand positions and sent via BLE

## Quick Start

```bash
# Install dependencies
pip install bleak requests

# Run the app
python weret_revival.py
```

### First-time Setup

1. **Get a Stormglass API key** (free) at https://stormglass.io
2. Run `python weret_revival.py`
3. The app will scan for your Weret watch via Bluetooth
4. Select your surf spot and enter your API key
5. Push live surf data to the watch!

## Watch Data Display

When you push surf data, the watch hands show:

**Page 0** (first crown press — Swell & Wind):
| Hand | Data | Range |
|------|------|-------|
| Hour | Swell height | 0–4 meters |
| Minute | Swell direction | Compass bearing |
| Second | Swell period | 0–20 seconds |
| Left subdial | Wind speed | 0–40 knots |
| Right subdial | Wind direction | Compass bearing |

**Page 1** (second crown press — Temperature & Tide):
| Hand | Data | Range |
|------|------|-------|
| Hour | Water temperature | 0–35°C |
| Minute | Tide height | -2m to +2m |
| Left subdial | Air pressure | 980–1040 hPa |

## Project Structure

```
weret_revival.py      # Main interactive CLI app
weret_protocol.py     # BLE protocol (reverse-engineered from APK)
stormglass_client.py  # Stormglass.io API client
requirements.txt      # Python dependencies
app/                  # Android companion app (Kotlin, WIP)
```

## BLE Protocol Details

The Weret uses a custom BLE service with UUID `00006820-5369-6f6e-1223-536f70726f64`.

### Key Characteristics

| Name | Partial UUID | Full UUID | Properties |
|------|-------------|-----------|------------|
| MotorInit | 6821 | `00006821-5369-6f6e-1223-536f70726f64` | Write |
| MoveMultipleMotors | 6822 | `00006822-5369-6f6e-1223-536f70726f64` | Write |
| MotorSpec | 6823 | `00006823-5369-6f6e-1223-536f70726f64` | Read |
| DateTime | 6825 | `00006825-5369-6f6e-1223-536f70726f64` | Read/Write |
| FunctionMode | 6827 | `00006827-5369-6f6e-1223-536f70726f64` | Notify/Read/Write |
| MotorMoveInstances | 6828 | `00006828-5369-6f6e-1223-536f70726f64` | Read/Write |
| ButtonState | 6829 | `00006829-5369-6f6e-1223-536f70726f64` | Read |
| Settings | 6835 | `00006835-5369-6f6e-1223-536f70726f64` | Read/Write |

### Motor Command Format (MoveMultipleMotors)

7 bytes: `[motorId, moveSettings, second, minute, hour, leftSubdial, rightSubdial]`

- `motorId`: Dataset page index (0 or 1)
- `moveSettings`: 0x00 = normal, 0x40 = force
- Positions: `value * steps` where steps = [60, 180, 180, 180, 180]
- Values represent 0.0–1.0 (fraction of full rotation)

### Function Modes

| Mode | Value | Description |
|------|-------|-------------|
| Time | 0x0100 (256) | Normal timekeeping |
| Live | 0x0200 \| index (512+) | Live data display |
| Init | 0x0600 (1536) | Calibration |

## Requirements

- Python 3.10+
- Bluetooth Low Energy capable computer/phone
- A Weret watch (obviously)
- Stormglass.io API key (free tier available)

## Credits

- Original Weret watch by [Weret / Pansar](https://weret.com) (Sweden)
- Surf data by [Stormglass.io](https://stormglass.io)
- BLE protocol reverse-engineered from the original Android APK
