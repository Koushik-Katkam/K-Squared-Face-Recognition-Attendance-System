import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/auth_provider.dart';
import '../../../logic/session_provider.dart';
import '../student_enrollment_screen.dart';
import '../../widgets/ui_formatters.dart';

/// Dedicated Student Mobile Portal (Firebase Sign-In / Sign-Up -> PostgreSQL Student Dossier).
class StudentPortalScreen extends ConsumerStatefulWidget {
  const StudentPortalScreen({super.key});

  @override
  ConsumerState<StudentPortalScreen> createState() => _StudentPortalScreenState();
}

class _StudentPortalScreenState extends ConsumerState<StudentPortalScreen> {
  bool _loading = true;
  String? _error;
  Map<String, dynamic>? _profile;
  List<Map<String, dynamic>> _attendance = [];
  Map<String, dynamic>? _consent;
  List<Map<String, dynamic>> _appeals = [];

  @override
  void initState() {
    super.initState();
    _loadDossier();
  }

  Future<void> _loadDossier() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final api = ref.read(apiProvider);
    try {
      final results = await Future.wait([
        api.getStudentMe(),
        api.getStudentAttendance(),
        api.getStudentConsent(),
        api.getStudentAppeals(),
      ]);
      if (mounted) {
        setState(() {
          _profile = results[0] as Map<String, dynamic>;
          _attendance = results[1] as List<Map<String, dynamic>>;
          _consent = results[2] as Map<String, dynamic>;
          _appeals = results[3] as List<Map<String, dynamic>>;
          _loading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = e.toString().replaceFirst('Exception: ', '');
          _loading = false;
        });
      }
    }
  }

  Future<void> _openAppealDialog() async {
    final sessionCtrl = TextEditingController();
    final reasonCtrl = TextEditingController();
    await showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Submit Attendance Appeal'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: sessionCtrl,
              decoration: const InputDecoration(labelText: 'Session ID', border: OutlineInputBorder()),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: reasonCtrl,
              maxLines: 3,
              decoration: const InputDecoration(labelText: 'Reason / Evidence Notes', border: OutlineInputBorder()),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          ElevatedButton(
            onPressed: () async {
              if (sessionCtrl.text.trim().isEmpty || reasonCtrl.text.trim().isEmpty) return;
              try {
                await ref.read(apiProvider).submitStudentAppeal(
                  sessionId: sessionCtrl.text.trim(),
                  reason: reasonCtrl.text.trim(),
                );
                if (ctx.mounted) Navigator.pop(ctx);
                await _loadDossier();
              } catch (e) {
                if (mounted) {
                  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed));
                }
              }
            },
            style: ElevatedButton.styleFrom(backgroundColor: AppTheme.primaryNavy, foregroundColor: Colors.white),
            child: const Text('Submit'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authProvider);
    final hasConsent = _consent?['granted'] == true;

    return Scaffold(
      backgroundColor: AppTheme.backgroundLight,
      appBar: AppBar(
        backgroundColor: AppTheme.primaryNavy,
        foregroundColor: Colors.white,
        title: const Text('Student Portal', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
        actions: [
          IconButton(icon: const Icon(Icons.refresh), onPressed: _loadDossier),
          IconButton(icon: const Icon(Icons.logout), onPressed: () => ref.read(authProvider.notifier).logout()),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(_error!, textAlign: TextAlign.center, style: const TextStyle(color: AppTheme.errorRed)),
                        const SizedBox(height: 12),
                        ElevatedButton(onPressed: _loadDossier, child: const Text('Retry')),
                      ],
                    ),
                  ),
                )
              : RefreshIndicator(
                  onRefresh: _loadDossier,
                  child: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      Card(
                        elevation: 0,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                          side: const BorderSide(color: AppTheme.borderLight),
                        ),
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Row(
                            children: [
                              CircleAvatar(
                                radius: 24,
                                backgroundColor: AppTheme.primaryNavy.withValues(alpha: 0.1),
                                child: Text(
                                  () {
                                    final rawName = (_profile?['full_name']?.toString() ?? auth.email ?? 'S').trim();
                                    return (rawName.isNotEmpty ? rawName.substring(0, 1) : 'S').toUpperCase();
                                  }(),
                                  style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                                ),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      _profile?['full_name']?.toString() ?? (auth.email ?? 'Student'),
                                      style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                                    ),
                                    const SizedBox(height: 3),
                                    Text(
                                      [
                                        if ((_profile?['roll_number']?.toString() ?? '').isNotEmpty) 'Roll ${_profile!['roll_number']}',
                                        if ((_profile?['cohort_name']?.toString() ?? '').isNotEmpty) _profile!['cohort_name'].toString(),
                                      ].join(' · '),
                                      style: const TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
                                    ),
                                    if ((_profile?['department_name']?.toString() ?? '').isNotEmpty)
                                      Text(
                                        '${_profile!['department_name']}${_profile?['academic_year'] != null ? ' (${_profile!['academic_year']})' : ''}',
                                        style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
                                      ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 12),
                      Card(
                        elevation: 0,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                          side: const BorderSide(color: AppTheme.borderLight),
                        ),
                        child: ListTile(
                          leading: Icon(
                            hasConsent ? Icons.verified_user : Icons.privacy_tip_outlined,
                            color: hasConsent ? AppTheme.statusMatched : Colors.amber.shade700,
                          ),
                          title: const Text('Face Profile & Consent', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 14)),
                          subtitle: Text(
                            hasConsent
                                ? 'Active (${_consent?['notice_version'] ?? 'Standard'})'
                                : 'Not enrolled. Manual roll-call attendance remains active.',
                            style: const TextStyle(fontSize: 12),
                          ),
                          trailing: TextButton(
                            onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const StudentEnrollmentScreen())),
                            child: Text(hasConsent ? 'Update' : 'Enroll'),
                          ),
                        ),
                      ),
                      const SizedBox(height: 18),
                      const Text('Subject Attendance', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                      const SizedBox(height: 8),
                      if (_attendance.isEmpty)
                        const Card(
                          child: Padding(padding: EdgeInsets.all(16), child: Text('No attendance records yet.')),
                        )
                      else
                        ..._attendance.map((item) {
                          final pct = item['attendance_percent'];
                          final pctStr = pct is num ? '${pct.toStringAsFixed(1)}%' : 'N/A';
                          final pctColor = pct is num
                              ? (pct >= 75 ? AppTheme.statusMatched : Colors.amber.shade800)
                              : AppTheme.textMutedLight;
                          return Card(
                            elevation: 0,
                            margin: const EdgeInsets.only(bottom: 8),
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                              side: const BorderSide(color: AppTheme.borderLight),
                            ),
                            child: ListTile(
                              title: Text('${item['subject_code']} — ${item['subject_name']}', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14)),
                              subtitle: Text(
                                '${item['attended_conducted_units']} of ${item['eligible_conducted_units']} units · ${formatStatusLabel(item['eligibility_status']?.toString())}',
                                style: const TextStyle(fontSize: 12),
                              ),
                              trailing: StatusPill(label: pctStr, color: pctColor),
                            ),
                          );
                        }),
                      const SizedBox(height: 18),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text('Appeals', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          TextButton.icon(
                            onPressed: _openAppealDialog,
                            icon: const Icon(Icons.add, size: 16),
                            label: const Text('Submit Appeal'),
                          ),
                        ],
                      ),
                      if (_appeals.isEmpty)
                        const Card(
                          child: Padding(padding: EdgeInsets.all(16), child: Text('No appeals submitted.')),
                        )
                      else
                        ..._appeals.asMap().entries.map((entry) {
                          final ap = entry.value;
                          final st = ap['status']?.toString() ?? 'PENDING';
                          final titleText = ap['subject_name']?.toString() ??
                              ap['subject_code']?.toString() ??
                              'Appeal #${entry.key + 1}';
                          return Card(
                            elevation: 0,
                            margin: const EdgeInsets.only(bottom: 8),
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                              side: const BorderSide(color: AppTheme.borderLight),
                            ),
                            child: ListTile(
                              title: Text(titleText, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
                              subtitle: Text(ap['reason']?.toString() ?? '', style: const TextStyle(fontSize: 12)),
                              trailing: StatusPill(
                                label: formatStatusLabel(st),
                                color: st == 'APPROVED'
                                    ? AppTheme.statusMatched
                                    : (st == 'REJECTED' ? AppTheme.errorRed : Colors.amber.shade800),
                              ),
                            ),
                          );
                        }),
                    ],
                  ),
                ),
    );
  }
}
