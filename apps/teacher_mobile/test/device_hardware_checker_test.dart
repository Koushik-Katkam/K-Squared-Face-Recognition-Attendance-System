import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:frs_teacher_app/core/hardware/device_hardware_checker.dart';
import 'package:frs_teacher_app/logic/session_provider.dart';

class MockHardwareDelegate implements DeviceHardwareDelegate {
  int mockBattery;
  int mockStorageMb;
  String mockThermal;

  MockHardwareDelegate({
    this.mockBattery = 80,
    this.mockStorageMb = 1024,
    this.mockThermal = 'NOMINAL',
  });

  @override
  Future<int> getBatteryPercent() async => mockBattery;

  @override
  Future<int> getFreeStorageMb() async => mockStorageMb;

  @override
  Future<String> getThermalStatus() async => mockThermal;

  @override
  Future<double?> getTiltDegrees() async => 1.5;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('DeviceHardwareChecker Pre-Sweep Tests (APP-09, APP-10)', () {
    test('passes when battery >= 15% and storage >= 200 MB', () async {
      final delegate = MockHardwareDelegate(mockBattery: 85, mockStorageMb: 2048);
      final checker = DeviceHardwareChecker(delegate: delegate);

      final res = await checker.checkReadiness();
      expect(res.isReady, isTrue);
      expect(res.batteryPercent, 85);
      expect(res.freeStorageMb, 2048);
      expect(res.warningMessage, isNull);
    });

    test('fails when battery is below 15%', () async {
      final delegate = MockHardwareDelegate(mockBattery: 12, mockStorageMb: 1024);
      final checker = DeviceHardwareChecker(delegate: delegate);

      final res = await checker.checkReadiness();
      expect(res.isReady, isFalse);
      expect(res.batteryPercent, 12);
      expect(res.warningMessage, contains('Battery level is critically low'));
    });

    test('fails when storage is below 200 MB', () async {
      final delegate = MockHardwareDelegate(mockBattery: 90, mockStorageMb: 150);
      final checker = DeviceHardwareChecker(delegate: delegate);

      final res = await checker.checkReadiness();
      expect(res.isReady, isFalse);
      expect(res.freeStorageMb, 150);
      expect(res.warningMessage, contains('Device free storage is critically low'));
    });

    test('SessionNotifier.checkHardwareReadiness updates error state on failure', () async {
      final container = ProviderContainer();
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      final delegate = MockHardwareDelegate(mockBattery: 10, mockStorageMb: 500);
      final checker = DeviceHardwareChecker(delegate: delegate);

      final result = await notifier.checkHardwareReadiness(checker: checker);
      expect(result.isReady, isFalse);

      final state = container.read(sessionProvider);
      expect(state.errorMessage, contains('Battery level is critically low'));
    });

    test('fails when device is severely throttled thermally', () async {
      final delegate = MockHardwareDelegate(
        mockBattery: 90,
        mockStorageMb: 2048,
        mockThermal: 'SEVERE',
      );
      final checker = DeviceHardwareChecker(delegate: delegate);
      final res = await checker.checkReadiness();
      expect(res.isReady, isFalse);
      expect(res.thermalStatus, 'SEVERE');
      expect(res.warningMessage, contains('thermal throttling'));
    });
  });
}
