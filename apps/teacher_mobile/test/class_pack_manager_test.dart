import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter_test/flutter_test.dart';
import 'package:pointycastle/export.dart' as pc;
import 'package:frs_teacher_app/core/network/api_service.dart';
import 'package:frs_teacher_app/core/storage/class_pack_manager.dart';

class TestEcdsaFixture {
  late final pc.ECPrivateKey privateKey;
  late final String publicKeyB64;

  TestEcdsaFixture() {
    final domain = pc.ECDomainParameters('secp256r1');
    final secureRandom = pc.FortunaRandom();
    final seed = Uint8List.fromList(List.generate(32, (i) => (i * 17 + 5) & 0xFF));
    secureRandom.seed(pc.KeyParameter(seed));
    final keyGen = pc.ECKeyGenerator()
      ..init(pc.ParametersWithRandom(pc.ECKeyGeneratorParameters(domain), secureRandom));
    final pair = keyGen.generateKeyPair();
    privateKey = pair.privateKey;
    final pubKey = pair.publicKey;
    final pubBytes = pubKey.Q!.getEncoded(false);
    publicKeyB64 = base64Encode(pubBytes);
  }

  static Uint8List _bigIntTo32Bytes(BigInt number) {
    final out = Uint8List(32);
    var n = number;
    for (int i = 31; i >= 0; i--) {
      out[i] = (n & BigInt.from(0xFF)).toInt();
      n >>= 8;
    }
    return out;
  }

  Map<String, dynamic> signPack(Map<String, dynamic> rawPack) {
    final pack = Map<String, dynamic>.from(rawPack);
    final msgBytes = ClassPackSignatureVerifier.canonicalPackBytes(pack);
    final signer = pc.ECDSASigner(pc.SHA256Digest(), pc.Mac('SHA-256/HMAC'));
    signer.init(true, pc.PrivateKeyParameter<pc.ECPrivateKey>(privateKey));
    final sig = signer.generateSignature(msgBytes) as pc.ECSignature;

    final rawSig = Uint8List(64);
    rawSig.setRange(0, 32, _bigIntTo32Bytes(sig.r));
    rawSig.setRange(32, 64, _bigIntTo32Bytes(sig.s));

    pack['signature_algorithm'] = 'ECDSA-P256-SHA256';
    pack['signature'] = base64Encode(rawSig);
    return pack;
  }
}

class MockClassPackApiService extends FrsApiService {
  final TestEcdsaFixture ecdsaFixture;

  MockClassPackApiService(this.ecdsaFixture) : super(baseUrl: 'http://mock-test/api/v1');

  final List<Map<String, dynamic>> mockOfferings = [
    {
      'id': 'offering-test-001',
      'subject_code': 'CS301',
      'subject_name': 'Operating Systems',
      'department_code': 'CSE',
      'academic_year': '2026-2027',
      'section': 'A',
      'enrolled_count': 42,
    },
  ];

  Map<String, dynamic> buildUnsignedPack({
    DateTime? issuedAt,
    DateTime? expiresAt,
    String facultyId = 'fac-001',
  }) {
    final now = issuedAt ?? DateTime.now().toUtc();
    final exp = expiresAt ?? now.add(const Duration(hours: 24));
    return {
      'pack_id': 'offering-test-001',
      'offering_id': 'offering-test-001',
      'faculty_id': facultyId,
      'title': 'CSE — 2026-2027 · A',
      'department': 'CSE',
      'academic_year': '2026-2027',
      'section': 'A',
      'subject_code': 'CS301',
      'subject_name': 'Operating Systems',
      'schema_version': '1.0.0',
      'model_artifact_id': 'face_recognition_sface_2021dec',
      'embedding_namespace': 'sface_128d_v1',
      'consent_version': 'DPDP_ACT_2023_V1',
      'issued_at': now.toIso8601String(),
      'expires_at': exp.toIso8601String(),
      'students': [
        {
          'student_id': 'stud-001',
          'roll_number': '23CSE01',
          'full_name': 'Aarav Sharma',
          'embeddings': {
            'sface_128d_v1': List.filled(128, 0.05),
          },
        },
      ],
    };
  }

  late Map<String, dynamic> mockPackPayload = ecdsaFixture.signPack(buildUnsignedPack());

  @override
  Future<List<Map<String, dynamic>>> getAssignedOfferings() async => mockOfferings;

  @override
  Future<Map<String, dynamic>> getClassPack(String offeringId) async {
    if (offeringId == 'offering-test-001') {
      return mockPackPayload;
    }
    throw Exception('Offering $offeringId not found');
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('ClassPackManager Dynamic Loading & ECDSA P-256 Verification (NEW-32, NEW-33)', () {
    late TestEcdsaFixture fixture;

    setUp(() {
      fixture = TestEcdsaFixture();
    });

    test('fetchAssignedPacks populates packs from ApiService and parses attributes', () async {
      final manager = ClassPackManager();
      manager.configureSignatureVerifier(
        ClassPackSignatureVerifier(trustedPublicKeyB64: fixture.publicKeyB64),
      );
      final mockApi = MockClassPackApiService(fixture);

      await manager.fetchAssignedPacks(mockApi);

      expect(manager.packs.length, 1);
      final pack = manager.packs.first;
      expect(pack.id, 'offering-test-001');
      expect(pack.subjectCode, 'CS301');
      expect(pack.department, 'CSE');
      expect(pack.enrolledStudentCount, 42);
      expect(pack.isDownloaded, false);
      expect(manager.isLoading, false);
      expect(manager.error, isNull);
    });

    test('validatePackPayload accepts authentic canonical ECDSA P-256 signed pack', () {
      final manager = ClassPackManager();
      manager.configureSignatureVerifier(
        ClassPackSignatureVerifier(trustedPublicKeyB64: fixture.publicKeyB64),
      );
      final mockApi = MockClassPackApiService(fixture);

      // Should not throw
      manager.validatePackPayload(
        'offering-test-001',
        mockApi.mockPackPayload,
        expectedFacultyId: 'fac-001',
      );
    });

    test('rejects tampered metadata or invalid ECDSA signature', () async {
      final manager = ClassPackManager();
      manager.configureSignatureVerifier(
        ClassPackSignatureVerifier(trustedPublicKeyB64: fixture.publicKeyB64),
      );
      final badApi = MockClassPackApiService(fixture);
      // Tamper with department after signing
      badApi.mockPackPayload['department'] = 'ECE';

      await manager.fetchAssignedPacks(badApi);
      expect(
        () => manager.downloadClassPack('offering-test-001', apiService: badApi),
        throwsA(isA<FormatException>()),
      );
    });

    test('rejects missing, malformed, and expired expires_at (NEW-33)', () async {
      final manager = ClassPackManager();
      manager.configureSignatureVerifier(
        ClassPackSignatureVerifier(trustedPublicKeyB64: fixture.publicKeyB64),
      );

      // 1. Expired timestamp
      final expiredApi = MockClassPackApiService(fixture);
      expiredApi.mockPackPayload = fixture.signPack(
        expiredApi.buildUnsignedPack(
          issuedAt: DateTime.now().toUtc().subtract(const Duration(hours: 25)),
          expiresAt: DateTime.now().toUtc().subtract(const Duration(minutes: 5)),
        ),
      );
      await manager.fetchAssignedPacks(expiredApi);
      expect(
        () => manager.downloadClassPack('offering-test-001', apiService: expiredApi),
        throwsA(isA<StateError>()),
      );

      // 2. Malformed expires_at
      final malformedApi = MockClassPackApiService(fixture);
      final rawMalformed = malformedApi.buildUnsignedPack();
      rawMalformed['expires_at'] = 'not-a-valid-date';
      malformedApi.mockPackPayload = fixture.signPack(rawMalformed);
      await manager.fetchAssignedPacks(malformedApi);
      expect(
        () => manager.downloadClassPack('offering-test-001', apiService: malformedApi),
        throwsA(isA<FormatException>()),
      );

      // 3. Missing expires_at
      final missingExpApi = MockClassPackApiService(fixture);
      final rawMissing = missingExpApi.buildUnsignedPack()..remove('expires_at');
      missingExpApi.mockPackPayload = fixture.signPack(rawMissing);
      await manager.fetchAssignedPacks(missingExpApi);
      expect(
        () => manager.downloadClassPack('offering-test-001', apiService: missingExpApi),
        throwsA(isA<FormatException>()),
      );
    });

    test('rejects pack bound to a different faculty account', () {
      final manager = ClassPackManager();
      manager.configureSignatureVerifier(
        ClassPackSignatureVerifier(trustedPublicKeyB64: fixture.publicKeyB64),
      );
      final mockApi = MockClassPackApiService(fixture);
      expect(
        () => manager.validatePackPayload(
          'offering-test-001',
          mockApi.mockPackPayload,
          expectedFacultyId: 'fac-999',
        ),
        throwsA(isA<StateError>()),
      );
    });
  });
}
