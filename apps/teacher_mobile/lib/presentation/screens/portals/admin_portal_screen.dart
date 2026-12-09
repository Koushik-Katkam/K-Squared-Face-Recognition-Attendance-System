import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/auth_provider.dart';
import '../../../logic/session_provider.dart';
import '../demo_visualizer_screen.dart';
import '../home_screen.dart';
import 'clerk_directory_widget.dart';

/// Department Admin (HOD) Mobile Portal: Dept KPIs, Biometric Queue, Appeals, and Faculty Clerk Invite Management.
class AdminPortalScreen extends ConsumerStatefulWidget {
  const AdminPortalScreen({super.key});

  @override
  ConsumerState<AdminPortalScreen> createState() => _AdminPortalScreenState();
}

class _AdminPortalScreenState extends ConsumerState<AdminPortalScreen> {
  int _tabIndex = 0;
  bool _loading = true;
  Map<String, dynamic> _stats = {};
  List<Map<String, dynamic>> _submissions = [];
  List<Map<String, dynamic>> _appeals = [];

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() => _loading = true);
    final api = ref.read(apiProvider);
    try {
      final results = await Future.wait([
        api.getAdminDashboardStats(),
        api.getEnrollmentSubmissions(statusFilter: 'PENDING_REVIEW'),
        api.getAllAppeals(),
      ]);
      if (mounted) {
        setState(() {
          _stats = results[0] as Map<String, dynamic>;
          _submissions = results[1] as List<Map<String, dynamic>>;
          _appeals = results[2] as List<Map<String, dynamic>>;
          _loading = false;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _decideSubmission(String id, String decision) async {
    try {
      await ref.read(apiProvider).reviewEnrollmentSubmission(
        submissionId: id,
        decision: decision,
        reason: decision == 'approve' ? 'Approved by Dept Admin' : 'Requires verification',
      );
      await _refresh();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  Future<void> _decideAppeal(String id, bool approved) async {
    try {
      await ref.read(apiProvider).reviewAppeal(
        appealId: id,
        approved: approved,
        reviewNotes: approved ? 'Verified by Dept Admin' : 'Insufficient evidence',
      );
      await _refresh();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authProvider);

    final pages = [
      RefreshIndicator(
        onRefresh: _refresh,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text(
              'Department Admin Workspace',
              style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
            ),
            Text(auth.email ?? '', style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
            const SizedBox(height: 16),
            GridView.count(
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              crossAxisCount: 2,
              childAspectRatio: 1.5,
              crossAxisSpacing: 10,
              mainAxisSpacing: 10,
              children: [
                _KpiTile('Total Students', '${_stats['total_students'] ?? 0}', Icons.people_outline),
                _KpiTile('Approved Biometrics', '${_stats['approved_biometrics'] ?? 0}', Icons.verified_outlined),
                _KpiTile('Pending Biometrics', '${_stats['pending_approvals'] ?? _submissions.length}', Icons.pending_actions),
                _KpiTile('Total Sessions', '${_stats['total_sessions'] ?? 0}', Icons.fact_check_outlined),
              ],
            ),
            const SizedBox(height: 16),
            ElevatedButton.icon(
              onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const HomeScreen())),
              icon: const Icon(Icons.camera_alt_outlined),
              label: const Text('Open Classroom Attendance & Sweep'),
              style: ElevatedButton.styleFrom(backgroundColor: AppTheme.primaryNavy, foregroundColor: Colors.white, padding: const EdgeInsets.all(14)),
            ),
            const SizedBox(height: 8),
            OutlinedButton.icon(
              onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DemoVisualizerScreen())),
              icon: const Icon(Icons.biotech_outlined),
              label: const Text('Open Vision Model Visualizer'),
            ),
          ],
        ),
      ),
      RefreshIndicator(
        onRefresh: _refresh,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text('Pending Biometric Enrollments (${_submissions.length})', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: AppTheme.primaryNavy)),
            const SizedBox(height: 8),
            if (_submissions.isEmpty) const Card(child: Padding(padding: EdgeInsets.all(14), child: Text('No pending biometric submissions.'))),
            ..._submissions.map((s) => Card(
                  child: ListTile(
                    title: Text('${s['full_name']} (${s['roll_number']})'),
                    subtitle: Text('Status: ${s['status']}'),
                    trailing: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        IconButton(icon: const Icon(Icons.check_circle, color: AppTheme.statusMatched), onPressed: () => _decideSubmission(s['id'].toString(), 'approve')),
                        IconButton(icon: const Icon(Icons.cancel, color: AppTheme.errorRed), onPressed: () => _decideSubmission(s['id'].toString(), 'reject')),
                      ],
                    ),
                  ),
                )),
            const SizedBox(height: 16),
            Text('Appeals (${_appeals.length})', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: AppTheme.primaryNavy)),
            const SizedBox(height: 8),
            ..._appeals.map((a) => Card(
                  child: ListTile(
                    title: Text('Appeal ${a['id'].toString().substring(0, 8)} • ${a['status']}'),
                    subtitle: Text(a['reason']?.toString() ?? ''),
                    trailing: a['status'] == 'PENDING'
                        ? Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              IconButton(icon: const Icon(Icons.check, color: AppTheme.statusMatched), onPressed: () => _decideAppeal(a['id'].toString(), true)),
                              IconButton(icon: const Icon(Icons.close, color: AppTheme.errorRed), onPressed: () => _decideAppeal(a['id'].toString(), false)),
                            ],
                          )
                        : null,
                  ),
                )),
          ],
        ),
      ),
      ClerkDirectoryWidget(isSuperAdmin: false, departmentId: auth.departmentId),
    ];

    return Scaffold(
      backgroundColor: AppTheme.backgroundLight,
      appBar: AppBar(
        backgroundColor: AppTheme.primaryNavy,
        foregroundColor: Colors.white,
        title: const Text('KUCET Dept Admin Portal', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
        actions: [
          if (_loading) const Padding(padding: EdgeInsets.all(14), child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(color: Colors.white, strokeWidth: 2))),
          IconButton(icon: const Icon(Icons.logout), onPressed: () => ref.read(authProvider.notifier).logout()),
        ],
      ),
      body: pages[_tabIndex],
      bottomNavigationBar: BottomNavigationBar(
        currentIndex: _tabIndex,
        selectedItemColor: AppTheme.primaryNavy,
        onTap: (i) => setState(() => _tabIndex = i),
        items: const [
          BottomNavigationBarItem(icon: Icon(Icons.dashboard_outlined), label: 'Dept Home'),
          BottomNavigationBarItem(icon: Icon(Icons.fact_check_outlined), label: 'Approvals'),
          BottomNavigationBarItem(icon: Icon(Icons.manage_accounts_outlined), label: 'Clerk Faculty'),
        ],
      ),
    );
  }
}

class _KpiTile extends StatelessWidget {
  final String label;
  final String value;
  final IconData icon;
  const _KpiTile(this.label, this.value, this.icon);

  @override
  Widget build(BuildContext context) {
    return Card(
      elevation: 0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: AppTheme.borderLight)),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(icon, size: 18, color: AppTheme.primaryNavy),
            const SizedBox(height: 6),
            Text(value, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
            Text(label, style: const TextStyle(fontSize: 11, color: AppTheme.textMutedLight)),
          ],
        ),
      ),
    );
  }
}
