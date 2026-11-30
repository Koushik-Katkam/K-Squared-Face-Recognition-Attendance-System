import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'offline_sync_journal.dart';

/// Coordinates automatic durable synchronization when connectivity restores or retry windows open (NEW-60).
class OfflineSyncCoordinator extends ChangeNotifier {
  static const EventChannel _connectivityChannel = EventChannel('com.kucet.frs/connectivity');

  final OfflineSyncJournal journal;
  final Future<int> Function() onSyncRequested;

  StreamSubscription<dynamic>? _connectivitySub;
  Timer? _retryTimer;
  bool _isOnline = true;
  bool _isSyncing = false;
  DateTime? _lastSyncAttemptAt;
  String? _lastSyncStatus;

  OfflineSyncCoordinator({
    required this.journal,
    required this.onSyncRequested,
  });

  bool get isOnline => _isOnline;
  bool get isSyncing => _isSyncing;
  DateTime? get lastSyncAttemptAt => _lastSyncAttemptAt;
  String? get lastSyncStatus => _lastSyncStatus;

  void startListening({Duration retryInterval = const Duration(seconds: 45)}) {
    try {
      _connectivitySub = _connectivityChannel.receiveBroadcastStream().listen(
        (event) {
          if (event is bool) {
            unawaited(handleConnectivityChanged(event));
          }
        },
        onError: (Object err) {
          debugPrint('[OfflineSyncCoordinator] Connectivity stream notice: $err');
        },
      );
    } catch (e) {
      debugPrint('[OfflineSyncCoordinator] EventChannel unavailable (headless/test): $e');
    }

    _retryTimer?.cancel();
    _retryTimer = Timer.periodic(retryInterval, (_) {
      if (_isOnline && journal.pendingCount > 0) {
        unawaited(triggerSync(reason: 'periodic_backoff_retry'));
      }
    });
  }

  Future<void> handleConnectivityChanged(bool nowOnline) async {
    final transitionedOnline = !_isOnline && nowOnline;
    _isOnline = nowOnline;
    notifyListeners();

    if ((transitionedOnline || nowOnline) && journal.pendingCount > 0) {
      await triggerSync(reason: 'connectivity_restored');
    }
  }

  Future<int> triggerSync({String reason = 'manual'}) async {
    if (_isSyncing || journal.pendingCount <= 0) return 0;
    _isSyncing = true;
    _lastSyncAttemptAt = DateTime.now();
    _lastSyncStatus = 'SYNCING ($reason)';
    notifyListeners();

    try {
      final synced = await onSyncRequested();
      _lastSyncStatus = synced > 0
          ? 'Synced $synced mutation(s)'
          : 'Awaiting reachable control plane';
      return synced;
    } catch (e) {
      _lastSyncStatus = 'Retry scheduled: $e';
      return 0;
    } finally {
      _isSyncing = false;
      notifyListeners();
    }
  }

  @override
  void dispose() {
    _connectivitySub?.cancel();
    _retryTimer?.cancel();
    super.dispose();
  }
}
