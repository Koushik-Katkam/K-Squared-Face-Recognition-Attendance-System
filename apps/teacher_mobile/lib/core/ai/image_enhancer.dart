import 'dart:isolate';
import 'dart:math';
import 'dart:typed_data';
import 'package:image/image.dart' as img;

/// Pure-Dart / Isolate image enhancer for classroom face crops and stored student portraits.
/// Runs mild JPEG de-blocking, bicubic super-sampling, luminance contrast stretch + shadow recovery,
/// and gentle unsharp-mask sharpening so both Observed crops and Database portraits render crisply.
class ImageEnhancer {
  /// Synchronously enhances an already-decoded [img.Image] frame (safe inside background Isolate).
  static img.Image enhancePortrait(
    img.Image src, {
    int targetMinSide = 480,
    double sharpenAmount = 0.55,
  }) {
    if (src.width <= 0 || src.height <= 0) return src;

    var working = src;
    final origMax = max(working.width, working.height);

    // 1. Subtle 3x3 edge-preserving de-block filter on very small/compressed crops (< 160px)
    if (origMax < 160) {
      working = _mildDeblock(working);
    }

    // 2. Bicubic super-sampling up to targetMinSide (never shrink crisp full-res portraits below targetMinSide)
    if (origMax < targetMinSide) {
      final scale = targetMinSide / origMax;
      working = img.copyResize(
        working,
        width: max(1, (working.width * scale).round()),
        height: max(1, (working.height * scale).round()),
        interpolation: img.Interpolation.cubic,
      );
    }

    // 3. Adaptive luminance contrast stretch (P2..P98) + shadow gamma lift preserving hue
    working = _autoToneContrast(working);

    // 4. Multi-scale unsharp mask sharpening for crisp facial details
    if (sharpenAmount > 0.0) {
      working = _unsharpMask(working, amount: sharpenAmount, threshold: 4);
    }

    return working;
  }

  /// Asynchronously enhances encoded image bytes inside a worker Isolate if resolution/contrast benefits.
  static Future<Uint8List> enhanceBytesInIsolate(
    Uint8List rawBytes, {
    int targetMinSide = 560,
    int quality = 94,
  }) async {
    return Isolate.run(() {
      final decoded = img.decodeImage(rawBytes);
      if (decoded == null) return rawBytes;
      final upright = img.bakeOrientation(decoded);
      final enhanced = enhancePortrait(upright, targetMinSide: targetMinSide);
      return Uint8List.fromList(img.encodeJpg(enhanced, quality: quality));
    });
  }

  static img.Image _mildDeblock(img.Image src) {
    final w = src.width;
    final h = src.height;
    final out = img.Image(width: w, height: h, numChannels: src.numChannels);
    const edgeTol = 26.0;
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        final center = src.getPixel(x, y);
        final cLuma = 0.299 * center.r + 0.587 * center.g + 0.114 * center.b;
        double sumR = center.r * 2.0;
        double sumG = center.g * 2.0;
        double sumB = center.b * 2.0;
        double wSum = 2.0;

        for (int dy = -1; dy <= 1; dy++) {
          for (int dx = -1; dx <= 1; dx++) {
            if (dx == 0 && dy == 0) continue;
            final nx = (x + dx).clamp(0, w - 1);
            final ny = (y + dy).clamp(0, h - 1);
            final nb = src.getPixel(nx, ny);
            final nLuma = 0.299 * nb.r + 0.587 * nb.g + 0.114 * nb.b;
            if ((nLuma - cLuma).abs() <= edgeTol) {
              sumR += nb.r;
              sumG += nb.g;
              sumB += nb.b;
              wSum += 1.0;
            }
          }
        }
        out.setPixelRgba(
          x,
          y,
          (sumR / wSum).round().clamp(0, 255),
          (sumG / wSum).round().clamp(0, 255),
          (sumB / wSum).round().clamp(0, 255),
          center.a.toInt(),
        );
      }
    }
    return out;
  }

  static img.Image _autoToneContrast(img.Image src) {
    final w = src.width;
    final h = src.height;
    final hist = List<int>.filled(256, 0);
    double sumLuma = 0.0;
    final total = w * h;
    if (total == 0) return src;

    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        final p = src.getPixel(x, y);
        final l = (0.299 * p.r + 0.587 * p.g + 0.114 * p.b).round().clamp(0, 255);
        hist[l]++;
        sumLuma += l;
      }
    }

    int lo = 0;
    int hi = 255;
    final loCut = (total * 0.02).round();
    final hiCut = (total * 0.985).round();
    int acc = 0;
    for (int i = 0; i < 256; i++) {
      acc += hist[i];
      if (acc >= loCut) {
        lo = i;
        break;
      }
    }
    acc = 0;
    for (int i = 0; i < 256; i++) {
      acc += hist[i];
      if (acc >= hiCut) {
        hi = i;
        break;
      }
    }

    final span = max(24, hi - lo);
    final meanLuma = sumLuma / total;
    final double gamma = meanLuma < 100.0 ? 0.86 : 1.0;

    final out = img.Image(width: w, height: h, numChannels: src.numChannels);
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        final p = src.getPixel(x, y);
        final r = p.r.toDouble();
        final g = p.g.toDouble();
        final b = p.b.toDouble();
        final l = (0.299 * r + 0.587 * g + 0.114 * b).clamp(1.0, 255.0);

        // Stretch luminance smoothly between P2 and P98.5 with optional dark shadow lift
        final norm = ((l - lo) / span).clamp(0.0, 1.0);
        final curved = gamma == 1.0 ? norm : pow(norm, gamma).toDouble();
        final targetL = (8.0 + curved * 240.0).clamp(1.0, 252.0);
        final ratio = (targetL / l).clamp(0.75, 1.65);

        out.setPixelRgba(
          x,
          y,
          (r * ratio).round().clamp(0, 255),
          (g * ratio).round().clamp(0, 255),
          (b * ratio).round().clamp(0, 255),
          p.a.toInt(),
        );
      }
    }
    return out;
  }

  static img.Image _unsharpMask(img.Image src, {double amount = 0.55, int threshold = 4}) {
    final blurred = img.gaussianBlur(src, radius: 1);
    final w = src.width;
    final h = src.height;
    final out = img.Image(width: w, height: h, numChannels: src.numChannels);

    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        final o = src.getPixel(x, y);
        final b = blurred.getPixel(x, y);

        int sharpChannel(num orig, num blur) {
          final diff = orig - blur;
          if (diff.abs() < threshold) return orig.round().clamp(0, 255);
          return (orig + diff * amount).round().clamp(0, 255);
        }

        out.setPixelRgba(
          x,
          y,
          sharpChannel(o.r, b.r),
          sharpChannel(o.g, b.g),
          sharpChannel(o.b, b.b),
          o.a.toInt(),
        );
      }
    }
    return out;
  }
}
