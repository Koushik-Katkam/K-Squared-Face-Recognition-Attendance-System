import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';
import '../../core/ai/on_device_vision_service.dart';
import '../../core/database/local_database_service.dart';
import '../../core/network/bidirectional_sync_service.dart';
import '../../core/theme/app_theme.dart';
import '../../core/utils/kucet_roll_parser.dart';
import '../../logic/session_provider.dart';
import '../widgets/full_screen_image_viewer.dart';
import '../widgets/ui_formatters.dart';
import 'login_screen.dart';

class DeveloperStudentManagerScreen extends ConsumerStatefulWidget {
  const DeveloperStudentManagerScreen({super.key});

  @override
  ConsumerState<DeveloperStudentManagerScreen> createState() => _DeveloperStudentManagerScreenState();
}

enum _StudentSourceTab { phone, server }

class _DeveloperStudentManagerScreenState extends ConsumerState<DeveloperStudentManagerScreen> {
  final LocalDatabaseService _localDb = LocalDatabaseService();

  _StudentSourceTab _sourceTab = _StudentSourceTab.phone;
  List<Map<String, dynamic>> _students = [];
  bool _isLoading = true;
  bool _isCleaning = false;
  String? _errorMessage;
  String _searchQuery = '';
  String _selectedDepartment = 'ALL';
  String _selectedCohort = 'ALL';
  int _duplicateStudentCount = 0;
  int _duplicatePoseCount = 0;
  List<
      ({
        Map<String, dynamic> studentA,
        Map<String, dynamic> studentB,
        double similarity,
        bool exactPhotoMatch,
        String reason,
      })> _crossStudentConflicts = const [];
  Map<String, String> _conflictNoteByRoll = const {};

  final List<String> _departments = const [
    'ALL',
    'CIVIL',
    'CSE',
    'CSD',
    'MECH',
    'ECE',
    'EEE',
    'IT',
  ];

  final List<String> _academicYears = const [
    '2026-2030',
    '2025-2029',
    '2024-2028',
    '2023-2027',
    'First Year',
    'Second Year',
    'Third Year',
    'Final Year',
  ];

  DateTime? _lastObservedSyncAt;
  bool _syncListenerAttached = false;
  int _loadGeneration = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || _syncListenerAttached) return;
      _syncListenerAttached = true;
      final syncSvc = ref.read(bidirectionalSyncProvider);
      _lastObservedSyncAt = syncSvc.status.value.lastSyncedAt;
      syncSvc.status.addListener(_onSyncStatusChanged);
    });
    _loadStudents();
  }

  void _onSyncStatusChanged() {
    if (!mounted) return;
    final snap = ref.read(bidirectionalSyncProvider).status.value;
    if (!snap.isSyncing && snap.lastSyncedAt != null && snap.lastSyncedAt != _lastObservedSyncAt) {
      _lastObservedSyncAt = snap.lastSyncedAt;
      if (_sourceTab == _StudentSourceTab.phone) {
        unawaited(_refreshLocalOnlySilently(force: true));
      }
    }
  }

  Future<void> _loadStudents() async {
    final requestGen = ++_loadGeneration;
    final requestedTab = _sourceTab;
    setState(() {
      _isLoading = true;
      _errorMessage = null;
    });

    try {
      if (requestedTab == _StudentSourceTab.phone) {
        unawaited(
          ref.read(bidirectionalSyncProvider).checkAndAutoSync().then((_) {
            if (mounted && _sourceTab == _StudentSourceTab.phone) {
              _refreshLocalOnlySilently();
            }
          }),
        );
        final localRecords = await _localDb.loadAllLocalPhotoRecords();
        final dupReport = await _localDb.inspectAndDeduplicateLocalDatabase(dryRun: true);
        final crossConflicts = await _localDb.findCrossStudentDuplicateFaces();
        final noteMap = <String, String>{};
        for (final c in crossConflicts) {
          final rA = (c.studentA['roll_number'] as String? ?? '').trim().toUpperCase();
          final nA = (c.studentA['full_name'] as String? ?? 'Student').trim();
          final rB = (c.studentB['roll_number'] as String? ?? '').trim().toUpperCase();
          final nB = (c.studentB['full_name'] as String? ?? 'Student').trim();
          if (rA.isNotEmpty && rB.isNotEmpty) {
            noteMap.putIfAbsent(rA, () => 'Same person as $rB ($nB)');
            noteMap.putIfAbsent(rB, () => 'Same person as $rA ($nA)');
          }
        }
        if (!mounted || requestGen != _loadGeneration || _sourceTab != requestedTab) return;
        setState(() {
          _students = localRecords.map((s) {
            final b64 = (s['portrait_base64'] as String?)?.trim();
            return {
              'student_id': s['student_id'],
              'roll_number': s['roll_number'] ?? '',
              'full_name': s['full_name'] ?? 'Student',
              'department_code': (s['department'] ?? 'ALL').toString(),
              'academic_year': (s['academic_year'] ?? 'ALL').toString(),
              'reference_photo_base64': b64,
              'has_reference_photo': b64 != null && b64.isNotEmpty,
              'storage_kind': s['storage_kind'] ?? 'standalone',
              'source_label': s['source_label'] ?? 'Saved on Phone',
              'pose_count': s['pose_count'] ?? 1,
            };
          }).toList();
          _duplicateStudentCount = dupReport.duplicateStudents;
          _duplicatePoseCount = dupReport.duplicatePoses;
          _crossStudentConflicts = crossConflicts;
          _conflictNoteByRoll = noteMap;
          _isLoading = false;
        });
      } else {
        final api = ref.read(apiProvider);
        if ((api.authToken ?? '').isEmpty) {
          throw Exception('Please sign in first to view student photos stored on your college server.');
        }
        final serverRecords = await ref
            .read(bidirectionalSyncProvider)
            .fetchServerStudentsSnapshot()
            .timeout(const Duration(seconds: 60));
        // Trigger incremental check without duplicating full downloads if cursor isn't set yet.
        unawaited(ref.read(bidirectionalSyncProvider).checkAndAutoSync());
        if (!mounted || requestGen != _loadGeneration || _sourceTab != requestedTab) return;
        setState(() {
          _students = serverRecords.map((s) {
            final b64 = (s['portrait_base64'] as String?)?.trim();
            return {
              'student_id': s['student_id'],
              'roll_number': s['roll_number'] ?? '',
              'full_name': s['full_name'] ?? 'Student',
              'department_code': (s['department'] ?? 'ALL').toString(),
              'academic_year': (s['academic_year'] ?? 'ALL').toString(),
              'reference_photo_base64': b64,
              'has_reference_photo': b64 != null && b64.isNotEmpty,
              'storage_kind': 'server',
              'source_label': b64 != null && b64.isNotEmpty ? 'Saved on College Server' : 'Photo removed on server',
              'pose_count': 1,
            };
          }).toList();
          _duplicateStudentCount = 0;
          _duplicatePoseCount = 0;
          _crossStudentConflicts = const [];
          _conflictNoteByRoll = const {};
          _isLoading = false;
        });
      }
    } catch (e) {
      if (!mounted || requestGen != _loadGeneration || _sourceTab != requestedTab) return;
      setState(() {
        _errorMessage = e.toString().replaceFirst('Exception: ', '');
        _isLoading = false;
      });
    }
  }

  Future<void> _cleanDuplicates() async {
    setState(() => _isCleaning = true);
    try {
      final result = await _localDb.inspectAndDeduplicateLocalDatabase(dryRun: false);
      final crossConflicts = await _localDb.findCrossStudentDuplicateFaces();
      try {
        await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 6));
      } catch (_) {}
      if (!mounted) return;
      final totalCleaned = result.removedRecords;
      if (crossConflicts.isNotEmpty) {
        setState(() => _isCleaning = false);
        await _showCrossStudentResolutionDialog(crossConflicts);
        await _loadStudents();
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            totalCleaned > 0
                ? 'Removed $totalCleaned duplicate item${totalCleaned == 1 ? '' : 's'} from your phone.'
                : 'No duplicates found on this phone.',
          ),
          backgroundColor: totalCleaned > 0 ? AppTheme.statusMatched : AppTheme.primaryNavy,
        ),
      );
      await _loadStudents();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Could not remove duplicates: $e'), backgroundColor: AppTheme.errorRed),
      );
    } finally {
      if (mounted) setState(() => _isCleaning = false);
    }
  }

  Future<void> _showCrossStudentResolutionDialog(
    List<
        ({
          Map<String, dynamic> studentA,
          Map<String, dynamic> studentB,
          double similarity,
          bool exactPhotoMatch,
          String reason,
        })> conflicts,
  ) async {
    for (int idx = 0; idx < conflicts.length; idx++) {
      if (!mounted) return;
      final conflict = conflicts[idx];
      final a = conflict.studentA;
      final b = conflict.studentB;
      final bytesA = _decodeBase64Safe(a['portrait_base64'] as String?);
      final bytesB = _decodeBase64Safe(b['portrait_base64'] as String?);
      final nameA = (a['full_name'] as String? ?? 'Student A').trim();
      final rollA = (a['roll_number'] as String? ?? '').trim();
      final sidA = a['student_id'] as String? ?? '';
      final nameB = (b['full_name'] as String? ?? 'Student B').trim();
      final rollB = (b['roll_number'] as String? ?? '').trim();
      final sidB = b['student_id'] as String? ?? '';

      final action = await showModalBottomSheet<String>(
        context: context,
        isScrollControlled: true,
        backgroundColor: Colors.white,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
        ),
        builder: (ctx) => Padding(
          padding: const EdgeInsets.fromLTRB(20, 20, 20, 24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                'Same Person Under Different Names (${idx + 1}/${conflicts.length})',
                style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
              ),
              const SizedBox(height: 4),
              Text(
                '${conflict.reason}. Choose which entry is wrong so we do not double-count or mis-match.',
                style: const TextStyle(fontSize: 12.5, color: AppTheme.textMutedLight),
              ),
              const SizedBox(height: 14),
              Row(
                children: [
                  Expanded(
                    child: Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        border: Border.all(color: AppTheme.borderLight),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Column(
                        children: [
                          ClipRRect(
                            borderRadius: BorderRadius.circular(8),
                            child: Container(
                              height: 110,
                              width: double.infinity,
                              color: Colors.grey.shade200,
                              child: bytesA != null
                                  ? Image.memory(
                                      bytesA,
                                      fit: BoxFit.cover,
                                      alignment: const Alignment(0, -0.55),
                                      filterQuality: FilterQuality.high,
                                    )
                                  : const Icon(Icons.person_outline, size: 40),
                            ),
                          ),
                          const SizedBox(height: 8),
                          Text(rollA, style: const TextStyle(fontFamily: 'monospace', fontWeight: FontWeight.bold, fontSize: 12)),
                          Text(nameA, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                          const SizedBox(height: 8),
                          SizedBox(
                            width: double.infinity,
                            child: OutlinedButton(
                              onPressed: () => Navigator.pop(ctx, 'clear_a'),
                              child: const Text('Remove Photo', style: TextStyle(fontSize: 11.5)),
                            ),
                          ),
                          TextButton(
                            onPressed: () => Navigator.pop(ctx, 'delete_a'),
                            style: TextButton.styleFrom(foregroundColor: AppTheme.errorRed),
                            child: const Text('Delete Student', style: TextStyle(fontSize: 11.5)),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        border: Border.all(color: AppTheme.borderLight),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Column(
                        children: [
                          ClipRRect(
                            borderRadius: BorderRadius.circular(8),
                            child: Container(
                              height: 110,
                              width: double.infinity,
                              color: Colors.grey.shade200,
                              child: bytesB != null
                                  ? Image.memory(
                                      bytesB,
                                      fit: BoxFit.cover,
                                      alignment: const Alignment(0, -0.55),
                                      filterQuality: FilterQuality.high,
                                    )
                                  : const Icon(Icons.person_outline, size: 40),
                            ),
                          ),
                          const SizedBox(height: 8),
                          Text(rollB, style: const TextStyle(fontFamily: 'monospace', fontWeight: FontWeight.bold, fontSize: 12)),
                          Text(nameB, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                          const SizedBox(height: 8),
                          SizedBox(
                            width: double.infinity,
                            child: OutlinedButton(
                              onPressed: () => Navigator.pop(ctx, 'clear_b'),
                              child: const Text('Remove Photo', style: TextStyle(fontSize: 11.5)),
                            ),
                          ),
                          TextButton(
                            onPressed: () => Navigator.pop(ctx, 'delete_b'),
                            style: TextButton.styleFrom(foregroundColor: AppTheme.errorRed),
                            child: const Text('Delete Student', style: TextStyle(fontSize: 11.5)),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              TextButton(
                onPressed: () => Navigator.pop(ctx, 'skip'),
                child: const Text('Keep Both & Skip'),
              ),
            ],
          ),
        ),
      );

      if (action == 'clear_a' && sidA.isNotEmpty) {
        await _localDb.updateStandalonePortrait(studentId: sidA, portraitBase64: null);
      } else if (action == 'clear_b' && sidB.isNotEmpty) {
        await _localDb.updateStandalonePortrait(studentId: sidB, portraitBase64: null);
      } else if (action == 'delete_a' && sidA.isNotEmpty) {
        await _localDb.deleteStandaloneStudentRecord(studentId: sidA);
      } else if (action == 'delete_b' && sidB.isNotEmpty) {
        await _localDb.deleteStandaloneStudentRecord(studentId: sidB);
      } else if (action == null) {
        break;
      }
    }
    unawaited(ref.read(bidirectionalSyncProvider).syncNow());
  }

  void _viewStudentPhotoFullScreen(Map<String, dynamic> s) {
    final roll = (s['roll_number'] as String? ?? '').trim();
    final name = (s['full_name'] as String? ?? 'Student').trim();
    final b64 = (s['reference_photo_base64'] as String?)?.trim();
    final photoUrl = (s['photo_url'] as String? ?? s['reference_photo_url'] as String?)?.trim();
    final sourceLabel = s['source_label'] as String? ?? 'Student Photo';
    final storageKind = s['storage_kind'] as String? ?? 'standalone';
    final studentId = s['student_id'] as String? ?? roll;

    openFullScreenImageViewer(
      context,
      title: name,
      subtitle: '$roll · $sourceLabel',
      base64Data: b64,
      imageUrl: photoUrl,
      onReplace: storageKind == 'standalone' || storageKind == 'server'
          ? () => _openEditModal(s)
          : null,
      onDelete: (b64 != null && b64.isNotEmpty && (storageKind == 'standalone' || storageKind == 'server'))
          ? () => _confirmQuickRemovePhoto(studentId: studentId, storageKind: storageKind, name: name)
          : null,
    );
  }

  Future<void> _confirmQuickRemovePhoto({
    required String studentId,
    required String storageKind,
    required String name,
  }) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove Photo'),
        content: Text('Remove the saved photo for $name?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: AppTheme.errorRed, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      if (storageKind == 'standalone') {
        await _localDb.updateStandalonePortrait(studentId: studentId, portraitBase64: null);
      } else {
        await ref.read(apiProvider).deleteStudentPhoto(studentId: studentId);
      }
      if (mounted) {
        unawaited(ref.read(bidirectionalSyncProvider).syncNow());
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Photo removed.'), backgroundColor: AppTheme.statusMatched),
        );
      }
      await _loadStudents();
    } catch (e) {
      if (mounted) {
        unawaited(ref.read(bidirectionalSyncProvider).syncNow());
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not remove photo: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Map<String, int> get _rollCounts {
    final counts = <String, int>{};
    for (final s in _students) {
      final roll = (s['roll_number'] as String? ?? '').trim().toUpperCase();
      if (roll.isEmpty) continue;
      counts[roll] = (counts[roll] ?? 0) + 1;
    }
    return counts;
  }

  Future<void> _refreshLocalOnlySilently({bool force = false}) async {
    try {
      final localRecords = await _localDb.loadAllLocalPhotoRecords();
      final crossConflicts = await _localDb.findCrossStudentDuplicateFaces();
      final dupReport = await _localDb.inspectAndDeduplicateLocalDatabase(dryRun: true);
      final noteMap = <String, String>{};
      for (final c in crossConflicts) {
        final rA = (c.studentA['roll_number'] as String? ?? '').trim().toUpperCase();
        final nA = (c.studentA['full_name'] as String? ?? 'Student').trim();
        final rB = (c.studentB['roll_number'] as String? ?? '').trim().toUpperCase();
        final nB = (c.studentB['full_name'] as String? ?? 'Student').trim();
        if (rA.isNotEmpty && rB.isNotEmpty) {
          noteMap.putIfAbsent(rA, () => 'Same person as $rB ($nB)');
          noteMap.putIfAbsent(rB, () => 'Same person as $rA ($nA)');
        }
      }
      if (!mounted) return;
      if (!force &&
          localRecords.length == _students.length &&
          crossConflicts.length == _crossStudentConflicts.length) {
        return;
      }
      setState(() {
        _students = localRecords.map((s) {
          final b64 = (s['portrait_base64'] as String?)?.trim();
          return {
            'student_id': s['student_id'],
            'roll_number': s['roll_number'] ?? '',
            'full_name': s['full_name'] ?? 'Student',
            'department_code': (s['department'] ?? 'ALL').toString(),
            'academic_year': (s['academic_year'] ?? 'ALL').toString(),
            'reference_photo_base64': b64,
            'has_reference_photo': b64 != null && b64.isNotEmpty,
            'storage_kind': s['storage_kind'] ?? 'standalone',
            'source_label': s['source_label'] ?? 'Saved on Phone',
            'pose_count': s['pose_count'] ?? 1,
          };
        }).toList();
        _duplicateStudentCount = dupReport.duplicateStudents;
        _duplicatePoseCount = dupReport.duplicatePoses;
        _crossStudentConflicts = crossConflicts;
        _conflictNoteByRoll = noteMap;
      });
    } catch (_) {}
  }

  static String? _inferBatchFromRoll(String rollNumber) {
    return KucetRollParser.parse(rollNumber)?.batchRange;
  }

  static bool _matchesCohort(String rawYear, String selectedCohort, {String rollNumber = ''}) {
    if (selectedCohort == 'ALL') return true;
    var y = rawYear.trim().toLowerCase();
    if (y.isEmpty || y == 'all') {
      final inferred = _inferBatchFromRoll(rollNumber);
      if (inferred == null) return true;
      y = inferred.toLowerCase();
    }
    switch (selectedCohort) {
      case 'First Year':
        return y == '1' ||
            y.contains('1st') ||
            y.contains('first') ||
            y.contains('2026-2030') ||
            y.contains('class of 2030');
      case 'Second Year':
        return y == '2' ||
            y.contains('2nd') ||
            y.contains('second') ||
            y.contains('2025-2029') ||
            y.contains('class of 2029');
      case 'Third Year':
        return y == '3' ||
            y.contains('2024-2028') ||
            y.contains('class of 2028') ||
            ((y.contains('3rd') || y.contains('third')) && !y.contains('2027'));
      case 'Final Year':
        return y == '4' ||
            y.contains('4th') ||
            y.contains('fourth') ||
            y.contains('final') ||
            y.contains('2023-2027') ||
            y.contains('class of 2027') ||
            y.contains('2022-2026') ||
            y.contains('class of 2026');
      default:
        return y == selectedCohort.toLowerCase();
    }
  }

  static String _formatCohortLabel(String rawYear) {
    final y = rawYear.trim();
    switch (y.toLowerCase()) {
      case '1':
        return '1st Year';
      case '2':
        return '2nd Year';
      case '3':
        return '3rd Year';
      case '4':
        return 'Final Year';
      default:
        return y;
    }
  }

  List<Map<String, dynamic>> get _filteredStudents {
    return _students.where((s) {
      final roll = (s['roll_number'] as String? ?? '').toUpperCase();
      final name = (s['full_name'] as String? ?? '').toUpperCase();
      final dept = (s['department_code'] as String? ?? 'ALL').toUpperCase();
      final year = (s['academic_year'] as String? ?? 'ALL');

      final matchesQuery = _searchQuery.isEmpty ||
          roll.contains(_searchQuery.toUpperCase()) ||
          name.contains(_searchQuery.toUpperCase());

      final matchesDept = _selectedDepartment == 'ALL' || dept == _selectedDepartment || dept == 'ALL';
      final matchesCohort = _matchesCohort(year, _selectedCohort, rollNumber: roll);

      return matchesQuery && matchesDept && matchesCohort;
    }).toList();
  }

  void _openAddStudentModal() {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => _AddStudentSheet(
        departments: _departments.where((d) => d != 'ALL').toList(),
        academicYears: _academicYears,
        defaultDepartment: _selectedDepartment != 'ALL' ? _selectedDepartment : 'CSE',
        defaultYear: _selectedCohort != 'ALL' ? _selectedCohort : '2026-2030',
        onAdded: () {
          Navigator.pop(ctx);
          _loadStudents();
        },
      ),
    );
  }

  void _openEditModal(Map<String, dynamic> student) {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => _StudentEditSheet(
        student: student,
        departments: _departments.where((d) => d != 'ALL').toList(),
        academicYears: _academicYears,
        onUpdated: () {
          Navigator.pop(ctx);
          _loadStudents();
        },
      ),
    );
  }

  Uint8List? _decodeBase64Safe(String? raw) {
    if (raw == null || raw.trim().isEmpty) return null;
    try {
      final clean = raw.contains(',') ? raw.split(',').last : raw;
      return base64Decode(clean);
    } catch (_) {
      return null;
    }
  }

  @override
  void dispose() {
    if (_syncListenerAttached) {
      try {
        ref.read(bidirectionalSyncProvider).status.removeListener(_onSyncStatusChanged);
      } catch (_) {}
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final filtered = _filteredStudents;
    final rollCounts = _rollCounts;
    final hasAnyDuplicates = _duplicateStudentCount > 0 || _duplicatePoseCount > 0 || _crossStudentConflicts.isNotEmpty;

    return Scaffold(
      appBar: AppBar(
        title: const Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Student Photos', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
            Text(
              'View photos, edit details, or remove duplicates',
              style: TextStyle(fontSize: 11, color: Colors.white70),
            ),
          ],
        ),
        actions: [
          if (_sourceTab == _StudentSourceTab.phone)
            IconButton(
              icon: _isCleaning
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                    )
                  : const Icon(Icons.cleaning_services_outlined),
              tooltip: 'Check & Remove Duplicates',
              onPressed: _isCleaning ? null : _cleanDuplicates,
            ),
          IconButton(
            icon: const Icon(Icons.person_add_alt_1_rounded),
            tooltip: 'Add Student & Photo',
            onPressed: _openAddStudentModal,
          ),
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Refresh List',
            onPressed: _loadStudents,
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        backgroundColor: AppTheme.primaryNavy,
        foregroundColor: Colors.white,
        onPressed: _openAddStudentModal,
        icon: const Icon(Icons.person_add_alt_1_rounded),
        label: const Text('Add Student'),
      ),
      body: SafeArea(
        child: Column(
          children: [
            // Source Switcher: Phone vs Server
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
              child: SegmentedButton<_StudentSourceTab>(
                segments: const [
                  ButtonSegment(
                    value: _StudentSourceTab.phone,
                    label: Text('On This Phone'),
                    icon: Icon(Icons.smartphone_outlined, size: 16),
                  ),
                  ButtonSegment(
                    value: _StudentSourceTab.server,
                    label: Text('College Server'),
                    icon: Icon(Icons.cloud_outlined, size: 16),
                  ),
                ],
                selected: {_sourceTab},
                onSelectionChanged: (sel) {
                  setState(() => _sourceTab = sel.first);
                  _loadStudents();
                },
              ),
            ),

            // Sync Banner: shows actionable upload notice when signed out or when local changes are queued
            ValueListenableBuilder<SyncStatusSnapshot>(
              valueListenable: ref.read(bidirectionalSyncProvider).status,
              builder: (context, syncSnap, _) {
                final signedOut = (ref.read(apiProvider).authToken ?? '').isEmpty;
                if (!signedOut && syncSnap.pendingLocalChanges == 0 && !syncSnap.isSyncing) {
                  return const SizedBox.shrink();
                }
                final label = signedOut
                    ? (syncSnap.pendingLocalChanges > 0
                        ? '${syncSnap.pendingLocalChanges} local update(s) queued — Sign in as Staff to upload'
                        : 'Sign in once to enable automatic online sync')
                    : (syncSnap.isSyncing
                        ? syncSnap.label
                        : '${syncSnap.pendingLocalChanges} local update(s) ready to upload — Tap to sync');
                return Padding(
                  padding: const EdgeInsets.fromLTRB(16, 2, 16, 6),
                  child: InkWell(
                    onTap: () {
                      if (signedOut) {
                        Navigator.of(context).push(
                          MaterialPageRoute(builder: (_) => const LoginScreen()),
                        );
                      } else if (!syncSnap.isSyncing) {
                        unawaited(ref.read(bidirectionalSyncProvider).syncNow());
                      }
                    },
                    borderRadius: BorderRadius.circular(12),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                      decoration: BoxDecoration(
                        color: signedOut ? Colors.amber.shade50 : const Color(0xFFEFF6FF),
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(
                          color: signedOut ? Colors.amber.shade300 : const Color(0xFFBFDBFE),
                        ),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            signedOut ? Icons.cloud_off_rounded : Icons.cloud_upload_outlined,
                            size: 14,
                            color: signedOut ? Colors.amber.shade900 : AppTheme.primaryNavy,
                          ),
                          const SizedBox(width: 6),
                          Flexible(
                            child: Text(
                              label,
                              style: TextStyle(
                                fontSize: 11.5,
                                fontWeight: FontWeight.w600,
                                color: signedOut ? Colors.amber.shade900 : AppTheme.primaryNavy,
                              ),
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                );
              },
            ),

            // Duplicate Cleanup Banner
            if (_sourceTab == _StudentSourceTab.phone && hasAnyDuplicates)
              Container(
                margin: const EdgeInsets.fromLTRB(16, 4, 16, 6),
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                decoration: BoxDecoration(
                  color: Colors.amber.shade50,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: Colors.amber.shade400),
                ),
                child: Row(
                  children: [
                    Icon(Icons.content_copy_rounded, color: Colors.amber.shade900, size: 22),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Same person / duplicate photos found',
                            style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13, color: Colors.amber.shade900),
                          ),
                          Text(
                            '${_crossStudentConflicts.length} same-face conflict(s) · $_duplicateStudentCount duplicate row(s) · $_duplicatePoseCount extra angle(s)',
                            style: TextStyle(fontSize: 11, color: Colors.amber.shade900),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),
                    ElevatedButton(
                      onPressed: _isCleaning ? null : _cleanDuplicates,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: AppTheme.primaryNavy,
                        foregroundColor: Colors.white,
                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                        textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                      ),
                      child: const Text('Remove'),
                    ),
                  ],
                ),
              ),

            // Year / Batch Filter Chips
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
              child: SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    for (final entry in const [
                      ('ALL', 'All Batches'),
                      ('First Year', 'First Year'),
                      ('Second Year', 'Second Year'),
                      ('Third Year', 'Third Year'),
                      ('Final Year', 'Final Year'),
                    ]) ...[
                      ChoiceChip(
                        label: Text(entry.$2),
                        selected: _selectedCohort == entry.$1,
                        selectedColor: AppTheme.primaryNavy,
                        labelStyle: TextStyle(
                          color: _selectedCohort == entry.$1 ? Colors.white : AppTheme.textMainLight,
                          fontWeight: _selectedCohort == entry.$1 ? FontWeight.bold : FontWeight.normal,
                          fontSize: 12,
                        ),
                        onSelected: (val) {
                          if (val) setState(() => _selectedCohort = entry.$1);
                        },
                      ),
                      const SizedBox(width: 8),
                    ],
                  ],
                ),
              ),
            ),

            // Search Bar
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
              child: TextField(
                decoration: InputDecoration(
                  hintText: 'Search by roll number or name...',
                  prefixIcon: const Icon(Icons.search, size: 20),
                  suffixIcon: _searchQuery.isNotEmpty
                      ? IconButton(
                          icon: const Icon(Icons.clear, size: 18),
                          onPressed: () => setState(() => _searchQuery = ''),
                        )
                      : null,
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                  contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  isDense: true,
                ),
                onChanged: (val) => setState(() => _searchQuery = val),
              ),
            ),

            // Department Filter Chips
            SizedBox(
              height: 42,
              child: ListView.separated(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                scrollDirection: Axis.horizontal,
                itemCount: _departments.length,
                separatorBuilder: (_, __) => const SizedBox(width: 8),
                itemBuilder: (context, index) {
                  final dept = _departments[index];
                  final isSelected = _selectedDepartment == dept;
                  return ChoiceChip(
                    label: Text(dept, style: TextStyle(fontSize: 12, fontWeight: isSelected ? FontWeight.bold : FontWeight.normal)),
                    selected: isSelected,
                    selectedColor: AppTheme.primaryNavy,
                    labelStyle: TextStyle(color: isSelected ? Colors.white : AppTheme.textMainLight),
                    onSelected: (selected) {
                      if (selected) setState(() => _selectedDepartment = dept);
                    },
                  );
                },
              ),
            ),

            // Count Header
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 4),
              child: Row(
                children: [
                  Text(
                    '${filtered.length} Student${filtered.length == 1 ? '' : 's'}',
                    style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13, color: AppTheme.textMutedLight),
                  ),
                  const Spacer(),
                  const Flexible(
                    child: Text(
                      'Tap any photo to zoom',
                      style: TextStyle(fontSize: 11, color: AppTheme.secondaryBlue),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ],
              ),
            ),

            const Divider(height: 1),

            // Main List
            Expanded(
              child: _isLoading
                  ? const Center(child: CircularProgressIndicator())
                  : _errorMessage != null
                      ? Center(
                          child: Padding(
                            padding: const EdgeInsets.all(20),
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const Icon(Icons.cloud_off_rounded, color: AppTheme.errorRed, size: 36),
                                const SizedBox(height: 10),
                                Text(_errorMessage!, textAlign: TextAlign.center),
                                const SizedBox(height: 12),
                                ElevatedButton.icon(
                                  icon: const Icon(Icons.refresh, size: 16),
                                  label: const Text('Try Again'),
                                  onPressed: _loadStudents,
                                ),
                              ],
                            ),
                          ),
                        )
                      : filtered.isEmpty
                          ? const Center(
                              child: Text(
                                'No saved student photos found for this filter.',
                                style: TextStyle(color: AppTheme.textMutedLight),
                              ),
                            )
                          : ListView.separated(
                              padding: const EdgeInsets.fromLTRB(16, 8, 16, 92),
                              itemCount: filtered.length,
                              separatorBuilder: (_, __) => const SizedBox(height: 10),
                              itemBuilder: (context, index) {
                                final s = filtered[index];
                                final roll = (s['roll_number'] as String? ?? 'ROLL').trim();
                                final name = (s['full_name'] as String? ?? 'Student').trim();
                                final dept = (s['department_code'] as String? ?? 'ALL').trim();
                                final cohortYr = (s['academic_year'] as String? ?? '').trim();
                                final photoB64 = s['reference_photo_base64'] as String?;
                                final decodedBytes = _decodeBase64Safe(photoB64);
                                final hasPhoto = decodedBytes != null;
                                final sourceLabel = s['source_label'] as String? ?? '';
                                final poseCount = (s['pose_count'] as num?)?.toInt() ?? 1;
                                final isDupRoll = (rollCounts[roll.toUpperCase()] ?? 0) > 1;
                                final conflictNote = _conflictNoteByRoll[roll.toUpperCase()];

                                return Card(
                                  elevation: 0,
                                  shape: RoundedRectangleBorder(
                                    borderRadius: BorderRadius.circular(12),
                                    side: BorderSide(
                                      color: (isDupRoll || conflictNote != null) ? Colors.amber.shade500 : AppTheme.borderLight,
                                    ),
                                  ),
                                  child: InkWell(
                                    borderRadius: BorderRadius.circular(12),
                                    onTap: () => _openEditModal(s),
                                    child: Padding(
                                      padding: const EdgeInsets.all(12),
                                      child: Row(
                                        children: [
                                          // Clickable Thumbnail -> Full Screen Image Viewer
                                          GestureDetector(
                                            onTap: hasPhoto ? () => _viewStudentPhotoFullScreen(s) : null,
                                            child: Stack(
                                              children: [
                                                ClipRRect(
                                                  borderRadius: BorderRadius.circular(8),
                                                  child: Container(
                                                    width: 56,
                                                    height: 64,
                                                    color: Colors.grey.shade200,
                                                    child: hasPhoto
                                                        ? Image.memory(
                                                            decodedBytes,
                                                            fit: BoxFit.cover,
                                                            filterQuality: FilterQuality.high,
                                                            errorBuilder: (_, __, ___) => const Icon(Icons.broken_image, size: 24),
                                                          )
                                                        : Center(
                                                            child: Text(
                                                              name.isNotEmpty
                                                                  ? name.substring(0, 1).toUpperCase()
                                                                  : (roll.length >= 2 ? roll.substring(0, 2) : '?'),
                                                              style: const TextStyle(
                                                                fontWeight: FontWeight.bold,
                                                                fontSize: 18,
                                                                color: AppTheme.primaryNavy,
                                                              ),
                                                            ),
                                                          ),
                                                  ),
                                                ),
                                                if (hasPhoto)
                                                  Positioned(
                                                    right: 3,
                                                    bottom: 3,
                                                    child: Container(
                                                      padding: const EdgeInsets.all(2),
                                                      decoration: BoxDecoration(
                                                        color: Colors.black.withValues(alpha: 0.65),
                                                        borderRadius: BorderRadius.circular(4),
                                                      ),
                                                      child: const Icon(Icons.zoom_out_map, size: 12, color: Colors.white),
                                                    ),
                                                  ),
                                              ],
                                            ),
                                          ),
                                          const SizedBox(width: 14),

                                          // Details
                                          Expanded(
                                            child: Column(
                                              crossAxisAlignment: CrossAxisAlignment.start,
                                              children: [
                                                Wrap(
                                                  spacing: 6,
                                                  runSpacing: 4,
                                                  crossAxisAlignment: WrapCrossAlignment.center,
                                                  children: [
                                                    Text(
                                                      roll,
                                                      style: const TextStyle(
                                                        fontWeight: FontWeight.bold,
                                                        fontSize: 13,
                                                        fontFamily: 'monospace',
                                                      ),
                                                    ),
                                                    if (dept.isNotEmpty && dept != 'ALL')
                                                      Container(
                                                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                        decoration: BoxDecoration(
                                                          color: AppTheme.primaryNavy.withValues(alpha: 0.08),
                                                          borderRadius: BorderRadius.circular(4),
                                                        ),
                                                        child: Text(
                                                          dept,
                                                          style: const TextStyle(
                                                            fontWeight: FontWeight.bold,
                                                            fontSize: 10.5,
                                                            color: AppTheme.primaryNavy,
                                                          ),
                                                        ),
                                                      ),
                                                    if (cohortYr.isNotEmpty && cohortYr != 'ALL')
                                                      Container(
                                                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                        decoration: BoxDecoration(
                                                          color: AppTheme.accentGold.withValues(alpha: 0.14),
                                                          borderRadius: BorderRadius.circular(4),
                                                        ),
                                                        child: Text(
                                                          _formatCohortLabel(cohortYr),
                                                          style: const TextStyle(
                                                            fontWeight: FontWeight.w600,
                                                            fontSize: 10,
                                                            color: AppTheme.primaryNavy,
                                                          ),
                                                        ),
                                                      ),
                                                    if (isDupRoll || conflictNote != null)
                                                      Container(
                                                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                        decoration: BoxDecoration(
                                                          color: Colors.amber.shade100,
                                                          borderRadius: BorderRadius.circular(4),
                                                        ),
                                                        child: Text(
                                                          conflictNote ?? 'Duplicate',
                                                          style: TextStyle(
                                                            fontWeight: FontWeight.bold,
                                                            fontSize: 10,
                                                            color: Colors.amber.shade900,
                                                          ),
                                                        ),
                                                      ),
                                                  ],
                                                ),
                                                const SizedBox(height: 3),
                                                Text(
                                                  name,
                                                  style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14),
                                                ),
                                                const SizedBox(height: 3),
                                                Row(
                                                  children: [
                                                    Icon(
                                                      hasPhoto ? Icons.check_circle_rounded : Icons.info_outline,
                                                      size: 13,
                                                      color: hasPhoto ? AppTheme.statusMatched : Colors.amber.shade800,
                                                    ),
                                                    const SizedBox(width: 4),
                                                    Expanded(
                                                      child: Text(
                                                        hasPhoto
                                                            ? '$sourceLabel${poseCount > 1 ? ' · $poseCount angles' : ''}'
                                                            : 'No photo saved yet · $sourceLabel',
                                                        overflow: TextOverflow.ellipsis,
                                                        style: TextStyle(
                                                          fontSize: 11,
                                                          color: hasPhoto ? AppTheme.statusMatched : Colors.amber.shade900,
                                                          fontWeight: FontWeight.w500,
                                                        ),
                                                      ),
                                                    ),
                                                  ],
                                                ),
                                              ],
                                            ),
                                          ),

                                          if (hasPhoto)
                                            IconButton(
                                              icon: const Icon(Icons.fullscreen_rounded, size: 22, color: AppTheme.primaryNavy),
                                              tooltip: 'View Full Photo',
                                              onPressed: () => _viewStudentPhotoFullScreen(s),
                                            ),
                                          const Icon(Icons.edit_outlined, size: 20, color: AppTheme.secondaryBlue),
                                        ],
                                      ),
                                    ),
                                  ),
                                );
                              },
                            ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Edit Sheet supporting both phone-saved students and server-saved students.
class _StudentEditSheet extends ConsumerStatefulWidget {
  final Map<String, dynamic> student;
  final List<String> departments;
  final List<String> academicYears;
  final VoidCallback onUpdated;

  const _StudentEditSheet({
    required this.student,
    required this.departments,
    required this.academicYears,
    required this.onUpdated,
  });

  @override
  ConsumerState<_StudentEditSheet> createState() => _StudentEditSheetState();
}

class _StudentEditSheetState extends ConsumerState<_StudentEditSheet> {
  final LocalDatabaseService _localDb = LocalDatabaseService();
  late TextEditingController _nameController;
  late TextEditingController _rollController;
  late TextEditingController _emailController;
  late String _selectedDept;
  late String _selectedYear;

  Uint8List? _newPhotoBytes;
  bool _isSaving = false;
  String? _statusText;

  final ImagePicker _picker = ImagePicker();

  bool get _isStandaloneLocal => (widget.student['storage_kind'] as String?) == 'standalone';
  bool get _isServer => (widget.student['storage_kind'] as String?) == 'server';

  @override
  void initState() {
    super.initState();
    final s = widget.student;
    _nameController = TextEditingController(text: s['full_name'] as String? ?? '');
    _rollController = TextEditingController(text: s['roll_number'] as String? ?? '');
    _emailController = TextEditingController(
      text: _rollController.text.isEmpty ? '' : '${_rollController.text.toLowerCase()}@kucet.ac.in',
    );
    _selectedDept = (s['department_code'] as String? ?? 'CSE').toUpperCase();
    if (!widget.departments.contains(_selectedDept)) {
      _selectedDept = widget.departments.first;
    }
    final rawYear = (s['academic_year'] as String? ?? '').trim();
    _selectedYear = _normalizeDropdownYear(rawYear, _rollController.text, widget.academicYears);
  }

  static String _normalizeDropdownYear(String rawYear, String rollNumber, List<String> allowed) {
    final y = rawYear.trim().toLowerCase();
    String candidate;
    if (y.contains('2026-2030') || y.contains('2030') || y.contains('first') || y == '1' || y.contains('1st')) {
      candidate = '2026-2030';
    } else if (y.contains('2025-2029') || y.contains('2029') || y.contains('second') || y == '2' || y.contains('2nd')) {
      candidate = '2025-2029';
    } else if (y.contains('2024-2028') || y.contains('2028') || ((y.contains('3rd') || y.contains('third')) && !y.contains('2027'))) {
      candidate = '2024-2028';
    } else if (y.contains('2023-2027') || y.contains('2027') || y.contains('fourth') || y.contains('4th') || y == '4') {
      candidate = '2023-2027';
    } else {
      candidate = _DeveloperStudentManagerScreenState._inferBatchFromRoll(rollNumber) ?? rawYear;
    }
    return allowed.contains(candidate) ? candidate : allowed.first;
  }

  @override
  void dispose() {
    _nameController.dispose();
    _rollController.dispose();
    _emailController.dispose();
    super.dispose();
  }

  Uint8List? _existingBytes() {
    final raw = widget.student['reference_photo_base64'] as String?;
    if (raw == null || raw.trim().isEmpty) return null;
    try {
      return base64Decode(raw.contains(',') ? raw.split(',').last : raw);
    } catch (_) {
      return null;
    }
  }

  Future<void> _pickPhoto(ImageSource source) async {
    try {
      final XFile? file = await _picker.pickImage(
        source: source,
        imageQuality: 100,
        preferredCameraDevice: CameraDevice.front,
      );
      if (file == null) return;
      final bytes = await file.readAsBytes();
      setState(() {
        _newPhotoBytes = bytes;
      });
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Could not pick photo: $e'), backgroundColor: AppTheme.errorRed),
      );
    }
  }

  void _openPreviewFullScreen() {
    final currentBytes = _newPhotoBytes ?? _existingBytes();
    if (currentBytes == null) return;
    openFullScreenImageViewer(
      context,
      title: _nameController.text.trim().isEmpty ? 'Student Photo' : _nameController.text.trim(),
      subtitle: _rollController.text.trim().toUpperCase(),
      imageBytes: currentBytes,
    );
  }

  Future<void> _commitFullUpdate() async {
    final studentId = widget.student['student_id'] as String? ?? widget.student['roll_number'] as String;
    setState(() {
      _isSaving = true;
      _statusText = 'Saving changes...';
    });

    try {
      final cleanRoll = _rollController.text.trim().toUpperCase();
      final cleanName = _nameController.text.trim();
      if (cleanRoll.isEmpty || cleanName.isEmpty) {
        throw Exception('Student name and roll number are required.');
      }

      final bool savedLocally = _isStandaloneLocal || _newPhotoBytes != null;
      if (savedLocally) {
        if (_newPhotoBytes != null) {
          setState(() => _statusText = 'Updating photo & face templates...');
          try {
            await OnDeviceVisionService().enrollStandaloneFace(
              imageBytes: _newPhotoBytes!,
              rollNumber: cleanRoll,
              fullName: cleanName,
              department: _selectedDept,
              academicYear: _selectedYear,
              replacePrimaryEmbeddings: true,
            );
          } catch (_) {
            await _localDb.updateStandaloneStudentRecord(
              studentId: studentId,
              rollNumber: cleanRoll,
              fullName: cleanName,
              department: _selectedDept,
              academicYear: _selectedYear,
            );
            await _localDb.updateStandalonePortrait(
              studentId: studentId,
              portraitBase64: base64Encode(_newPhotoBytes!),
            );
          }
        } else {
          await _localDb.updateStandaloneStudentRecord(
            studentId: studentId,
            rollNumber: cleanRoll,
            fullName: cleanName,
            department: _selectedDept,
            academicYear: _selectedYear,
          );
        }
      } else {
        final api = ref.read(apiProvider);
        await api.updateStudentDetails(
          studentId: studentId,
          fullName: cleanName,
          rollNumber: cleanRoll,
          departmentCode: _selectedDept,
          academicYear: _selectedYear,
          institutionalEmail: _emailController.text.trim(),
        );
      }

      setState(() => _statusText = 'Syncing changes with college server...');
      bool syncedOnline = false;
      try {
        final syncRes = await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 30));
        syncedOnline = !syncRes.skipped;
      } catch (_) {}

      if (mounted) {
        final message = syncedOnline
            ? 'Saved $cleanRoll & synced photo/embeddings with college server.'
            : (savedLocally
                ? 'Saved $cleanRoll on phone (will sync online automatically).'
                : 'Saved $cleanRoll on college server (phone refresh did not finish).');
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(message),
            backgroundColor: AppTheme.statusMatched,
          ),
        );
        widget.onUpdated();
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _isSaving = false;
          _statusText = null;
        });
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not save changes: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Future<void> _deletePhoto() async {
    final studentId = widget.student['student_id'] as String? ?? widget.student['roll_number'] as String;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove Photo'),
        content: const Text(
          'Remove the saved photo for this student?',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: AppTheme.errorRed, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove Photo'),
          ),
        ],
      ),
    );

    if (confirmed == true) {
      try {
        if (_isStandaloneLocal) {
          await _localDb.updateStandalonePortrait(studentId: studentId, portraitBase64: null);
          try {
            await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 20));
          } catch (_) {}
        } else {
          await ref.read(apiProvider).deleteStudentPhoto(studentId: studentId);
          try {
            await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 20));
          } catch (_) {}
        }
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Photo removed.')),
          );
          widget.onUpdated();
        }
      } catch (e) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('Could not remove photo: $e'), backgroundColor: AppTheme.errorRed),
          );
        }
      }
    }
  }

  Future<void> _deleteStudent() async {
    final studentId = widget.student['student_id'] as String? ?? widget.student['roll_number'] as String;
    final roll = widget.student['roll_number'] as String? ?? '';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete Student'),
        content: Text(
          _isStandaloneLocal
              ? 'Remove $roll from this phone’s saved student list?'
              : 'Permanently delete student $roll from the college server?',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: AppTheme.errorRed, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete Student'),
          ),
        ],
      ),
    );

    if (confirmed == true) {
      try {
        if (_isStandaloneLocal) {
          await _localDb.deleteStandaloneIdentity(studentId);
        } else {
          await ref.read(apiProvider).deleteStudent(studentId: studentId);
        }
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Student deleted.')),
          );
          widget.onUpdated();
        }
      } catch (e) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('Could not delete student: $e'), backgroundColor: AppTheme.errorRed),
          );
        }
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final previewBytes = _newPhotoBytes ?? _existingBytes();
    final canModify = _isStandaloneLocal || _isServer;

    return Padding(
      padding: EdgeInsets.only(
        left: 20,
        right: 20,
        top: 20,
        bottom: MediaQuery.of(context).viewInsets.bottom + 20,
      ),
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              children: [
                const Icon(Icons.edit_note_rounded, color: AppTheme.primaryNavy, size: 24),
                const SizedBox(width: 10),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Student Details & Photo', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
                      Text('Tap thumbnail to view full photo', style: TextStyle(fontSize: 11, color: AppTheme.textMutedLight)),
                    ],
                  ),
                ),
                IconButton(icon: const Icon(Icons.close), onPressed: () => Navigator.pop(context)),
              ],
            ),

            const SizedBox(height: 14),
            const Divider(),
            const SizedBox(height: 10),

            const Text('Student Photo', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13)),
            const SizedBox(height: 8),

            Row(
              children: [
                GestureDetector(
                  onTap: previewBytes != null ? _openPreviewFullScreen : null,
                  child: Stack(
                    children: [
                      ClipRRect(
                        borderRadius: BorderRadius.circular(8),
                        child: Container(
                          width: 78,
                          height: 92,
                          color: Colors.grey.shade200,
                          child: previewBytes != null
                              ? Image.memory(previewBytes, fit: BoxFit.cover, filterQuality: FilterQuality.high)
                              : const Icon(Icons.person, size: 36, color: Colors.grey),
                        ),
                      ),
                      if (previewBytes != null)
                        Positioned(
                          right: 4,
                          bottom: 4,
                          child: Container(
                            padding: const EdgeInsets.all(3),
                            decoration: BoxDecoration(
                              color: Colors.black.withValues(alpha: 0.65),
                              borderRadius: BorderRadius.circular(4),
                            ),
                            child: const Icon(Icons.zoom_out_map, size: 14, color: Colors.white),
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _newPhotoBytes != null
                            ? 'New photo ready to save'
                            : (previewBytes != null ? 'Tap photo to view full screen' : 'No photo saved yet'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.bold,
                          color: _newPhotoBytes != null ? AppTheme.statusMatched : AppTheme.textMainLight,
                        ),
                      ),
                      if (canModify) ...[
                        const SizedBox(height: 8),
                        Wrap(
                          spacing: 8,
                          children: [
                            OutlinedButton.icon(
                              style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4)),
                              icon: const Icon(Icons.camera_alt_outlined, size: 14),
                              label: const Text('Camera', style: TextStyle(fontSize: 12)),
                              onPressed: () => _pickPhoto(ImageSource.camera),
                            ),
                            OutlinedButton.icon(
                              style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4)),
                              icon: const Icon(Icons.photo_library_outlined, size: 14),
                              label: const Text('Gallery', style: TextStyle(fontSize: 12)),
                              onPressed: () => _pickPhoto(ImageSource.gallery),
                            ),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
              ],
            ),

            const SizedBox(height: 18),

            TextFormField(
              controller: _nameController,
              enabled: canModify,
              decoration: const InputDecoration(
                labelText: 'Full Name *',
                border: OutlineInputBorder(),
                isDense: true,
              ),
            ),
            const SizedBox(height: 12),

            TextFormField(
              controller: _rollController,
              enabled: canModify,
              textCapitalization: TextCapitalization.characters,
              inputFormatters: [UpperCaseTextInputFormatter()],
              autocorrect: false,
              enableSuggestions: false,
              decoration: const InputDecoration(
                labelText: 'Roll Number *',
                border: OutlineInputBorder(),
                isDense: true,
              ),
            ),
            const SizedBox(height: 12),

            Row(
              children: [
                Expanded(
                  child: DropdownButtonFormField<String>(
                    value: _selectedDept,
                    decoration: const InputDecoration(labelText: 'Branch / Dept', border: OutlineInputBorder(), isDense: true),
                    items: widget.departments.map((d) => DropdownMenuItem(value: d, child: Text(d))).toList(),
                    onChanged: canModify
                        ? (val) {
                            if (val != null) setState(() => _selectedDept = val);
                          }
                        : null,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: DropdownButtonFormField<String>(
                    value: _selectedYear,
                    isExpanded: true,
                    decoration: const InputDecoration(labelText: 'Batch / Year', border: OutlineInputBorder(), isDense: true),
                    items: widget.academicYears.map((y) => DropdownMenuItem(value: y, child: Text(y, overflow: TextOverflow.ellipsis))).toList(),
                    onChanged: canModify
                        ? (val) {
                            if (val != null) setState(() => _selectedYear = val);
                          }
                        : null,
                  ),
                ),
              ],
            ),

            if (_isServer) ...[
              const SizedBox(height: 12),
              TextFormField(
                controller: _emailController,
                decoration: const InputDecoration(
                  labelText: 'Institutional Email',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ],

            if (canModify) ...[
              const SizedBox(height: 20),
              SizedBox(
                width: double.infinity,
                height: 48,
                child: ElevatedButton.icon(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppTheme.primaryNavy,
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                  icon: _isSaving
                      ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                      : const Icon(Icons.save_rounded, size: 20),
                  label: Text(
                    _isSaving ? (_statusText ?? 'Saving...') : 'Save Changes',
                    style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14),
                  ),
                  onPressed: _isSaving ? null : _commitFullUpdate,
                ),
              ),
              const SizedBox(height: 16),
              const Divider(),
              if (_isStandaloneLocal && (widget.student['pose_count'] as int? ?? 0) > 0) ...[
                const SizedBox(height: 8),
                SizedBox(
                  width: double.infinity,
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppTheme.secondaryBlue,
                      side: const BorderSide(color: AppTheme.secondaryBlue),
                    ),
                    icon: const Icon(Icons.cleaning_services_outlined, size: 16),
                    label: Text(
                      'Reset Extra Saved Angles (${widget.student['pose_count']})',
                      style: const TextStyle(fontSize: 12),
                    ),
                    onPressed: () async {
                      final sid = widget.student['student_id'] as String? ?? '';
                      if (sid.isEmpty) return;
                      final cleared = await _localDb.clearExtraTemplatesForStudent(sid);
                      if (!context.mounted) return;
                      ScaffoldMessenger.of(context).showSnackBar(
                        SnackBar(content: Text('Cleared $cleared extra saved angle(s).')),
                      );
                      widget.onUpdated();
                    },
                  ),
                ),
              ],
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: AppTheme.accentGold,
                        side: const BorderSide(color: AppTheme.accentGold),
                      ),
                      icon: const Icon(Icons.image_not_supported_outlined, size: 16),
                      label: const Text('Remove Photo', style: TextStyle(fontSize: 12)),
                      onPressed: _deletePhoto,
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: AppTheme.errorRed,
                        side: const BorderSide(color: AppTheme.errorRed),
                      ),
                      icon: const Icon(Icons.delete_forever_rounded, size: 16),
                      label: const Text('Delete Student', style: TextStyle(fontSize: 12)),
                      onPressed: _deleteStudent,
                    ),
                  ),
                ],
              ),
            ] else ...[
              const SizedBox(height: 16),
              const Text(
                'This photo comes from a downloaded Offline Class Pack. Re-download the pack in Offline Classes to update it.',
                style: TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Modal Sheet enabling Developer/Staff to add a brand-new student photo & templates directly.
class _AddStudentSheet extends ConsumerStatefulWidget {
  final List<String> departments;
  final List<String> academicYears;
  final String defaultDepartment;
  final String defaultYear;
  final VoidCallback onAdded;

  const _AddStudentSheet({
    required this.departments,
    required this.academicYears,
    required this.defaultDepartment,
    required this.defaultYear,
    required this.onAdded,
  });

  @override
  ConsumerState<_AddStudentSheet> createState() => _AddStudentSheetState();
}

class _AddStudentSheetState extends ConsumerState<_AddStudentSheet> {
  final TextEditingController _nameController = TextEditingController();
  final TextEditingController _rollController = TextEditingController();
  final ImagePicker _picker = ImagePicker();

  late String _selectedDept;
  late String _selectedYear;
  bool _deptManuallyChosen = false;
  bool _yearManuallyChosen = false;
  Uint8List? _photoBytes;
  bool _isSaving = false;
  String? _statusText;

  @override
  void initState() {
    super.initState();
    _selectedDept = widget.departments.contains(widget.defaultDepartment)
        ? widget.defaultDepartment
        : widget.departments.first;
    _selectedYear = _StudentEditSheetState._normalizeDropdownYear(
      widget.defaultYear,
      '',
      widget.academicYears,
    );
    _rollController.addListener(_onRollChanged);
  }

  void _onRollChanged() {
    if (!mounted) return;
    final info = KucetRollParser.parse(_rollController.text);
    if (info == null) return;
    bool changed = false;
    String nextDept = _selectedDept;
    String nextYear = _selectedYear;
    if (!_deptManuallyChosen && info.departmentCode != null && widget.departments.contains(info.departmentCode)) {
      if (info.departmentCode != nextDept) {
        nextDept = info.departmentCode!;
        changed = true;
      }
    }
    if (!_yearManuallyChosen && widget.academicYears.contains(info.batchRange)) {
      if (info.batchRange != nextYear) {
        nextYear = info.batchRange;
        changed = true;
      }
    }
    if (changed) {
      setState(() {
        _selectedDept = nextDept;
        _selectedYear = nextYear;
      });
    }
  }

  @override
  void dispose() {
    _rollController.removeListener(_onRollChanged);
    _nameController.dispose();
    _rollController.dispose();
    super.dispose();
  }

  Future<void> _pickPhoto(ImageSource source) async {
    try {
      final XFile? file = await _picker.pickImage(
        source: source,
        imageQuality: 100,
        preferredCameraDevice: CameraDevice.front,
      );
      if (file == null) return;
      final bytes = await file.readAsBytes();
      if (mounted) {
        setState(() => _photoBytes = bytes);
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not pick photo: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Future<void> _saveNewStudent() async {
    final cleanName = _nameController.text.trim();
    final cleanRoll = _rollController.text.trim().toUpperCase();
    if (cleanName.isEmpty || cleanRoll.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Enter student full name and roll number.'), backgroundColor: AppTheme.errorRed),
      );
      return;
    }
    if (_photoBytes == null || _photoBytes!.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Capture or pick a student photo first.'), backgroundColor: AppTheme.errorRed),
      );
      return;
    }

    setState(() {
      _isSaving = true;
      _statusText = 'Extracting face templates...';
    });

    try {
      await OnDeviceVisionService().enrollStandaloneFace(
        imageBytes: _photoBytes!,
        rollNumber: cleanRoll,
        fullName: cleanName,
        department: _selectedDept,
        academicYear: _selectedYear,
        replacePrimaryEmbeddings: true,
      );

      setState(() => _statusText = 'Uploading photo & templates to server...');
      bool syncedOnline = false;
      try {
        final syncRes = await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 30));
        syncedOnline = !syncRes.skipped;
      } catch (_) {}

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              syncedOnline
                  ? 'Added $cleanName ($cleanRoll) locally & uploaded to server + Cloudinary!'
                  : 'Added $cleanName ($cleanRoll) on phone (will sync online automatically).',
            ),
            backgroundColor: AppTheme.statusMatched,
          ),
        );
        widget.onAdded();
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _isSaving = false;
          _statusText = null;
        });
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not add student: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.only(
        left: 20,
        right: 20,
        top: 20,
        bottom: MediaQuery.of(context).viewInsets.bottom + 20,
      ),
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              children: [
                const Icon(Icons.person_add_alt_1_rounded, color: AppTheme.primaryNavy),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    'Add Student & Photo',
                    style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                  ),
                ),
                IconButton(icon: const Icon(Icons.close), onPressed: () => Navigator.pop(context)),
              ],
            ),
            const Divider(),
            const SizedBox(height: 8),
            Row(
              children: [
                GestureDetector(
                  onTap: _photoBytes == null
                      ? null
                      : () => openFullScreenImageViewer(
                            context,
                            title: _nameController.text.trim().isEmpty ? 'New Student Photo' : _nameController.text.trim(),
                            subtitle: _rollController.text.trim().toUpperCase(),
                            imageBytes: _photoBytes,
                          ),
                  child: Container(
                    width: 84,
                    height: 84,
                    decoration: BoxDecoration(
                      color: Colors.grey.shade200,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: AppTheme.borderLight),
                    ),
                    child: _photoBytes != null
                        ? ClipRRect(
                            borderRadius: BorderRadius.circular(11),
                            child: Image.memory(_photoBytes!, fit: BoxFit.cover, filterQuality: FilterQuality.high),
                          )
                        : const Icon(Icons.add_a_photo_outlined, size: 34, color: Colors.grey),
                  ),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      OutlinedButton.icon(
                        icon: const Icon(Icons.camera_alt_outlined, size: 16),
                        label: const Text('Camera', style: TextStyle(fontSize: 12)),
                        onPressed: _isSaving ? null : () => _pickPhoto(ImageSource.camera),
                      ),
                      OutlinedButton.icon(
                        icon: const Icon(Icons.photo_library_outlined, size: 16),
                        label: const Text('Gallery', style: TextStyle(fontSize: 12)),
                        onPressed: _isSaving ? null : () => _pickPhoto(ImageSource.gallery),
                      ),
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),
            TextField(
              controller: _nameController,
              decoration: const InputDecoration(
                labelText: 'Full Name *',
                border: OutlineInputBorder(),
                isDense: true,
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _rollController,
              textCapitalization: TextCapitalization.characters,
              inputFormatters: [UpperCaseTextInputFormatter()],
              autocorrect: false,
              enableSuggestions: false,
              decoration: const InputDecoration(
                labelText: 'Roll Number *',
                hintText: 'e.g. 24567T0901 or 255673069L',
                border: OutlineInputBorder(),
                isDense: true,
              ),
            ),
            ValueListenableBuilder<TextEditingValue>(
              valueListenable: _rollController,
              builder: (_, value, __) {
                final info = KucetRollParser.parse(value.text);
                if (info == null) return const SizedBox.shrink();
                return Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Container(
                    width: double.infinity,
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                    decoration: BoxDecoration(
                      color: const Color(0xFFEFF6FF),
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: const Color(0xFFBFDBFE)),
                    ),
                    child: Text(
                      [
                        if (info.departmentCode != null) 'Dept: ${info.departmentCode}',
                        'Batch: ${info.yearFilterLabel} (${info.batchRange})',
                        if (info.isLateral) 'Lateral Entry (${info.degreeWindow})',
                      ].join(' · '),
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFF1E3A8A),
                      ),
                    ),
                  ),
                );
              },
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: DropdownButtonFormField<String>(
                    value: _selectedDept,
                    decoration: const InputDecoration(labelText: 'Branch / Dept', border: OutlineInputBorder(), isDense: true),
                    items: widget.departments.map((d) => DropdownMenuItem(value: d, child: Text(d))).toList(),
                    onChanged: _isSaving
                        ? null
                        : (v) => setState(() {
                              _selectedDept = v!;
                              _deptManuallyChosen = true;
                            }),
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: DropdownButtonFormField<String>(
                    value: _selectedYear,
                    isExpanded: true,
                    decoration: const InputDecoration(labelText: 'Batch / Year', border: OutlineInputBorder(), isDense: true),
                    items: widget.academicYears.map((y) => DropdownMenuItem(value: y, child: Text(y, overflow: TextOverflow.ellipsis))).toList(),
                    onChanged: _isSaving
                        ? null
                        : (v) => setState(() {
                              _selectedYear = v!;
                              _yearManuallyChosen = true;
                            }),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),
            SizedBox(
              width: double.infinity,
              height: 46,
              child: ElevatedButton.icon(
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppTheme.primaryNavy,
                  foregroundColor: Colors.white,
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                ),
                icon: _isSaving
                    ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                    : const Icon(Icons.cloud_upload_outlined, size: 20),
                label: Text(
                  _isSaving ? (_statusText ?? 'Saving...') : 'Save Student & Sync',
                  style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14),
                ),
                onPressed: _isSaving ? null : _saveNewStudent,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
