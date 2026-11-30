import 'dart:convert';
import 'dart:io';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:frs_teacher_app/core/network/offline_sync_journal.dart';

void main() {
  group('OfflineSyncJournal & Mutation LifeCycle (Checklist Controls 20-N001..20-N016)', () {
    late OfflineSyncJournal journal;

    setUp(() {
      journal = OfflineSyncJournal();
    });

    test('Enqueue mutation binds to teacher account and sets pending status', () {
      final mutation = QueuedMutation(
        id: 'mut-001',
        mutationType: 'MANUAL_ATTENDANCE',
        accountId: 'FAC-001',
        sessionId: 'SES-999',
        idempotencyKey: 'idemp-001',
        payload: {'student_id': 'STU-1', 'status': 'PRESENT_CONFIRMED'},
        createdAt: DateTime.now(),
      );

      final enqueued = journal.enqueueMutation(mutation);
      expect(enqueued, isTrue);
      expect(journal.queueLength, 1);
      expect(journal.pendingCount, 1);
      expect(journal.syncedCount, 0);

      final pending = journal.getPendingMutationsForAccount('FAC-001');
      expect(pending.length, 1);
      expect(pending.first.id, 'mut-001');
    });

    test('Account context isolation prevents mutation replay under different teacher (20-N006)', () {
      final mutation = QueuedMutation(
        id: 'mut-002',
        mutationType: 'SESSION_COMMIT',
        accountId: 'FAC-001',
        sessionId: 'SES-999',
        idempotencyKey: 'idemp-002',
        payload: {'conducted_units': 2},
        createdAt: DateTime.now(),
      );

      journal.enqueueMutation(mutation);

      // Querying as another teacher returns empty list
      final otherTeacherPending = journal.getPendingMutationsForAccount('FAC-002');
      expect(otherTeacherPending, isEmpty);

      // Querying as original teacher returns the queued mutation
      final originalTeacherPending = journal.getPendingMutationsForAccount('FAC-001');
      expect(originalTeacherPending.length, 1);
    });

    test('Status transitions: pending -> synced updates lastSuccessfulSyncAt (20-N007, 20-N015)', () {
      final mutation = QueuedMutation(
        id: 'mut-003',
        mutationType: 'MANUAL_ATTENDANCE',
        accountId: 'FAC-001',
        sessionId: 'SES-999',
        idempotencyKey: 'idemp-003',
        payload: {},
        createdAt: DateTime.now(),
      );

      journal.enqueueMutation(mutation);
      expect(journal.lastSuccessfulSyncAt, isNull);

      journal.markSynced('mut-003');
      expect(journal.syncedCount, 1);
      expect(journal.pendingCount, 0);
      expect(journal.lastSuccessfulSyncAt, isNotNull);
    });

    test('Terminal and retryable failure handling with exponential backoff (20-N005, 20-N012)', () {
      final mutation = QueuedMutation(
        id: 'mut-004',
        mutationType: 'MANUAL_ATTENDANCE',
        accountId: 'FAC-001',
        sessionId: 'SES-999',
        idempotencyKey: 'idemp-004',
        payload: {},
        createdAt: DateTime.now(),
      );

      journal.enqueueMutation(mutation);

      // 1st failure: retryable
      journal.recordFailure('mut-004', 'Temporary HTTP 503');
      expect(mutation.status, MutationSyncStatus.failedRetryable);
      expect(mutation.attemptCount, 1);

      // Check backoff increases
      final backoff1 = journal.calculateBackoffMs(1, baseMs: 100);
      expect(backoff1, greaterThanOrEqualTo(200));

      // Terminal failure
      journal.recordFailure('mut-004', 'Permanent 400 Bad Request', isTerminal: true);
      expect(mutation.status, MutationSyncStatus.failedTerminal);
    });

    test('Purge on logout clears all sensitive pending queue items (20-N016)', () {
      journal.enqueueMutation(QueuedMutation(
        id: 'mut-005',
        mutationType: 'MANUAL_ATTENDANCE',
        accountId: 'FAC-001',
        sessionId: 'SES-999',
        idempotencyKey: 'idemp-005',
        payload: {},
        createdAt: DateTime.now(),
      ));

      expect(journal.queueLength, 1);
      journal.purgeOnLogout();
      expect(journal.queueLength, 0);
      expect(journal.lastSuccessfulSyncAt, isNull);
    });

    test('Serialization and deserialization preserves all mutation state', () {
      final now = DateTime.now();
      journal.enqueueMutation(QueuedMutation(
        id: 'mut-006',
        mutationType: 'MANUAL_ATTENDANCE',
        accountId: 'FAC-001',
        sessionId: 'SES-888',
        idempotencyKey: 'idemp-006',
        payload: {'test_key': 'test_val'},
        createdAt: now,
      ));

      final serialized = journal.serialize();
      final newJournal = OfflineSyncJournal();
      newJournal.deserialize(serialized);

      expect(newJournal.queueLength, 1);
      final restored = newJournal.getPendingMutationsForAccount('FAC-001').first;
      expect(restored.id, 'mut-006');
      expect(restored.sessionId, 'SES-888');
      expect(restored.payload['test_key'], 'test_val');
    });

    test('FileJournalStorage persists mutations across app crash/process restarts', () async {
      final tempDir = await Directory.systemTemp.createTemp('journal_test_');
      final journalFile = File('${tempDir.path}/offline_queue.wal');
      const testKey = 'unit_test_journal_key_not_for_prod_32b';

      try {
        // 1. First app run: create journal, enqueue mutations
        final initialJournal = OfflineSyncJournal(
          storage: EncryptedFileJournalStorage(journalFile, secretKey: testKey),
        );
        expect(initialJournal.queueLength, 0);

        final now = DateTime.now();
        initialJournal.enqueueMutation(QueuedMutation(
          id: 'mut-crash-001',
          mutationType: 'SESSION_COMMIT',
          accountId: 'FAC-KUCET-101',
          sessionId: 'SES-CRASH-TEST',
          idempotencyKey: 'idemp-crash-001',
          payload: {'conducted_units': 2, 'records_count': 35},
          createdAt: now,
        ));

        initialJournal.recordFailure('mut-crash-001', 'Network unreachable 503');
        expect(initialJournal.queueLength, 1);
        expect(initialJournal.pendingCount, 1);

        // Verify the file was written
        expect(journalFile.existsSync(), isTrue);

        // 2. Simulate app kill/process restart: instantiate completely new journal with same file
        final recoveredJournal = OfflineSyncJournal(
          storage: EncryptedFileJournalStorage(journalFile, secretKey: testKey),
        );
        expect(recoveredJournal.queueLength, 1);
        expect(recoveredJournal.pendingCount, 1);

        final pending = recoveredJournal.getPendingMutationsForAccount('FAC-KUCET-101');
        expect(pending.length, 1);
        expect(pending.first.id, 'mut-crash-001');
        expect(pending.first.sessionId, 'SES-CRASH-TEST');
        expect(pending.first.status, MutationSyncStatus.failedRetryable);
        expect(pending.first.attemptCount, 1);
        expect(pending.first.lastErrorMessage, 'Network unreachable 503');

        // 3. Mark synced in recovered session and verify file update
        recoveredJournal.markSynced('mut-crash-001');
        expect(recoveredJournal.syncedCount, 1);

        final thirdRunJournal = OfflineSyncJournal(
          storage: EncryptedFileJournalStorage(journalFile, secretKey: testKey),
        );
        expect(thirdRunJournal.syncedCount, 1);
        expect(thirdRunJournal.pendingCount, 0);

        // 4. Logout purges memory and disk
        thirdRunJournal.purgeOnLogout();
        expect(thirdRunJournal.queueLength, 0);
        expect(journalFile.existsSync(), isFalse);
      } finally {
        if (tempDir.existsSync()) {
          tempDir.deleteSync(recursive: true);
        }
      }
    });

    test('EncryptedFileJournalStorage persists and recovers key across restarts without explicit key (NEW-06)', () async {
      final tempDir = await Directory.systemTemp.createTemp('journal_key_test_');
      final journalFile = File('${tempDir.path}/offline_queue_auto.wal');

      try {
        // First app run: explicitly enabled key fallback resolves/persists key in companion file
        final storage1 = EncryptedFileJournalStorage(journalFile, allowKeyFileFallback: true);
        storage1.writeJournalSync('{"secret_test": "persisted_value"}');

        // Companion key file must exist when explicitly permitted
        final keyFile = File('${journalFile.path}.key');
        expect(keyFile.existsSync(), isTrue);

        // Second app run: brand new storage instance with fallback permitted
        final storage2 = EncryptedFileJournalStorage(journalFile, allowKeyFileFallback: true);
        final readBack = storage2.readJournalSync();
        expect(readBack, isNotNull);
        expect(readBack, contains('persisted_value'));
      } finally {
        if (tempDir.existsSync()) {
          tempDir.deleteSync(recursive: true);
        }
      }
    });

    test('EncryptedFileJournalStorage encrypts data, rejects tampered bytes, and survives app restarts', () async {
      final tempDir = await Directory.systemTemp.createTemp('encrypted_journal_test_');
      final encFile = File('${tempDir.path}/offline_queue.enc');

      try {
        final storage = EncryptedFileJournalStorage(encFile, secretKey: 'test_secret_key_123');
        final journal1 = OfflineSyncJournal(storage: storage);

        journal1.enqueueMutation(QueuedMutation(
          id: 'mut-enc-001',
          mutationType: 'SESSION_COMMIT',
          accountId: 'FAC-ENC-99',
          sessionId: 'SES-ENC-TEST',
          idempotencyKey: 'idemp-enc-001',
          payload: {
            'candidates': [
              {'student_id': 'STU-100', 'status': 'PRESENT_CONFIRMED'}
            ]
          },
          createdAt: DateTime.now(),
        ));

        expect(encFile.existsSync(), isTrue);
        final rawOnDisk = encFile.readAsStringSync();
        // Encrypted file on disk must NOT contain plaintext JSON substrings
        expect(rawOnDisk.contains('mut-enc-001'), isFalse);
        expect(rawOnDisk.contains('PRESENT_CONFIRMED'), isFalse);

        // 2. Recovery across app restart
        final storage2 = EncryptedFileJournalStorage(encFile, secretKey: 'test_secret_key_123');
        final journal2 = OfflineSyncJournal(storage: storage2);
        expect(journal2.queueLength, 1);
        final recovered = journal2.getPendingMutationsForAccount('FAC-ENC-99').first;
        expect(recovered.id, 'mut-enc-001');
        expect(recovered.sessionId, 'SES-ENC-TEST');

        // 3. Tampering detection
        final tamperedBytes = encFile.readAsBytesSync();
        tamperedBytes[tamperedBytes.length - 2] ^= 0xFF; // Flip bit in ciphertext
        encFile.writeAsBytesSync(tamperedBytes);

        final storage3 = EncryptedFileJournalStorage(encFile, secretKey: 'test_secret_key_123');
        final journal3 = OfflineSyncJournal(storage: storage3);
        // Tampered payload fails AES-GCM verification, preserves .corrupt.bak, sets storageError, and refuses overwrite
        expect(journal3.queueLength, 0);
        expect(journal3.isStorageAvailable, isFalse);
        expect(journal3.storageError, isNotNull);
        expect(File('${encFile.path}.corrupt.bak').existsSync(), isTrue);
      } finally {
        if (tempDir.existsSync()) {
          tempDir.deleteSync(recursive: true);
        }
      }
    });

    test('EncryptedFileJournalStorage migrates authentic legacy HMAC journal to AES-256-GCM and propagates write failures (NEW-52, NEW-53)', () {
      final tempDir = Directory.systemTemp.createTempSync('k2_legacy_journal_test_');
      try {
        final legacyFile = File('${tempDir.path}/legacy_journal.dat');
        const secretKey = 'test_legacy_migration_secret_key_32b';
        final legacyJson = jsonEncode([
          {
            'id': 'mut-legacy-01',
            'mutation_type': 'MANUAL_ATTENDANCE',
            'account_id': 'FAC-LEG-01',
            'session_id': 'SES-LEG-01',
            'idempotency_key': 'idemp-leg-01',
            'payload': {'student_id': 'STU-LEG', 'status': 'PRESENT_CONFIRMED'},
            'created_at': DateTime.now().toIso8601String(),
            'attempt_count': 0,
            'status': 'pending',
          }
        ]);
        final b64Payload = base64Encode(utf8.encode(legacyJson));
        final mac = Hmac(sha256, utf8.encode(secretKey)).convert(utf8.encode(b64Payload)).toString();
        legacyFile.writeAsStringSync('$mac:$b64Payload', flush: true);

        final migratedStorage = EncryptedFileJournalStorage(legacyFile, secretKey: secretKey);
        final migratedJournal = OfflineSyncJournal(storage: migratedStorage);

        expect(migratedJournal.isStorageAvailable, isTrue);
        expect(migratedJournal.queueLength, 1);
        expect(migratedJournal.getPendingMutationsForAccount('FAC-LEG-01').first.id, 'mut-legacy-01');
        expect(File('${legacyFile.path}.legacy.bak').existsSync(), isTrue);

        // Disk file should now be encrypted with K2G2 magic header
        final upgradedRaw = base64Decode(legacyFile.readAsStringSync().trim());
        expect(utf8.decode(upgradedRaw.sublist(0, 4)), 'K2G2');

        // NEW-53: Propagate write failure cleanly without returning true
        final failingJournal = OfflineSyncJournal(storage: _FailingWriteJournalStorage());
        final ok = failingJournal.enqueueMutation(QueuedMutation(
          id: 'mut-fail-write',
          mutationType: 'MANUAL_ATTENDANCE',
          accountId: 'FAC-ERR',
          sessionId: 'SES-ERR',
          idempotencyKey: 'idemp-err',
          payload: {},
          createdAt: DateTime.now(),
        ));
        expect(ok, isFalse);
        expect(failingJournal.isStorageAvailable, isFalse);
        expect(failingJournal.storageError, contains('STORAGE_WRITE_FAILED'));
        expect(failingJournal.queueLength, 0);
      } finally {
        if (tempDir.existsSync()) {
          tempDir.deleteSync(recursive: true);
        }
      }
    });

    test('Journal key cache changes only after durable key operations succeed', () async {
      final store = _RejectingHardwareStorage();
      final original = EncryptedFileJournalStorage.generateEphemeralSecureKey();
      final provider = SecureStorageJournalKeyProvider(storage: store, initialKey: original);
      await expectLater(provider.writeKey(EncryptedFileJournalStorage.generateEphemeralSecureKey()),
          throwsA(isA<SecureStorageUnavailableException>()));
      expect(provider.readKeySync(), original);
      await expectLater(provider.deleteKey(), throwsA(isA<SecureStorageUnavailableException>()));
      expect(provider.readKeySync(), original);
    });

    test('EncryptedFileJournalStorage with JournalKeyProvider isolates key from disk (NEW-19)', () async {
      final tempDir = Directory.systemTemp.createTempSync('k2_key_provider_test_');
      try {
        final journalFile = File('${tempDir.path}/secure_journal.dat');

        // Test in-memory provider implementation
        final mockProvider = _MockJournalKeyProvider();
        expect(() => EncryptedFileJournalStorage(journalFile, keyProvider: mockProvider),
            throwsA(isA<SecureStorageUnavailableException>()));
        await mockProvider.writeKey(EncryptedFileJournalStorage.generateEphemeralSecureKey());
        final storage1 = EncryptedFileJournalStorage(journalFile, keyProvider: mockProvider);
        final journal1 = OfflineSyncJournal(storage: storage1);

        journal1.enqueueMutation(QueuedMutation(
          id: 'mut-keystore-001',
          mutationType: 'SESSION_COMMIT',
          accountId: 'FAC-KEYSTORE-01',
          sessionId: 'SES-KEYSTORE-TEST',
          idempotencyKey: 'idemp-keystore-001',
          payload: {'secure': 'hardware_backed'},
          createdAt: DateTime.now(),
        ));

        // Companion .key file must NOT be created on disk when KeyProvider is used
        final companionKey = File('${journalFile.path}.key');
        expect(companionKey.existsSync(), isFalse, reason: 'Plaintext companion key was written to disk!');

        // Key was saved in provider
        expect(mockProvider.storedKey, isNotNull);
        expect(mockProvider.storedKey!.length, greaterThanOrEqualTo(32));

        // Restart recovery using the same KeyProvider
        final storage2 = EncryptedFileJournalStorage(journalFile, keyProvider: mockProvider);
        final journal2 = OfflineSyncJournal(storage: storage2);
        expect(journal2.queueLength, 1);
        final restored = journal2.getPendingMutationsForAccount('FAC-KEYSTORE-01').first;
        expect(restored.id, 'mut-keystore-001');
      } finally {
        if (tempDir.existsSync()) {
          tempDir.deleteSync(recursive: true);
        }
      }
    });
  });
}

class _RejectingHardwareStorage implements FlutterSecureStorage {
  @override
  dynamic noSuchMethod(Invocation invocation) => throw StateError('Hardware unavailable');
}

class _MockJournalKeyProvider implements JournalKeyProvider {
  String? storedKey;

  @override
  String? readKeySync() => storedKey;

  @override
  Future<String?> readKey() async => storedKey;

  @override
  Future<void> writeKey(String key) async {
    storedKey = key;
  }

  @override
  Future<void> deleteKey() async {
    storedKey = null;
  }
}

class _FailingWriteJournalStorage implements JournalStorage {
  @override
  String? readJournalSync() => null;

  @override
  void writeJournalSync(String data) {
    throw const FileSystemException('Simulated disk full failure');
  }

  @override
  void clearJournalSync() {}
}
