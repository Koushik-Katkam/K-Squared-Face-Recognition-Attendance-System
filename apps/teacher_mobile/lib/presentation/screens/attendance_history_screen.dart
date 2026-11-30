import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/theme/app_theme.dart';
import '../../logic/session_provider.dart';

class AttendanceHistoryScreen extends ConsumerStatefulWidget {
  const AttendanceHistoryScreen({super.key});

  @override
  ConsumerState<AttendanceHistoryScreen> createState() => _AttendanceHistoryScreenState();
}

class _AttendanceHistoryScreenState extends ConsumerState<AttendanceHistoryScreen> {
  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _sessions = [];
  final Map<String, Map<String, dynamic>> _verifiedReceipts = {};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadHistory());
  }

  Future<void> _loadHistory() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = ref.read(apiProvider);
      final sessions = await api.getRecentSessions(limit: 25);
      if (!mounted) return;
      setState(() {
        _sessions = sessions;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = 'Unable to load attendance history: $e';
        _loading = false;
      });
    }
  }

  Future<void> _verifyReceipt(String sessionId) async {
    try {
      final api = ref.read(apiProvider);
      final result = await api.verifySessionReceipt(sessionId);
      if (!mounted || result == null) return;
      setState(() {
        _verifiedReceipts[sessionId] = result;
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            result['is_valid'] == true
                ? 'Receipt HMAC & ledger verified (${result['total_present_records']} present).'
                : 'Receipt verification warning: signature/ledger mismatch.',
          ),
          backgroundColor: result['is_valid'] == true ? AppTheme.statusMatched : AppTheme.errorRed,
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Receipt check failed: $e'), backgroundColor: AppTheme.errorRed),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Attendance History & Receipts'),
        actions: [
          IconButton(icon: const Icon(Icons.refresh_rounded), onPressed: _loadHistory),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_error!)))
              : _sessions.isEmpty
                  ? const Center(
                      child: Padding(
                        padding: EdgeInsets.all(24),
                        child: Text('No attendance sessions recorded for this account yet.'),
                      ),
                    )
                  : ListView.separated(
                      padding: const EdgeInsets.all(16),
                      itemCount: _sessions.length,
                      separatorBuilder: (_, __) => const SizedBox(height: 10),
                      itemBuilder: (context, idx) {
                        final s = _sessions[idx];
                        final id = s['id']?.toString() ?? '';
                        final state = s['state']?.toString() ?? 'UNKNOWN';
                        final dateStr = s['session_date']?.toString() ?? '';
                        final verified = _verifiedReceipts[id];
                        final isFinalized = state == 'FINALIZED';

                        return Card(
                          elevation: 0,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(12),
                            side: BorderSide(color: Colors.grey.shade300),
                          ),
                          child: Padding(
                            padding: const EdgeInsets.all(14),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Row(
                                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                  children: [
                                    Text(
                                      'Session $dateStr',
                                      style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14),
                                    ),
                                    Container(
                                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                      decoration: BoxDecoration(
                                        color: isFinalized ? Colors.green.shade50 : Colors.amber.shade50,
                                        borderRadius: BorderRadius.circular(6),
                                      ),
                                      child: Text(
                                        state,
                                        style: TextStyle(
                                          fontSize: 10,
                                          fontWeight: FontWeight.bold,
                                          color: isFinalized ? Colors.green.shade800 : Colors.amber.shade900,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  'ID: ${id.length > 12 ? id.substring(0, 12) : id} • Planned Units: ${s['planned_units'] ?? 1}',
                                  style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
                                ),
                                if (verified != null) ...[
                                  const SizedBox(height: 8),
                                  Text(
                                    'Receipt: ${verified['is_valid'] == true ? "VALID" : "INVALID"} • '
                                    'Present ${verified['total_present_records']} / Absent ${verified['total_absent_records']}',
                                    style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w600,
                                      color: verified['is_valid'] == true ? Colors.green.shade800 : AppTheme.errorRed,
                                    ),
                                  ),
                                ],
                                if (isFinalized) ...[
                                  const SizedBox(height: 8),
                                  Align(
                                    alignment: Alignment.centerRight,
                                    child: TextButton.icon(
                                      onPressed: () => _verifyReceipt(id),
                                      icon: const Icon(Icons.verified_outlined, size: 16),
                                      label: const Text('Verify Receipt'),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        );
                      },
                    ),
    );
  }
}
