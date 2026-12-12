import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import '../../core/ai/image_enhancer.dart';
import '../../core/theme/app_theme.dart';

/// Opens a dynamic, zoomable full-screen photo viewer with automatic HD enhancement
/// for any student portrait, classroom crop, or locally saved reference photo.
Future<void> openFullScreenImageViewer(
  BuildContext context, {
  required String title,
  String? subtitle,
  Uint8List? imageBytes,
  String? base64Data,
  String? imageUrl,
  Map<String, String>? headers,
  VoidCallback? onReplace,
  VoidCallback? onDelete,
  String replaceLabel = 'Replace Photo',
  String deleteLabel = 'Remove Photo',
}) {
  return Navigator.of(context).push(
    MaterialPageRoute(
      fullscreenDialog: true,
      builder: (_) => FullScreenImageViewer(
        title: title,
        subtitle: subtitle,
        imageBytes: imageBytes,
        base64Data: base64Data,
        imageUrl: imageUrl,
        headers: headers,
        onReplace: onReplace,
        onDelete: onDelete,
        replaceLabel: replaceLabel,
        deleteLabel: deleteLabel,
      ),
    ),
  );
}

class FullScreenImageViewer extends StatefulWidget {
  final String title;
  final String? subtitle;
  final Uint8List? imageBytes;
  final String? base64Data;
  final String? imageUrl;
  final Map<String, String>? headers;
  final VoidCallback? onReplace;
  final VoidCallback? onDelete;
  final String replaceLabel;
  final String deleteLabel;

  const FullScreenImageViewer({
    super.key,
    required this.title,
    this.subtitle,
    this.imageBytes,
    this.base64Data,
    this.imageUrl,
    this.headers,
    this.onReplace,
    this.onDelete,
    this.replaceLabel = 'Replace Photo',
    this.deleteLabel = 'Remove Photo',
  });

  @override
  State<FullScreenImageViewer> createState() => _FullScreenImageViewerState();
}

class _FullScreenImageViewerState extends State<FullScreenImageViewer> {
  Uint8List? _rawBytes;
  Uint8List? _enhancedBytes;
  bool _showEnhanced = true;

  @override
  void initState() {
    super.initState();
    _rawBytes = _resolveBytes();
    if (_rawBytes != null) {
      _runAutoEnhance(_rawBytes!);
    }
  }

  Uint8List? _resolveBytes() {
    if (widget.imageBytes != null && widget.imageBytes!.isNotEmpty) return widget.imageBytes;
    final raw = widget.base64Data?.trim();
    if (raw == null || raw.isEmpty) return null;
    try {
      final clean = raw.contains(',') ? raw.split(',').last : raw;
      return base64Decode(clean);
    } catch (_) {
      return null;
    }
  }

  Future<void> _runAutoEnhance(Uint8List bytes) async {
    try {
      final enhanced = await ImageEnhancer.enhanceBytesInIsolate(bytes, targetMinSide: 720, quality: 95);
      if (mounted) {
        setState(() => _enhancedBytes = enhanced);
      }
    } catch (_) {}
  }

  Widget _buildImageContent() {
    final activeBytes = (_showEnhanced && _enhancedBytes != null) ? _enhancedBytes : _rawBytes;
    if (activeBytes != null) {
      return SizedBox.expand(
        child: Image.memory(
          activeBytes,
          width: double.infinity,
          height: double.infinity,
          fit: BoxFit.contain,
          filterQuality: FilterQuality.high,
          gaplessPlayback: true,
          errorBuilder: (_, __, ___) => _emptyPlaceholder('Could not display this image.'),
        ),
      );
    }

    final url = widget.imageUrl?.trim();
    if (url != null && url.isNotEmpty) {
      return SizedBox.expand(
        child: Image.network(
          url,
          headers: widget.headers,
          width: double.infinity,
          height: double.infinity,
          fit: BoxFit.contain,
          filterQuality: FilterQuality.high,
          loadingBuilder: (context, child, progress) {
            if (progress == null) return child;
            return const Center(
              child: CircularProgressIndicator(color: Colors.white),
            );
          },
          errorBuilder: (_, __, ___) => _emptyPlaceholder('Could not load photo from server.'),
        ),
      );
    }

    return Center(child: _emptyPlaceholder('No photo available for this student.'));
  }

  Widget _emptyPlaceholder(String message) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        const Icon(Icons.broken_image_outlined, size: 64, color: Colors.white54),
        const SizedBox(height: 12),
        Text(
          message,
          style: const TextStyle(color: Colors.white70, fontSize: 14),
          textAlign: TextAlign.center,
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final hasActions = widget.onReplace != null || widget.onDelete != null;
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black.withValues(alpha: 0.85),
        foregroundColor: Colors.white,
        elevation: 0,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              widget.title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: Colors.white),
            ),
            if (widget.subtitle != null && widget.subtitle!.trim().isNotEmpty)
              Text(
                widget.subtitle!,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 12, color: Colors.white70),
              ),
          ],
        ),
        actions: [
          if (_enhancedBytes != null)
            TextButton.icon(
              onPressed: () => setState(() => _showEnhanced = !_showEnhanced),
              icon: Icon(
                _showEnhanced ? Icons.auto_fix_high : Icons.image_outlined,
                size: 16,
                color: _showEnhanced ? const Color(0xFF34D399) : Colors.white70,
              ),
              label: Text(
                _showEnhanced ? 'HD Enhanced' : 'Original',
                style: TextStyle(
                  fontSize: 12,
                  color: _showEnhanced ? const Color(0xFF34D399) : Colors.white70,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
        ],
      ),
      body: Stack(
        children: [
          Positioned.fill(
            child: SizedBox.expand(
              child: InteractiveViewer(
                minScale: 0.8,
                maxScale: 6.0,
                child: _buildImageContent(),
              ),
            ),
          ),
          Positioned(
            left: 16,
            right: 16,
            bottom: hasActions ? 86 : 20,
            child: Center(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                decoration: BoxDecoration(
                  color: Colors.black.withValues(alpha: 0.6),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: const Text(
                  'Pinch with two fingers to zoom',
                  style: TextStyle(color: Colors.white70, fontSize: 11),
                ),
              ),
            ),
          ),
        ],
      ),
      bottomNavigationBar: hasActions
          ? SafeArea(
              child: Container(
                color: const Color(0xFF111827),
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                child: Row(
                  children: [
                    if (widget.onReplace != null)
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: () {
                            Navigator.of(context).pop();
                            widget.onReplace!();
                          },
                          icon: const Icon(Icons.photo_camera_outlined, size: 18),
                          label: Text(widget.replaceLabel),
                          style: OutlinedButton.styleFrom(
                            foregroundColor: Colors.white,
                            side: const BorderSide(color: Colors.white38),
                            padding: const EdgeInsets.symmetric(vertical: 12),
                          ),
                        ),
                      ),
                    if (widget.onReplace != null && widget.onDelete != null) const SizedBox(width: 12),
                    if (widget.onDelete != null)
                      Expanded(
                        child: ElevatedButton.icon(
                          onPressed: () {
                            Navigator.of(context).pop();
                            widget.onDelete!();
                          },
                          icon: const Icon(Icons.delete_outline, size: 18),
                          label: Text(widget.deleteLabel),
                          style: ElevatedButton.styleFrom(
                            backgroundColor: AppTheme.errorRed,
                            foregroundColor: Colors.white,
                            padding: const EdgeInsets.symmetric(vertical: 12),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            )
          : null,
    );
  }
}
