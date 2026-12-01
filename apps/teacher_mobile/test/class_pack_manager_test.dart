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
  Future<Map<String, dynamic>> getClassPack(String offeringId, {String? embeddingNamespace}) async {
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
        () => manager.downloadClassPack(
          'offering-test-001',
          apiService: badApi,
          expectedFacultyId: 'fac-001',
          expectedModelArtifactId: 'face_recognition_sface_2021dec',
        ),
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
        () => manager.downloadClassPack(
          'offering-test-001',
          apiService: expiredApi,
          expectedFacultyId: 'fac-001',
          expectedModelArtifactId: 'face_recognition_sface_2021dec',
        ),
        throwsA(isA<StateError>()),
      );

      // 2. Malformed expires_at
      final malformedApi = MockClassPackApiService(fixture);
      final rawMalformed = malformedApi.buildUnsignedPack();
      rawMalformed['expires_at'] = 'not-a-valid-date';
      malformedApi.mockPackPayload = fixture.signPack(rawMalformed);
      await manager.fetchAssignedPacks(malformedApi);
      expect(
        () => manager.downloadClassPack(
          'offering-test-001',
          apiService: malformedApi,
          expectedFacultyId: 'fac-001',
          expectedModelArtifactId: 'face_recognition_sface_2021dec',
        ),
        throwsA(isA<FormatException>()),
      );

      // 3. Missing expires_at
      final missingExpApi = MockClassPackApiService(fixture);
      final rawMissing = missingExpApi.buildUnsignedPack()..remove('expires_at');
      missingExpApi.mockPackPayload = fixture.signPack(rawMissing);
      await manager.fetchAssignedPacks(missingExpApi);
      expect(
        () => manager.downloadClassPack(
          'offering-test-001',
          apiService: missingExpApi,
          expectedFacultyId: 'fac-001',
          expectedModelArtifactId: 'face_recognition_sface_2021dec',
        ),
        throwsA(isA<FormatException>()),
      );
    });

    test('rejects pack with missing/mismatched faculty or model bindings (NEW-48)', () async {
      final manager = ClassPackManager();
      manager.configureSignatureVerifier(
        ClassPackSignatureVerifier(trustedPublicKeyB64: fixture.publicKeyB64),
      );
      final mockApi = MockClassPackApiService(fixture);
      await manager.fetchAssignedPacks(mockApi);

      // Missing expectedFacultyId during network download -> must throw StateError
      await expectLater(
        manager.downloadClassPack(
          'offering-test-001',
          apiService: mockApi,
          expectedModelArtifactId: 'face_recognition_sface_2021dec',
        ),
        throwsA(isA<StateError>()),
      );

      // Missing expectedModelArtifactId during network download -> must throw StateError
      await expectLater(
        manager.downloadClassPack(
          'offering-test-001',
          apiService: mockApi,
          expectedFacultyId: 'fac-001',
        ),
        throwsA(isA<StateError>()),
      );

      // Mismatched faculty_id
      expect(
        () => manager.validatePackPayload(
          'offering-test-001',
          mockApi.mockPackPayload,
          expectedFacultyId: 'fac-other-user',
          expectedModelArtifactId: 'face_recognition_sface_2021dec',
          requireAccountAndModelBinding: true,
        ),
        throwsA(isA<StateError>()),
      );

      // Mismatched model_artifact_id
      expect(
        () => manager.validatePackPayload(
          'offering-test-001',
          mockApi.mockPackPayload,
          expectedFacultyId: 'fac-001',
          expectedModelArtifactId: 'other_model_v9',
          requireAccountAndModelBinding: true,
        ),
        throwsA(isA<StateError>()),
      );
    });

    test('verifies real Python-signed ECDSA P-256 canonical class pack with Unicode & floats (NEW-62)', () {
      const pythonPubKeyB64 =
          'BEjT9T753ZV/1j4Yd87efTPzkUm8kpYgcia/D1t7HzcudOe4t0hyvaBMEx3dRnoxJ6hzrMySt8jvquTBJcLtxwY=';
      final pythonSignedPack = <String, dynamic>{
        'schema_version': '1.0.0',
        'pack_id': 'offering-cross-lang-01',
        'offering_id': 'offering-cross-lang-01',
        'faculty_id': 'fac-cross-01',
        'title': 'B.Tech CSE — Sri Krishna CS301',
        'department': 'CSE',
        'academic_year': '2026-2027',
        'section': 'Section A',
        'subject_code': 'CS301',
        'subject_name': 'Systems — Lab',
        'enrolled_student_count': 1,
        'embeddings_count': 1,
        'size_bytes': 512,
        'model_artifact_id': 'face_recognition_sface_2021dec',
        'model_artifact_hash': '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79',
        'embedding_namespace': 'sface_128d_v1',
        'consent_version': 'DPDP_ACT_2023_V1',
        'issued_at': '2026-11-30T00:00:00+00:00',
        'expires_at': '2099-11-30T00:00:00+00:00',
        'students': [
          {
            'student_id': 's-unicode',
            'roll_number': '23CSE99',
            'full_name': 'Śrī Kṛṣṇa Rāo',
            'department': 'CSE',
            'academic_year': '2026-2027',
            'section': 'A',
            'biometric_consent_active': true,
            'profile_version': 2,
            'portrait_base64': '',
            'embeddings': {
              'sface_128d_v1': [1.0, 0.5, 0.123456, 0.0005],
            },
          },
        ],
        'signature_algorithm': 'ECDSA-P256-SHA256',
        'signature': 'nDVFNqLn/+qfzxBqi3WX8SnxzF2lZoimTdd24mOJqmJf3OIiKHLKIFxgSkBBOT6rRayTTSNOf6mT2lVKr+3GeA==',
      };

      final verifier = ClassPackSignatureVerifier(trustedPublicKeyB64: pythonPubKeyB64);
      expect(verifier.verify(pythonSignedPack), isTrue);

      final manager = ClassPackManager()..configureSignatureVerifier(verifier);
      manager.validatePackPayload(
        'offering-cross-lang-01',
        pythonSignedPack,
        expectedFacultyId: 'fac-cross-01',
        expectedModelArtifactId: 'face_recognition_sface_2021dec',
        requireAccountAndModelBinding: true,
      );

      // Mutating a Unicode name invalidates signature
      final tampered = Map<String, dynamic>.from(pythonSignedPack);
      tampered['students'] = [
        Map<String, dynamic>.from((pythonSignedPack['students'] as List).first as Map)
          ..['full_name'] = 'Sri Krishna Rao',
      ];
      expect(verifier.verify(tampered), isFalse);
    });
  });
}
