import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/core/security/sync_e2ee.dart';

void main() {
  group('SyncE2ee ECDH-P256 + HKDF-SHA256 + AES-256-GCM', () {
    test('roundtrips sealed student payload and keeps sensitive fields unreadable on wire', () {
      final serverPair = SyncE2ee.generateEphemeralKeyPair();
      final serverPointB64 = SyncE2ee.encodePublicPointB64(serverPair.publicKey);
      const aad = 'sync-push:teacher-001';

      final envelope = SyncE2ee.encryptEnvelope(
        keyId: 'k12345678',
        serverPointB64: serverPointB64,
        payload: {
          'operations': [
            {
              'op_id': 'op-1',
              'action': 'UPSERT',
              'roll_number': 'ROLL0001',
              'full_name': 'Confidential Student',
            }
          ]
        },
        aad: aad,
      );

      final wireJson = jsonEncode(envelope);
      expect(wireJson.contains('ROLL0001'), isFalse);
      expect(wireJson.contains('Confidential Student'), isFalse);

      final decrypted = SyncE2ee.decryptEnvelope(
        clientPrivateKey: serverPair.privateKey,
        envelope: envelope,
        expectedAad: aad,
      );
      final ops = decrypted['operations'] as List;
      expect(ops.length, equals(1));
      expect((ops.first as Map)['roll_number'], equals('ROLL0001'));
    });

    test('fails closed on tampered ciphertext or mismatched AAD', () {
      final serverPair = SyncE2ee.generateEphemeralKeyPair();
      final serverPointB64 = SyncE2ee.encodePublicPointB64(serverPair.publicKey);
      final envelope = SyncE2ee.encryptEnvelope(
        keyId: 'k12345678',
        serverPointB64: serverPointB64,
        payload: {'secret': 'student_data'},
        aad: 'sync-push:teacher-001',
      );

      expect(
        () => SyncE2ee.decryptEnvelope(
          clientPrivateKey: serverPair.privateKey,
          envelope: envelope,
          expectedAad: 'sync-push:attacker',
        ),
        throwsFormatException,
      );

      final ct = base64Decode(envelope['ciphertext_b64']!);
      ct[0] ^= 0xFF;
      final tampered = Map<String, dynamic>.from(envelope)
        ..['ciphertext_b64'] = base64Encode(ct);

      expect(
        () => SyncE2ee.decryptEnvelope(
          clientPrivateKey: serverPair.privateKey,
          envelope: tampered,
          expectedAad: 'sync-push:teacher-001',
        ),
        throwsException,
      );
    });
  });
}
