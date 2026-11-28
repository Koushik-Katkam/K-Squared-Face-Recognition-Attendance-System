import 'package:flutter/material.dart';
import '../../../data/models/domain_contracts.dart';
import 'sweep_models.dart';

class FaceBoxesPainter extends CustomPainter {
  final List<DemoFaceBox> detectedFaces;
  final int? selectedFaceIndex;
  final Rect imageRect;
  final OverlayDisplayMode displayMode;
  final void Function(int) onFaceTap;

  FaceBoxesPainter({
    required this.detectedFaces,
    required this.selectedFaceIndex,
    required this.imageRect,
    required this.displayMode,
    required this.onFaceTap,
  });

  Color _parseHex(String hex) {
    try {
      final clean = hex.replaceAll('#', '');
      return Color(int.parse('FF$clean', radix: 16));
    } catch (_) {
      return Colors.blue;
    }
  }

  @override
  void paint(Canvas canvas, Size size) {
    if (displayMode == OverlayDisplayMode.rawPhoto) {
      return;
    }

    for (final face in detectedFaces) {
      final box = face.box;
      final x1 = imageRect.left + box[0] * imageRect.width;
      final y1 = imageRect.top + box[1] * imageRect.height;
      final x2 = imageRect.left + box[2] * imageRect.width;
      final y2 = imageRect.top + box[3] * imageRect.height;

      final color = _parseHex(face.colorHex);
      final isSelected = selectedFaceIndex == face.faceIndex;
      final isMatched = face.attendanceGranted ||
          face.status == 'MATCHED' ||
          face.status == 'PRESENT' ||
          face.badgeLabel == 'MATCHED';

      final paint = Paint()
        ..color = isSelected ? Colors.white : color
        ..style = PaintingStyle.stroke
        ..strokeWidth = isSelected ? 3.5 : (isMatched ? 2.2 : 1.5);

      final rect = Rect.fromLTRB(x1, y1, x2, y2);
      canvas.drawRRect(RRect.fromRectAndRadius(rect, const Radius.circular(6)), paint);

      if (isSelected) {
        final outerPaint = Paint()
          ..color = color.withValues(alpha: 0.5)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 5.0;
        canvas.drawRRect(RRect.fromRectAndRadius(rect.inflate(3), const Radius.circular(8)), outerPaint);
      }

      if (displayMode == OverlayDisplayMode.boxesOnly) {
        continue;
      }

      if (isMatched) {
        final firstName = (face.fullName ?? 'Student').trim().split(' ').first;
        final labelText = firstName.length > 9 ? '${firstName.substring(0, 8)}..' : firstName;

        final textSpan = TextSpan(
          text: labelText,
          style: const TextStyle(
            color: Colors.white,
            fontSize: 9.5,
            fontWeight: FontWeight.bold,
          ),
        );
        final textPainter = TextPainter(text: textSpan, textDirection: TextDirection.ltr);
        textPainter.layout();

        final pillW = textPainter.width + 10;
        const pillH = 15.0;
        final pillY = (y1 - 16).clamp(imageRect.top, imageRect.bottom - pillH);
        final pillX = x1.clamp(imageRect.left, imageRect.right - pillW);
        final pillRect = Rect.fromLTWH(pillX, pillY, pillW, pillH);

        final bgPaint = Paint()..color = const Color(0xFF10B981).withValues(alpha: 0.95);
        canvas.drawRRect(RRect.fromRectAndRadius(pillRect, const Radius.circular(4)), bgPaint);
        textPainter.paint(canvas, Offset(pillX + 5, pillY + 1));
      } else {
        const dotSize = 14.0;
        final dotX = (x2 - dotSize + 2).clamp(imageRect.left, imageRect.right - dotSize);
        final dotY = (y1 - 6).clamp(imageRect.top, imageRect.bottom - dotSize);
        final dotRect = Rect.fromLTWH(dotX, dotY, dotSize, dotSize);

        final dotPaint = Paint()..color = color.withValues(alpha: 0.85);
        canvas.drawCircle(dotRect.center, dotSize / 2, dotPaint);

        const textSpan = TextSpan(
          text: '?',
          style: TextStyle(
            color: Colors.white,
            fontSize: 8.5,
            fontWeight: FontWeight.bold,
          ),
        );
        final textPainter = TextPainter(text: textSpan, textDirection: TextDirection.ltr);
        textPainter.layout();
        textPainter.paint(
          canvas,
          Offset(dotRect.center.dx - textPainter.width / 2, dotRect.center.dy - textPainter.height / 2),
        );
      }
    }
  }

  @override
  bool shouldRepaint(covariant FaceBoxesPainter oldDelegate) {
    return oldDelegate.detectedFaces != detectedFaces ||
        oldDelegate.selectedFaceIndex != selectedFaceIndex ||
        oldDelegate.imageRect != imageRect ||
        oldDelegate.displayMode != displayMode;
  }
}
