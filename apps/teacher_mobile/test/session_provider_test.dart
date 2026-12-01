import 'dart:io';
import 'fixtures/memory_session_drafts.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:frs_teacher_app/core/network/api_service.dart';
import 'package:frs_teacher_app/core/network/offline_sync_journal.dart';
import 'package:frs_teacher_app/logic/session_provider.dart';
import 'package:frs_teacher_app/data/models/domain_contracts.dart';
import 'fixtures/mock_test_candidates.dart';

class MockServerSuccessApiService extends FrsApiService {
  MockServerSuccessApiService() : super(currentUserId: 'FAC-KUCET-001', authToken: 'test-token');

  @override
  Future<String?> createSession({
    required String offeringId,
    required int plannedUnits,
    String? slotId,
    String? sessionDate,
    String? clientRequestId,
  }) async {
    return 'SES-MOCK-001';
  }

  @override
  Future<bool> uploadFrame({
    required String sessionId,
    required String batchId,
    required int frameIndex,
    required List<int> imageBytes,
    required String filename,
    void Function(int sent, int total)? onBytesSent,
  }) async {
    return true;
  }

  @override
  Future<Map<String, dynamic>> pollProposalData({
    required String sessionId,
    int maxAttempts = 6,
    Duration interval = const Duration(seconds: 1),
  }) async {
    return {
      'candidates': MockTestCandidates.getInitialCandidates().map((c) => c.toJson()).toList(),
      'unknown_faces': MockTestCandidates.getUnassignedObservations().map((o) => o.toJson()).toList(),
    };
  }

  @override
  Future<CommitReceiptResponse?> commitSession({
    required String sessionId,
    required String idempotencyKey,
    required int conductedUnitsCount,
    required List<CandidateProposalItem> candidates,
  }) async {
    return CommitReceiptResponse(
      id: 'RCP-AUTH-SERVER-001',
      sessionId: sessionId,
      idempotencyKey: idempotencyKey,
      committedByUserId: 'FAC-KUCET-001',
      totalConductedUnits: conductedUnitsCount,
      totalPresentRecords: 2,
      totalAbsentRecords: 0,
      receiptHash: '0xauthhash123456',
      committedAt: DateTime.now(),
    );
  }

  @override
  Future<Map<String, dynamic>?> adjudicateSession({
    required String sessionId,
    required List<Map<String, dynamic>> adjudications,
  }) async {
    return {
      'session_id': sessionId,
      'adjudications_applied': adjudications.length,
      'status': 'ADJUDICATIONS_RECORDED',
    };
  }

  @override
  Future<CommitReceiptResponse?> getSessionReceipt(String sessionId) async {
    return CommitReceiptResponse(
      id: 'RCP-AUTH-SERVER-001',
      sessionId: sessionId,
      idempotencyKey: 'IDEMP-SAVED',
      committedByUserId: 'FAC-KUCET-001',
      totalConductedUnits: 2,
      totalPresentRecords: 2,
      totalAbsentRecords: 0,
      receiptHash: '0xauthhash123456',
      committedAt: DateTime.now(),
    );
  }
}

class MockServerOfflineCommitFailureApiService extends MockServerSuccessApiService {
  @override
  Future<CommitReceiptResponse?> commitSession({
    required String sessionId,
    required String idempotencyKey,
    required int conductedUnitsCount,
    required List<CandidateProposalItem> candidates,
  }) async {
    throw Exception('Connection refused (OS Error: Connection refused, errno = 111)');
  }
}

class MockRecordingCommitApiService extends MockServerSuccessApiService {
  List<CandidateProposalItem>? capturedCandidates;

  @override
  Future<CommitReceiptResponse?> commitSession({
    required String sessionId,
    required String idempotencyKey,
    required int conductedUnitsCount,
    required List<CandidateProposalItem> candidates,
  }) async {
    capturedCandidates = List.from(candidates);
    return super.commitSession(
      sessionId: sessionId,
      idempotencyKey: idempotencyKey,
      conductedUnitsCount: conductedUnitsCount,
      candidates: candidates,
    );
  }
}

void main() {
  group('Session Workflow Riverpod State Machine', () {
    setUp(() {
      final defaultFile = OfflineSyncJournal.defaultJournalFile();
      if (defaultFile.existsSync()) {
        defaultFile.deleteSync();
      }
    });

    tearDown(() {
      final defaultFile = OfflineSyncJournal.defaultJournalFile();
      if (defaultFile.existsSync()) {
        defaultFile.deleteSync();
      }
    });

    test('Initial state is draft with 2 conducted units default', () {
      final container = ProviderContainer();
      addTearDown(container.dispose);

      final state = container.read(sessionProvider);
      expect(state.state, SessionState.draft);
      expect(state.conductedUnitsCount, 2);
      expect(state.capturedFrames, isEmpty);
      expect(state.candidates, isEmpty);
    });

    test('Selecting offering transitions state to rosterFrozen and assigns session IDs', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerSuccessApiService()),
        ],
      );
      addTearDown(container.dispose);

      await container.read(sessionProvider.notifier).selectOffering({
        'id': 'OFF-CS401-2026',
        'code': 'CS401',
        'name': 'Cloud Computing',
      });

      final state = container.read(sessionProvider);
      expect(state.state, SessionState.rosterFrozen);
      expect(state.sessionId, startsWith('SES-'));
      expect(state.batchId, startsWith('BAT-'));
    });

    test('Conducted units enforces bounds 1 <= units <= 4', () {
      final container = ProviderContainer();
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      notifier.setConductedUnits(3);
      expect(container.read(sessionProvider).conductedUnitsCount, 3);

      notifier.setConductedUnits(0); // Out of bounds, ignored
      expect(container.read(sessionProvider).conductedUnitsCount, 3);

      notifier.setConductedUnits(5); // Out of bounds, ignored
      expect(container.read(sessionProvider).conductedUnitsCount, 3);
    });

    test('Adding and removing captured frames updates state and transitions to capturing', () async {
      final container = ProviderContainer(overrides: [
        sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
        apiProvider.overrideWithValue(MockServerSuccessApiService()),
      ]);
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401'});
      await notifier.addCapturedFrame(
        frameId: 'FRM-01', bytes: [1, 2, 3],
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
      );

      var state = container.read(sessionProvider);
      expect(state.state, SessionState.capturing);
      expect(state.capturedFrames.length, 1);

      await notifier.removeFrame(0);
      state = container.read(sessionProvider);
      expect(state.capturedFrames, isEmpty);
    });

    test('Submitting batch updates state to inReview with populated candidates on server success', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerSuccessApiService()),
        ],
      );
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});
      await notifier.addCapturedFrame(
        frameId: 'FRM-01',
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
        bytes: [1, 2, 3],
      );

      await notifier.submitBatchForProcessing();

      final state = container.read(sessionProvider);
      expect(state.state, SessionState.inReview);
      expect(state.candidates, isNotEmpty);
      expect(state.errorMessage, isNull);
    });

    test('Submitting batch failure when backend is unreachable stays in capturing and records real error without silent mock fallback', () async {
      final container = ProviderContainer(overrides: [
        sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
        apiProvider.overrideWithValue(FrsApiService(currentUserId: 'teacher')),
      ]);
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});

      await notifier.addCapturedFrame(
        frameId: 'FRM-01',
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
        bytes: [1, 2, 3],
      );

      await expectLater(
        notifier.submitBatchForProcessing(),
        throwsA(isA<Exception>()),
      );

      final state = container.read(sessionProvider);
      expect(state.state, SessionState.capturing);
      expect(state.errorMessage, isNotNull);
      expect(state.candidates, isEmpty);
    });

    test('P0-G: Missing faculty adjudication rejects commit without silent absent defaults', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerSuccessApiService()),
        ],
      );
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});
      await notifier.addCapturedFrame(
        frameId: 'FRM-01',
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
        bytes: [1, 2, 3],
      );
      await notifier.submitBatchForProcessing();

      // Attempt commit while unassigned/unmatched candidates are unadjudicated
      final receipt = await notifier.commitFinalAttendance();
      final state = container.read(sessionProvider);

      expect(receipt, isNull);
      expect(state.state, SessionState.inReview);
      expect(state.errorMessage, contains('Adjudication incomplete'));
    });

    test('P0.4: Committing offline after adjudication forbids client-minted receipt, records real error and enqueues to journal', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerOfflineCommitFailureApiService()),
          offlineSyncJournalProvider.overrideWith((ref) => OfflineSyncJournal()),
        ],
      );
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});
      await notifier.addCapturedFrame(
        frameId: 'FRM-01',
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
        bytes: [1, 2, 3],
      );
      await notifier.submitBatchForProcessing();

      // Explicitly adjudicate unconfirmed candidates
      notifier.markAllUnadjudicatedAsAbsent();

      // Attempt commit with failing/offline server
      final receipt = await notifier.commitFinalAttendance();
      final state = container.read(sessionProvider);
      final journal = container.read(offlineSyncJournalProvider);

      // P0.4: Forbid client from entering SessionState.finalized without authoritative server receipt
      expect(receipt, isNull);
      expect(state.state, SessionState.inReview);
      expect(state.receipt, isNull);
      expect(state.errorMessage, contains('Commit failed: Connection refused'));
      expect(journal.pendingCount, 1);
    });

    test('P0.4 & P0-G: Committing after explicit adjudication transitions to finalized', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerSuccessApiService()),
        ],
      );
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});
      await notifier.addCapturedFrame(
        frameId: 'FRM-01',
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
        bytes: [1, 2, 3],
      );
      await notifier.submitBatchForProcessing();

      // Explicitly adjudicate unconfirmed candidates
      notifier.markAllUnadjudicatedAsAbsent();

      final receipt = await notifier.commitFinalAttendance();
      final state = container.read(sessionProvider);

      expect(state.state, SessionState.finalized);
      expect(state.receipt, isNotNull);
      expect(receipt?.id, 'RCP-AUTH-SERVER-001');
      expect(receipt?.receiptHash, '0xauthhash123456');
      expect(receipt?.totalConductedUnits, 2);
    });

    test('P0.4: checkCommitReceiptStatus recovers durable receipt from server', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerSuccessApiService()),
        ],
      );
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});

      final recovered = await notifier.checkCommitReceiptStatus();
      final state = container.read(sessionProvider);

      expect(recovered, isNotNull);
      expect(recovered?.id, 'RCP-AUTH-SERVER-001');
      expect(state.state, SessionState.finalized);
    });

    test('P1: syncAdjudications persists faculty review decisions to audit control plane', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(MockServerSuccessApiService()),
        ],
      );
      addTearDown(container.dispose);

      final notifier = container.read(sessionProvider.notifier);
      await notifier.selectOffering({'id': 'OFF-CS401-2026'});
      await notifier.addCapturedFrame(
        frameId: 'FRM-01',
        hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
        bytes: [1, 2, 3],
      );
      await notifier.submitBatchForProcessing();

      // Explicitly adjudicate unconfirmed candidates
      notifier.markAllUnadjudicatedAsAbsent();

      // Trigger sync
      await notifier.syncAdjudications();
      final state = container.read(sessionProvider);
      expect(state.errorMessage, isNull);
    });

    test('P0: syncOfflineJournal restores candidates from mutation payload across restart/kill', () async {
      final tempDir = await Directory.systemTemp.createTemp('session_journal_restart_');
      final journalFile = File('${tempDir.path}/offline_queue.enc');
      const testKey = 'unit_test_session_journal_key_32b';
      final storage1 = EncryptedFileJournalStorage(journalFile, secretKey: testKey);

      final failingApi = MockServerOfflineCommitFailureApiService();

      try {
        // 1. Initial app run: capture, review, adjudicate, then fail commit offline
        final container1 = ProviderContainer(
          overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
            apiProvider.overrideWithValue(failingApi),
            offlineSyncJournalProvider.overrideWith((ref) => OfflineSyncJournal(storage: storage1)),
          ],
        );

        final notifier1 = container1.read(sessionProvider.notifier);
        await notifier1.selectOffering({'id': 'OFF-CS401-2026'});
        await notifier1.addCapturedFrame(
          frameId: 'FRM-01',
          hash: '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81',
          bytes: [1, 2, 3],
        );
        await notifier1.submitBatchForProcessing();
        notifier1.markAllUnadjudicatedAsAbsent();

        // Trigger offline commit -> mutation queued with candidates
        final failedReceipt = await notifier1.commitFinalAttendance();
        expect(failedReceipt, isNull);

        container1.dispose();

        // 2. Simulate complete app restart / memory wipe: fresh container with EMPTY in-memory session state
        // and new OfflineSyncJournal reading from the encrypted journal file
        final storage2 = EncryptedFileJournalStorage(journalFile, secretKey: testKey);
        final recordingApi = MockRecordingCommitApiService();
        final container2 = ProviderContainer(
          overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
            apiProvider.overrideWithValue(recordingApi),
            offlineSyncJournalProvider.overrideWith((ref) => OfflineSyncJournal(storage: storage2)),
          ],
        );
        addTearDown(container2.dispose);

        final notifier2 = container2.read(sessionProvider.notifier);
        // State in container2 is brand new and has ZERO candidates
        final initialRestartState = container2.read(sessionProvider);
        expect(initialRestartState.candidates, isEmpty);

        // 3. Perform background offline synchronization on restart
        recordingApi.currentUserId = 'different-account';
        expect(await notifier2.syncOfflineJournal(), 0);
        expect(recordingApi.capturedCandidates, isNull);
        recordingApi.currentUserId = 'FAC-KUCET-001';
        final replay = notifier2.syncOfflineJournal();
        expect(identical(replay, notifier2.syncOfflineJournal()), isTrue);
        final syncedCount = await replay;
        expect(syncedCount, 1);

        // Verify server received restored candidates from queued payload, NOT empty in-memory list
        expect(recordingApi.capturedCandidates, isNotNull);
        expect(recordingApi.capturedCandidates!.length, greaterThan(0));
        expect(recordingApi.capturedCandidates!.first.studentId, isNotEmpty);
      } finally {
        if (tempDir.existsSync()) {
          tempDir.deleteSync(recursive: true);
        }
      }
    });
  });
}
