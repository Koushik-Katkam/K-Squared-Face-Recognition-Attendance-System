import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/auth_provider.dart';
import '../../../logic/session_provider.dart';
import '../student_enrollment_screen.dart';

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
        title: const Text('KUCET Student Portal', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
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
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                _profile?['full_name']?.toString() ?? (auth.email ?? 'Student'),
                                style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                              ),
                              const SizedBox(height: 4),
                              Text(
                                'Roll: ${_profile?['roll_number'] ?? '-'} • ${_profile?['cohort_name'] ?? ''}',
                                style: const TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
                              ),
                              Text(
                                '${_profile?['department_name'] ?? ''} (${_profile?['academic_year'] ?? ''})',
                                style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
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
                          title: const Text('Biometric Consent & Portrait Enrollment', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 14)),
                          subtitle: Text(
                            hasConsent
                                ? 'Consent granted (Notice ${_consent?['notice_version'] ?? ''})'
                                : 'No active biometric consent on file — photo-free manual attendance remains eligible.',
                            style: const TextStyle(fontSize: 12),
                          ),
                          trailing: TextButton(
                            onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const StudentEnrollmentScreen())),
                            child: const Text('Enroll Photo'),
                          ),
                        ),
                      ),
                      const SizedBox(height: 18),
                      const Text('Subject Attendance Summary', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                      const SizedBox(height: 8),
                      if (_attendance.isEmpty)
                        const Card(
                          child: Padding(padding: EdgeInsets.all(16), child: Text('No finalized course units recorded yet.')),
                        )
                      else
                        ..._attendance.map((item) {
                          final pct = item['attendance_percent'];
                          final pctStr = pct is num ? '${pct.toStringAsFixed(1)}%' : 'N/A';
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
                                'Attended ${item['attended_conducted_units']} / ${item['eligible_conducted_units']} units • ${item['eligibility_status']}',
                                style: const TextStyle(fontSize: 12),
                              ),
                              trailing: Text(
                                pctStr,
                                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: AppTheme.primaryNavy),
                              ),
                            ),
                          );
                        }),
                      const SizedBox(height: 18),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text('Attendance Appeals', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          TextButton.icon(
                            onPressed: _openAppealDialog,
                            icon: const Icon(Icons.add, size: 16),
                            label: const Text('New Appeal'),
                          ),
                        ],
                      ),
                      if (_appeals.isEmpty)
                        const Card(
                          child: Padding(padding: EdgeInsets.all(16), child: Text('No appeals filed.')),
                        )
                      else
                        ..._appeals.map((ap) => Card(
                              elevation: 0,
                              margin: const EdgeInsets.only(bottom: 8),
                              child: ListTile(
                                title: Text('Session ${ap['session_id']}', style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                                subtitle: Text('${ap['reason']} • Status: ${ap['status']}', style: const TextStyle(fontSize: 12)),
                              ),
                            )),
                    ],
                  ),
                ),
    );
  }
}
