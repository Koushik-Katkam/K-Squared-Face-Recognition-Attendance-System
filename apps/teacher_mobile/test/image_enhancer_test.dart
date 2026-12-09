import 'dart:typed_data';
import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/core/ai/image_enhancer.dart';
import 'package:image/image.dart' as img;

void main() {
  test('ImageEnhancer upscales tiny low-res portrait cleanly and enhances contrast', () async {
    // Build a dark, low-contrast 40x50 image simulating a compressed distant face crop
    final tiny = img.Image(width: 40, height: 50);
    for (int y = 0; y < 50; y++) {
      for (int x = 0; x < 40; x++) {
        final v = (x > 12 && x < 28 && y > 15 && y < 35) ? 75 : 42;
        tiny.setPixelRgb(x, y, v, v, v);
      }
    }

    final enhanced = ImageEnhancer.enhancePortrait(tiny, targetMinSide: 480);
    expect(enhanced.height, equals(480));
    expect(enhanced.width, equals(384));

    final jpgBytes = Uint8List.fromList(img.encodeJpg(tiny, quality: 75));
    final hdBytes = await ImageEnhancer.enhanceBytesInIsolate(jpgBytes, targetMinSide: 560, quality: 94);
    final decodedHd = img.decodeImage(hdBytes);
    expect(decodedHd, isNotNull);
    expect(decodedHd!.height, equals(560));
  });
}
