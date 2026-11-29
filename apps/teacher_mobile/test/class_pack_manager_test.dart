import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/core/network/api_service.dart';
import 'package:frs_teacher_app/core/storage/class_pack.dart';
import 'package:frs_teacher_app/core/storage/class_pack_manager.dart';

class MockClassPackApiService extends FrsApiService {
  MockClassPackApiService() : super(baseUrl: 'http://mock-test/api/v1');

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

  final Map<String, dynamic> mockPackPayload = {
    'pack_id': 'offering-test-001',
    'title': 'CSE — 2026-2027 · A',
    'department': 'CSE',
    'academic_year': '2026-2027',
    'section': 'A',
    'subject_code': 'CS301',
    'subject_name': 'Operating Systems',
    'schema_version': '1.0.0',
    'consent_version': 'DPDP_ACT_2023_V1',
    'integrity_hmac_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'expires_at': DateTime.now().add(const Duration(hours: 24)).toIso8601String(),
    'students': [
      {
        'student_id': 'stud-001',
        'roll_number': '23CSE01',
        'full_name': 'Aarav Sharma',
        'embeddings': [
          List.filled(128, 0.05),
        ],
      },
    ],
  };

  @override
  Future<List<Map<String, dynamic>>> getAssignedOfferings() async {
    return mockOfferings;
  }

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

  group('ClassPackManager Dynamic Loading Tests', () {
    test('fetchAssignedPacks populates packs from ApiService and parses attributes', () async {
      final manager = ClassPackManager();
      final mockApi = MockClassPackApiService();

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

    test('ClassDataPack.fromOffering sets correct title, subtitle and formatted size', () {
      final pack = ClassDataPack.fromOffering({
        'id': 'off-99',
        'department_code': 'CIVIL',
        'academic_year': '2026-2027',
        'section': 'B',
        'subject_code': 'CE201',
        'subject_name': 'Surveying I',
        'enrolled_count': 60,
      });

      expect(pack.title, 'CIVIL — 2026-2027 · B');
      expect(pack.subtitle, 'CE201: Surveying I');
      expect(pack.enrolledStudentCount, 60);
      expect(pack.formattedSize, isNotEmpty);
    });

    test('downloadClassPack rejects payload lacking valid 64-char HMAC signature', () async {
      final manager = ClassPackManager();
      final badApi = MockClassPackApiService();
      badApi.mockPackPayload['integrity_hmac_sha256'] = 'invalid-short-hmac';

      await manager.fetchAssignedPacks(badApi);

      expect(
        () => manager.downloadClassPack('offering-test-001', apiService: badApi),
        throwsA(isA<FormatException>()),
      );
    });

    test('downloadClassPack rejects expired class pack', () async {
      final manager = ClassPackManager();
      final expiredApi = MockClassPackApiService();
      expiredApi.mockPackPayload['integrity_hmac_sha256'] = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';
      expiredApi.mockPackPayload['expires_at'] = DateTime.now().subtract(const Duration(minutes: 5)).toIso8601String();

      await manager.fetchAssignedPacks(expiredApi);

      expect(
        () => manager.downloadClassPack('offering-test-001', apiService: expiredApi),
        throwsA(isA<StateError>()),
      );
    });
  });
}
