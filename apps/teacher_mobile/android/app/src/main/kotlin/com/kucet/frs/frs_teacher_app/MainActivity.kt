package com.kucet.frs.frs_teacher_app

import android.content.Context
import android.os.BatteryManager
import android.os.Build
import android.os.Environment
import android.os.PowerManager
import android.os.StatFs
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private val hardwareChannelName = "com.kucet.frs/hardware"

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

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
                    else -> result.notImplemented()
                }
            }
    }
}
