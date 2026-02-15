package com.weret.revival.ble

import java.nio.ByteBuffer
import java.util.Calendar
import java.util.UUID

/**
 * Weret BLE Protocol — reverse-engineered from com.weret.app APK v1.0.13
 *
 * The Weret watch uses a custom BLE service ("Clock Service") with
 * characteristics for motor control, function mode, date/time, and more.
 *
 * Watch anatomy:
 *   - Hour hand, Minute hand, Second hand (main dial)
 *   - Left subdial, Right subdial (small gauges)
 *   - Crown button (cycles through data modes)
 *
 * Motor step counts (from PhyMotorSpecifications):
 *   - Second hand: 60 steps (0-59)
 *   - Minute hand: 180 steps (0-179)
 *   - Hour hand: 180 steps (0-179)
 *   - Left subdial: 180 steps (0-179)
 *   - Right subdial: 180 steps (0-179)
 *
 * Values are expressed as 0.0–1.0 doubles, then multiplied by step count.
 */
object WeretProtocol {

    // ── BLE Service UUIDs ──────────────────────────────────────────────
    // From ClockService.java: "00006820-5369-6F6E-1223-536F70726F64"
    val CLOCK_SERVICE_UUID: UUID =
        UUID.fromString("00006820-5369-6F6E-1223-536F70726F64")

    // Standard BLE services
    val BATTERY_SERVICE_UUID: UUID =
        UUID.fromString("0000180f-0000-1000-8000-00805f9b34fb")

    val DEVICE_INFO_SERVICE_UUID: UUID =
        UUID.fromString("0000180a-0000-1000-8000-00805f9b34fb")

    // ── Characteristic UUIDs ───────────────────────────────────────────
    // Built by replacing chars 4-7 of the service UUID with the partial UUID.
    // From WatchCharacteristics enum values:

    /** Write: 3 bytes [motor, direction, initCommand] */
    val MOTOR_INIT_UUID: UUID = charUuid("6821")

    /** Write: 7 bytes [motorId, moveSettings, second, minute, hour, leftSub, rightSub] */
    val MOVE_MULTIPLE_MOTORS_UUID: UUID = charUuid("6822")

    /** Read: Motor step specifications */
    val MOTOR_SPEC_UUID: UUID = charUuid("6823")

    /** Read: Current motor positions */
    val MOTOR_POS_UUID: UUID = charUuid("6824")

    /** Read/Write: 7 bytes [hour, min, sec, day, month, yearLo, yearHi] */
    val DATE_TIME_UUID: UUID = charUuid("6825")

    /** Notify/Read/Write: 2 bytes function mode */
    val FUNCTION_MODE_UUID: UUID = charUuid("6827")

    /** Read/Write: Motor Move Instances count */
    val MOTOR_MOVE_INSTANCES_UUID: UUID = charUuid("6828")

    /** Read: Button state notifications */
    val BUTTON_STATE_UUID: UUID = charUuid("6829")

    /** Read/Write: Vibration control */
    val VIBRATE_UUID: UUID = charUuid("6832")

    /** Read: Production batch info */
    val PRODUCTION_BATCH_UUID: UUID = charUuid("6833")

    /** Read: Serial number */
    val SERIAL_NUMBER_UUID: UUID = charUuid("6834")

    /** Read/Write: Watch settings */
    val SETTINGS_UUID: UUID = charUuid("6835")

    /** Read: Battery level (standard BLE) */
    val BATTERY_LEVEL_UUID: UUID =
        UUID.fromString("00002A19-0000-1000-8000-00805f9b34fb")

    /** Read: Firmware version (standard BLE) */
    val FIRMWARE_VERSION_UUID: UUID =
        UUID.fromString("00002A26-0000-1000-8000-00805f9b34fb")

    // ── Motor Specifications (hardcoded in PhyMotorSpecifications) ──
    val MOTOR_STEPS = shortArrayOf(60, 180, 180, 180, 180)
    // Index: 0=second, 1=minute, 2=hour, 3=leftSubdial, 4=rightSubdial

    // ── Function Mode Values ───────────────────────────────────────────
    // From PhyFunctionMode: baseValue encoded as BigInteger
    const val MODE_TIME: Int = 256       // 0x0100 — normal time display
    const val MODE_LIVE_BASE: Int = 512  // 0x0200 — live data mode (OR with index+1)
    const val MODE_INIT: Int = 1536      // 0x0600 — initialization/calibration
    const val MODE_SAV: Int = 5632       // 0x1600 — SAV/test mode

    // ── Move Settings ──────────────────────────────────────────────────
    const val MOVE_NORMAL: Byte = 0x00
    const val MOVE_FORCE: Byte = 0x40

    // ── Helper: Build characteristic UUID from partial ──
    private fun charUuid(partial: String): UUID {
        val base = CLOCK_SERVICE_UUID.toString()
        // Replace positions 4-7 (the "6820" part) with the partial UUID
        val modified = base.substring(0, 4) + partial + base.substring(8)
        return UUID.fromString(modified)
    }

    // ── Data Builders ──────────────────────────────────────────────────

    /**
     * Build motor move command bytes.
     *
     * @param motorId  Which motor move instance (0 = first dataset, 1 = second)
     * @param second   0.0–1.0 position for second hand
     * @param minute   0.0–1.0 position for minute hand
     * @param hour     0.0–1.0 position for hour hand
     * @param leftSub  0.0–1.0 position for left subdial
     * @param rightSub 0.0–1.0 position for right subdial
     * @return 7-byte array to write to MOVE_MULTIPLE_MOTORS_UUID
     */
    fun buildMotorCommand(
        motorId: Int = 0,
        second: Double = 0.0,
        minute: Double = 0.0,
        hour: Double = 0.0,
        leftSub: Double = 0.0,
        rightSub: Double = 0.0
    ): ByteArray {
        val values = doubleArrayOf(second, minute, hour, leftSub, rightSub)
        val buffer = ByteBuffer.allocate(values.size + 2)
        buffer.put((motorId and 0xFF).toByte())
        buffer.put(MOVE_NORMAL)
        for (i in values.indices) {
            val clamped = values[i].coerceIn(0.0, 1.0)
            buffer.put((clamped * MOTOR_STEPS[i]).toInt().toByte())
        }
        return buffer.array()
    }

    /**
     * Build function mode command bytes.
     * @param mode One of MODE_TIME, MODE_LIVE_BASE, etc.
     * @param liveIndex For live mode, the dataset index (0-based)
     */
    fun buildFunctionModeCommand(mode: Int, liveIndex: Int = 0): ByteArray {
        val value = if (mode == MODE_LIVE_BASE) {
            mode or ((liveIndex + 1) and 0xFF)
        } else {
            mode
        }
        return java.math.BigInteger.valueOf(value.toLong()).toByteArray()
    }

    /**
     * Build date/time sync command bytes.
     * 7 bytes: [hour, minute, second, day, month, yearLo, yearHi]
     */
    fun buildDateTimeCommand(calendar: Calendar = Calendar.getInstance()): ByteArray {
        val hour = calendar.get(Calendar.HOUR_OF_DAY)
        val minute = calendar.get(Calendar.MINUTE)
        val second = calendar.get(Calendar.SECOND) + 1 // +1s for BLE write latency
        val day = calendar.get(Calendar.DAY_OF_MONTH)
        val month = calendar.get(Calendar.MONTH) + 1
        val year = calendar.get(Calendar.YEAR)
        return byteArrayOf(
            (hour and 0xFF).toByte(),
            (minute and 0xFF).toByte(),
            (second and 0xFF).toByte(),
            (day and 0xFF).toByte(),
            (month and 0xFF).toByte(),
            (year and 0xFF).toByte(),
            ((year shr 8) and 0xFF).toByte()
        )
    }

    /**
     * Build Motor Move Instances (MMI) command.
     * Sets how many data "pages" the watch cycles through.
     */
    fun buildMMICommand(instances: Int): ByteArray {
        return java.math.BigInteger.valueOf(instances.toLong()).toByteArray()
    }

    /**
     * Build "all hands pointing down" (neutral/idle position).
     * All hands at 0.5 (6 o'clock / center position).
     */
    fun buildAllHandsDown(): ByteArray {
        return buildMotorCommand(second = 0.5, minute = 0.5, hour = 0.5, leftSub = 0.5, rightSub = 0.5)
    }
}
