"""
Weret Watch BLE Protocol
========================
Reverse-engineered from com.weret.app APK v1.0.13 (via jadx decompilation).

The Weret is a Swedish-designed, Swiss-made analog smartwatch that used
Magic Seaweed for surf data. MSW was shut down in 2023, bricking the smart
features. This module implements the BLE protocol to revive the watch.

Watch Anatomy:
  - Hour hand, Minute hand, Second hand (main dial)
  - Left subdial, Right subdial (small gauges at 9 and 3 o'clock)
  - Crown button (press to cycle through data modes)

Motor Step Counts (from PhyMotorSpecifications.java):
  - Second hand:    60 steps  (each step = 6 degrees)
  - Minute hand:   180 steps  (each step = 2 degrees)
  - Hour hand:     180 steps  (each step = 2 degrees)
  - Left subdial:  180 steps  (each step = 2 degrees)
  - Right subdial: 180 steps  (each step = 2 degrees)

Position values are 0.0–1.0 (fraction of full rotation),
multiplied by step count and sent as a single byte per hand.
"""

import struct
import math
from datetime import datetime


# ═══════════════════════════════════════════════════════════════════════
# BLE Service & Characteristic UUIDs
# ═══════════════════════════════════════════════════════════════════════

# From ClockService.java
CLOCK_SERVICE_UUID = "00006820-5369-6f6e-1223-536f70726f64"

# Standard BLE services
BATTERY_SERVICE_UUID = "0000180f-0000-1000-8000-00805f9b34fb"
DEVICE_INFO_SERVICE_UUID = "0000180a-0000-1000-8000-00805f9b34fb"


def _char_uuid(partial: str) -> str:
    """Build characteristic UUID by replacing chars 4-7 of the service UUID."""
    base = CLOCK_SERVICE_UUID
    return base[:4] + partial + base[8:]


# From WatchCharacteristics.java enum
MOTOR_INIT_UUID = _char_uuid("6821")          # Write: motor init/calibration
MOVE_MOTORS_UUID = _char_uuid("6822")         # Write: move multiple motors
MOTOR_SPEC_UUID = _char_uuid("6823")          # Read: motor specifications
MOTOR_POS_UUID = _char_uuid("6824")           # Read: motor positions
DATE_TIME_UUID = _char_uuid("6825")           # Read/Write: date & time
FUNCTION_MODE_UUID = _char_uuid("6827")       # Notify/Read/Write: mode
MOTOR_MOVE_INSTANCES_UUID = _char_uuid("6828")  # Read/Write: MMI count
BUTTON_STATE_UUID = _char_uuid("6829")        # Read: crown button
VIBRATE_UUID = _char_uuid("6832")             # Read/Write: vibration
PRODUCTION_BATCH_UUID = _char_uuid("6833")    # Read: production batch
SERIAL_NUMBER_UUID = _char_uuid("6834")       # Read: serial number
SETTINGS_UUID = _char_uuid("6835")            # Read/Write: settings

# Standard BLE characteristics
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"
FIRMWARE_VERSION_UUID = "00002a26-0000-1000-8000-00805f9b34fb"


# ═══════════════════════════════════════════════════════════════════════
# Motor Specifications
# ═══════════════════════════════════════════════════════════════════════

# Hardcoded in PhyMotorSpecifications.java valueOf() method
MOTOR_STEPS = [60, 180, 180, 180, 180]
# Index:        0=sec  1=min  2=hour 3=leftSub 4=rightSub


# ═══════════════════════════════════════════════════════════════════════
# Function Mode Values (from PhyFunctionMode.java)
# ═══════════════════════════════════════════════════════════════════════

MODE_TIME = 256       # 0x0100 — normal timekeeping
MODE_LIVE_BASE = 512  # 0x0200 — live data display (OR with index+1)
MODE_INIT = 1536      # 0x0600 — calibration mode
MODE_SAV = 5632       # 0x1600 — SAV/test mode

# Move settings (from PhyMoveSettings.java)
MOVE_NORMAL = 0x00
MOVE_FORCE = 0x40


# ═══════════════════════════════════════════════════════════════════════
# Command Builders
# ═══════════════════════════════════════════════════════════════════════

def build_motor_command(
    motor_id: int = 0,
    second: float = 0.0,
    minute: float = 0.0,
    hour: float = 0.0,
    left_sub: float = 0.0,
    right_sub: float = 0.0,
    force: bool = False
) -> bytes:
    """
    Build a MoveMultipleMotors command (7 bytes).

    Byte layout: [motorId, moveSettings, second, minute, hour, leftSub, rightSub]

    Each position is a float 0.0–1.0 representing the fraction of full rotation.
    It gets multiplied by the motor's step count and sent as a single byte.

    Args:
        motor_id: Dataset page index (0 or 1)
        second:   Second hand position (0.0 = 12 o'clock, 0.5 = 6 o'clock)
        minute:   Minute hand position
        hour:     Hour hand position
        left_sub: Left subdial position
        right_sub: Right subdial position
        force:    Use force move (bypasses normal movement smoothing)
    """
    values = [second, minute, hour, left_sub, right_sub]
    move_settings = MOVE_FORCE if force else MOVE_NORMAL

    data = bytearray(7)
    data[0] = motor_id & 0xFF
    data[1] = move_settings
    for i, val in enumerate(values):
        clamped = max(0.0, min(1.0, val))
        data[2 + i] = int(clamped * MOTOR_STEPS[i])

    return bytes(data)


def build_function_mode(mode: int, live_index: int = 0) -> bytes:
    """
    Build a FunctionMode command.

    For live data mode, the low byte encodes the dataset index (1-based).
    The value is encoded as a BigInteger byte array.
    """
    if mode == MODE_LIVE_BASE:
        value = mode | ((live_index + 1) & 0xFF)
    else:
        value = mode

    # BigInteger.toByteArray() encoding (big-endian, signed)
    if value == 0:
        return b'\x00'
    byte_length = (value.bit_length() + 8) // 8  # +8 for sign bit
    return value.to_bytes(byte_length, byteorder='big', signed=True)


def build_datetime(dt: datetime = None) -> bytes:
    """
    Build a DateTime sync command (7 bytes).

    Byte layout: [hour, minute, second, day, month, yearLo, yearHi]
    Adds 1 second to compensate for BLE write latency.
    """
    if dt is None:
        dt = datetime.now()

    # Add 1 second for BLE latency (matching original app behavior)
    second = dt.second + 1
    if second >= 60:
        second = 0

    return bytes([
        dt.hour & 0xFF,
        dt.minute & 0xFF,
        second & 0xFF,
        dt.day & 0xFF,
        dt.month & 0xFF,
        dt.year & 0xFF,
        (dt.year >> 8) & 0xFF,
    ])


def build_mmi(instances: int) -> bytes:
    """
    Build Motor Move Instances command.
    Sets how many data pages the crown button cycles through.
    """
    if instances == 0:
        return b'\x00'
    byte_length = (instances.bit_length() + 8) // 8
    return instances.to_bytes(byte_length, byteorder='big', signed=True)


def build_vibrate(enabled: bool = True, duration: int = 200) -> bytes:
    """Build vibration command."""
    enable_byte = 0x01 if enabled else 0x00
    return bytes([enable_byte, duration & 0xFF])


def all_hands_down() -> bytes:
    """All hands pointing to 6 o'clock (neutral/idle position)."""
    return build_motor_command(second=0.5, minute=0.5, hour=0.5,
                               left_sub=0.5, right_sub=0.5)


# ═══════════════════════════════════════════════════════════════════════
# Surf Data Mapping Helpers
# ═══════════════════════════════════════════════════════════════════════

def swell_height_to_position(height_m: float, max_height: float = 4.0) -> float:
    """Map swell height (meters) to hand position 0.0–1.0."""
    return min(height_m / max_height, 1.0)


def wind_speed_to_position(speed_kts: float, max_speed: float = 40.0) -> float:
    """Map wind speed (knots) to hand position 0.0–1.0."""
    return min(speed_kts / max_speed, 1.0)


def direction_to_position(degrees: float) -> float:
    """Map compass direction (0–360) to hand position 0.0–1.0."""
    return (degrees % 360) / 360.0


def temperature_to_position(temp_c: float, min_t: float = 0.0, max_t: float = 35.0) -> float:
    """Map temperature (Celsius) to hand position 0.0–1.0."""
    return max(0.0, min(1.0, (temp_c - min_t) / (max_t - min_t)))


def tide_to_position(height: float, min_h: float = -2.0, max_h: float = 2.0) -> float:
    """Map tide height to hand position 0.0–1.0."""
    return max(0.0, min(1.0, (height - min_h) / (max_h - min_h)))
