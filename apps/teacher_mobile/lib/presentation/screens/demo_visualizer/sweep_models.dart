import 'dart:typed_data';
import 'package:flutter/material.dart';
import '../../../data/models/domain_contracts.dart';

enum OverlayDisplayMode {
  clean,     // Clean focus: compact student name pill on matched, minimal ? dot on unknown
  boxesOnly, // Colored bounding boxes only, zero text (100% face visibility)
  rawPhoto,  // Clean raw photograph without overlays
}

class SweepFrame {
  final Uint8List bytes;
  final String name;
  final Size? pixelSize;
  DemoAnalysisResponse? analysis;
  bool isAnalyzing;
  String? analysisStatus;
  String? error;

  SweepFrame({
    required this.bytes,
    required this.name,
    this.pixelSize,
    this.analysis,
    this.isAnalyzing = false,
    this.analysisStatus,
    this.error,
  });
}

class MetricPill extends StatelessWidget {
  final String label;
  final int count;
  final Color color;

  const MetricPill({
    super.key,
    required this.label,
    required this.count,
    required this.color,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: color.withValues(alpha: 0.3)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('$count', style: TextStyle(fontWeight: FontWeight.bold, color: color, fontSize: 12)),
          const SizedBox(width: 4),
          Text(label, style: TextStyle(fontSize: 10, color: color, fontWeight: FontWeight.w500)),
        ],
      ),
    );
  }
}
