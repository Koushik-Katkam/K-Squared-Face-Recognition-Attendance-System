import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/theme/app_theme.dart';
import '../../../logic/auth_provider.dart';
import '../../../logic/session_provider.dart';
import '../demo_visualizer_screen.dart';
import '../developer_student_manager_screen.dart';
import '../model_manager_screen.dart';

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
        title: const Text('K² Developer Console', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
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
                          const Text('Operator Identity & Endpoint', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          const SizedBox(height: 6),
                          Text('Email: ${auth.email ?? '-'} • Role: ${auth.role ?? 'DEVELOPER'}', style: const TextStyle(fontSize: 13)),
                          Text('Control Plane: ${api.baseUrl}', style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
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
                          const Text('Backend Readiness Telemetry', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          const SizedBox(height: 8),
                          _kvRow('Overall Status', _readiness['status']),
                          _kvRow('Database', _readiness['database']),
                          _kvRow('Worker Queue', _readiness['worker_queue']),
                          _kvRow('Storage Provider', _readiness['storage']),
                          _kvRow('Model Registry', _readiness['model_registry']),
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
                          const Text('SLOs & Circuit Breakers', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                          const SizedBox(height: 8),
                          Text(_slos.isEmpty ? 'No SLO samples recorded yet.' : _slos.toString(), style: const TextStyle(fontSize: 11, fontFamily: 'monospace')),
                          const Divider(),
                          Text(_breakers.isEmpty ? 'All circuit breakers closed.' : _breakers.toString(), style: const TextStyle(fontSize: 11, fontFamily: 'monospace')),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  const Text('Developer AI & Device Diagnostics', style: TextStyle(fontWeight: FontWeight.bold, color: AppTheme.primaryNavy)),
                  const SizedBox(height: 8),
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.hub_outlined, color: AppTheme.primaryNavy),
                      title: const Text('ONNX Model Manager & Benchmarks'),
                      subtitle: const Text('Inspect SFace / MobileFaceNet / Fine-Tuned SHA-256 digests'),
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const ModelManagerScreen())),
                    ),
                  ),
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.camera_enhance_outlined, color: Color(0xFF059669)),
                      title: const Text('Debug Face Visualizer'),
                      subtitle: const Text('Test Dual Fusion AI, ArcFace 512-D, SFace 128-D live'),
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DemoVisualizerScreen())),
                    ),
                  ),
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.storage_outlined, color: AppTheme.primaryNavy),
                      title: const Text('Local SQLCipher Biometric Gallery Inspector'),
                      subtitle: const Text('Manage local device embeddings & portrait cache'),
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DeveloperStudentManagerScreen())),
                    ),
                  ),
                ],
              ),
            ),
    );
  }

  Widget _kvRow(String key, dynamic val) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          Text(key, style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
          Flexible(child: Text('${val ?? '-'}', textAlign: TextAlign.end, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600))),
        ],
      ),
    );
  }
}
