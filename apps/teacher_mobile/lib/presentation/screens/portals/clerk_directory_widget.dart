import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/session_provider.dart';
import '../../widgets/ui_formatters.dart';

/// Shared Clerk Email & Role Directory Manager used by both Super Admin (campus-wide)
/// and Department Admin (department-scoped Faculty / Sub-Admin) portals.
class ClerkDirectoryWidget extends ConsumerStatefulWidget {
  final bool isSuperAdmin;
  final String? departmentId;

  const ClerkDirectoryWidget({
    super.key,
    required this.isSuperAdmin,
    this.departmentId,
  });

  @override
  ConsumerState<ClerkDirectoryWidget> createState() => _ClerkDirectoryWidgetState();
}

class _ClerkDirectoryWidgetState extends ConsumerState<ClerkDirectoryWidget> {
  bool _loading = true;
  bool _clerkConfigured = false;
  String? _error;
  String _searchQuery = '';
  List<Map<String, dynamic>> _entries = [];
  List<Map<String, dynamic>> _departments = [];

  @override
  void initState() {
    super.initState();
    _loadData();
  }

  Future<void> _loadData() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final api = ref.read(apiProvider);
    try {
      final results = await Future.wait([
        api.getClerkDirectory(),
        api.getDepartments(),
      ]);
      final dir = results[0] as Map<String, dynamic>;
      final depts = results[1] as List<Map<String, dynamic>>;
      if (mounted) {
        setState(() {
          _clerkConfigured = dir['clerk_configured'] == true;
          _entries = List<Map<String, dynamic>>.from((dir['entries'] as List?) ?? const []);
          _departments = depts;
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

  Future<void> _openProvisionDialog({Map<String, dynamic>? existing}) async {
    final emailCtrl = TextEditingController(text: existing?['email']?.toString() ?? '');
    final nameCtrl = TextEditingController(text: existing?['full_name']?.toString() ?? '');
    final empCtrl = TextEditingController();
    final roles = widget.isSuperAdmin
        ? const ['FACULTY', 'SUB_ADMIN', 'ADMIN', 'SUPER_ADMIN', 'DEVELOPER']
        : const ['FACULTY', 'SUB_ADMIN'];

    String selectedRole = roles.contains(existing?['role'])
        ? existing!['role'].toString()
        : 'FACULTY';
    String? selectedDept = existing?['department_id']?.toString() ??
        widget.departmentId ??
        (_departments.isNotEmpty ? _departments.first['id']?.toString() : null);
    bool sendInvite = existing == null || existing['clerk_status'] != 'CLERK_ACTIVE';
    bool submitting = false;

    await showDialog(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (context, setDlgState) {
          final needsDept = selectedRole == 'FACULTY' || selectedRole == 'SUB_ADMIN' || selectedRole == 'ADMIN';
          return AlertDialog(
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
            title: Text(
              existing == null ? 'Invite Staff Member' : 'Update Staff Role',
              style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold),
            ),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextField(
                    controller: emailCtrl,
                    readOnly: existing != null,
                    keyboardType: TextInputType.emailAddress,
                    decoration: const InputDecoration(
                      labelText: 'Email Address',
                      hintText: 'faculty@kucet.ac.in',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  DropdownButtonFormField<String>(
                    initialValue: selectedRole,
                    decoration: const InputDecoration(
                      labelText: 'Institutional Role',
                      border: OutlineInputBorder(),
                    ),
                    items: roles
                        .map((r) => DropdownMenuItem(value: r, child: Text(formatRoleLabel(r))))
                        .toList(),
                    onChanged: (val) {
                      if (val != null) setDlgState(() => selectedRole = val);
                    },
                  ),
                  if (needsDept) ...[
                    const SizedBox(height: 12),
                    DropdownButtonFormField<String>(
                      initialValue: _departments.any((d) => d['id']?.toString() == selectedDept)
                          ? selectedDept
                          : (_departments.isNotEmpty ? _departments.first['id']?.toString() : null),
                      decoration: const InputDecoration(
                        labelText: 'Department',
                        border: OutlineInputBorder(),
                      ),
                      items: _departments
                          .where((d) => widget.isSuperAdmin || widget.departmentId == null || d['id']?.toString() == widget.departmentId)
                          .map((d) => DropdownMenuItem(
                                value: d['id'].toString(),
                                child: Text('${d['code']} — ${d['name']}'),
                              ))
                          .toList(),
                      onChanged: widget.isSuperAdmin
                          ? (val) => setDlgState(() => selectedDept = val)
                          : null,
                    ),
                  ],
                  if (selectedRole == 'FACULTY' || selectedRole == 'SUB_ADMIN') ...[
                    const SizedBox(height: 12),
                    TextField(
                      controller: nameCtrl,
                      decoration: const InputDecoration(
                        labelText: 'Full Name (Faculty Profile)',
                        hintText: 'Dr. Ramesh Kumar',
                        border: OutlineInputBorder(),
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: empCtrl,
                      decoration: const InputDecoration(
                        labelText: 'Employee ID (optional)',
                        hintText: 'Auto-generated if blank',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ],
                  const SizedBox(height: 8),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Send Email Invite', style: TextStyle(fontSize: 13)),
                    subtitle: const Text(
                      'Emails a sign-in link to this staff member',
                      style: TextStyle(fontSize: 11),
                    ),
                    value: sendInvite,
                    onChanged: (v) => setDlgState(() => sendInvite = v),
                  ),
                ],
              ),
            ),
            actions: [
              TextButton(
                onPressed: submitting ? null : () => Navigator.pop(ctx),
                child: const Text('Cancel'),
              ),
              ElevatedButton(
                onPressed: submitting
                    ? null
                    : () async {
                        final email = emailCtrl.text.trim();
                        if (!email.contains('@')) return;
                        setDlgState(() => submitting = true);
                        final messenger = ScaffoldMessenger.of(context);
                        try {
                          await ref.read(apiProvider).provisionClerkAccount(
                            email: email,
                            role: selectedRole,
                            departmentId: needsDept ? selectedDept : null,
                            fullName: nameCtrl.text,
                            employeeId: empCtrl.text,
                            sendClerkInvite: sendInvite,
                          );
                          if (ctx.mounted) Navigator.pop(ctx);
                          await _loadData();
                          messenger.showSnackBar(
                            SnackBar(content: Text('Updated access for $email (${formatRoleLabel(selectedRole)})')),
                          );
                        } catch (e) {
                          if (ctx.mounted) setDlgState(() => submitting = false);
                          messenger.showSnackBar(
                            SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed),
                          );
                        }
                      },
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppTheme.primaryNavy,
                  foregroundColor: Colors.white,
                ),
                child: submitting
                    ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                    : const Text('Save & Sync'),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _toggleStatus(Map<String, dynamic> entry) async {
    final userId = entry['local_user_id']?.toString();
    if (userId == null) return;
    final nextActive = !(entry['is_active'] == true);
    try {
      await ref.read(apiProvider).updateUserActiveStatus(
        userId: userId,
        isActive: nextActive,
        reason: nextActive ? 'Re-activated by administrator' : 'Suspended by administrator',
      );
      await _loadData();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed));
      }
    }
  }

  Future<void> _revokeInvite(String invitationId) async {
    try {
      await ref.read(apiProvider).revokeClerkInvitation(invitationId);
      await _loadData();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e'), backgroundColor: AppTheme.errorRed));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final filtered = _entries.where((e) {
      if (_searchQuery.trim().isEmpty) return true;
      final q = _searchQuery.trim().toLowerCase();
      return (e['email']?.toString().toLowerCase().contains(q) ?? false) ||
          (e['role']?.toString().toLowerCase().contains(q) ?? false) ||
          (e['full_name']?.toString().toLowerCase().contains(q) ?? false);
    }).toList();

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
          child: Row(
            children: [
              Expanded(
                child: TextField(
                  decoration: InputDecoration(
                    hintText: 'Search email, role, or name...',
                    prefixIcon: const Icon(Icons.search, size: 18),
                    isDense: true,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                  onChanged: (v) => setState(() => _searchQuery = v),
                ),
              ),
              const SizedBox(width: 10),
              ElevatedButton.icon(
                onPressed: () => _openProvisionDialog(),
                icon: const Icon(Icons.person_add_alt_1, size: 16),
                label: const Text('Invite Staff'),
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppTheme.primaryNavy,
                  foregroundColor: Colors.white,
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                ),
              ),
            ],
          ),
        ),
        if (!_clerkConfigured)
          Container(
            margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: Colors.amber.shade50,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: Colors.amber.shade300),
            ),
            child: const Text(
              'Email invites are unavailable on this server; showing local staff accounts.',
              style: TextStyle(fontSize: 12, color: Colors.black87),
            ),
          ),
        Expanded(
          child: _loading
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
                            OutlinedButton(onPressed: _loadData, child: const Text('Retry')),
                          ],
                        ),
                      ),
                    )
                  : RefreshIndicator(
                      onRefresh: _loadData,
                      child: ListView.separated(
                        padding: const EdgeInsets.all(16),
                        itemCount: filtered.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (ctx, i) {
                          final item = filtered[i];
                          final email = item['email']?.toString() ?? '';
                          final role = item['role']?.toString() ?? 'UNASSIGNED';
                          final clerkStatus = item['clerk_status']?.toString() ?? 'DIRECTORY_ONLY';
                          final isActive = item['is_active'] == true;
                          final deptName = item['department_name']?.toString();
                          final invId = item['invitation_id']?.toString();
                          final needsRole = item['local_user_id'] == null;

                          return Card(
                            elevation: 0,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                              side: const BorderSide(color: AppTheme.borderLight),
                            ),
                            child: ListTile(
                              title: Text(
                                email,
                                style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14),
                              ),
                              subtitle: Padding(
                                padding: const EdgeInsets.only(top: 4),
                                child: Wrap(
                                  spacing: 6,
                                  runSpacing: 4,
                                  children: [
                                    StatusPill(
                                      label: formatRoleLabel(role),
                                      color: needsRole ? Colors.orange.shade800 : AppTheme.primaryNavy,
                                    ),
                                    StatusPill(
                                      label: formatStatusLabel(clerkStatus),
                                      color: clerkStatus == 'CLERK_ACTIVE'
                                          ? AppTheme.statusMatched
                                          : AppTheme.textMutedLight,
                                    ),
                                    if (deptName != null)
                                      StatusPill(
                                        label: deptName,
                                        color: AppTheme.secondaryBlue,
                                      ),
                                  ],
                                ),
                              ),
                              trailing: PopupMenuButton<String>(
                                onSelected: (choice) {
                                  if (choice == 'assign') {
                                    _openProvisionDialog(existing: item);
                                  } else if (choice == 'toggle') {
                                    _toggleStatus(item);
                                  } else if (choice == 'revoke' && invId != null) {
                                    _revokeInvite(invId);
                                  }
                                },
                                itemBuilder: (_) => [
                                  PopupMenuItem(
                                    value: 'assign',
                                    child: Text(needsRole ? 'Assign Role' : 'Edit Role'),
                                  ),
                                  if (item['local_user_id'] != null)
                                    PopupMenuItem(
                                      value: 'toggle',
                                      child: Text(isActive ? 'Suspend Access' : 'Restore Access'),
                                    ),
                                  if (invId != null)
                                    const PopupMenuItem(
                                      value: 'revoke',
                                      child: Text('Cancel Invitation'),
                                    ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
                    ),
        ),
      ],
    );
  }
}
