import 'dart:convert';
import 'dart:io';
import 'fixtures/memory_session_drafts.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:frs_teacher_app/core/ai/model_pack_manager.dart';
import 'package:frs_teacher_app/core/database/local_database_service.dart';
import 'package:frs_teacher_app/core/network/api_service.dart';
import 'package:frs_teacher_app/data/models/domain_contracts.dart';
import 'package:frs_teacher_app/logic/session_provider.dart';

class _InMemoryKeyProvider implements BiometricDbKeyProvider {
  String? _key;

  @override
  Future<String?> readKey() async => _key;

  @override
  Future<void> writeKey(String key) async {
    _key = key;
  }

  @override
  Future<void> deleteKey() async {
    _key = null;
  }
}

class _FailingSessionApiService extends FrsApiService {
  @override
  Future<String?> createSession({
    required String offeringId,
    required int plannedUnits,
    String? slotId,
    String? sessionDate,
    String? clientRequestId,
  }) async {
    throw Exception('Backend offline');
  }
}

void main() {
  group('SEC-05 & Mobile Fallback Remediations', () {
    test('Detects plaintext SQLite format 3 header accurately', () {
      final tmpDir = Directory.systemTemp.createTempSync('k2_db_sec_');
      try {
        final plainFile = File('${tmpDir.path}/plain.db')
          ..writeAsBytesSync([
            ...utf8.encode('SQLite format 3\x00'),
            0x10,
            0x00,
          ]);
        final encFile = File('${tmpDir.path}/cipher.db')
          ..writeAsBytesSync([0x89, 0x42, 0xFA, 0x19, 0xAA, 0x12, 0x33, 0x99, 1, 2, 3, 4, 5, 6, 7, 8, 9]);

        expect(LocalDatabaseService.isPlaintextSqliteFile(plainFile), isTrue);
        expect(LocalDatabaseService.isPlaintextSqliteFile(encFile), isFalse);
      } finally {
        tmpDir.deleteSync(recursive: true);
      }
    });

    test('Generates distinct high-entropy 256-bit database passphrases', () {
      final k1 = LocalDatabaseService.generateSecurePassphrase();
      final k2 = LocalDatabaseService.generateSecurePassphrase();
      expect(k1, isNot(equals(k2)));
      expect(base64Url.decode(k1).length, equals(32));
    });

    test('BiometricKeyProvider roundtrips key cleanly', () async {
      final provider = _InMemoryKeyProvider();
      expect(await provider.readKey(), isNull);
      final k = LocalDatabaseService.generateSecurePassphrase();
      await provider.writeKey(k);
      expect(await provider.readKey(), equals(k));
      await provider.deleteKey();
      expect(await provider.readKey(), isNull);
    });

    test('FB-08: Offline session creation stays pending draft instead of rosterFrozen', () async {
      final container = ProviderContainer(
        overrides: [
          sessionDraftStoreProvider.overrideWithValue(MemorySessionDrafts()),
          apiProvider.overrideWithValue(_FailingSessionApiService()..currentUserId = 'teacher'),
        ],
      );
      addTearDown(container.dispose);

      await container.read(sessionProvider.notifier).selectOffering({
        'id': 'OFF-CS401',
        'code': 'CS401',
      });

      final state = container.read(sessionProvider);
      expect(state.isServerRegistered, isFalse);
      expect(state.state, equals(SessionState.draft));
      expect(state.sessionId.startsWith('DRAFT-LOCAL-'), isTrue);
      expect(state.errorMessage, contains('Pending offline draft'));
    });

    test('FB-09: ModelPackManager installPack does not simulate fake progress for uninstalled packs', () async {
      final mgr = ModelPackManager();
      await mgr.uninstallPack('option_1');
      expect(
        () => mgr.installPack('option_1'),
        throwsA(isA<UnsupportedError>()),
      );
      // Restore default installed flag for test isolation
      mgr.packs.firstWhere((p) => p.id == 'option_1').isInstalled = true;
    });

    test('NEW-50: Local roster and vector queries enforce class_packs expiry and strict account isolation', () {
      final studentSpec = LocalDatabaseService.buildEnrolledStudentsQuerySpec(
        activeAccountId: 'fac-123',
        departmentCode: 'CSE',
      );
      final studentSql = studentSpec['sql'] as String;
      expect(studentSql, contains('JOIN class_packs cp ON s.pack_id = cp.id'));
      expect(studentSql, contains("julianday(cp.expires_at) > julianday('now')"));
      expect(studentSql, contains('cp.owner_account_id = ?'));
      expect(studentSql, contains('s.owner_account_id = ?'));
      expect(studentSql.contains('IS NULL OR'), isFalse);

      final vecSpec = LocalDatabaseService.buildVectorMatchQuerySpec(
        namespace: 'sface_128d_v1',
        packId: 'course-1',
        academicYear: '2026-2027',
        activeAccountId: 'fac-123',
      );
      final vecSql = vecSpec['sql'] as String;
      expect(vecSql, contains('JOIN class_packs cp ON s.pack_id = cp.id'));
      expect(vecSql, contains("julianday(cp.expires_at) > julianday('now')"));
      expect(vecSql, contains('cp.owner_account_id = ?'));
      expect(vecSql, contains('s.owner_account_id = ?'));
      expect(vecSql, contains('e.pack_id = s.pack_id'));
      expect(vecSql, contains('cp.embedding_namespace = e.namespace'));
      expect(vecSql, contains('s.pack_id = ?'));
      expect(vecSql.contains('IS NULL OR'), isFalse);
      expect(vecSpec['args'], equals(['sface_128d_v1', 'fac-123', 'fac-123', 'course-1', '2026-2027']));
    });
  });
}
