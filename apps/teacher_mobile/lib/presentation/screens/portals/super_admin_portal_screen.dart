import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/auth_provider.dart';
import '../../../logic/session_provider.dart';
import '../home_screen.dart';
import '../../widgets/ui_formatters.dart';
import 'clerk_directory_widget.dart';
import 'developer_portal_screen.dart';

/// Super Admin / Principal Mobile Portal: Campus Overview, Full Clerk Role & Email Directory,
/// Biometric & Governance Approvals, and Audit Trail.
class SuperAdminPortalScreen extends ConsumerStatefulWidget {
  const SuperAdminPortalScreen({super.key});

  @override
  ConsumerState<SuperAdminPortalScreen> createState() => _SuperAdminPortalScreenState();
}

class _SuperAdminPortalScreenState extends ConsumerState<SuperAdminPortalScreen> {
  int _tabIndex = 0;
  Map<String, dynamic> _stats = {};
  Map<String, dynamic> _governance = {};
  List<Map<String, dynamic>> _departments = [];
  List<Map<String, dynamic>> _submissions = [];
  List<Map<String, dynamic>> _audits = [];

  @override
  void initState() {
    super.initState();
    _loadCampusData();
  }

  Future<void> _loadCampusData() async {
    final api = ref.read(apiProvider);
    try {
      final results = await Future.wait([
        api.getAdminDashboardStats(),
        api.getGovernanceStatus(),
        api.getDepartments(),
        api.getEnrollmentSubmissions(statusFilter: 'PENDING_REVIEW'),
        api.getAuditEvents(),
      ]);
      if (mounted) {
        setState(() {
          _stats = results[0] as Map<String, dynamic>;
          _governance = results[1] as Map<String, dynamic>;
          _departments = results[2] as List<Map<String, dynamic>>;
          _submissions = results[3] as List<Map<String, dynamic>>;
          _audits = results[4] as List<Map<String, dynamic>>;
        });
      }
    } catch (_) {}
  }

  Future<void> _createDeptDialog() async {
    final codeCtrl = TextEditingController();
    final nameCtrl = TextEditingController();
    await showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Create Department'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: codeCtrl,
              textCapitalization: TextCapitalization.characters,
              inputFormatters: [UpperCaseTextInputFormatter()],
              decoration: const InputDecoration(labelText: 'Department Code (e.g. CSD)', border: OutlineInputBorder()),
            ),
            const SizedBox(height: 10),
            TextField(controller: nameCtrl, decoration: const InputDecoration(labelText: 'Department Name', border: OutlineInputBorder())),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          ElevatedButton(
            onPressed: () async {
              if (codeCtrl.text.trim().isEmpty || nameCtrl.text.trim().isEmpty) return;
              final messenger = ScaffoldMessenger.of(context);
              try {
                await ref.read(apiProvider).createDepartment(code: codeCtrl.text, name: nameCtrl.text);
                if (ctx.mounted) Navigator.pop(ctx);
                await _loadCampusData();
              } catch (e) {
                if (!mounted) return;
                messenger.showSnackBar(SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed));
              }
            },
            style: ElevatedButton.styleFrom(backgroundColor: AppTheme.primaryNavy, foregroundColor: Colors.white),
            child: const Text('Create'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authProvider);

    final pages = [
      RefreshIndicator(
        onRefresh: _loadCampusData,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            const Text('Principal / Super Admin Executive Control', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
            Text(auth.email ?? '', style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
            const SizedBox(height: 14),
            GridView.count(
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              crossAxisCount: 2,
              childAspectRatio: 1.65,
              crossAxisSpacing: 10,
              mainAxisSpacing: 10,
              children: [
                _ExecCard('Students', '${_stats['total_students'] ?? 0}'),
                _ExecCard('Departments', '${_departments.length}'),
                _ExecCard('Pending Biometrics', '${_submissions.length}'),
                _ExecCard('Consent Active', '${_governance['active_consented_students'] ?? '-'}'),
              ],
            ),
            const SizedBox(height: 14),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                ElevatedButton.icon(
                  onPressed: _createDeptDialog,
                  icon: const Icon(Icons.add_business_outlined, size: 18),
                  label: const Text('New Department'),
                  style: ElevatedButton.styleFrom(backgroundColor: AppTheme.primaryNavy, foregroundColor: Colors.white),
                ),
                OutlinedButton.icon(
                  onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const HomeScreen())),
                  icon: const Icon(Icons.camera_enhance_outlined, size: 18),
                  label: const Text('Classroom Capture'),
                ),
                OutlinedButton.icon(
                  onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DeveloperPortalScreen(embeddedPreview: true))),
                  icon: const Icon(Icons.monitor_heart_outlined, size: 18),
                  label: const Text('System Diagnostics'),
                ),
              ],
            ),
            const SizedBox(height: 16),
            const Text('Departments', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 14, color: AppTheme.primaryNavy)),
            const SizedBox(height: 6),
            ..._departments.map((d) => Card(
                  elevation: 0,
                  margin: const EdgeInsets.only(bottom: 6),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10), side: const BorderSide(color: AppTheme.borderLight)),
                  child: ListTile(
                    dense: true,
                    leading: StatusPill(label: d['code']?.toString() ?? '-', color: AppTheme.primaryNavy),
                    title: Text(d['name']?.toString() ?? '', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14)),
                  ),
                )),
          ],
        ),
      ),
      const ClerkDirectoryWidget(isSuperAdmin: true),
      RefreshIndicator(
        onRefresh: _loadCampusData,
        child: ListView.builder(
          padding: const EdgeInsets.all(16),
          itemCount: _submissions.length,
          itemBuilder: (_, i) {
            final s = _submissions[i];
            return Card(
              child: ListTile(
                title: Text('${s['full_name']} (${s['roll_number']})'),
                subtitle: Text(formatStatusLabel(s['status']?.toString())),
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    IconButton(
                      icon: const Icon(Icons.check_circle, color: AppTheme.statusMatched),
                      onPressed: () async {
                        final messenger = ScaffoldMessenger.of(context);
                        try {
                          await ref.read(apiProvider).reviewEnrollmentSubmission(submissionId: s['id'].toString(), decision: 'approve');
                          await _loadCampusData();
                        } catch (e) {
                          if (!mounted) return;
                          messenger.showSnackBar(SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed));
                        }
                      },
                    ),
                    IconButton(
                      icon: const Icon(Icons.cancel, color: AppTheme.errorRed),
                      onPressed: () async {
                        final messenger = ScaffoldMessenger.of(context);
                        try {
                          await ref.read(apiProvider).reviewEnrollmentSubmission(submissionId: s['id'].toString(), decision: 'reject', reason: 'Rejected by Super Admin');
                          await _loadCampusData();
                        } catch (e) {
                          if (!mounted) return;
                          messenger.showSnackBar(SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed));
                        }
                      },
                    ),
                  ],
                ),
              ),
            );
          },
        ),
      ),
      RefreshIndicator(
        onRefresh: _loadCampusData,
        child: ListView.builder(
          padding: const EdgeInsets.all(16),
          itemCount: _audits.length,
          itemBuilder: (_, i) {
            final ev = _audits[i];
            return Card(
              elevation: 0,
              margin: const EdgeInsets.only(bottom: 8),
              child: ListTile(
                dense: true,
                title: Text(formatStatusLabel(ev['action']?.toString()), style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                subtitle: Text(
                  [
                    if ((ev['reason']?.toString() ?? '').isNotEmpty) ev['reason'].toString(),
                    formatTimestampShort(ev['timestamp']?.toString()),
                  ].where((s) => s.isNotEmpty).join('\n'),
                  style: const TextStyle(fontSize: 12),
                ),
              ),
            );
          },
        ),
      ),
    ];

    return Scaffold(
      backgroundColor: AppTheme.backgroundLight,
      appBar: AppBar(
        backgroundColor: AppTheme.primaryNavy,
        foregroundColor: Colors.white,
        title: const Text('Campus Administration', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
        actions: [
          IconButton(icon: const Icon(Icons.logout), onPressed: () => ref.read(authProvider.notifier).logout()),
        ],
      ),
      body: pages[_tabIndex],
      bottomNavigationBar: BottomNavigationBar(
        currentIndex: _tabIndex,
        type: BottomNavigationBarType.fixed,
        selectedItemColor: AppTheme.primaryNavy,
        onTap: (i) => setState(() => _tabIndex = i),
        items: const [
          BottomNavigationBarItem(icon: Icon(Icons.account_balance_outlined), label: 'Campus'),
          BottomNavigationBarItem(icon: Icon(Icons.manage_accounts_outlined), label: 'Staff Access'),
          BottomNavigationBarItem(icon: Icon(Icons.how_to_reg_outlined), label: 'Enrollments'),
          BottomNavigationBarItem(icon: Icon(Icons.receipt_long_outlined), label: 'Activity'),
        ],
      ),
    );
  }
}

class _ExecCard extends StatelessWidget {
  final String label;
  final String value;
  const _ExecCard(this.label, this.value);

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
            Text(value, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
            const SizedBox(height: 4),
            Text(label, style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
          ],
        ),
      ),
    );
  }
}
