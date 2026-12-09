class KucetRollInfo {
  final int cohortAdmissionYear;
  final int cohortGraduationYear;
  final String batchRange;
  final String yearFilterLabel;
  final String numericYearCode;
  final String? departmentCode;
  final bool isLateral;
  final String? degreeWindow;

  const KucetRollInfo({
    required this.cohortAdmissionYear,
    required this.cohortGraduationYear,
    required this.batchRange,
    required this.yearFilterLabel,
    required this.numericYearCode,
    this.departmentCode,
    this.isLateral = false,
    this.degreeWindow,
  });
}

class KucetRollParser {
  static const Map<String, String> branchCodeToDept = {
    '00': 'CIVIL',
    '03': 'MECH',
    '09': 'CSE',
    '12': 'EEE',
    '15': 'ECE',
    '18': 'IT',
    '30': 'CSD',
  };

  static final RegExp _lateralFullRegex = RegExp(r'^(\d{2})567(\d{2})[A-Z0-9]{2,}L$');
  static final RegExp _regularFullRegex = RegExp(r'^(\d{2})567T(\d{2})[A-Z0-9]{2,}$');
  static final RegExp _regularBranchOnlyRegex = RegExp(r'^(\d{2})567T(\d{2})$');

  static KucetRollInfo? parse(String rawRoll) {
    final roll = rawRoll.trim().toUpperCase();
    if (roll.length < 4) return null;

    // 1. Lateral entry: <YY>567<DD><RR>L (joins 2nd year -> cohort admission is YY - 1)
    final latMatch = _lateralFullRegex.firstMatch(roll);
    if (latMatch != null) {
      final entryYear = 2000 + int.parse(latMatch.group(1)!);
      final deptCode = branchCodeToDept[latMatch.group(2)!];
      final cohortAdm = entryYear - 1;
      final cohortGrad = entryYear + 3;
      return _buildInfo(
        cohortAdm: cohortAdm,
        cohortGrad: cohortGrad,
        deptCode: deptCode,
        isLateral: true,
        degreeWindow: '$entryYear-$cohortGrad',
      );
    }

    // 2. Regular entry: <YY>567T<DD><RR>
    final regMatch = _regularFullRegex.firstMatch(roll) ?? _regularBranchOnlyRegex.firstMatch(roll);
    if (regMatch != null) {
      final admYear = 2000 + int.parse(regMatch.group(1)!);
      final deptCode = branchCodeToDept[regMatch.group(2)!];
      return _buildInfo(
        cohortAdm: admYear,
        cohortGrad: admYear + 4,
        deptCode: deptCode,
        isLateral: false,
      );
    }

    // 3. Partial prefix fallback (without trailing 'L')
    if (!roll.endsWith('L')) {
      if (roll.startsWith('2656')) {
        return _buildInfo(cohortAdm: 2026, cohortGrad: 2030);
      }
      if (roll.startsWith('2556') || roll.startsWith('2565')) {
        return _buildInfo(cohortAdm: 2025, cohortGrad: 2029);
      }
      if (roll.startsWith('2456')) {
        return _buildInfo(cohortAdm: 2024, cohortGrad: 2028);
      }
      if (roll.startsWith('2356')) {
        return _buildInfo(cohortAdm: 2023, cohortGrad: 2027);
      }
    }
    return null;
  }

  static KucetRollInfo _buildInfo({
    required int cohortAdm,
    required int cohortGrad,
    String? deptCode,
    bool isLateral = false,
    String? degreeWindow,
  }) {
    final batchRange = '$cohortAdm-$cohortGrad';
    final (String filterLabel, String numCode) = switch (cohortAdm) {
      >= 2026 => ('First Year', '1'),
      2025 => ('Second Year', '2'),
      2024 => ('Third Year', '3'),
      _ => ('Final Year', '4'),
    };
    return KucetRollInfo(
      cohortAdmissionYear: cohortAdm,
      cohortGraduationYear: cohortGrad,
      batchRange: batchRange,
      yearFilterLabel: filterLabel,
      numericYearCode: numCode,
      departmentCode: deptCode,
      isLateral: isLateral,
      degreeWindow: degreeWindow ?? batchRange,
    );
  }
}
