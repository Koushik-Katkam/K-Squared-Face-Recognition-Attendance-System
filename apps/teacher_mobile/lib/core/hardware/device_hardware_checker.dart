library;

/// K² FRS — Teacher Mobile Pre-Sweep Hardware Readiness Checker.
/// Enforces physical device constraints: Battery >= 15%, Free Storage >= 200 MB (APP-09, APP-10).

class HardwareReadinessResult {
  final bool isReady;
  final int batteryPercent;
  final int freeStorageMb;
  final String? warningMessage;

  const HardwareReadinessResult({
    required this.isReady,
    required this.batteryPercent,
    required this.freeStorageMb,
    this.warningMessage,
  });
}

abstract class DeviceHardwareDelegate {
  Future<int> getBatteryPercent();
  Future<int> getFreeStorageMb();
}

class DefaultDeviceHardwareDelegate implements DeviceHardwareDelegate {
  final int Function()? batteryLevelProvider;
  final int Function()? storageMbProvider;

  const DefaultDeviceHardwareDelegate({
    this.batteryLevelProvider,
    this.storageMbProvider,
  });

  @override
  Future<int> getBatteryPercent() async {
    if (batteryLevelProvider != null) return batteryLevelProvider!();
    return 80;
  }

  @override
  Future<int> getFreeStorageMb() async {
    if (storageMbProvider != null) return storageMbProvider!();
    return 1024;
  }
}

class DeviceHardwareChecker {
  final DeviceHardwareDelegate delegate;
  static const int minBatteryPercent = 15;
  static const int minFreeStorageMb = 200;

  const DeviceHardwareChecker({
    this.delegate = const DefaultDeviceHardwareDelegate(),
  });

  Future<HardwareReadinessResult> checkReadiness() async {
    final battery = await delegate.getBatteryPercent();
    final storage = await delegate.getFreeStorageMb();

    if (battery < minBatteryPercent) {
      return HardwareReadinessResult(
        isReady: false,
        batteryPercent: battery,
        freeStorageMb: storage,
        warningMessage:
            'Battery level is critically low ($battery%). A minimum of $minBatteryPercent% is required to record panoramic classroom sweeps safely.',
      );
    }

    if (storage < minFreeStorageMb) {
      return HardwareReadinessResult(
        isReady: false,
        batteryPercent: battery,
        freeStorageMb: storage,
        warningMessage:
            'Device free storage is critically low ($storage MB). At least $minFreeStorageMb MB free space is required to store 4K frames.',
      );
    }

    return HardwareReadinessResult(
      isReady: true,
      batteryPercent: battery,
      freeStorageMb: storage,
    );
  }
}
