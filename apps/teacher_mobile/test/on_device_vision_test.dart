import 'dart:math';
import 'dart:typed_data';
import 'dart:ui' show Rect;
import 'package:flutter_test/flutter_test.dart';
import 'package:image/image.dart' as img;
import 'package:frs_teacher_app/core/ai/on_device_vision_service.dart';
import 'package:frs_teacher_app/core/database/local_database_service.dart';

void main() {
  group('OnDeviceVisionService Preprocessing & Matching Tests', () {
    test('buildOnnxInputFloats uses RGB [0..255] for option_3 (matching cv2.FaceRecognizerSF) and normalized RGB [-1..1] for option_1/finetuned_v2', () {
      final image = img.Image(width: 112, height: 112);
      // Set pixel (0, 0) to R=255, G=128, B=10
      image.setPixelRgb(0, 0, 255, 128, 10);
      const planeSize = 112 * 112;

      final sfaceFloats = OnDeviceVisionService.buildOnnxInputFloats(image, 'option_3');
      expect(sfaceFloats[0], closeTo(255.0, 1e-4)); // Plane 0 = R
      expect(sfaceFloats[planeSize], closeTo(128.0, 1e-4)); // Plane 1 = G
      expect(sfaceFloats[2 * planeSize], closeTo(10.0, 1e-4)); // Plane 2 = B

      for (final modelId in ['option_1', 'finetuned_v2']) {
        final rgbFloats = OnDeviceVisionService.buildOnnxInputFloats(image, modelId);
        expect(rgbFloats[0], closeTo((255.0 / 127.5) - 1.0, 1e-4)); // Plane 0 = R (+1.0)
        expect(rgbFloats[planeSize], closeTo((128.0 / 127.5) - 1.0, 1e-3)); // Plane 1 = G (~0.004)
        expect(rgbFloats[2 * planeSize], closeTo((10.0 / 127.5) - 1.0, 1e-4)); // Plane 2 = B (~-0.92)
      }
    });

    test('l2Normalize produces unit vector', () {
      final normalized = OnDeviceVisionService.l2Normalize([3.0, 4.0, 0.0]);
      final norm = sqrt(normalized.fold<double>(0.0, (acc, v) => acc + v * v));
      expect(norm, closeTo(1.0, 1e-6));
      expect(normalized[0], closeTo(0.6, 1e-6));
      expect(normalized[1], closeTo(0.8, 1e-6));
    });

    test('computeLaplacianSharpness scores sharp edges higher than flat blurry images', () {
      final flat = img.Image(width: 48, height: 48);
      for (int y = 0; y < 48; y++) {
        for (int x = 0; x < 48; x++) {
          flat.setPixelRgb(x, y, 120, 120, 120);
        }
      }

      final sharp = img.Image(width: 48, height: 48);
      for (int y = 0; y < 48; y++) {
        for (int x = 0; x < 48; x++) {
          final v = ((x + y) % 2 == 0) ? 240 : 15;
          sharp.setPixelRgb(x, y, v, v, v);
        }
      }

      final flatScore = OnDeviceVisionService.computeLaplacianSharpness(flat);
      final sharpScore = OnDeviceVisionService.computeLaplacianSharpness(sharp);
      expect(sharpScore, greaterThan(flatScore));
    });

    test('assignFacesOptimal enforces global 1-to-1 descending assignment without duplicate steals', () {
      final aliceVec = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final bobVec = OnDeviceVisionService.l2Normalize([0.0, 1.0, 0.0]);
      final carolVec = OnDeviceVisionService.l2Normalize([0.0, 0.0, 1.0]);

      final gallery = [
        {
          'student_id': 's_alice',
          'roll_number': '22CS01',
          'full_name': 'Alice',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': aliceVec,
        },
        {
          'student_id': 's_bob',
          'roll_number': '22CS02',
          'full_name': 'Bob',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': bobVec,
        },
        {
          'student_id': 's_carol',
          'roll_number': '22CS03',
          'full_name': 'Carol',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': carolVec,
        },
      ];

      // Probe 0 mildly resembles Alice (0.55) and Bob (0.20); Probe 1 strongly matches Alice (0.98).
      final probes = [
        PreEmbeddedProbe(
          faceIndex: 1,
          box: const [0.1, 0.1, 0.3, 0.3],
          widthPx: 100,
          heightPx: 100,
          sharpnessScore: 80.0,
          faceCropBase64: '',
          embedding: OnDeviceVisionService.l2Normalize([0.55, 0.20, 0.0]),
        ),
        PreEmbeddedProbe(
          faceIndex: 2,
          box: const [0.5, 0.1, 0.7, 0.3],
          widthPx: 100,
          heightPx: 100,
          sharpnessScore: 85.0,
          faceCropBase64: '',
          embedding: OnDeviceVisionService.l2Normalize([0.98, 0.0, 0.05]),
        ),
      ];

      final assignments = OnDeviceVisionService.assignFacesOptimal(
        probes: probes,
        gallery: gallery,
        matchThreshold: 0.380,
        marginThreshold: 0.10,
      );

      // Probe 1 claims Alice with highest global similarity; Probe 0 cannot steal or duplicate Alice
      expect(assignments[1]?.isGranted, isTrue);
      expect(assignments[1]?.rollNumber, '22CS01');
      expect(assignments[0]?.isGranted, isFalse);
    });

    test('assignFacesOptimal flags tight lookalike scores as AMBIGUOUS', () {
      final twinA = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final twinB = OnDeviceVisionService.l2Normalize([0.999, 0.04, 0.0]);

      final gallery = [
        {
          'student_id': 's_a',
          'roll_number': '22CS10',
          'full_name': 'Twin A',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': twinA,
        },
        {
          'student_id': 's_b',
          'roll_number': '22CS11',
          'full_name': 'Twin B',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': twinB,
        },
      ];

      final probes = [
        PreEmbeddedProbe(
          faceIndex: 1,
          box: const [0.1, 0.1, 0.4, 0.4],
          widthPx: 120,
          heightPx: 120,
          sharpnessScore: 75.0,
          faceCropBase64: '',
          embedding: OnDeviceVisionService.l2Normalize([1.0, 0.02, 0.0]),
        ),
      ];

      final assignments = OnDeviceVisionService.assignFacesOptimal(
        probes: probes,
        gallery: gallery,
        matchThreshold: 0.380,
        marginThreshold: 0.10,
      );

      expect(assignments[0]?.isGranted, isFalse);
      expect(assignments[0]?.isAmbiguous, isTrue);
    });

    test('standalone local gallery methods degrade gracefully in headless VM without SQLCipher plugin', () async {
      final db = LocalDatabaseService();
      expect(await db.countStandaloneEnrolledStudents(namespace: 'mobilefacenet_512d_v1'), 0);
      expect(await db.listStandaloneEnrolledStudents(), isEmpty);
      expect(
        await db.syncBootstrapBundleIfPresent(candidatePaths: const ['/nonexistent/offline_gallery_sync.json']),
        0,
      );
      expect((await db.getStandaloneLearningStats())['students'], 0);
    });

    test('shouldAddAdaptiveTemplate blocks duplicate clone frames and accepts genuine new poses', () {
      final base = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final identicalClone = OnDeviceVisionService.l2Normalize([0.99, 0.05, 0.0]); // cos ~ 0.998
      final newAnglePose = OnDeviceVisionService.l2Normalize([0.75, 0.66, 0.0]); // cos ~ 0.75

      expect(LocalDatabaseService.shouldAddAdaptiveTemplate(identicalClone, [base]), isFalse);
      expect(LocalDatabaseService.shouldAddAdaptiveTemplate(newAnglePose, [base]), isTrue);
    });

    test('assignFacesOptimal uses multi-template memories and dual-model fusion cleanly', () {
      final primaryVec = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final sidePoseTpl = OnDeviceVisionService.l2Normalize([0.1, 0.99, 0.0]);
      final otherStudent = OnDeviceVisionService.l2Normalize([0.0, 0.0, 1.0]);

      final primaryGallery = [
        {
          'student_id': 's_side',
          'roll_number': '22CS99',
          'full_name': 'Side Pose Student',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': primaryVec,
          'templates': [primaryVec, sidePoseTpl],
        },
        {
          'student_id': 's_other',
          'roll_number': '22CS88',
          'full_name': 'Other Student',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': otherStudent,
          'templates': [otherStudent],
        },
      ];

      final secSide = OnDeviceVisionService.l2Normalize([0.0, 1.0, 0.0]);
      final secOther = OnDeviceVisionService.l2Normalize([0.0, 0.0, 1.0]);
      final secondaryGallery = [
        {'student_id': 's_side', 'vec': secSide, 'templates': [secSide]},
        {'student_id': 's_other', 'vec': secOther, 'templates': [secOther]},
      ];

      // Probe only matches the learned side-pose template (primary ArcFace + secondary SFace agree)
      final probes = [
        PreEmbeddedProbe(
          faceIndex: 1,
          box: const [0.2, 0.2, 0.4, 0.4],
          widthPx: 90,
          heightPx: 90,
          sharpnessScore: 72.0,
          faceCropBase64: '',
          embedding: OnDeviceVisionService.l2Normalize([0.12, 0.98, 0.0]),
          secondaryEmbedding: OnDeviceVisionService.l2Normalize([0.0, 0.99, 0.05]),
        ),
      ];

      final res = OnDeviceVisionService.assignFacesOptimal(
        probes: probes,
        gallery: primaryGallery,
        secondaryGallery: secondaryGallery,
        matchThreshold: 0.375,
        marginThreshold: 0.08,
      );

      expect(res[0]?.isGranted, isTrue);
      expect(res[0]?.rollNumber, '22CS99');
      expect(res[0]?.similarityScore, greaterThan(0.95));
    });

    test('assignFacesOptimal rejects single-model spike when secondary model disagrees', () {
      final s1Primary = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final s1Sec = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final gallery = [
        {
          'student_id': 's1',
          'roll_number': '22CS01',
          'full_name': 'Student One',
          'portrait_base64': null,
          'department': 'CSE',
          'vec': s1Primary,
          'templates': [s1Primary],
        },
      ];
      final secondaryGallery = [
        {'student_id': 's1', 'vec': s1Sec, 'templates': [s1Sec]},
      ];

      // ArcFace says 0.49 (false borderline spike), SFace strongly disagrees at 0.10
      final probes = [
        PreEmbeddedProbe(
          faceIndex: 1,
          box: const [0.1, 0.1, 0.3, 0.3],
          widthPx: 80,
          heightPx: 80,
          sharpnessScore: 70.0,
          faceCropBase64: '',
          embedding: OnDeviceVisionService.l2Normalize([0.49, 0.87, 0.0]),
          secondaryEmbedding: OnDeviceVisionService.l2Normalize([0.10, 0.99, 0.0]),
        ),
      ];

      final res = OnDeviceVisionService.assignFacesOptimal(
        probes: probes,
        gallery: gallery,
        secondaryGallery: secondaryGallery,
        matchThreshold: 0.410,
        marginThreshold: 0.10,
      );
      expect(res[0]?.isGranted, isFalse);
    });

    test('computeMeanLuminance and applyConditionalGammaBoost brighten dark face crops cleanly', () {
      final dark = img.Image(width: 32, height: 32);
      for (int y = 0; y < 32; y++) {
        for (int x = 0; x < 32; x++) {
          dark.setPixelRgb(x, y, 36, 36, 36);
        }
      }

      final darkLuma = OnDeviceVisionService.computeMeanLuminance(dark);
      expect(darkLuma, closeTo(36.0, 0.5));

      final boosted = OnDeviceVisionService.applyConditionalGammaBoost(dark);
      final boostedLuma = OnDeviceVisionService.applyConditionalGammaBoost(boosted);
      expect(OnDeviceVisionService.computeMeanLuminance(boosted), greaterThan(darkLuma + 30.0));
      expect(OnDeviceVisionService.computeMeanLuminance(boostedLuma), lessThan(255.0));
    });

    test('assignFacesOptimal rescues occluded/tilted face when both models independently agree top-1', () {
      final vA = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0, 0.0]);
      final vB = OnDeviceVisionService.l2Normalize([0.0, 1.0, 0.0, 0.0]);
      final vC = OnDeviceVisionService.l2Normalize([0.0, 0.0, 1.0, 0.0]);

      final gallery = [
        {'student_id': 's_a', 'roll_number': 'R1', 'full_name': 'A', 'portrait_base64': null, 'department': 'CSD', 'vec': vA, 'templates': [vA]},
        {'student_id': 's_b', 'roll_number': 'R2', 'full_name': 'B', 'portrait_base64': null, 'department': 'CSD', 'vec': vB, 'templates': [vB]},
        {'student_id': 's_c', 'roll_number': 'R3', 'full_name': 'C', 'portrait_base64': null, 'department': 'CSD', 'vec': vC, 'templates': [vC]},
      ];
      final secondaryGallery = [
        {'student_id': 's_a', 'vec': vA, 'templates': [vA]},
        {'student_id': 's_b', 'vec': vB, 'templates': [vB]},
        {'student_id': 's_c', 'vec': vC, 'templates': [vC]},
      ];

      final consensusProbe = PreEmbeddedProbe(
        faceIndex: 1,
        box: const [0.1, 0.1, 0.3, 0.3],
        widthPx: 60,
        heightPx: 60,
        sharpnessScore: 45.0,
        faceCropBase64: '',
        embedding: OnDeviceVisionService.l2Normalize([0.05, 0.31, 0.05, 0.94]),
        secondaryEmbedding: OnDeviceVisionService.l2Normalize([0.05, 0.37, 0.05, 0.92]),
      );

      final res = OnDeviceVisionService.assignFacesOptimal(
        probes: [consensusProbe],
        gallery: gallery,
        secondaryGallery: secondaryGallery,
        matchThreshold: 0.410,
        marginThreshold: 0.10,
      );
      expect(res[0]?.isGranted, isTrue);
      expect(res[0]?.rollNumber, 'R2');
    });

    test('applyTeacherRecorrection safely handles empty DB / uninitialized storage', () async {
      final vision = OnDeviceVisionService();
      final count = await vision.applyTeacherRecorrection(
        targetStudentId: 's_test',
        verifiedReferenceEmbeddings: {
          'mobilefacenet_512d_v1': OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0, 0.0]),
        },
      );
      expect(count, 0);

      const sample = ReferenceVerificationResult(
        matchedStudentId: 's_test',
        rollNumber: '26567T0025',
        fullName: 'Srikar',
        similarity: 0.78,
        margin: 0.35,
        isConfidentMatch: true,
        faceCropBase64: '',
        embeddingsByNamespace: {},
        sharpnessScore: 80.0,
      );
      expect(sample.rollNumber, '26567T0025');
      expect(sample.isConfidentMatch, isTrue);
    });

    test('assignFacesOptimal blocks Non-DB Stranger exclusions globally and per-student rejections cleanly', () async {
      final db = LocalDatabaseService();
      final emptyExcl = await db.loadNegativeExclusions(namespace: 'mobilefacenet_512d_v1');
      expect(emptyExcl.global, isEmpty);
      expect(emptyExcl.perStudent, isEmpty);

      final vA = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final vB = OnDeviceVisionService.l2Normalize([0.0, 1.0, 0.0]);
      final gallery = [
        {'student_id': 's_first_yr', 'roll_number': '26R1', 'full_name': 'First Year Student', 'portrait_base64': null, 'department': 'CSD', 'vec': vA, 'templates': [vA]},
        {'student_id': 's_other', 'roll_number': '26R2', 'full_name': 'Second Student', 'portrait_base64': null, 'department': 'CSD', 'vec': vB, 'templates': [vB]},
      ];

      final nonDbFaceVec = OnDeviceVisionService.l2Normalize([0.92, 0.39, 0.0]); // High false sim 0.92 to s_first_yr!
      final probe = PreEmbeddedProbe(
        faceIndex: 1,
        box: const [0.1, 0.1, 0.3, 0.3],
        widthPx: 80,
        heightPx: 80,
        sharpnessScore: 70.0,
        faceCropBase64: '',
        embedding: nonDbFaceVec,
      );

      // 1. Global Non-DB Stranger rule blocks matching ANY student
      final globalBlocked = OnDeviceVisionService.assignFacesOptimal(
        probes: [probe],
        gallery: gallery,
        globalNegativeVectors: [nonDbFaceVec],
        matchThreshold: 0.410,
        marginThreshold: 0.10,
      );
      expect(globalBlocked[0]?.isGranted, isFalse);
      expect(globalBlocked[0]?.blockedAsStranger, isTrue);

      // 2. Per-student exclusion flips a face that otherwise matches s_first_yr so s_first_yr is excluded
      final vNearA = OnDeviceVisionService.l2Normalize([0.90, 0.43, 0.0]);
      final probePerStudent = PreEmbeddedProbe(
        faceIndex: 1,
        box: const [0.1, 0.1, 0.3, 0.3],
        widthPx: 80,
        heightPx: 80,
        sharpnessScore: 70.0,
        faceCropBase64: '',
        embedding: vNearA,
      );
      final withoutExclusion = OnDeviceVisionService.assignFacesOptimal(
        probes: [probePerStudent],
        gallery: gallery,
        matchThreshold: 0.410,
        marginThreshold: 0.10,
      );
      expect(withoutExclusion[0]?.isGranted, isTrue);
      expect(withoutExclusion[0]?.studentId, 's_first_yr');

      final studentBlocked = OnDeviceVisionService.assignFacesOptimal(
        probes: [probePerStudent],
        gallery: gallery,
        perStudentNegativeVectors: {
          's_first_yr': [vNearA],
        },
        matchThreshold: 0.410,
        marginThreshold: 0.10,
      );
      expect(studentBlocked[0]?.isGranted, isTrue);
      expect(studentBlocked[0]?.studentId, 's_other');
    });

    test('deduplicateFaceIndices preserves non-overlapping face even if an intermediate loser overlapped both', () {
      final boxMiddle = const Rect.fromLTWH(25, 0, 50, 50); // overlaps both, 4 landmarks
      final boxLeft = const Rect.fromLTWH(12, 0, 50, 50); // distinct from boxRight, 3 landmarks
      final boxRight = const Rect.fromLTWH(40, 0, 50, 50); // highest priority on right, 5 landmarks

      final kept = OnDeviceVisionService.deduplicateFaceIndices([
        (rect: boxMiddle, landmarksCount: 4),
        (rect: boxLeft, landmarksCount: 3),
        (rect: boxRight, landmarksCount: 5),
      ]);

      expect(kept, equals([1, 2]));
    });

    test('deduplicateFaceIndices collapses nested duplicate ML Kit boxes and keeps distinct faces', () {
      // Nested duplicate boxes on a single tilted face (outer loose box vs tighter inner box)
      final outerLoose = const Rect.fromLTWH(50, 30, 180, 220);
      final innerTight = const Rect.fromLTWH(75, 55, 130, 140);
      // Separate distinct face beside them
      final neighborFace = const Rect.fromLTWH(280, 50, 110, 120);
      // Tiny phantom box inside neighborFace (< 25% area)
      final tinyPhantom = const Rect.fromLTWH(310, 80, 30, 35);

      final kept = OnDeviceVisionService.deduplicateFaceIndices([
        (rect: outerLoose, landmarksCount: 5),
        (rect: innerTight, landmarksCount: 5),
        (rect: neighborFace, landmarksCount: 5),
        (rect: tinyPhantom, landmarksCount: 2),
      ]);

      expect(kept, equals([1, 2])); // Keeps innerTight (tighter crop) + neighborFace, drops outerLoose & tinyPhantom
    });

    test('assignFacesOptimal enforces per-student exclusions at 0.65 threshold and across secondary SFace vectors', () {
      final vA = OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0]);
      final gallery = [
        {'student_id': 's_maneesh', 'roll_number': '24567T0021', 'full_name': 'maneesh', 'portrait_base64': null, 'department': 'CSD', 'vec': vA, 'templates': [vA]},
      ];
      final probe = PreEmbeddedProbe(
        faceIndex: 1,
        box: const [0.1, 0.1, 0.3, 0.3],
        widthPx: 80,
        heightPx: 80,
        sharpnessScore: 50.0,
        faceCropBase64: '',
        embedding: vA,
        secondaryEmbedding: OnDeviceVisionService.l2Normalize([0.70, 0.714, 0.0]),
      );

      // Even if secondary SFace matches a saved rejection at ~0.70 (>= 0.65), student is blocked cleanly.
      final res = OnDeviceVisionService.assignFacesOptimal(
        probes: [probe],
        gallery: gallery,
        secondaryPerStudentNegativeVectors: {
          's_maneesh': [OnDeviceVisionService.l2Normalize([1.0, 0.0, 0.0])],
        },
        matchThreshold: 0.410,
        marginThreshold: 0.10,
      );
      expect(res[0]?.isGranted, isFalse);
    });

    test('prepareDisplayFrame bakes EXIF orientation and scales down oversized frames cleanly', () async {
      final raw = img.Image(width: 2400, height: 1200);
      raw.exif.imageIfd.orientation = 6; // 90 deg CW -> upright should swap dimensions to portrait (<= 2000px max edge)
      final jpgBytes = Uint8List.fromList(img.encodeJpg(raw, quality: 90));

      final prepared = await OnDeviceVisionService.prepareDisplayFrame(jpgBytes, maxDimension: 1600);
      expect(prepared.pixelSize.height, 1600);
      expect(prepared.pixelSize.width, 800);
      expect(prepared.bytes.isNotEmpty, isTrue);
    });
  });
}
