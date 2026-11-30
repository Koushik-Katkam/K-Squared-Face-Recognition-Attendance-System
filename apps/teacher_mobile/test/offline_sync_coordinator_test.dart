import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/core/network/offline_sync_coordinator.dart';
import 'package:frs_teacher_app/core/network/offline_sync_journal.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('OfflineSyncCoordinator triggers durable sync automatically when connectivity restores (NEW-60)', () async {
    final journal = OfflineSyncJournal();
    journal.enqueueMutation(QueuedMutation(
      id: 'mut-conn-01',
      mutationType: 'SESSION_COMMIT',
      accountId: 'FAC-1',
      sessionId: 'SES-1',
      idempotencyKey: 'idemp-conn-01',
      payload: {'units': 1},
      createdAt: DateTime.now(),
    ));

    var syncCalls = 0;
    final coordinator = OfflineSyncCoordinator(
      journal: journal,
      onSyncRequested: () async {
        syncCalls += 1;
        journal.markSynced('mut-conn-01');
        return 1;
      },
    );

    // Offline transition should NOT trigger sync
    await coordinator.handleConnectivityChanged(false);
    expect(coordinator.isOnline, isFalse);
    expect(syncCalls, 0);

    // Restoring connectivity automatically dispatches sync
    await coordinator.handleConnectivityChanged(true);
    expect(coordinator.isOnline, isTrue);
    expect(syncCalls, 1);
    expect(journal.pendingCount, 0);
    expect(coordinator.lastSyncStatus, contains('Synced 1'));

    coordinator.dispose();
  });
}
