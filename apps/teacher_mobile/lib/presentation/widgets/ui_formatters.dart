import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Forces ASCII letters in text fields (such as student roll numbers) to uppercase
/// without recreating controllers or disrupting the cursor/composing range.
class UpperCaseTextInputFormatter extends TextInputFormatter {
  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    if (newValue.composing.isValid && !newValue.composing.isCollapsed) {
      return newValue;
    }
    final units = newValue.text.codeUnits;
    var changed = false;
    final converted = List<int>.generate(units.length, (i) {
      final c = units[i];
      if (c >= 0x61 && c <= 0x7A) {
        changed = true;
        return c - 32;
      }
      return c;
    });
    if (!changed) return newValue;
    return newValue.copyWith(text: String.fromCharCodes(converted));
  }
}

/// Human-readable formatting helpers so internal enums, UUIDs, and ISO strings
/// never leak raw into user-facing UI.
String formatRoleLabel(String? role) {
  switch ((role ?? '').trim().toUpperCase()) {
    case 'FACULTY':
      return 'Faculty';
    case 'SUB_ADMIN':
      return 'Dept Coordinator';
    case 'ADMIN':
      return 'Department Admin';
    case 'SUPER_ADMIN':
      return 'Principal / Super Admin';
    case 'DEVELOPER':
      return 'Developer';
    case 'STUDENT':
      return 'Student';
    default:
      final clean = (role ?? '').trim();
      return clean.isEmpty ? 'User' : formatStatusLabel(clean);
  }
}

String formatStatusLabel(String? raw) {
  final val = (raw ?? '').trim();
  if (val.isEmpty) return '-';
  switch (val.toUpperCase()) {
    case 'CLERK_ACTIVE':
      return 'Active';
    case 'INVITED':
      return 'Invited';
    case 'PENDING_CLERK_SIGNIN':
      return 'Pending Sign-In';
    case 'DIRECTORY_ONLY':
      return 'Local Only';
    case 'PENDING_REVIEW':
      return 'Pending Review';
    case 'SUBSTITUTE_DUTY':
      return 'Substitute';
    case 'SUBSTITUTED_OUT':
      return 'Substituted';
    case 'USER_STATUS_CHANGED':
      return 'Account Updated';
    case 'ATTENDANCE_COMMITTED':
      return 'Attendance Committed';
    case 'ATTENDANCE_CORRECTED':
      return 'Attendance Corrected';
  }
  return val
      .replaceAll('_', ' ')
      .toLowerCase()
      .split(RegExp(r'\s+'))
      .where((w) => w.isNotEmpty)
      .map((w) => '${w[0].toUpperCase()}${w.substring(1)}')
      .join(' ');
}

String formatTimestampShort(String? iso) {
  if (iso == null || iso.trim().isEmpty) return '';
  final dt = DateTime.tryParse(iso.trim())?.toLocal();
  if (dt == null) return iso.trim();
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  final d = dt.day.toString().padLeft(2, '0');
  final m = months[dt.month - 1];
  final hh = dt.hour.toString().padLeft(2, '0');
  final mm = dt.minute.toString().padLeft(2, '0');
  return '$d $m ${dt.year}, $hh:$mm';
}

class StatusPill extends StatelessWidget {
  final String label;
  final Color color;

  const StatusPill({super.key, required this.label, required this.color});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: color.withValues(alpha: 0.25)),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w600,
          color: color,
        ),
      ),
    );
  }
}
