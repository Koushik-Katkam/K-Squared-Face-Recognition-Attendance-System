library;

import 'package:flutter/services.dart';

/// K² FRS — Teacher Mobile Pre-Sweep Hardware Readiness Checker.
/// Reads real device battery, available storage, and thermal state via Android/iOS platform channels.
/// Enforces physical constraints: Battery >= 15%, Free Storage >= 200 MB, Thermal != SEVERE/CRITICAL (APP-09, APP-10).

class HardwareReadinessResult {
  final bool isReady;
  final int batteryPercent;
  final int freeStorageMb;
  final String thermalStatus;
  final String? warningMessage;

  const HardwareReadinessResult({
    required this.isReady,
    required this.batteryPercent,
    required this.freeStorageMb,
    this.thermalStatus = 'NOMINAL',
    this.warningMessage,
  });
}

abstract class DeviceHardwareDelegate {
  Future<int> getBatteryPercent();
  Future<int> getFreeStorageMb();
  Future<String> getThermalStatus() async => 'NOMINAL';
  Future<double?> getTiltDegrees() async => null;
}

/// Production platform-channel delegate invoking native Android BatteryManager / StatFs / PowerManager APIs.
/// Zero hardcoded synthetic readiness defaults.
class PlatformDeviceHardwareDelegate implements DeviceHardwareDelegate {
  static const MethodChannel _channel = MethodChannel('com.kucet.frs/hardware');

  const PlatformDeviceHardwareDelegate();

  @override
  Future<int> getBatteryPercent() async {
    final val = await _channel.invokeMethod<int>('getBatteryPercent');
    if (val == null || val < 0 || val > 100) {
      throw PlatformException(
        code: 'BATTERY_UNAVAILABLE',
        message: 'Native battery sensor returned invalid capacity: $val',
      );
    }
    return val;
  }

  @override
  Future<int> getFreeStorageMb() async {
    final val = await _channel.invokeMethod<int>('getFreeStorageMb');
    if (val == null || val < 0) {
      throw PlatformException(
        code: 'STORAGE_UNAVAILABLE',
        message: 'Native storage StatFs returned invalid free capacity: $val',
      );
    }
    return val;
  }

  @override
  Future<String> getThermalStatus() async {
    final val = await _channel.invokeMethod<String>('getThermalStatus');
    return val ?? 'UNKNOWN';
  }

  @override
  Future<double?> getTiltDegrees() async {
    try {
      final val = await _channel.invokeMethod<num>('getDeviceTiltDegrees');
      return val?.toDouble();
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }
}

/// Injectable delegate for deterministic widget/unit tests only; delegates to platform channel if no mock callback is given.
class DefaultDeviceHardwareDelegate implements DeviceHardwareDelegate {
  final int Function()? batteryLevelProvider;
  final int Function()? storageMbProvider;
  final String Function()? thermalStatusProvider;
  final double? Function()? tiltDegreesProvider;
  final PlatformDeviceHardwareDelegate _platform = const PlatformDeviceHardwareDelegate();

  const DefaultDeviceHardwareDelegate({
    this.batteryLevelProvider,
    this.storageMbProvider,
    this.thermalStatusProvider,
    this.tiltDegreesProvider,
  });

  @override
  Future<int> getBatteryPercent() async {
    if (batteryLevelProvider != null) return batteryLevelProvider!();
    return _platform.getBatteryPercent();
  }

  @override
  Future<int> getFreeStorageMb() async {
    if (storageMbProvider != null) return storageMbProvider!();
    return _platform.getFreeStorageMb();
  }

  @override
  Future<String> getThermalStatus() async {
    if (thermalStatusProvider != null) return thermalStatusProvider!();
    return _platform.getThermalStatus();
  }

  @override
  Future<double?> getTiltDegrees() async {
    if (tiltDegreesProvider != null) return tiltDegreesProvider!();
    return _platform.getTiltDegrees();
  }
}

class DeviceHardwareChecker {
  final DeviceHardwareDelegate delegate;
  static const int minBatteryPercent = 15;
  static const int minFreeStorageMb = 200;

  const DeviceHardwareChecker({
    this.delegate = const PlatformDeviceHardwareDelegate(),
  });

  Future<double?> getTiltDegrees() => delegate.getTiltDegrees();

  Future<HardwareReadinessResult> checkReadiness() async {
    try {
      final battery = await delegate.getBatteryPercent();
      final storage = await delegate.getFreeStorageMb();
      final thermal = await delegate.getThermalStatus();

      if (thermal == 'SEVERE' || thermal == 'CRITICAL') {
        return HardwareReadinessResult(
          isReady: false,
          batteryPercent: battery,
          freeStorageMb: storage,
          thermalStatus: thermal,
          warningMessage:
              'Device thermal throttling ($thermal) detected. Let device cool down before running high-resolution sweeps.',
        );
      }

      if (battery < minBatteryPercent) {
        return HardwareReadinessResult(
          isReady: false,
          batteryPercent: battery,
          freeStorageMb: storage,
          thermalStatus: thermal,
          warningMessage:
              'Battery level is critically low ($battery%). A minimum of $minBatteryPercent% is required to record classroom sweeps safely.',
        );
      }

      if (storage < minFreeStorageMb) {
        return HardwareReadinessResult(
          isReady: false,
          batteryPercent: battery,
          freeStorageMb: storage,
          thermalStatus: thermal,
          warningMessage:
              'Device free storage is critically low ($storage MB). At least $minFreeStorageMb MB free space is required to store high-resolution frames.',
        );
      }

      return HardwareReadinessResult(
        isReady: true,
        batteryPercent: battery,
        freeStorageMb: storage,
        thermalStatus: thermal,
      );
    } on PlatformException catch (e) {
      return HardwareReadinessResult(
        isReady: false,
        batteryPercent: -1,
        freeStorageMb: -1,
        thermalStatus: 'UNAVAILABLE',
        warningMessage: 'Hardware readiness check failed: ${e.message ?? e.code}',
      );
    }
  }
}
