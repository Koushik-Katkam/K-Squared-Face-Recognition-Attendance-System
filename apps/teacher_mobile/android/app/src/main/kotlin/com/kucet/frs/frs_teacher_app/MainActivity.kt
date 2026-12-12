package com.kucet.frs.frs_teacher_app

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.StatFs
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.sqrt

class MainActivity : FlutterActivity() {
    private val hardwareChannelName = "com.kucet.frs/hardware"
    private val connectivityChannelName = "com.kucet.frs/connectivity"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Enforce FLAG_SECURE in non-debug builds so OS screenshots and Recents thumbnails never capture student data.
        val isDebuggable = (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        if (!isDebuggable) {
            window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        AttendanceSyncJob.attach(this, flutterEngine)

        EventChannel(flutterEngine.dartExecutor.binaryMessenger, connectivityChannelName)
            .setStreamHandler(object : EventChannel.StreamHandler {
                private var callback: ConnectivityManager.NetworkCallback? = null

                override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                    val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
                    val mainHandler = Handler(Looper.getMainLooper())
                    val activeNet = cm.activeNetwork
                    val caps = cm.getNetworkCapabilities(activeNet)
                    val initialOnline = caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true ||
                        caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
                    mainHandler.post { events?.success(initialOnline) }

                    callback = object : ConnectivityManager.NetworkCallback() {
                        override fun onAvailable(network: Network) {
                            mainHandler.post { events?.success(true) }
                        }

                        override fun onCapabilitiesChanged(network: Network, networkCapabilities: NetworkCapabilities) {
                            val online = networkCapabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                            mainHandler.post { events?.success(online) }
                        }

                        override fun onLost(network: Network) {
                            mainHandler.post { events?.success(false) }
                        }
                    }
                    cm.registerDefaultNetworkCallback(callback!!)
                }

                override fun onCancel(arguments: Any?) {
                    val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                    callback?.let {
                        try {
                            cm?.unregisterNetworkCallback(it)
                        } catch (_: Exception) {}
                    }
                    callback = null
                }
            })

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, hardwareChannelName)
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "getBatteryPercent" -> {
                        val bm = getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
                        val level = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
                        if (level in 0..100) {
                            result.success(level)
                        } else {
                            result.error("BATTERY_UNAVAILABLE", "Unable to read battery level from BatteryManager", null)
                        }
                    }
                    "getFreeStorageMb" -> {
                        try {
                            val stat = StatFs(Environment.getDataDirectory().path)
                            val availMb = (stat.availableBytes / (1024L * 1024L)).toInt()
                            result.success(availMb)
                        } catch (e: Exception) {
                            result.error("STORAGE_UNAVAILABLE", e.message, null)
                        }
                    }
                    "getThermalStatus" -> {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                            val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager
                            val status = when (pm?.currentThermalStatus) {
                                PowerManager.THERMAL_STATUS_NONE -> "NOMINAL"
                                PowerManager.THERMAL_STATUS_LIGHT -> "LIGHT"
                                PowerManager.THERMAL_STATUS_MODERATE -> "MODERATE"
                                PowerManager.THERMAL_STATUS_SEVERE -> "SEVERE"
                                PowerManager.THERMAL_STATUS_CRITICAL -> "CRITICAL"
                                PowerManager.THERMAL_STATUS_EMERGENCY,
                                PowerManager.THERMAL_STATUS_SHUTDOWN -> "CRITICAL"
                                else -> "UNKNOWN"
                            }
                            result.success(status)
                        } else {
                            result.success("UNSUPPORTED_API")
                        }
                    }
                    "getDeviceTiltDegrees" -> {
                        val sm = getSystemService(Context.SENSOR_SERVICE) as? SensorManager
                        val accel = sm?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
                        if (sm == null || accel == null) {
                            result.success(null)
                            return@setMethodCallHandler
                        }
                        val delivered = AtomicBoolean(false)
                        val handler = Handler(Looper.getMainLooper())
                        var listener: SensorEventListener? = null
                        val timeoutRunnable = Runnable {
                            if (delivered.compareAndSet(false, true)) {
                                listener?.let { sm.unregisterListener(it) }
                                result.success(null)
                            }
                        }
                        listener = object : SensorEventListener {
                            override fun onSensorChanged(event: SensorEvent?) {
                                if (event == null || event.values.size < 3) return
                                if (delivered.compareAndSet(false, true)) {
                                    handler.removeCallbacks(timeoutRunnable)
                                    sm.unregisterListener(this)
                                    val x = event.values[0].toDouble()
                                    val y = event.values[1].toDouble()
                                    val z = event.values[2].toDouble()
                                    // Vertical roll deviation from landscape axis in degrees
                                    val rollRad = atan2(abs(y), sqrt(x * x + z * z))
                                    val rollDeg = Math.toDegrees(rollRad)
                                    result.success(rollDeg)
                                }
                            }
                            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
                        }
                        sm.registerListener(listener, accel, SensorManager.SENSOR_DELAY_UI)
                        handler.postDelayed(timeoutRunnable, 300L)
                    }
                    else -> result.notImplemented()
                }
            }
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        AttendanceSyncJob.detach(flutterEngine)
        super.cleanUpFlutterEngine(flutterEngine)
    }
}
