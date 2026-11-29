/// Offline Class Database Pack Specification for K² FRS.
/// Represents a scoped, authorized class database containing
/// student identity metadata, portrait thumbnails, and approved biometric embeddings.
class ClassDataPack {
  final String id;
  final String department;
  final String academicYear;
  final String section;
  final String subjectCode;
  final String subjectName;
  final int enrolledStudentCount;
  final int embeddingsCount;
  final int sizeBytes;
  final DateTime? expiresAt;
  final bool isBundled;
  final String? assetPath;
  bool isDownloaded;
  DateTime? downloadedAt;

  ClassDataPack({
    required this.id,
    required this.department,
    required this.academicYear,
    required this.section,
    required this.subjectCode,
    required this.subjectName,
    required this.enrolledStudentCount,
    required this.embeddingsCount,
    required this.sizeBytes,
    this.expiresAt,
    this.isBundled = false,
    this.assetPath,
    this.isDownloaded = false,
    this.downloadedAt,
  });

  factory ClassDataPack.fromOffering(Map<String, dynamic> json) {
    final offeringId = json['id'] as String? ?? '';
    final dept = json['department_code'] as String? ?? json['department'] as String? ?? 'General';
    final year = json['academic_year'] as String? ?? 'Current';
    final section = json['section'] as String? ?? 'A';
    final subjectCode = json['subject_code'] as String? ?? '';
    final subjectName = json['subject_name'] as String? ?? '';
    final count = json['enrolled_count'] as int? ?? json['enrolled_student_count'] as int? ?? 0;

    return ClassDataPack(
      id: offeringId,
      department: dept,
      academicYear: year,
      section: section,
      subjectCode: subjectCode,
      subjectName: subjectName,
      enrolledStudentCount: count,
      embeddingsCount: json['embeddings_count'] as int? ?? count,
      sizeBytes: json['size_bytes'] as int? ?? (count * 1250),
      expiresAt: json['expires_at'] != null ? DateTime.tryParse(json['expires_at'] as String) : null,
      isBundled: false,
      assetPath: null,
      isDownloaded: false,
    );
  }

  factory ClassDataPack.fromLocalDbRow(Map<String, dynamic> row) {
    return ClassDataPack(
      id: row['id'] as String? ?? '',
      department: row['department'] as String? ?? '',
      academicYear: row['academic_year'] as String? ?? '',
      section: row['section'] as String? ?? '',
      subjectCode: row['subject_code'] as String? ?? '',
      subjectName: row['subject_name'] as String? ?? '',
      enrolledStudentCount: row['enrolled_student_count'] as int? ?? 0,
      embeddingsCount: row['embeddings_count'] as int? ?? 0,
      sizeBytes: row['size_bytes'] as int? ?? 50000,
      expiresAt: row['expires_at'] != null ? DateTime.tryParse(row['expires_at'] as String) : null,
      isBundled: false,
      assetPath: null,
      isDownloaded: (row['is_downloaded'] as int? ?? 0) == 1,
      downloadedAt: row['downloaded_at'] != null ? DateTime.tryParse(row['downloaded_at'] as String) : null,
    );
  }

  String get title => '$department — $academicYear · $section';
  String get subtitle => '$subjectCode: $subjectName';

  String get formattedSize {
    if (sizeBytes < 1024 * 1024) {
      return '${(sizeBytes / 1024).toStringAsFixed(1)} KB';
    }
    return '${(sizeBytes / (1024 * 1024)).toStringAsFixed(1)} MB';
  }

  /// Reference catalog for preview/offline fallback testing only.
  /// Never used as synthetic production fallback.
  static List<ClassDataPack> get sampleAuthorizedPacks => [
    ClassDataPack(
      id: 'pack_civil_first_year',
      department: 'CIVIL',
      academicYear: 'First Year',
      section: 'Class of 2030',
      subjectCode: 'CE101',
      subjectName: 'Engineering Mechanics & Surveying',
      enrolledStudentCount: 39,
      embeddingsCount: 156,
      sizeBytes: 486190,
      isDownloaded: false,
      isBundled: false,
      assetPath: null,
    ),
    ClassDataPack(
      id: 'pack_cse_final_year',
      department: 'CSE',
      academicYear: 'Final Year',
      section: 'Class of 2026',
      subjectCode: 'CS401',
      subjectName: 'Distributed Cloud Architectures & AI',
      enrolledStudentCount: 4,
      embeddingsCount: 16,
      sizeBytes: 52077,
      isDownloaded: false,
      isBundled: false,
      assetPath: null,
    ),
    ClassDataPack(
      id: 'pack_csd_third_year',
      department: 'CSD',
      academicYear: 'Third Year',
      section: 'Class of 2027',
      subjectCode: 'CD301',
      subjectName: 'Statistical Learning & Data Engineering',
      enrolledStudentCount: 2,
      embeddingsCount: 8,
      sizeBytes: 26192,
      isDownloaded: false,
      isBundled: false,
      assetPath: null,
    ),
    ClassDataPack(
      id: 'pack_civil_final_year',
      department: 'CIVIL',
      academicYear: 'Final Year',
      section: 'Class of 2026',
      subjectCode: 'CE401',
      subjectName: 'Structural Analysis & Geotechnics',
      enrolledStudentCount: 2,
      embeddingsCount: 8,
      sizeBytes: 24195,
      isDownloaded: false,
      isBundled: false,
      assetPath: null,
    ),
    ClassDataPack(
      id: 'pack_mech_final_year',
      department: 'MECH',
      academicYear: 'Final Year',
      section: 'Class of 2026',
      subjectCode: 'ME401',
      subjectName: 'Thermal Systems & CAD/CAM',
      enrolledStudentCount: 2,
      embeddingsCount: 8,
      sizeBytes: 24996,
      isDownloaded: false,
      isBundled: false,
      assetPath: null,
    ),
  ];
}
