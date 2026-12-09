import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/core/utils/kucet_roll_parser.dart';

void main() {
  test('KucetRollParser parses all 7 branch codes for regular students', () {
    final cases = <String, (String dept, String batch, String label)>{
      '24567T0901': ('CSE', '2024-2028', 'Third Year'),
      '24567T1501': ('ECE', '2024-2028', 'Third Year'),
      '24567T1201': ('EEE', '2024-2028', 'Third Year'),
      '24567T0301': ('MECH', '2024-2028', 'Third Year'),
      '24567T1801': ('IT', '2024-2028', 'Third Year'),
      '24567T0001': ('CIVIL', '2024-2028', 'Third Year'),
      '24567T3001': ('CSD', '2024-2028', 'Third Year'),
      '26567T0003': ('CIVIL', '2026-2030', 'First Year'),
      '25567T0905': ('CSE', '2025-2029', 'Second Year'),
      '23567T1510': ('ECE', '2023-2027', 'Final Year'),
    };

    for (final entry in cases.entries) {
      final parsed = KucetRollParser.parse(entry.key);
      expect(parsed, isNotNull, reason: 'Failed for ${entry.key}');
      expect(parsed!.departmentCode, entry.value.$1, reason: entry.key);
      expect(parsed.batchRange, entry.value.$2, reason: entry.key);
      expect(parsed.yearFilterLabel, entry.value.$3, reason: entry.key);
      expect(parsed.isLateral, isFalse, reason: entry.key);
    }
  });

  test('KucetRollParser maps lateral entry rolls (ending with L, no T) to prior regular cohort', () {
    // 255673069L: joined 2025 (2025-2028) into 2024-2028 Third Year CSD cohort
    final lat3 = KucetRollParser.parse('255673069L');
    expect(lat3, isNotNull);
    expect(lat3!.isLateral, isTrue);
    expect(lat3.departmentCode, 'CSD');
    expect(lat3.cohortAdmissionYear, 2024);
    expect(lat3.cohortGraduationYear, 2028);
    expect(lat3.batchRange, '2024-2028');
    expect(lat3.yearFilterLabel, 'Third Year');
    expect(lat3.degreeWindow, '2025-2028');

    // 245670969L: joined 2024 (2024-2027) into 2023-2027 Final Year CSE cohort
    final lat4 = KucetRollParser.parse('245670969L');
    expect(lat4, isNotNull);
    expect(lat4!.isLateral, isTrue);
    expect(lat4.departmentCode, 'CSE');
    expect(lat4.batchRange, '2023-2027');
    expect(lat4.yearFilterLabel, 'Final Year');
    expect(lat4.degreeWindow, '2024-2027');

    // 265671512L: joined 2026 (2026-2029) into 2025-2029 Second Year ECE cohort
    final lat2 = KucetRollParser.parse('265671512L');
    expect(lat2, isNotNull);
    expect(lat2!.isLateral, isTrue);
    expect(lat2.departmentCode, 'ECE');
    expect(lat2.batchRange, '2025-2029');
    expect(lat2.yearFilterLabel, 'Second Year');
    expect(lat2.degreeWindow, '2026-2029');
  });
}
