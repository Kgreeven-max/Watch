#!/usr/bin/env python3
"""
Weret Revival — Bring your Weret surf watch back to life!
==========================================================

This app reconnects your Weret analog smartwatch to live surf data
using the Stormglass.io API (replacing the defunct Magic Seaweed).

The BLE protocol was reverse-engineered from the original Weret Android
APK (com.weret.app v1.0.13) by decompiling with jadx.

Requirements:
    pip install bleak requests

Usage:
    python weret_revival.py

Setup:
    1. Get a free Stormglass API key at https://stormglass.io
    2. Run this script and follow the prompts
    3. The script will scan for your Weret watch via Bluetooth
    4. Once connected, it pushes live surf data to the watch hands

How the watch displays data:
    Page 0 (first crown press):
      - Hour hand:     Swell height (0–4m maps to full rotation)
      - Minute hand:   Swell direction (compass bearing)
      - Second hand:   Swell period (0–20s)
      - Left subdial:  Wind speed (0–40kts)
      - Right subdial: Wind direction (compass bearing)

    Page 1 (second crown press):
      - Hour hand:     Water temperature (0–35°C)
      - Minute hand:   Tide height (-2m to +2m)
      - Second hand:   (unused, points down)
      - Left subdial:  Air pressure (normalized)
      - Right subdial: (unused, points down)
"""

import asyncio
import sys
import os
import json
from datetime import datetime
from pathlib import Path

try:
    from bleak import BleakClient, BleakScanner
    from bleak.exc import BleakError
except ImportError:
    print("ERROR: 'bleak' is required. Install it with:")
    print("  pip install bleak")
    sys.exit(1)

from weret_protocol import (
    CLOCK_SERVICE_UUID, MOVE_MOTORS_UUID, FUNCTION_MODE_UUID,
    DATE_TIME_UUID, MOTOR_MOVE_INSTANCES_UUID, MOTOR_SPEC_UUID,
    BATTERY_LEVEL_UUID, FIRMWARE_VERSION_UUID, BUTTON_STATE_UUID,
    SERIAL_NUMBER_UUID,
    build_motor_command, build_function_mode, build_datetime,
    build_mmi, all_hands_down,
    swell_height_to_position, wind_speed_to_position,
    direction_to_position, temperature_to_position, tide_to_position,
    MODE_TIME, MODE_LIVE_BASE,
)

from stormglass_client import StormglassClient, SurfConditions


# ═══════════════════════════════════════════════════════════════════════
# Configuration
# ═══════════════════════════════════════════════════════════════════════

CONFIG_FILE = Path.home() / ".weret_revival.json"

# Default surf spots (can be customized)
DEFAULT_SPOTS = {
    "Scripps Pier, La Jolla": (32.867, -117.257),
    "Blacks Beach, San Diego": (32.882, -117.252),
    "Cardiff Reef": (33.024, -117.279),
    "Swamis, Encinitas": (33.034, -117.293),
    "Oceanside Pier": (33.193, -117.389),
    "Huntington Beach Pier": (33.655, -117.999),
    "Trestles, San Clemente": (33.383, -117.588),
    "Rincon, Santa Barbara": (34.374, -119.476),
    "Pipeline, Oahu": (21.665, -158.053),
    "Hossegor, France": (43.668, -1.441),
    "Jeffreys Bay, South Africa": (-34.041, 25.526),
    "Gold Coast, Australia": (-28.100, 153.430),
}


def load_config() -> dict:
    """Load saved configuration."""
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except (json.JSONDecodeError, IOError):
            pass
    return {}


def save_config(config: dict):
    """Save configuration to disk."""
    CONFIG_FILE.write_text(json.dumps(config, indent=2))


# ═══════════════════════════════════════════════════════════════════════
# BLE Operations
# ═══════════════════════════════════════════════════════════════════════

async def scan_for_weret() -> str | None:
    """Scan for a Weret watch and return its BLE address."""
    print("\n  Scanning for Weret watch...")
    print("  (Press the crown button on the watch to wake it up)\n")

    found_address = None

    def detection_callback(device, advertising_data):
        nonlocal found_address
        name = device.name or ""
        if any(kw in name.lower() for kw in ["weret", "pansar", "clock"]):
            print(f"  Found: {name} ({device.address})")
            found_address = device.address

    scanner = BleakScanner(detection_callback=detection_callback)
    await scanner.start()

    # Wait up to 20 seconds
    for i in range(20):
        if found_address:
            break
        await asyncio.sleep(1)
        if (i + 1) % 5 == 0:
            print(f"  Still scanning... ({i + 1}s)")

    await scanner.stop()

    if not found_address:
        # Try scanning for all devices and look for the clock service UUID
        print("  Trying broader scan...")
        devices = await BleakScanner.discover(timeout=10)
        for d in devices:
            name = d.name or ""
            uuids = [str(u).lower() for u in (d.metadata.get("uuids", []))]
            if any(kw in name.lower() for kw in ["weret", "pansar", "clock"]):
                found_address = d.address
                print(f"  Found: {name} ({d.address})")
                break
            if CLOCK_SERVICE_UUID.lower() in uuids:
                found_address = d.address
                print(f"  Found by service UUID: {name} ({d.address})")
                break

    return found_address


async def connect_and_run(address: str, config: dict):
    """Connect to the watch and run the interactive session."""
    print(f"\n  Connecting to {address}...")

    async with BleakClient(address, timeout=20.0) as client:
        if not client.is_connected:
            print("  Failed to connect!")
            return

        print("  Connected!\n")

        # Read device info
        try:
            fw = await client.read_gatt_char(FIRMWARE_VERSION_UUID)
            print(f"  Firmware: {fw.decode('utf-8', errors='replace')}")
        except Exception:
            print("  Firmware: (could not read)")

        try:
            battery = await client.read_gatt_char(BATTERY_LEVEL_UUID)
            print(f"  Battery:  {battery[0]}%")
        except Exception:
            print("  Battery:  (could not read)")

        try:
            serial = await client.read_gatt_char(SERIAL_NUMBER_UUID)
            print(f"  Serial:   {serial.hex()}")
        except Exception:
            print("  Serial:   (could not read)")

        try:
            spec = await client.read_gatt_char(MOTOR_SPEC_UUID)
            print(f"  Motors:   {[b for b in spec]} steps")
        except Exception:
            print("  Motors:   (could not read)")

        # Sync time
        print("\n  Syncing watch clock...")
        await client.write_gatt_char(DATE_TIME_UUID, build_datetime())
        print("  Clock synced!")

        # Run interactive menu
        await interactive_menu(client, config)


async def interactive_menu(client: BleakClient, config: dict):
    """Interactive menu for controlling the watch."""

    api_key = config.get("api_key", "")
    spot_name = config.get("spot_name", "")
    spot_lat = config.get("spot_lat", 0.0)
    spot_lng = config.get("spot_lng", 0.0)

    while True:
        print("\n" + "=" * 50)
        print("  WERET REVIVAL — Main Menu")
        print("=" * 50)
        print(f"  Current spot: {spot_name or '(not set)'}")
        print(f"  API key: {'configured' if api_key else 'NOT SET'}")
        print()
        print("  1. Set surf spot")
        print("  2. Set Stormglass API key")
        print("  3. Push live surf data to watch")
        print("  4. Sync watch clock")
        print("  5. Set watch to Time mode")
        print("  6. Move hands manually (test)")
        print("  7. All hands down (idle)")
        print("  8. Auto-update mode (refresh every 10 min)")
        print("  9. Disconnect & exit")
        print()

        choice = await asyncio.get_event_loop().run_in_executor(
            None, lambda: input("  Choice [1-9]: ").strip()
        )

        if choice == "1":
            spot_name, spot_lat, spot_lng = await select_spot()
            config["spot_name"] = spot_name
            config["spot_lat"] = spot_lat
            config["spot_lng"] = spot_lng
            save_config(config)

        elif choice == "2":
            key = await asyncio.get_event_loop().run_in_executor(
                None, lambda: input("\n  Enter Stormglass API key: ").strip()
            )
            if key:
                api_key = key
                config["api_key"] = api_key
                save_config(config)
                print("  API key saved!")

        elif choice == "3":
            if not api_key:
                print("\n  Set your Stormglass API key first! (option 2)")
                print("  Get a free key at https://stormglass.io")
                continue
            if not spot_name:
                print("\n  Set a surf spot first! (option 1)")
                continue
            await push_surf_data(client, api_key, spot_lat, spot_lng)

        elif choice == "4":
            await client.write_gatt_char(DATE_TIME_UUID, build_datetime())
            print("\n  Clock synced!")

        elif choice == "5":
            await client.write_gatt_char(
                FUNCTION_MODE_UUID, build_function_mode(MODE_TIME)
            )
            print("\n  Watch set to Time mode")

        elif choice == "6":
            await manual_test(client)

        elif choice == "7":
            await client.write_gatt_char(
                MOTOR_MOVE_INSTANCES_UUID, build_mmi(1)
            )
            await asyncio.sleep(0.2)
            await client.write_gatt_char(MOVE_MOTORS_UUID, all_hands_down())
            print("\n  All hands pointing down")

        elif choice == "8":
            if not api_key or not spot_name:
                print("\n  Set API key and surf spot first!")
                continue
            await auto_update_mode(client, api_key, spot_lat, spot_lng)

        elif choice == "9":
            print("\n  Disconnecting...")
            # Set back to time mode before disconnecting
            try:
                await client.write_gatt_char(
                    FUNCTION_MODE_UUID, build_function_mode(MODE_TIME)
                )
            except Exception:
                pass
            break

        else:
            print("  Invalid choice")


async def select_spot() -> tuple:
    """Let user pick a surf spot."""
    print("\n  Popular surf spots:")
    spots = list(DEFAULT_SPOTS.items())
    for i, (name, _) in enumerate(spots, 1):
        print(f"    {i:2d}. {name}")
    print(f"    {len(spots) + 1:2d}. Enter custom coordinates")

    choice = await asyncio.get_event_loop().run_in_executor(
        None, lambda: input(f"\n  Choice [1-{len(spots) + 1}]: ").strip()
    )

    try:
        idx = int(choice)
        if 1 <= idx <= len(spots):
            name, (lat, lng) = spots[idx - 1]
            print(f"\n  Selected: {name} ({lat}, {lng})")
            return name, lat, lng
        elif idx == len(spots) + 1:
            name = await asyncio.get_event_loop().run_in_executor(
                None, lambda: input("  Spot name: ").strip()
            )
            lat = float(await asyncio.get_event_loop().run_in_executor(
                None, lambda: input("  Latitude: ").strip()
            ))
            lng = float(await asyncio.get_event_loop().run_in_executor(
                None, lambda: input("  Longitude: ").strip()
            ))
            print(f"\n  Custom spot: {name} ({lat}, {lng})")
            return name, lat, lng
    except (ValueError, IndexError):
        pass

    print("  Invalid choice, keeping current spot")
    return "", 0.0, 0.0


async def push_surf_data(
    client: BleakClient,
    api_key: str,
    lat: float,
    lng: float
):
    """Fetch surf data from Stormglass and push to the watch."""
    print("\n  Fetching surf conditions from Stormglass...")

    sg = StormglassClient(api_key)
    conditions = sg.get_surf_conditions(lat, lng)

    if not conditions:
        print("  Failed to fetch surf data!")
        return

    # Also try to get tide data
    tide = sg.get_tide(lat, lng)
    if tide is not None:
        conditions.tide_height = tide

    print(f"\n  Current conditions ({datetime.now().strftime('%H:%M')}):")
    print(conditions.summary())

    # Set up 2 data pages
    print("\n  Sending to watch...")
    await client.write_gatt_char(MOTOR_MOVE_INSTANCES_UUID, build_mmi(2))
    await asyncio.sleep(0.2)

    # Page 0: Swell + Wind
    wind_kts = conditions.wind_speed * 1.944
    page0 = build_motor_command(
        motor_id=0,
        hour=swell_height_to_position(conditions.swell_height),
        minute=direction_to_position(conditions.swell_direction),
        second=min(conditions.swell_period / 20.0, 1.0),
        left_sub=wind_speed_to_position(wind_kts),
        right_sub=direction_to_position(conditions.wind_direction),
    )
    await client.write_gatt_char(MOVE_MOTORS_UUID, page0)
    await asyncio.sleep(0.2)

    # Page 1: Temperature + Tide
    page1 = build_motor_command(
        motor_id=1,
        hour=temperature_to_position(conditions.water_temp),
        minute=tide_to_position(conditions.tide_height),
        second=0.5,  # unused, point down
        left_sub=max(0.0, min(1.0, (conditions.pressure - 980) / 60)),  # ~980-1040 hPa
        right_sub=0.5,  # unused, point down
    )
    await client.write_gatt_char(MOVE_MOTORS_UUID, page1)
    await asyncio.sleep(0.2)

    # Switch to live mode, page 0
    await client.write_gatt_char(
        FUNCTION_MODE_UUID, build_function_mode(MODE_LIVE_BASE, 0)
    )

    print("\n  Data sent! Press the crown button to cycle between pages:")
    print("    Page 0: Swell height/direction/period + Wind speed/direction")
    print("    Page 1: Water temp + Tide + Pressure")


async def manual_test(client: BleakClient):
    """Let user manually position the watch hands for testing."""
    print("\n  Manual Hand Control")
    print("  Enter positions as 0.0–1.0 (0=12 o'clock, 0.5=6 o'clock)")
    print("  Press Enter for default (0.0)\n")

    def get_val(prompt, default=0.0):
        v = input(f"    {prompt} [{default}]: ").strip()
        return float(v) if v else default

    vals = await asyncio.get_event_loop().run_in_executor(None, lambda: {
        "hour": get_val("Hour hand", 0.0),
        "minute": get_val("Minute hand", 0.0),
        "second": get_val("Second hand", 0.0),
        "left": get_val("Left subdial", 0.0),
        "right": get_val("Right subdial", 0.0),
    })

    await client.write_gatt_char(MOTOR_MOVE_INSTANCES_UUID, build_mmi(1))
    await asyncio.sleep(0.2)

    cmd = build_motor_command(
        motor_id=0,
        hour=vals["hour"],
        minute=vals["minute"],
        second=vals["second"],
        left_sub=vals["left"],
        right_sub=vals["right"],
    )
    await client.write_gatt_char(MOVE_MOTORS_UUID, cmd)
    await asyncio.sleep(0.2)

    await client.write_gatt_char(
        FUNCTION_MODE_UUID, build_function_mode(MODE_LIVE_BASE, 0)
    )
    print("\n  Hands moved!")


async def auto_update_mode(
    client: BleakClient,
    api_key: str,
    lat: float,
    lng: float
):
    """Automatically refresh surf data every 10 minutes."""
    print("\n  Auto-update mode (Ctrl+C to stop)")
    print("  Refreshing every 10 minutes...\n")

    try:
        while True:
            await push_surf_data(client, api_key, lat, lng)
            print("\n  Next update in 10 minutes...")
            await asyncio.sleep(600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n  Auto-update stopped")
    except BleakError as e:
        print(f"\n  BLE connection lost: {e}")


# ═══════════════════════════════════════════════════════════════════════
# Main Entry Point
# ═══════════════════════════════════════════════════════════════════════

async def main():
    print()
    print("  ╔══════════════════════════════════════════╗")
    print("  ║         WERET REVIVAL v1.0.0             ║")
    print("  ║   Bring your surf watch back to life!    ║")
    print("  ║                                          ║")
    print("  ║   BLE protocol reverse-engineered from   ║")
    print("  ║   the original Weret APK (v1.0.13)      ║")
    print("  ╚══════════════════════════════════════════╝")

    config = load_config()

    # Check for saved watch address
    saved_address = config.get("watch_address")
    address = None

    if saved_address:
        print(f"\n  Previously paired watch: {saved_address}")
        use_saved = await asyncio.get_event_loop().run_in_executor(
            None, lambda: input("  Reconnect to this watch? [Y/n]: ").strip().lower()
        )
        if use_saved != "n":
            address = saved_address

    if not address:
        address = await scan_for_weret()
        if not address:
            print("\n  No Weret watch found!")
            print("  Make sure:")
            print("    - The watch is nearby and charged")
            print("    - Press the crown button to wake it")
            print("    - Bluetooth is enabled on this computer")
            return

    # Save the address for next time
    config["watch_address"] = address
    save_config(config)

    try:
        await connect_and_run(address, config)
    except BleakError as e:
        print(f"\n  Bluetooth error: {e}")
        print("  Try moving closer to the watch and running again.")
    except Exception as e:
        print(f"\n  Error: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n  Goodbye!")
