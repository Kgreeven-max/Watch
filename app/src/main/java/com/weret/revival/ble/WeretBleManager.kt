package com.weret.revival.ble

import android.annotation.SuppressLint
import android.bluetooth.*
import android.bluetooth.le.*
import android.content.Context
import android.os.ParcelUuid
import android.util.Log
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*

/**
 * BLE connection manager for the Weret watch.
 *
 * Handles scanning, connecting, and writing characteristics
 * using the protocol reverse-engineered from the original APK.
 */
class WeretBleManager(private val context: Context) {

    companion object {
        private const val TAG = "WeretBLE"
    }

    sealed class ConnectionState {
        object Disconnected : ConnectionState()
        object Scanning : ConnectionState()
        object Connecting : ConnectionState()
        data class Connected(val deviceName: String) : ConnectionState()
        data class Error(val message: String) : ConnectionState()
    }

    private val _connectionState = MutableStateFlow<ConnectionState>(ConnectionState.Disconnected)
    val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _batteryLevel = MutableStateFlow<Int?>(null)
    val batteryLevel: StateFlow<Int?> = _batteryLevel.asStateFlow()

    private val _firmwareVersion = MutableStateFlow<String?>(null)
    val firmwareVersion: StateFlow<String?> = _firmwareVersion.asStateFlow()

    private val _buttonPressed = MutableSharedFlow<Unit>()
    val buttonPressed: SharedFlow<Unit> = _buttonPressed.asSharedFlow()

    private var bluetoothGatt: BluetoothGatt? = null
    private var scanner: BluetoothLeScanner? = null
    private var writeQueue = ArrayDeque<Pair<UUID, ByteArray>>()
    private var isWriting = false
    private val scope = CoroutineScope(Dispatchers.Main + SupervisorJob())

    private val bluetoothAdapter: BluetoothAdapter?
        get() {
            val manager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
            return manager?.adapter
        }

    // ── Scanning ───────────────────────────────────────────────────────

    @SuppressLint("MissingPermission")
    fun startScan() {
        val adapter = bluetoothAdapter ?: run {
            _connectionState.value = ConnectionState.Error("Bluetooth not available")
            return
        }

        if (!adapter.isEnabled) {
            _connectionState.value = ConnectionState.Error("Bluetooth is disabled")
            return
        }

        scanner = adapter.bluetoothLeScanner ?: run {
            _connectionState.value = ConnectionState.Error("BLE scanner not available")
            return
        }

        _connectionState.value = ConnectionState.Scanning

        val filter = ScanFilter.Builder()
            .setServiceUuid(ParcelUuid(WeretProtocol.CLOCK_SERVICE_UUID))
            .build()

        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        scanner?.startScan(listOf(filter), settings, scanCallback)

        // Also scan without filter as fallback (Weret may not advertise service UUID)
        scope.launch {
            delay(3000)
            if (_connectionState.value is ConnectionState.Scanning) {
                scanner?.stopScan(scanCallback)
                scanner?.startScan(null, settings, scanCallbackUnfiltered)

                // Auto-stop after 15 seconds
                delay(15000)
                if (_connectionState.value is ConnectionState.Scanning) {
                    stopScan()
                    _connectionState.value = ConnectionState.Error(
                        "No Weret watch found. Make sure:\n" +
                        "1. The watch is nearby\n" +
                        "2. Press the crown button to wake it\n" +
                        "3. Bluetooth is enabled"
                    )
                }
            }
        }
    }

    @SuppressLint("MissingPermission")
    fun stopScan() {
        scanner?.stopScan(scanCallback)
        scanner?.stopScan(scanCallbackUnfiltered)
    }

    private val scanCallback = object : ScanCallback() {
        @SuppressLint("MissingPermission")
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device
            val name = device.name ?: return
            Log.d(TAG, "Found device: $name (${device.address})")
            if (name.contains("Weret", ignoreCase = true) ||
                name.contains("Pansar", ignoreCase = true) ||
                name.contains("Clock", ignoreCase = true)
            ) {
                stopScan()
                connectToDevice(device)
            }
        }
    }

    private val scanCallbackUnfiltered = object : ScanCallback() {
        @SuppressLint("MissingPermission")
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device
            val name = device.name ?: return
            Log.d(TAG, "Unfiltered scan found: $name (${device.address})")
            if (name.contains("Weret", ignoreCase = true) ||
                name.contains("Pansar", ignoreCase = true) ||
                name.contains("Clock", ignoreCase = true)
            ) {
                stopScan()
                connectToDevice(device)
            }
        }
    }

    // ── Connection ─────────────────────────────────────────────────────

    @SuppressLint("MissingPermission")
    private fun connectToDevice(device: BluetoothDevice) {
        _connectionState.value = ConnectionState.Connecting
        Log.d(TAG, "Connecting to ${device.name}...")
        bluetoothGatt = device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
    }

    @SuppressLint("MissingPermission")
    fun disconnect() {
        bluetoothGatt?.disconnect()
        bluetoothGatt?.close()
        bluetoothGatt = null
        _connectionState.value = ConnectionState.Disconnected
    }

    private val gattCallback = object : BluetoothGattCallback() {
        @SuppressLint("MissingPermission")
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            when (newState) {
                BluetoothProfile.STATE_CONNECTED -> {
                    Log.d(TAG, "Connected! Discovering services...")
                    gatt.discoverServices()
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    Log.d(TAG, "Disconnected")
                    _connectionState.value = ConnectionState.Disconnected
                }
            }
        }

        @SuppressLint("MissingPermission")
        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                _connectionState.value = ConnectionState.Error("Service discovery failed")
                return
            }

            val clockService = gatt.getService(WeretProtocol.CLOCK_SERVICE_UUID)
            if (clockService == null) {
                _connectionState.value = ConnectionState.Error(
                    "Not a Weret watch (Clock Service not found)"
                )
                return
            }

            val deviceName = gatt.device.name ?: "Weret Watch"
            _connectionState.value = ConnectionState.Connected(deviceName)
            Log.d(TAG, "Weret watch connected: $deviceName")

            // Log discovered characteristics
            for (char in clockService.characteristics) {
                Log.d(TAG, "  Characteristic: ${char.uuid} props=${char.properties}")
            }

            // Enable button state notifications
            enableNotifications(gatt, clockService, WeretProtocol.BUTTON_STATE_UUID)

            // Read initial state
            readCharacteristic(gatt, WeretProtocol.BATTERY_SERVICE_UUID, WeretProtocol.BATTERY_LEVEL_UUID)
            readCharacteristic(gatt, WeretProtocol.DEVICE_INFO_SERVICE_UUID, WeretProtocol.FIRMWARE_VERSION_UUID)
            readCharacteristic(gatt, WeretProtocol.CLOCK_SERVICE_UUID, WeretProtocol.MOTOR_SPEC_UUID)
        }

        override fun onCharacteristicRead(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            if (status != BluetoothGatt.GATT_SUCCESS) return
            val value = characteristic.value ?: return

            when (characteristic.uuid) {
                WeretProtocol.BATTERY_LEVEL_UUID -> {
                    if (value.isNotEmpty()) {
                        _batteryLevel.value = value[0].toInt() and 0xFF
                        Log.d(TAG, "Battery: ${_batteryLevel.value}%")
                    }
                }
                WeretProtocol.FIRMWARE_VERSION_UUID -> {
                    _firmwareVersion.value = String(value)
                    Log.d(TAG, "Firmware: ${_firmwareVersion.value}")
                }
                WeretProtocol.MOTOR_SPEC_UUID -> {
                    Log.d(TAG, "Motor specs: ${value.map { it.toInt() and 0xFF }}")
                }
            }
        }

        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic
        ) {
            when (characteristic.uuid) {
                WeretProtocol.BUTTON_STATE_UUID -> {
                    Log.d(TAG, "Button pressed!")
                    scope.launch { _buttonPressed.emit(Unit) }
                }
            }
        }

        override fun onCharacteristicWrite(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            Log.d(TAG, "Write ${characteristic.uuid}: status=$status")
            isWriting = false
            processWriteQueue()
        }
    }

    // ── Write Operations ───────────────────────────────────────────────

    @SuppressLint("MissingPermission")
    fun writeCharacteristic(characteristicUuid: UUID, value: ByteArray) {
        writeQueue.addLast(Pair(characteristicUuid, value))
        if (!isWriting) {
            processWriteQueue()
        }
    }

    @SuppressLint("MissingPermission")
    private fun processWriteQueue() {
        val gatt = bluetoothGatt ?: return
        val (uuid, value) = writeQueue.removeFirstOrNull() ?: return

        val service = gatt.getService(WeretProtocol.CLOCK_SERVICE_UUID) ?: return
        val characteristic = service.getCharacteristic(uuid) ?: run {
            Log.e(TAG, "Characteristic $uuid not found")
            processWriteQueue()
            return
        }

        characteristic.value = value
        characteristic.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
        isWriting = true
        gatt.writeCharacteristic(characteristic)
        Log.d(TAG, "Writing $uuid: ${value.map { it.toInt() and 0xFF }}")
    }

    // ── High-Level Commands ────────────────────────────────────────────

    /** Set the watch to Live data mode for the given dataset index */
    fun setLiveMode(datasetIndex: Int = 0) {
        writeCharacteristic(
            WeretProtocol.FUNCTION_MODE_UUID,
            WeretProtocol.buildFunctionModeCommand(WeretProtocol.MODE_LIVE_BASE, datasetIndex)
        )
    }

    /** Set the watch back to Time mode */
    fun setTimeMode() {
        writeCharacteristic(
            WeretProtocol.FUNCTION_MODE_UUID,
            WeretProtocol.buildFunctionModeCommand(WeretProtocol.MODE_TIME)
        )
    }

    /** Sync the watch's clock with the phone */
    fun syncDateTime() {
        writeCharacteristic(
            WeretProtocol.DATE_TIME_UUID,
            WeretProtocol.buildDateTimeCommand()
        )
    }

    /** Set number of data pages (Motor Move Instances) */
    fun setMMI(instances: Int) {
        writeCharacteristic(
            WeretProtocol.MOTOR_MOVE_INSTANCES_UUID,
            WeretProtocol.buildMMICommand(instances)
        )
    }

    /**
     * Move the watch hands to show surf data.
     *
     * @param motorId  Dataset page (0 or 1)
     * @param second   Second hand position (0.0–1.0)
     * @param minute   Minute hand position (0.0–1.0)
     * @param hour     Hour hand position (0.0–1.0)
     * @param leftSub  Left subdial position (0.0–1.0)
     * @param rightSub Right subdial position (0.0–1.0)
     */
    fun moveHands(
        motorId: Int = 0,
        second: Double = 0.0,
        minute: Double = 0.0,
        hour: Double = 0.0,
        leftSub: Double = 0.0,
        rightSub: Double = 0.0
    ) {
        writeCharacteristic(
            WeretProtocol.MOVE_MULTIPLE_MOTORS_UUID,
            WeretProtocol.buildMotorCommand(motorId, second, minute, hour, leftSub, rightSub)
        )
    }

    /** Move all hands to center/down position (idle state) */
    fun setAllHandsDown() {
        setMMI(1)
        scope.launch {
            delay(200)
            writeCharacteristic(
                WeretProtocol.MOVE_MULTIPLE_MOTORS_UUID,
                WeretProtocol.buildAllHandsDown()
            )
        }
    }

    // ── Helper Methods ─────────────────────────────────────────────────

    @SuppressLint("MissingPermission")
    private fun readCharacteristic(gatt: BluetoothGatt, serviceUuid: UUID, charUuid: UUID) {
        val service = gatt.getService(serviceUuid) ?: return
        val characteristic = service.getCharacteristic(charUuid) ?: return
        gatt.readCharacteristic(characteristic)
    }

    @SuppressLint("MissingPermission")
    private fun enableNotifications(
        gatt: BluetoothGatt,
        service: BluetoothGattService,
        charUuid: UUID
    ) {
        val characteristic = service.getCharacteristic(charUuid) ?: return
        gatt.setCharacteristicNotification(characteristic, true)
        val descriptor = characteristic.getDescriptor(
            UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
        )
        descriptor?.let {
            it.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
            gatt.writeDescriptor(it)
        }
    }

    fun destroy() {
        scope.cancel()
        disconnect()
    }
}
