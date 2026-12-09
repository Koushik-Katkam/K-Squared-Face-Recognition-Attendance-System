import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/network/offline_sync_coordinator.dart';
import '../../core/theme/app_theme.dart';
import '../../data/models/domain_contracts.dart';
import '../../logic/auth_provider.dart';
import '../../logic/session_provider.dart';
import '../widgets/ui_formatters.dart';
import 'attendance_history_screen.dart';
import 'capture_gallery_screen.dart';
import 'class_pack_screen.dart';
import 'developer_student_manager_screen.dart';
import 'model_manager_screen.dart';
import 'proposal_review_screen.dart';
import 'secure_storage_recovery_screen.dart';
import 'session_setup_screen.dart';
import 'student_enrollment_screen.dart';

class HomeScreen extends ConsumerStatefulWidget {
  const HomeScreen({super.key});

  @override
  ConsumerState<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends ConsumerState<HomeScreen> with WidgetsBindingObserver {
  bool _autoSyncInFlight = false;
  OfflineSyncCoordinator? _syncCoordinator;
  List<Map<String, dynamic>> _scheduleEntries = [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    Future.microtask(() async {
      try {
        await ref.read(sessionProvider.notifier).restoreDraft();
      } catch (e) {
        if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
      }
      if (!mounted) return;
      final journal = ref.read(offlineSyncJournalProvider);
      _syncCoordinator = OfflineSyncCoordinator(
        journal: journal,
        onSyncRequested: () => ref.read(sessionProvider.notifier).syncOfflineJournal(),
      )..startListening();
      await _attemptAutoSyncIfNeeded();
      await _loadFacultySchedule();
    });
  }

  static String _friendlyOfferingsError(Object err) {
    final raw = err.toString().replaceFirst('Exception: ', '').trim();
    final jsonStart = raw.indexOf('{');
    if (jsonStart >= 0) {
      try {
        final decoded = jsonDecode(raw.substring(jsonStart));
        if (decoded is Map) {
          final errObj = decoded['error'];
          if (errObj is Map && errObj['message'] is String) {
            return errObj['message'] as String;
          }
          if (decoded['detail'] is String) {
            return decoded['detail'] as String;
          }
        }
      } catch (_) {}
    }
    return raw.isEmpty ? 'Could not reach the college server.' : raw;
  }

  Future<void> _loadFacultySchedule() async {
    try {
      final api = ref.read(apiProvider);
      final sched = await api.getFacultySchedule(days: 7);
      if (mounted) {
        setState(() => _scheduleEntries = sched);
      }
    } catch (_) {
      // Schedule unavailable offline; omit silently without synthetic rows
    }
  }

  @override
  void dispose() {
    _syncCoordinator?.dispose();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _attemptAutoSyncIfNeeded();
    }
  }

  Future<void> _attemptAutoSyncIfNeeded() async {
    if (_autoSyncInFlight || !mounted) return;
    final journal = ref.read(offlineSyncJournalProvider);
    if (journal.pendingCount <= 0) return;

    _autoSyncInFlight = true;
    try {
      await ref.read(sessionProvider.notifier).syncOfflineJournal();
    } finally {
      _autoSyncInFlight = false;
    }
  }

  Future<void> _startOffering(Map<String, dynamic> offering) async {
    try {
      await ref.read(sessionProvider.notifier).selectOffering(offering, register: false);
      if (mounted) Navigator.push(context, MaterialPageRoute(builder: (_) => const SessionSetupScreen()));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  Future<void> _discardDraft() async {
    final confirmed = await showDialog<bool>(context: context, builder: (ctx) => AlertDialog(
      title: const Text('Discard this local draft?'),
      content: const Text('Saved photos and review edits on this device will be removed. Previously uploaded photos and queued commits remain on record.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Keep draft')),
        TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Discard draft')),
      ],
    ));
    if (confirmed == true && mounted) {
      try {
        await ref.read(sessionProvider.notifier).resetSession();
      } catch (e) {
        if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final offeringsAsync = ref.watch(assignedOfferingsProvider);
    final journal = ref.watch(offlineSyncJournalProvider);
    final sessionState = ref.watch(sessionProvider);
    final auth = ref.watch(authProvider);
    final accountPending = auth.userId == null
        ? 0
        : journal.getPendingMutationsForAccount(auth.userId!).length;
    final failed = journal.getFailedMutationsForAccount(auth.userId ?? '');
    final facultyDisplayName = auth.email ?? 'Faculty Member';
    final roleTitle = formatRoleLabel(auth.role ?? 'FACULTY');

    return Scaffold(
      appBar: AppBar(
        title: const Text('Faculty Workspace'),
        actions: [
          if (auth.role == 'ADMIN' || auth.role == 'SUPER_ADMIN')
            IconButton(
            icon: const Icon(Icons.person_add_alt_1_rounded),
            tooltip: 'Direct Student Enrollment',
            onPressed: () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => const StudentEnrollmentScreen(),
                ),
              );
            },
          ),
          IconButton(
            icon: const Icon(Icons.history_edu_outlined),
            tooltip: 'Attendance History & Receipts',
            onPressed: () {
              Navigator.push(
                context,
                MaterialPageRoute(builder: (_) => const AttendanceHistoryScreen()),
              );
            },
          ),
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Refresh Offerings',
            onPressed: () {
              ref.invalidate(assignedOfferingsProvider);
              _loadFacultySchedule();
            },
          ),
          IconButton(
            icon: const Icon(Icons.account_circle_outlined),
            tooltip: 'Faculty Profile',
            onPressed: () {
              final auth = ref.read(authProvider);
              showDialog(
                context: context,
                builder: (ctx) => AlertDialog(
                  title: const Text('Faculty Session'),
                  content: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        auth.email ?? 'Faculty Member',
                        style: const TextStyle(fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        'Role: ${formatRoleLabel(auth.role ?? "FACULTY")}',
                        style: TextStyle(color: Colors.grey.shade700, fontSize: 13),
                      ),
                      const SizedBox(height: 8),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: auth.isOfflineDemo ? Colors.amber.shade50 : Colors.green.shade50,
                          borderRadius: BorderRadius.circular(6),
                          border: Border.all(
                            color: auth.isOfflineDemo ? Colors.amber.shade300 : Colors.green.shade300,
                          ),
                        ),
                        child: Text(
                          auth.isOfflineDemo ? 'Offline Mode' : 'Connected to Server',
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            color: auth.isOfflineDemo ? Colors.amber.shade900 : Colors.green.shade900,
                          ),
                        ),
                      ),
                    ],
                  ),
                  actions: [
                    TextButton(
                      onPressed: () => Navigator.pop(ctx),
                      child: const Text('Close'),
                    ),
                    TextButton(
                      onPressed: () {
                        Navigator.pop(ctx);
                        ref.read(authProvider.notifier).logout();
                      },
                      style: TextButton.styleFrom(foregroundColor: AppTheme.errorRed),
                      child: const Text('Sign Out'),
                    ),
                  ],
                ),
              );
            },
          ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: () async => ref.refresh(assignedOfferingsProvider),
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.all(20.0),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // Faculty Header Banner
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(20),
                  decoration: BoxDecoration(
                    color: AppTheme.surfaceLight,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppTheme.borderLight),
                  ),
                  child: Row(
                    children: [
                      CircleAvatar(
                        radius: 28,
                        backgroundColor: AppTheme.primaryNavy.withValues(alpha: 0.1),
                        child: const Icon(Icons.school, size: 32, color: AppTheme.primaryNavy),
                      ),
                      const SizedBox(width: 16),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              facultyDisplayName,
                              style: theme.textTheme.titleLarge,
                            ),
                            const SizedBox(height: 2),
                            Text(
                              roleTitle,
                              style: theme.textTheme.bodyMedium?.copyWith(
                                color: AppTheme.primaryNavy,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              'Kakatiya University · KUCET',
                              style: theme.textTheme.bodyMedium,
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),

                const SizedBox(height: 16),

                if (auth.role == 'ADMIN' || auth.role == 'SUPER_ADMIN')
                  Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: AppTheme.surfaceLight,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppTheme.borderLight),
                  ),
                  child: Row(
                    children: [
                      CircleAvatar(
                        radius: 24,
                        backgroundColor: AppTheme.secondaryBlue.withValues(alpha: 0.1),
                        child: const Icon(Icons.person_add_rounded, color: AppTheme.secondaryBlue, size: 26),
                      ),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text(
                              'Student Enrollment',
                              style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: AppTheme.textMainLight),
                            ),
                            const SizedBox(height: 2),
                            const Text(
                              'Register student face photos and update consent.',
                              style: TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(width: 8),
                      ElevatedButton.icon(
                        style: ElevatedButton.styleFrom(
                          backgroundColor: AppTheme.primaryNavy,
                          foregroundColor: Colors.white,
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                        ),
                        icon: const Icon(Icons.add, size: 16),
                        label: const Text('Enroll', style: TextStyle(fontSize: 13, fontWeight: FontWeight.bold)),
                        onPressed: () {
                          Navigator.push(
                            context,
                            MaterialPageRoute(
                              builder: (_) => const StudentEnrollmentScreen(),
                            ),
                          );
                        },
                      ),
                    ],
                  ),
                ),

                const SizedBox(height: 12),

                // Vision Model Manager & Class Packs Quick Row
                Row(
                  children: [
                    Expanded(
                      child: InkWell(
                        onTap: () {
                          Navigator.push(
                            context,
                            MaterialPageRoute(
                              builder: (_) => const ModelManagerScreen(),
                            ),
                          );
                        },
                        borderRadius: BorderRadius.circular(12),
                        child: Container(
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: AppTheme.surfaceLight,
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: AppTheme.borderLight),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                children: [
                                  CircleAvatar(
                                    radius: 16,
                                    backgroundColor: AppTheme.primaryNavy.withValues(alpha: 0.1),
                                    child: const Icon(Icons.memory_rounded, color: AppTheme.primaryNavy, size: 18),
                                  ),
                                  const Spacer(),
                                  const Icon(Icons.arrow_forward_ios, size: 12, color: AppTheme.textMutedLight),
                                ],
                              ),
                              const SizedBox(height: 10),
                              const Text(
                                'Recognition Models',
                                style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                              ),
                              const SizedBox(height: 2),
                              const Text(
                                'On-device weights & checks',
                                style: TextStyle(fontSize: 11, color: AppTheme.textMutedLight),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: InkWell(
                        onTap: () {
                          Navigator.push(
                            context,
                            MaterialPageRoute(
                              builder: (_) => const ClassPackScreen(),
                            ),
                          );
                        },
                        borderRadius: BorderRadius.circular(12),
                        child: Container(
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: AppTheme.surfaceLight,
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: AppTheme.borderLight),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                children: [
                                  CircleAvatar(
                                    radius: 16,
                                    backgroundColor: AppTheme.statusMatched.withValues(alpha: 0.1),
                                    child: const Icon(Icons.folder_shared_outlined, color: AppTheme.statusMatched, size: 18),
                                  ),
                                  const Spacer(),
                                  const Icon(Icons.arrow_forward_ios, size: 12, color: AppTheme.textMutedLight),
                                ],
                              ),
                              const SizedBox(height: 10),
                              const Text(
                                'Offline Classes',
                                style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                              ),
                              const SizedBox(height: 2),
                              const Text(
                                'Saved rosters & class lists',
                                style: TextStyle(fontSize: 11, color: AppTheme.textMutedLight),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                InkWell(
                  onTap: () {
                    Navigator.push(
                      context,
                      MaterialPageRoute(
                        builder: (_) => const DeveloperStudentManagerScreen(),
                      ),
                    );
                  },
                  borderRadius: BorderRadius.circular(12),
                  child: Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: AppTheme.surfaceLight,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: AppTheme.borderLight),
                    ),
                    child: Row(
                      children: [
                        CircleAvatar(
                          radius: 16,
                          backgroundColor: AppTheme.secondaryBlue.withValues(alpha: 0.1),
                          child: const Icon(Icons.photo_library_outlined, color: AppTheme.secondaryBlue, size: 18),
                        ),
                        const SizedBox(width: 12),
                        const Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                'Student Photos & Duplicates',
                                style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                              ),
                              SizedBox(height: 2),
                              Text(
                                'View full-size photos on this phone and clean duplicates',
                                style: TextStyle(fontSize: 11, color: AppTheme.textMutedLight),
                              ),
                            ],
                          ),
                        ),
                        const Icon(Icons.arrow_forward_ios, size: 12, color: AppTheme.textMutedLight),
                      ],
                    ),
                  ),
                ),

                // Secure Storage Recovery Alert
                if (!journal.isStorageAvailable) ...[
                  const SizedBox(height: 16),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: Colors.red.shade50,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: Colors.red.shade300),
                    ),
                    child: Row(
                      children: [
                        Icon(Icons.lock_reset_rounded, color: Colors.red.shade800, size: 24),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                'Secure Storage Recovery Required',
                                style: TextStyle(fontWeight: FontWeight.bold, color: Colors.red.shade900, fontSize: 13),
                              ),
                              Text(
                                journal.storageError ?? 'Encrypted offline store needs re-initialization.',
                                style: TextStyle(color: Colors.red.shade800, fontSize: 11),
                              ),
                            ],
                          ),
                        ),
                        TextButton(
                          onPressed: () {
                            Navigator.push(
                              context,
                              MaterialPageRoute(builder: (_) => const SecureStorageRecoveryScreen()),
                            );
                          },
                          child: const Text('Recover', style: TextStyle(fontWeight: FontWeight.bold)),
                        ),
                      ],
                    ),
                  ),
                ],

                // Interrupted Session Resume Banner
                if (sessionState.sessionId.isNotEmpty && sessionState.state != SessionState.finalized) ...[
                  const SizedBox(height: 16),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: Colors.indigo.shade50,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: Colors.indigo.shade200),
                    ),
                    child: Row(
                      children: [
                        Icon(Icons.play_circle_outline_rounded, color: Colors.indigo.shade800, size: 24),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                'Unfinished Session',
                                style: TextStyle(fontWeight: FontWeight.bold, color: Colors.indigo.shade900, fontSize: 13),
                              ),
                              Text(
                                '${sessionState.selectedOffering?['subjectCode'] ?? 'Draft'} · ${formatStatusLabel(sessionState.state.name)}',
                                style: TextStyle(color: Colors.indigo.shade700, fontSize: 11),
                              ),
                            ],
                          ),
                        ),
                        IconButton(onPressed: _discardDraft, tooltip: 'Discard local draft', icon: const Icon(Icons.delete_outline)),
                        ElevatedButton(
                          style: ElevatedButton.styleFrom(
                            backgroundColor: Colors.indigo.shade700,
                            foregroundColor: Colors.white,
                            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                          ),
                          onPressed: () {
                            Widget targetScreen;
                            if (sessionState.state == SessionState.inReview) {
                              targetScreen = const ProposalReviewScreen();
                            } else if (sessionState.state == SessionState.capturing ||
                                sessionState.state == SessionState.rosterFrozen) {
                              targetScreen = const CaptureGalleryScreen();
                            } else {
                              targetScreen = const SessionSetupScreen();
                            }
                            Navigator.push(context, MaterialPageRoute(builder: (_) => targetScreen));
                          },
                          child: const Text('Resume', style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold)),
                        ),
                      ],
                    ),
                  ),
                ],

                for (final mutation in failed)
                  ListTile(
                    leading: const Icon(Icons.report_problem_outlined),
                    title: Text('Attendance needs review · ${mutation.sessionId}'),
                    subtitle: Text(mutation.lastErrorMessage ?? 'Synchronization attempts exhausted.'),
                  ),

                // Offline Sync Pending / Retry Banner
                if (accountPending > 0) ...[
                  const SizedBox(height: 16),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: Colors.amber.shade50,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: Colors.amber.shade300),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          (_syncCoordinator?.isOnline ?? true)
                              ? Icons.sync_rounded
                              : Icons.cloud_off_rounded,
                          color: Colors.amber.shade900,
                          size: 24,
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                '$accountPending Pending Sync',
                                style: TextStyle(
                                  fontWeight: FontWeight.bold,
                                  color: Colors.amber.shade900,
                                  fontSize: 13,
                                ),
                              ),
                              const SizedBox(height: 2),
                              Text(
                                _syncCoordinator?.lastSyncStatus ??
                                    'Saved locally and will upload once online.',
                                style: TextStyle(
                                  color: Colors.amber.shade800,
                                  fontSize: 11,
                                ),
                              ),
                            ],
                          ),
                        ),
                        TextButton(
                          onPressed: () async {
                            final count = await ref.read(sessionProvider.notifier).syncOfflineJournal();
                            if (context.mounted) {
                              ScaffoldMessenger.of(context).showSnackBar(
                                SnackBar(
                                  content: Text(
                                    count > 0
                                        ? 'Uploaded $count pending record(s).'
                                        : 'Nothing new to upload. Check session status.',
                                  ),
                                ),
                              );
                            }
                          },
                          child: const Text('Sync Now', style: TextStyle(fontWeight: FontWeight.bold)),
                        ),
                      ],
                    ),
                  ),
                ],

                // Today's & Upcoming Timetable Schedule (if populated by control plane)
                if (_scheduleEntries.isNotEmpty) ...[
                  const SizedBox(height: 20),
                  Text(
                    'Schedule',
                    style: theme.textTheme.headlineMedium?.copyWith(fontSize: 17),
                  ),
                  const SizedBox(height: 8),
                  ..._scheduleEntries.take(4).map((slot) {
                    final statusStr = slot['schedule_status']?.toString() ?? 'SCHEDULED';
                    final isCancelled = statusStr == 'CANCELLED';
                    final isSub = statusStr == 'SUBSTITUTE_DUTY';
                    return Container(
                      margin: const EdgeInsets.only(bottom: 8),
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(
                          color: isCancelled
                              ? Colors.red.shade200
                              : (isSub ? Colors.indigo.shade200 : Colors.grey.shade300),
                        ),
                      ),
                      child: Row(
                        children: [
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  '${slot['subject_code']} · ${slot['subject_name']} (${slot['section']})',
                                  style: TextStyle(
                                    fontWeight: FontWeight.bold,
                                    fontSize: 12.5,
                                    decoration: isCancelled ? TextDecoration.lineThrough : null,
                                  ),
                                ),
                                const SizedBox(height: 2),
                                Text(
                                  '${slot['scheduled_date']} • ${slot['start_time']}–${slot['end_time']} • ${slot['room_code']}',
                                  style: TextStyle(fontSize: 11, color: Colors.grey.shade600),
                                ),
                              ],
                            ),
                          ),
                          if (!isCancelled && statusStr != 'SUBSTITUTED_OUT')
                            IconButton(tooltip: 'Start this scheduled session',
                              onPressed: () => _startOffering({...slot, 'name': slot['subject_name'], 'code': slot['subject_code']}),
                              icon: const Icon(Icons.play_arrow)),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                            decoration: BoxDecoration(
                              color: isCancelled
                                  ? Colors.red.shade50
                                  : (isSub ? Colors.indigo.shade50 : Colors.green.shade50),
                              borderRadius: BorderRadius.circular(6),
                            ),
                            child: Text(
                              formatStatusLabel(statusStr),
                              style: TextStyle(
                                fontSize: 10,
                                fontWeight: FontWeight.bold,
                                color: isCancelled
                                    ? Colors.red.shade800
                                    : (isSub ? Colors.indigo.shade800 : Colors.green.shade800),
                              ),
                            ),
                          ),
                        ],
                      ),
                    );
                  }),
                ],

                const SizedBox(height: 28),

                // Section Title
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Expanded(
                      child: Text(
                        'Your Subjects',
                        style: theme.textTheme.headlineMedium?.copyWith(fontSize: 18),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                      decoration: BoxDecoration(
                        color: AppTheme.secondaryBlue.withValues(alpha: 0.1),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Text(
                        '${offeringsAsync.asData?.value.length ?? 0} Active',
                        style: const TextStyle(
                          color: AppTheme.secondaryBlue,
                          fontWeight: FontWeight.w600,
                          fontSize: 12,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Text(
                  'Choose a class or joint group to take attendance.',
                  style: theme.textTheme.bodyMedium,
                ),

                const SizedBox(height: 16),

                // Live Offerings List from Server
                offeringsAsync.when(
                  loading: () => const Center(
                    child: Padding(
                      padding: EdgeInsets.symmetric(vertical: 32.0),
                      child: Column(
                        children: [
                          CircularProgressIndicator(),
                          SizedBox(height: 12),
                          Text('Loading assigned subject offerings from server...'),
                        ],
                      ),
                    ),
                  ),
                  error: (err, stack) => Card(
                    color: AppTheme.errorRed.withValues(alpha: 0.05),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(12),
                      side: BorderSide(color: AppTheme.errorRed.withValues(alpha: 0.3)),
                    ),
                    child: Padding(
                      padding: const EdgeInsets.all(16.0),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: const [
                              Icon(Icons.cloud_off, color: AppTheme.errorRed, size: 20),
                              SizedBox(width: 8),
                              Text(
                                'Unable to Load Live Offerings',
                                style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.errorRed),
                              ),
                            ],
                          ),
                          const SizedBox(height: 8),
                          Text(
                            _friendlyOfferingsError(err),
                            style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
                          ),
                          const SizedBox(height: 12),
                          ElevatedButton.icon(
                            icon: const Icon(Icons.refresh, size: 16),
                            label: const Text('Retry Fetching Offerings'),
                            onPressed: () => ref.refresh(assignedOfferingsProvider),
                          ),
                        ],
                      ),
                    ),
                  ),
                  data: (offerings) {
                    if (offerings.isEmpty) {
                      return Card(
                        child: Padding(
                          padding: const EdgeInsets.all(24.0),
                          child: Column(
                            children: [
                              const Icon(Icons.school_outlined, size: 36, color: AppTheme.textMutedLight),
                              const SizedBox(height: 12),
                              const Text(
                                'No Subjects Assigned',
                                style: TextStyle(fontWeight: FontWeight.bold),
                              ),
                              const SizedBox(height: 4),
                              const Text(
                                'Contact your department coordinator if your classes are missing.',
                                textAlign: TextAlign.center,
                                style: TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
                              ),
                              const SizedBox(height: 12),
                              OutlinedButton.icon(
                                icon: const Icon(Icons.refresh, size: 16),
                                label: const Text('Refresh'),
                                onPressed: () => ref.refresh(assignedOfferingsProvider),
                              ),
                            ],
                          ),
                        ),
                      );
                    }

                    return Column(
                      children: offerings.map((offering) {
                        final isJoint = offering['isJointClass'] as bool? ?? false;
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 16.0),
                          child: Card(
                            child: Padding(
                              padding: const EdgeInsets.all(18.0),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                                        decoration: BoxDecoration(
                                          color: AppTheme.primaryNavy.withValues(alpha: 0.08),
                                          borderRadius: BorderRadius.circular(6),
                                        ),
                                        child: Text(
                                          offering['subjectCode'] as String? ?? 'SUB',
                                          style: const TextStyle(
                                            fontWeight: FontWeight.bold,
                                            fontSize: 12,
                                            color: AppTheme.primaryNavy,
                                          ),
                                        ),
                                      ),
                                      const Spacer(),
                                      if (isJoint)
                                        Container(
                                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                                          decoration: BoxDecoration(
                                            color: AppTheme.accentGold.withValues(alpha: 0.15),
                                            borderRadius: BorderRadius.circular(6),
                                          ),
                                          child: const Text(
                                            'Joint Class',
                                            style: TextStyle(
                                              fontWeight: FontWeight.bold,
                                              fontSize: 11,
                                              color: AppTheme.accentGold,
                                            ),
                                          ),
                                        ),
                                    ],
                                  ),
                                  const SizedBox(height: 10),
                                  Text(
                                    offering['subjectName'] as String? ?? 'Subject Offering',
                                    style: theme.textTheme.titleLarge?.copyWith(fontSize: 17),
                                  ),
                                  const SizedBox(height: 6),
                                  Text(
                                    offering['cohort'] as String? ?? 'Active Cohort',
                                    style: theme.textTheme.bodyMedium?.copyWith(color: AppTheme.textMutedLight),
                                  ),
                                  const SizedBox(height: 16),
                                  const Divider(height: 1),
                                  const SizedBox(height: 14),
                                  Wrap(
                                    alignment: WrapAlignment.spaceBetween,
                                    crossAxisAlignment: WrapCrossAlignment.center,
                                    spacing: 8,
                                    runSpacing: 10,
                                    children: [
                                      Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          const Icon(Icons.people_outline, size: 18, color: AppTheme.textMutedLight),
                                          const SizedBox(width: 6),
                                          Text(
                                            '${offering['enrolledCount'] ?? offering['enrolled_count'] ?? '—'} Enrolled Students',
                                            style: theme.textTheme.bodyMedium,
                                          ),
                                        ],
                                      ),
                                      ElevatedButton.icon(
                                        icon: const Icon(Icons.camera_alt_outlined, size: 18),
                                        label: const Text('Start Session'),
                                        onPressed: () => _startOffering(offering),
                                      ),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                          ),
                        );
                      }).toList(),
                    );
                  },
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

