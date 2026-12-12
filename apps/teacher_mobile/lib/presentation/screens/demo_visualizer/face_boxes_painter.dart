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

    final placedPillRects = <Rect>[];
    final sortedFaces = List<DemoFaceBox>.from(detectedFaces)
      ..sort((a, b) {
        final ay = a.box[1];
        final by = b.box[1];
        if ((ay - by).abs() > 0.02) return ay.compareTo(by);
        return a.box[0].compareTo(b.box[0]);
      });

    final allFaceRects = <Rect>[
      for (final f in sortedFaces)
        Rect.fromLTRB(
          imageRect.left + f.box[0] * imageRect.width,
          imageRect.top + f.box[1] * imageRect.height,
          imageRect.left + f.box[2] * imageRect.width,
          imageRect.top + f.box[3] * imageRect.height,
        ),
    ];

    int unknownIdx = 0;

    for (final face in sortedFaces) {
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
      final isLowQuality = face.status == 'LOW_QUALITY' || face.badgeLabel == 'LOW_QUALITY';
      final isStranger = !isMatched && !isLowQuality;

      final rect = Rect.fromLTRB(x1, y1, x2, y2);
      if (isStranger && !isSelected) {
        final yellowPaint = Paint()
          ..color = const Color(0xFFFACC15)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.0;
        canvas.drawRect(rect.inflate(1.2), yellowPaint);
      }

      final strokeColor = isSelected
          ? Colors.white
          : (isMatched
              ? const Color(0xFF10B981)
              : (isStranger ? const Color(0xFFEF4444) : color));
      final paint = Paint()
        ..color = strokeColor
        ..style = PaintingStyle.stroke
        ..strokeWidth = isSelected ? 2.8 : 1.7;

      canvas.drawRRect(RRect.fromRectAndRadius(rect, const Radius.circular(2.5)), paint);

      if (isSelected) {
        final outerPaint = Paint()
          ..color = strokeColor.withValues(alpha: 0.5)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 4.2;
        canvas.drawRRect(RRect.fromRectAndRadius(rect.inflate(2.5), const Radius.circular(5)), outerPaint);
      }

      if (displayMode == OverlayDisplayMode.boxesOnly) {
        continue;
      }

      String labelText;
      Color bgColor;
      if (isMatched) {
        final cleanRoll = (face.rollNumber ?? '').trim().toUpperCase();
        final rollSuffix = cleanRoll.length >= 4 ? cleanRoll.substring(cleanRoll.length - 4) : cleanRoll;
        final rawFirst = (face.fullName ?? 'Student').trim().split(RegExp(r'\s+')).first;
        final safeFirst = rawFirst.length > 11 ? '${rawFirst.substring(0, 10)}.' : rawFirst;
        labelText = rollSuffix.isNotEmpty ? '$rollSuffix $safeFirst' : safeFirst;
        bgColor = const Color(0xFF065F46);
      } else if (isLowQuality) {
        unknownIdx++;
        labelText = isSelected ? 'Blurry #$unknownIdx' : '!$unknownIdx';
        bgColor = const Color(0xFF92400E);
      } else {
        unknownIdx++;
        labelText = isSelected ? 'Unknown #$unknownIdx' : '?$unknownIdx';
        bgColor = const Color(0xFFB91C1C);
      }

      final textSpan = TextSpan(
        text: labelText,
        style: TextStyle(
          color: Colors.white,
          fontSize: isMatched ? 7.2 : 6.8,
          fontWeight: FontWeight.bold,
          height: 1.05,
        ),
      );
      final textPainter = TextPainter(text: textSpan, textDirection: TextDirection.ltr);
      textPainter.layout();

      final pillW = textPainter.width + 6;
      final pillH = textPainter.height + 3;
      final centerX = x1 + ((x2 - x1 - pillW) / 2);

      final candidateOffsets = <Offset>[
        Offset(x1, y1 - pillH - 1.5),
        Offset(centerX, y1 - pillH - 1.5),
        Offset(x1, y2 + 1.5),
        Offset(centerX, y2 + 1.5),
        Offset(x2 + 2, y1),
        Offset(x1 - pillW - 2, y1),
      ];

      Rect? chosenRect;
      // Pass 1: zero overlap with existing pills AND other faces
      for (final off in candidateOffsets) {
        final cx = off.dx.clamp(imageRect.left + 1, (imageRect.right - pillW - 1).clamp(imageRect.left + 1, imageRect.right));
        final cy = off.dy.clamp(imageRect.top + 1, (imageRect.bottom - pillH - 1).clamp(imageRect.top + 1, imageRect.bottom));
        final trial = Rect.fromLTWH(cx, cy, pillW, pillH);
        if (!placedPillRects.any((r) => r.overlaps(trial.inflate(0.5))) &&
            !allFaceRects.any((fr) => fr != rect && fr.overlaps(trial))) {
          chosenRect = trial;
          break;
        }
      }

      // Pass 2: avoid overlap with existing pills even if close to another box edge
      if (chosenRect == null) {
        for (final off in candidateOffsets) {
          final cx = off.dx.clamp(imageRect.left + 1, (imageRect.right - pillW - 1).clamp(imageRect.left + 1, imageRect.right));
          final cy = off.dy.clamp(imageRect.top + 1, (imageRect.bottom - pillH - 1).clamp(imageRect.top + 1, imageRect.bottom));
          final trial = Rect.fromLTWH(cx, cy, pillW, pillH);
          if (!placedPillRects.any((r) => r.overlaps(trial))) {
            chosenRect = trial;
            break;
          }
        }
      }

      if (chosenRect == null && isSelected) {
        final cx = x1.clamp(imageRect.left + 1, (imageRect.right - pillW - 1).clamp(imageRect.left + 1, imageRect.right));
        final cy = (y1 - pillH - 1.5).clamp(imageRect.top + 1, (imageRect.bottom - pillH - 1).clamp(imageRect.top + 1, imageRect.bottom));
        chosenRect = Rect.fromLTWH(cx, cy, pillW, pillH);
      }

      if (chosenRect != null) {
        placedPillRects.add(chosenRect);
        final bgPaint = Paint()..color = bgColor.withValues(alpha: 0.94);
        canvas.drawRRect(RRect.fromRectAndRadius(chosenRect, const Radius.circular(2.5)), bgPaint);
        textPainter.paint(canvas, Offset(chosenRect.left + 3, chosenRect.top + 1.5));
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
