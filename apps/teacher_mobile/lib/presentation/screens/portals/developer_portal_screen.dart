import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/auth_provider.dart';
import '../../../logic/session_provider.dart';
import '../demo_visualizer_screen.dart';
import '../developer_student_manager_screen.dart';
import '../model_manager_screen.dart';
import '../../widgets/ui_formatters.dart';

/// Technical Operator / Developer Console inside mobile (strictly scoped away from institutional ledger tables).
class DeveloperPortalScreen extends ConsumerStatefulWidget {
  final bool embeddedPreview;
  const DeveloperPortalScreen({super.key, this.embeddedPreview = false});

  @override
  ConsumerState<DeveloperPortalScreen> createState() => _DeveloperPortalScreenState();
}

class _DeveloperPortalScreenState extends ConsumerState<DeveloperPortalScreen> {
  bool _loading = true;
  String? _error;
  Map<String, dynamic> _readiness = {};
  Map<String, dynamic> _slos = {};
  Map<String, dynamic> _breakers = {};

  @override
  void initState() {
    super.initState();
    _loadTelemetry();
  }

  Future<void> _loadTelemetry() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final api = ref.read(apiProvider);
    try {
      final results = await Future.wait([
        api.getReadinessDetails(),
        api.getSloMetrics(),
        api.getCircuitBreakers(),
      ]);
      if (mounted) {
        setState(() {
          _readiness = results[0];
          _slos = results[1];
          _breakers = results[2];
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

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authProvider);
    final api = ref.read(apiProvider);

    return Scaffold(
      backgroundColor: AppTheme.backgroundLight,
      appBar: AppBar(
        backgroundColor: const Color(0xFF0F172A),
        foregroundColor: Colors.white,
        title: const Text('System Diagnostics', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
        actions: [
          IconButton(icon: const Icon(Icons.refresh), onPressed: _loadTelemetry),
          if (!widget.embeddedPreview)
            IconButton(icon: const Icon(Icons.logout), onPressed: () => ref.read(authProvider.notifier).logout()),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _loadTelemetry,
              child: ListView(
                padding: const EdgeInsets.all(16),
                children: [
                  if (_error != null)
                    Card(
                      color: Colors.red.shade50,
                      child: Padding(padding: const EdgeInsets.all(12), child: Text(_error!, style: const TextStyle(color: AppTheme.errorRed))),
                    ),
                  Card(
                    elevation: 0,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: AppTheme.borderLight)),
                    child: Padding(
                      padding: const EdgeInsets.all(16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text('Account & Endpoint', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          const SizedBox(height: 6),
                          _kvRow('Signed In', auth.email ?? '-'),
                          _kvRow('Role', formatRoleLabel(auth.role ?? 'DEVELOPER')),
                          _kvRow('Server', api.baseUrl),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  Card(
                    elevation: 0,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: AppTheme.borderLight)),
                    child: Padding(
                      padding: const EdgeInsets.all(16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text('Service Health', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          const SizedBox(height: 8),
                          _kvRow('Overall', _readiness['status']),
                          _kvRow('Database', _readiness['database']),
                          _kvRow('Worker Queue', _readiness['worker_queue']),
                          _kvRow('Storage', _readiness['storage']),
                          _kvRow('Models', _readiness['model_registry']),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  Card(
                    elevation: 0,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: AppTheme.borderLight)),
                    child: Padding(
                      padding: const EdgeInsets.all(16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text('System Status', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          const SizedBox(height: 8),
                          ..._buildReadableDiagnostics(),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  const Text('Tools', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                  const SizedBox(height: 8),
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.hub_outlined, color: AppTheme.primaryNavy),
                      title: const Text('Recognition Models'),
                      subtitle: const Text('Verify weights and SHA-256 checksums'),
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const ModelManagerScreen())),
                    ),
                  ),
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.camera_enhance_outlined, color: Color(0xFF059669)),
                      title: const Text('Face Recognition Preview'),
                      subtitle: const Text('Test camera detection & matching live'),
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DemoVisualizerScreen())),
                    ),
                  ),
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.photo_library_outlined, color: AppTheme.primaryNavy),
                      title: const Text('Student Photos'),
                      subtitle: const Text('View synced photos, edit details, or remove duplicates'),
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DeveloperStudentManagerScreen())),
                    ),
                  ),
                ],
              ),
            ),
    );
  }

  List<Widget> _buildReadableDiagnostics() {
    final rows = <Widget>[];
    final metrics = _slos['metrics'] ?? _slos['items'] ?? _slos['slos'];
    if (metrics is List && metrics.isNotEmpty) {
      for (final item in metrics) {
        if (item is Map) {
          final label = (item['name'] ?? formatStatusLabel(item['id']?.toString() ?? 'Metric')).toString();
          final perf = item['current_performance'];
          final target = item['target_percentage'];
          final rawStatus = (item['status'] ?? '').toString().toUpperCase();
          final valueText = perf != null
              ? '$perf%'
              : (rawStatus == 'NO_DATA' || rawStatus.isEmpty)
                  ? (target != null ? 'Ready ($target% target)' : 'Ready')
                  : formatStatusLabel(rawStatus);
          rows.add(_kvRow(label, valueText));
        }
      }
    } else if (_slos.isNotEmpty) {
      for (final e in _slos.entries) {
        if (e.value is! List && e.value is! Map) {
          rows.add(_kvRow(formatStatusLabel(e.key), e.value));
        }
      }
    }

    if (rows.isNotEmpty && _breakers.isNotEmpty) {
      rows.add(const Divider(height: 16));
    }

    if (_breakers.isNotEmpty) {
      final listVal = _breakers['circuit_breakers'] ?? _breakers['breakers'];
      if (listVal is List) {
        for (final b in listVal) {
          if (b is Map) {
            final name = _friendlyComponentName((b['name'] ?? 'Service').toString());
            final state = (b['state'] ?? 'CLOSED').toString().toUpperCase();
            final failures = (b['failure_count'] as num?)?.toInt() ?? 0;
            rows.add(_kvRow(name, state == 'CLOSED' && failures == 0 ? 'Healthy' : '$state ($failures errors)'));
          }
        }
      } else {
        for (final e in _breakers.entries) {
          final val = e.value;
          final name = _friendlyComponentName(e.key);
          if (val is Map) {
            final state = (val['state'] ?? 'CLOSED').toString().toUpperCase();
            final failures = (val['failure_count'] as num?)?.toInt() ?? 0;
            rows.add(_kvRow(name, state == 'CLOSED' && failures == 0 ? 'Healthy' : '$state ($failures errors)'));
          } else {
            rows.add(_kvRow(name, val));
          }
        }
      }
    }

    if (rows.isEmpty) {
      rows.add(const Text('All services running normally.', style: TextStyle(fontSize: 12, color: AppTheme.textMutedLight)));
    }
    return rows;
  }

  String _friendlyComponentName(String raw) {
    final lower = raw.trim().toLowerCase();
    if (lower.contains('cloudinary') || lower.contains('storage')) return 'Cloud Photo Storage';
    if (lower.contains('database') || lower.contains('postgres')) return 'College Database';
    return formatStatusLabel(raw);
  }

  String _formatMetricValue(dynamic val) {
    if (val == null) return '-';
    if (val is Map) {
      if (val.containsKey('status')) return formatStatusLabel(val['status']?.toString());
      return 'Healthy';
    }
    if (val is List) return '${val.length} active';
    if (val is String && val.contains('_')) return formatStatusLabel(val);
    return '$val';
  }

  Widget _kvRow(String key, dynamic val) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          Text(key, style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
          const SizedBox(width: 12),
          Flexible(child: Text(_formatMetricValue(val), textAlign: TextAlign.end, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600))),
        ],
      ),
    );
  }
}
