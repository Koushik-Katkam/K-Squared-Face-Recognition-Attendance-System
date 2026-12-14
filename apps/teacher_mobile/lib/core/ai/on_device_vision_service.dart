import 'dart:async' show Completer;
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:math';
import 'dart:ui' show Rect, Size;
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart';
import 'package:image/image.dart' as img;
import 'package:onnxruntime/onnxruntime.dart';
import 'package:path_provider/path_provider.dart';
import '../../data/models/domain_contracts.dart';
import '../database/local_database_service.dart';
import 'image_enhancer.dart';

class _PreprocessedFrame {
  final Uint8List jpegBytes;
  final img.Image decoded;
  final img.Image highRes;

  const _PreprocessedFrame({
    required this.jpegBytes,
    required this.decoded,
    required this.highRes,
  });
}

class PreEmbeddedProbe {
  final int faceIndex;
  final List<double> box;
  final int widthPx;
  final int heightPx;
  final double sharpnessScore;
  final String faceCropBase64;
  final List<double>? embedding;
  final List<double>? secondaryEmbedding;
  final double? headYawDeg;
  final bool lowLightEnhanced;
  final bool skippedLowQuality;
  final String? skipReason;
  final img.Image? fallbackCrop;

  const PreEmbeddedProbe({
    required this.faceIndex,
    required this.box,
    required this.widthPx,
    required this.heightPx,
    required this.sharpnessScore,
    required this.faceCropBase64,
    this.embedding,
    this.secondaryEmbedding,
    this.headYawDeg,
    this.lowLightEnhanced = false,
    this.skippedLowQuality = false,
    this.skipReason,
    this.fallbackCrop,
  });
}

class OptimalFaceAssignment {
  final String studentId;
  final String rollNumber;
  final String fullName;
  final String? portraitBase64;
  final String? department;
  final double similarityScore;
  final double margin;
  final bool isGranted;
  final bool isAmbiguous;
  final bool blockedAsStranger;

  const OptimalFaceAssignment({
    required this.studentId,
    required this.rollNumber,
    required this.fullName,
    this.portraitBase64,
    this.department,
    required this.similarityScore,
    required this.margin,
    required this.isGranted,
    required this.isAmbiguous,
    this.blockedAsStranger = false,
  });
}

class ReferenceVerificationResult {
  final String? matchedStudentId;
  final String? rollNumber;
  final String? fullName;
  final String? portraitBase64;
  final double similarity;
  final double margin;
  final bool isConfidentMatch;
  final String faceCropBase64;
  final Map<String, List<double>> embeddingsByNamespace;
  final double sharpnessScore;

  const ReferenceVerificationResult({
    this.matchedStudentId,
    this.rollNumber,
    this.fullName,
    this.portraitBase64,
    required this.similarity,
    required this.margin,
    required this.isConfidentMatch,
    required this.faceCropBase64,
    required this.embeddingsByNamespace,
    required this.sharpnessScore,
  });
}

/// On-Device Vision & Vector Search Engine for K² FRS Mobile.
/// Executes genuine ONNXRuntime neural inference on ARM64 CPUs against
/// local SQLite biometric templates without requiring a laptop backend.
class OnDeviceVisionService {
  static final OnDeviceVisionService _instance = OnDeviceVisionService._internal();
  factory OnDeviceVisionService() => _instance;
  OnDeviceVisionService._internal();

  final LocalDatabaseService _localDb = LocalDatabaseService();

  bool _ortInitialized = false;
  final Map<String, OrtSession> _sessionCache = {};
  final List<String> _sessionOrder = [];
  final Map<String, Future<OrtSession?>> _inFlightSessionLoads = {};
  final Map<String, ({int revision, List<Map<String, dynamic>> gallery})> _galleryCache = {};
  final Map<String, ({int revision, List<List<double>> global, Map<String, List<List<double>>> perStudent})>
      _negExclusionCache = {};
  FaceDetector? _faceDetector;
  Future<void>? _analysisLock;

  FaceDetector _getFaceDetector() {
    return _faceDetector ??= FaceDetector(
      options: FaceDetectorOptions(
        enableContours: false,
        enableLandmarks: true,
        performanceMode: FaceDetectorMode.accurate,
        minFaceSize: 0.06,
      ),
    );
  }

  /// Pre-loads ONNX sessions and ML Kit detector so the first photo runs immediately.
  Future<void> warmupModel(String modelId) async {
    _getFaceDetector();
    if (modelId == 'fusion_dual') {
      await _getSession('option_1');
      await _getSession('option_3');
    } else {
      await _getSession(modelId);
    }
  }

  static String _resolveModelAsset(String modelId) {
    switch (modelId) {
      case 'option_1':
      case 'ml_kit_v1':
      case 'fusion_dual':
        return 'assets/models/mobilefacenet_w600k.onnx';
      case 'option_3':
        return 'assets/models/face_recognition_sface_2021dec.onnx';
      case 'finetuned_v2':
      default:
        return 'assets/models/kucet_frs_sface_finetuned.onnx';
    }
  }

  Future<OrtSession?> _getSession(String modelId) async {
    final assetPath = _resolveModelAsset(modelId);
    final cached = _sessionCache[assetPath];
    if (cached != null) {
      return cached;
    }

    final existingLoad = _inFlightSessionLoads[assetPath];
    if (existingLoad != null) {
      return existingLoad;
    }

    final future = _loadOrtSession(assetPath, modelId);
    _inFlightSessionLoads[assetPath] = future;
    try {
      return await future;
    } finally {
      if (identical(_inFlightSessionLoads[assetPath], future)) {
        _inFlightSessionLoads.remove(assetPath);
      }
    }
  }

  Future<OrtSession?> _loadOrtSession(String assetPath, String modelId) async {
    final cached = _sessionCache[assetPath];
    if (cached != null) {
      return cached;
    }

    try {
      if (!_ortInitialized) {
        OrtEnv.instance.init();
        _ortInitialized = true;
      }

      final rawBytes = await rootBundle.load(assetPath);
      final opts = OrtSessionOptions();
      final session = OrtSession.fromBuffer(rawBytes.buffer.asUint8List(), opts);
      opts.release();

      // Keep at most 2 sessions hot in RAM so Dual Fusion never swaps on disk
      while (_sessionOrder.length >= 2) {
        final oldest = _sessionOrder.removeAt(0);
        if (oldest != assetPath) {
          _sessionCache.remove(oldest)?.release();
        }
      }

      _sessionCache[assetPath] = session;
      _sessionOrder.add(assetPath);
      debugPrint('[OnDeviceVisionService] Loaded ONNXRuntime session: $assetPath (cached=${_sessionCache.length})');
      return session;
    } catch (e) {
      debugPrint('[OnDeviceVisionService] ONNXRuntime load error for $modelId: $e');
      return null;
    }
  }

  /// Resolves the primary model namespace for a given model ID.
  static String resolveNamespace(String modelId) {
    switch (modelId) {
      case 'option_1':
      case 'ml_kit_v1':
      case 'fusion_dual':
        return 'mobilefacenet_512d_v1';
      case 'option_3':
        return 'sface_128d_v1';
      case 'finetuned_v2':
      default:
        return 'kucet_frs_sface_finetuned_v2';
    }
  }

  /// Resolves display name for model ID.
  static String resolveModelName(String modelId) {
    switch (modelId) {
      case 'fusion_dual':
        return 'ArcFace + SFace Fusion (Dual AI)';
      case 'option_1':
        return 'ArcFace MobileNet (512-D High Speed)';
      case 'option_3':
        return 'OpenCV Zoo SFace (128-D Standard)';
      case 'finetuned_v2':
        return 'KUCET Calibrated SFace (Experimental 128-D)';
      case 'ml_kit_v1':
      default:
        return 'Google ML Kit + MobileFaceNet (512-D High Accuracy)';
    }
  }

  /// Analyzes any image (camera capture, gallery upload, classroom sweep)
  /// 100% on the mobile device using real-time face detection and local SQLite database.
  Future<DemoAnalysisResponse> analyzeFrameLocally({
    required Uint8List imageBytes,
    required String filename,
    required String packId,
    required String modelId,
    double matchThreshold = 0.380,
    double marginThreshold = 0.080,
    String? departmentCode,
  }) async {
    debugPrint('[OnDeviceVisionService] Running on-device vision pipeline for $filename ($modelId)...');

    // 1. Ensure local SQLite database is ready
    await _localDb.init();
    final namespace = resolveNamespace(modelId);
    final owner = _localDb.activeAccountId;
    if (owner == null) throw StateError('Sign in before using offline recognition.');
    final lease = await _localDb.matchingLease(packId, namespace, owner);

    // 2. Fetch all local enrolled students from SQLite
    final enrolledList = await _localDb.getLocalEnrolledStudents(
      packId: packId,
      departmentCode: departmentCode,
      academicYear: 'ALL',
      modelNamespace: namespace,
    );
    final totalEnrolled = enrolledList.length;

    // 3. Real-time On-Device Face Detection & ONNX Inference
    final result = await _processRealtimeUploadedImage(
      imageBytes: imageBytes,
      filename: filename,
      packId: packId,
      enrolledList: enrolledList,
      totalEnrolled: totalEnrolled,
      modelId: modelId,
      namespace: namespace,
      matchThreshold: matchThreshold,
      marginThreshold: marginThreshold,
      departmentCode: departmentCode,
    );
    if (await _localDb.matchingLease(packId, namespace, owner) != lease) {
      throw StateError('Class pack changed during recognition. Please retry.');
    }
    return result;
  }

  /// Builds or returns cached multi-template gallery entries from SQLCipher without repeated JSON decoding.
  Future<List<Map<String, dynamic>>> _getStandaloneGalleryCached({
    required String namespace,
    String? departmentCode,
    String? academicYear,
  }) async {
    final cacheKey = '$namespace|${departmentCode ?? "ALL"}|${academicYear ?? "ALL"}';
    final rev = _localDb.standaloneRevision;
    final hit = _galleryCache[cacheKey];
    if (hit != null && hit.revision == rev) {
      return hit.gallery;
    }

    if (!await _localDb.hasStandaloneStorage()) {
      return const [];
    }

    final primaryRows = await _localDb.loadStandaloneEmbeddings(
      namespace: namespace,
      department: departmentCode,
      academicYear: academicYear,
    );
    final adaptiveRows = await _localDb.loadStandaloneAdaptiveTemplates(namespace: namespace);

    final adaptiveByStudent = <String, List<List<double>>>{};
    for (final ar in adaptiveRows) {
      try {
        final sid = ar['student_id'] as String;
        final vec = l2Normalize(
          (json.decode(ar['vector_json'] as String) as List).map((v) => (v as num).toDouble()).toList(),
        );
        adaptiveByStudent.putIfAbsent(sid, () => []).add(vec);
      } catch (_) {}
    }

    final gallery = <Map<String, dynamic>>[];
    for (final row in primaryRows) {
      try {
        final sid = row['student_id'] as String;
        final primaryVec = l2Normalize(
          (json.decode(row['vector_json'] as String) as List).map((v) => (v as num).toDouble()).toList(),
        );
        final templates = <List<double>>[
          primaryVec,
          ...?adaptiveByStudent[sid],
        ];
        gallery.add({
          'student_id': sid,
          'roll_number': row['roll_number'],
          'full_name': row['full_name'],
          'portrait_base64': row['portrait_base64'],
          'department': row['department'],
          'vec': primaryVec,
          'templates': templates,
        });
      } catch (_) {}
    }

    _galleryCache[cacheKey] = (revision: rev, gallery: gallery);
    return gallery;
  }

  /// Standalone offline analyzer using multi-template SQLCipher memory and optional Dual Fusion,
  /// requiring zero laptop backend and persisting high-confidence pose diversity across sessions.
  Future<DemoAnalysisResponse> analyzeStandalonePhoto({
    required Uint8List imageBytes,
    required String filename,
    required String modelId,
    double matchThreshold = 0.380,
    double marginThreshold = 0.080,
    double? blurThreshold,
    String? departmentCode,
    String? academicYear,
    String? packId,
    bool enableAdaptiveLearning = true,
    void Function(DemoAnalysisResponse partial, String statusLabel)? onProgress,
  }) async {
    final owner = _localDb.activeAccountId;
    if (owner != null && owner.isNotEmpty && packId != null && packId.isNotEmpty) {
      return analyzeFrameLocally(
        imageBytes: imageBytes,
        filename: filename,
        packId: packId,
        modelId: modelId == 'fusion_dual' ? 'option_1' : modelId,
        matchThreshold: matchThreshold,
        marginThreshold: marginThreshold,
        departmentCode: departmentCode,
      );
    }

    final namespace = resolveNamespace(modelId);
    final enrolledList = await _localDb.listStandaloneEnrolledStudents(
      department: departmentCode,
      academicYear: academicYear,
    );
    final primaryGallery = await _getStandaloneGalleryCached(
      namespace: namespace,
      departmentCode: departmentCode,
      academicYear: academicYear,
    );
    final secondaryGallery = (modelId == 'fusion_dual')
        ? await _getStandaloneGalleryCached(
            namespace: 'sface_128d_v1',
            departmentCode: departmentCode,
            academicYear: academicYear,
          )
        : null;
    final negExcl = await _getNegativeExclusionsCached(namespace: namespace);
    final secondaryNegExcl = (modelId == 'fusion_dual')
        ? await _getNegativeExclusionsCached(namespace: 'sface_128d_v1')
        : null;

    return _runRealtimePipeline(
      imageBytes: imageBytes,
      filename: filename,
      enrolledList: enrolledList,
      preloadedGallery: primaryGallery,
      secondaryGallery: secondaryGallery,
      globalNegativeVectors: negExcl.global,
      perStudentNegativeVectors: negExcl.perStudent,
      secondaryGlobalNegativeVectors: secondaryNegExcl?.global,
      secondaryPerStudentNegativeVectors: secondaryNegExcl?.perStudent,
      modelId: modelId,
      matchThreshold: matchThreshold,
      marginThreshold: marginThreshold,
      blurThreshold: blurThreshold,
      enableAdaptiveLearning: enableAdaptiveLearning,
      onProgress: onProgress,
    );
  }

  Future<({List<List<double>> global, Map<String, List<List<double>>> perStudent})> _getNegativeExclusionsCached({
    required String namespace,
  }) async {
    final rev = _localDb.standaloneRevision;
    final hit = _negExclusionCache[namespace];
    if (hit != null && hit.revision == rev) {
      return (global: hit.global, perStudent: hit.perStudent);
    }
    if (!await _localDb.hasStandaloneStorage()) {
      return (global: const <List<double>>[], perStudent: const <String, List<List<double>>>{});
    }
    final loaded = await _localDb.loadNegativeExclusions(namespace: namespace);
    _negExclusionCache[namespace] = (
      revision: rev,
      global: loaded.global,
      perStudent: loaded.perStudent,
    );
    return loaded;
  }

  /// Enrolls a single person (from camera portrait, gallery image, or cropped Stranger tile)
  /// across ALL bundled ONNX models into encrypted on-device SQLCipher storage.
  Future<String> enrollStandaloneFace({
    required Uint8List imageBytes,
    required String rollNumber,
    required String fullName,
    String department = 'ALL',
    String academicYear = '1',
    String activeModelId = 'option_1',
    bool isAlreadyFaceCrop = false,
    bool replacePrimaryEmbeddings = false,
  }) async {
    final totalSw = Stopwatch()..start();
    final extracted = await _extractDualEmbeddingsForSingleFace(
      imageBytes,
      activeModelId: activeModelId,
      isAlreadyFaceCrop: isAlreadyFaceCrop,
    );

    final studentId = await _localDb.saveStandaloneIdentity(
      rollNumber: rollNumber,
      fullName: fullName,
      department: department,
      academicYear: academicYear,
      portraitBase64: extracted.faceCropBase64,
      embeddingsByNamespace: extracted.embeddings,
      replacePrimaryEmbeddings: replacePrimaryEmbeddings,
    );
    debugPrint('[OnDeviceVisionService] Enrolled $rollNumber across ${extracted.embeddings.length} models in ${totalSw.elapsedMilliseconds}ms.');
    return studentId;
  }

  /// Extracts aligned 512-D ArcFace + 128-D SFace embeddings for a single portrait or face crop.
  Future<({String faceCropBase64, double sharpnessScore, Map<String, List<double>> embeddings})>
      _extractDualEmbeddingsForSingleFace(
    Uint8List imageBytes, {
    required String activeModelId,
    bool isAlreadyFaceCrop = false,
  }) async {
    final frame = await _preprocessInIsolate(imageBytes, maxDimension: isAlreadyFaceCrop ? 640 : 1600);
    final decoded = frame.decoded;

    List<Face> mlFaces = [];
    try {
      mlFaces = await _detectFacesOnPreprocessed(frame.jpegBytes);
    } catch (e) {
      debugPrint('[OnDeviceVisionService] Single-face detect note: $e');
    }

    Face? targetFace;
    if (mlFaces.isNotEmpty) {
      mlFaces.sort((a, b) => (b.boundingBox.width * b.boundingBox.height)
          .compareTo(a.boundingBox.width * a.boundingBox.height));
      targetFace = mlFaces.first;
    }

    img.Image portraitCrop;
    img.Image portraitDisplayCrop;
    if (targetFace != null) {
      final rect = targetFace.boundingBox;
      final cropX = rect.left.clamp(0, decoded.width - 1).toInt();
      final cropY = rect.top.clamp(0, decoded.height - 1).toInt();
      final cropW = rect.width.clamp(1, decoded.width - cropX).toInt();
      final cropH = rect.height.clamp(1, decoded.height - cropY).toInt();
      portraitCrop = img.copyCrop(decoded, x: cropX, y: cropY, width: cropW, height: cropH);
      final scaleX = frame.highRes.width / decoded.width;
      final scaleY = frame.highRes.height / decoded.height;
      final hiRect = Rect.fromLTRB(
        rect.left * scaleX,
        rect.top * scaleY,
        rect.right * scaleX,
        rect.bottom * scaleY,
      );
      portraitDisplayCrop = _cropWithMargin(frame.highRes, hiRect, marginRatio: 0.25);
    } else if (isAlreadyFaceCrop) {
      portraitCrop = decoded;
      portraitDisplayCrop = frame.highRes;
    } else {
      throw StateError('No clear face detected in the reference image.');
    }

    final isDark = computeMeanLuminance(portraitCrop) < 80.0;
    final sharpness = computeLaplacianSharpness(portraitCrop);
    final portraitB64 = _encodeCompactCropBase64(portraitDisplayCrop, maxSide: 640, quality: 94, enhance: true);

    const models = ['option_1', 'option_3'];
    final embeddingsByNamespace = <String, List<double>>{};
    for (final mId in models) {
      final session = await _getSession(mId);
      if (session == null) continue;
      final vec = _extractEmbeddingOnnx(
        session: session,
        modelId: mId,
        fullImage: decoded,
        bboxCrop: portraitCrop,
        face: targetFace,
        applyGammaBoost: isDark,
      );
      if (vec != null && vec.isNotEmpty) {
        embeddingsByNamespace[resolveNamespace(mId)] = vec;
      }
    }

    await warmupModel(activeModelId);
    if (embeddingsByNamespace.isEmpty) {
      throw StateError('Could not extract neural embeddings from the provided face image.');
    }
    return (
      faceCropBase64: portraitB64,
      sharpnessScore: sharpness,
      embeddings: embeddingsByNamespace,
    );
  }

  /// Verifies a single reference image against all SQLCipher students, identifying roll number & full name
  /// and returning extracted multi-model templates ready for teacher-confirmed training.
  Future<ReferenceVerificationResult> inspectReferencePhoto({
    required Uint8List referenceImageBytes,
    String activeModelId = 'fusion_dual',
  }) async {
    final extracted = await _extractDualEmbeddingsForSingleFace(
      referenceImageBytes,
      activeModelId: activeModelId,
      isAlreadyFaceCrop: false,
    );

    final primaryVec = extracted.embeddings['mobilefacenet_512d_v1'];
    final secondaryVec = extracted.embeddings['sface_128d_v1'];
    final primaryGallery = await _getStandaloneGalleryCached(namespace: 'mobilefacenet_512d_v1');
    final secondaryGallery = await _getStandaloneGalleryCached(namespace: 'sface_128d_v1');

    if (primaryGallery.isEmpty && secondaryGallery.isEmpty) {
      return ReferenceVerificationResult(
        similarity: 0.0,
        margin: 0.0,
        isConfidentMatch: false,
        faceCropBase64: extracted.faceCropBase64,
        embeddingsByNamespace: extracted.embeddings,
        sharpnessScore: extracted.sharpnessScore,
      );
    }

    final usePrimary = primaryVec != null && primaryGallery.isNotEmpty;
    final probe = PreEmbeddedProbe(
      faceIndex: 1,
      box: const [0.0, 0.0, 1.0, 1.0],
      widthPx: 112,
      heightPx: 112,
      sharpnessScore: extracted.sharpnessScore,
      faceCropBase64: extracted.faceCropBase64,
      embedding: usePrimary ? primaryVec : secondaryVec,
      secondaryEmbedding: usePrimary ? secondaryVec : null,
    );

    final assignments = assignFacesOptimal(
      probes: [probe],
      gallery: usePrimary ? primaryGallery : secondaryGallery,
      secondaryGallery: usePrimary ? secondaryGallery : null,
      matchThreshold: 0.34,
      marginThreshold: 0.04,
    );

    final match = assignments[0];
    if (match == null) {
      return ReferenceVerificationResult(
        similarity: 0.0,
        margin: 0.0,
        isConfidentMatch: false,
        faceCropBase64: extracted.faceCropBase64,
        embeddingsByNamespace: extracted.embeddings,
        sharpnessScore: extracted.sharpnessScore,
      );
    }

    return ReferenceVerificationResult(
      matchedStudentId: match.isGranted || match.similarityScore >= 0.30 ? match.studentId : null,
      rollNumber: match.isGranted || match.similarityScore >= 0.30 ? match.rollNumber : null,
      fullName: match.isGranted || match.similarityScore >= 0.30 ? match.fullName : null,
      portraitBase64: match.portraitBase64,
      similarity: match.similarityScore,
      margin: match.margin,
      isConfidentMatch: match.isGranted,
      faceCropBase64: extracted.faceCropBase64,
      embeddingsByNamespace: extracted.embeddings,
      sharpnessScore: extracted.sharpnessScore,
    );
  }

  /// Trains an enrolled student's encrypted SQLCipher template memory using the verified
  /// reference image and exact classroom probe vector (or fallback crop) while clearing conflicting exclusions.
  Future<int> applyTeacherRecorrection({
    required String targetStudentId,
    Uint8List? classroomCropBytes,
    List<double>? probeVector,
    List<double>? secondaryProbeVector,
    Map<String, List<double>>? verifiedReferenceEmbeddings,
    double referenceSharpness = 90.0,
    String activeModelId = 'fusion_dual',
  }) async {
    int storedCount = 0;
    final primaryNs = resolveNamespace(activeModelId == 'fusion_dual' ? 'option_1' : activeModelId);

    if (probeVector != null && probeVector.isNotEmpty) {
      await _localDb.clearMatchingNegativeExclusions(
        targetStudentId: targetStudentId,
        namespace: primaryNs,
        vector: probeVector,
      );
      final added = await _localDb.recordAdaptiveTemplate(
        studentId: targetStudentId,
        namespace: primaryNs,
        vector: probeVector,
        qualityScore: 98.0,
        sourceKind: 'TEACHER_RECORRECT',
        maxTemplatesPerStudent: 6,
        maxRedundancyCosine: 0.985,
      );
      if (added) storedCount++;
    }
    if (secondaryProbeVector != null && secondaryProbeVector.isNotEmpty) {
      await _localDb.clearMatchingNegativeExclusions(
        targetStudentId: targetStudentId,
        namespace: 'sface_128d_v1',
        vector: secondaryProbeVector,
      );
      final added = await _localDb.recordAdaptiveTemplate(
        studentId: targetStudentId,
        namespace: 'sface_128d_v1',
        vector: secondaryProbeVector,
        qualityScore: 98.0,
        sourceKind: 'TEACHER_RECORRECT',
        maxTemplatesPerStudent: 6,
        maxRedundancyCosine: 0.985,
      );
      if (added) storedCount++;
    }

    if (verifiedReferenceEmbeddings != null && verifiedReferenceEmbeddings.isNotEmpty) {
      for (final entry in verifiedReferenceEmbeddings.entries) {
        await _localDb.clearMatchingNegativeExclusions(
          targetStudentId: targetStudentId,
          namespace: entry.key,
          vector: entry.value,
        );
        final added = await _localDb.recordAdaptiveTemplate(
          studentId: targetStudentId,
          namespace: entry.key,
          vector: entry.value,
          qualityScore: max(85.0, referenceSharpness),
          sourceKind: 'REFERENCE_CORRECTION',
          maxTemplatesPerStudent: 6,
          maxRedundancyCosine: 0.985,
        );
        if (added) storedCount++;
      }
    }

    final suppliedNamespaces = <String>{
      if (probeVector != null && probeVector.isNotEmpty) primaryNs,
      if (secondaryProbeVector != null && secondaryProbeVector.isNotEmpty) 'sface_128d_v1',
    };
    final needsPrimary = !suppliedNamespaces.contains(primaryNs);
    final needsSecondary = activeModelId == 'fusion_dual' && !suppliedNamespaces.contains('sface_128d_v1');

    if ((needsPrimary || needsSecondary) && classroomCropBytes != null && classroomCropBytes.isNotEmpty) {
      final cropExtracted = await _extractDualEmbeddingsForSingleFace(
        classroomCropBytes,
        activeModelId: activeModelId,
        isAlreadyFaceCrop: true,
      );
      for (final entry in cropExtracted.embeddings.entries) {
        if (suppliedNamespaces.contains(entry.key)) continue;
        await _localDb.clearMatchingNegativeExclusions(
          targetStudentId: targetStudentId,
          namespace: entry.key,
          vector: entry.value,
        );
        final added = await _localDb.recordAdaptiveTemplate(
          studentId: targetStudentId,
          namespace: entry.key,
          vector: entry.value,
          qualityScore: 98.0,
          sourceKind: 'TEACHER_RECORRECT',
          maxTemplatesPerStudent: 6,
          maxRedundancyCosine: 0.985,
        );
        if (added) storedCount++;
      }
    }

    debugPrint('[OnDeviceVisionService] Teacher recorrection trained +$storedCount templates for $targetStudentId.');
    return storedCount;
  }

  /// Persists a teacher rejection rule using both exact probe vectors (when available) and face crop embeddings
  /// so rejected faces never re-match the student across re-scans or angle variants.
  Future<int> markFaceAsNegativeExclusion({
    required Uint8List classroomCropBytes,
    required String scopeStudentId,
    List<double>? probeVector,
    List<double>? secondaryProbeVector,
    String? label,
    String activeModelId = 'fusion_dual',
  }) async {
    final toSave = <String, List<double>>{};
    final primaryNs = resolveNamespace(activeModelId == 'fusion_dual' ? 'option_1' : activeModelId);
    if (probeVector != null && probeVector.isNotEmpty) {
      toSave[primaryNs] = probeVector;
    }
    if (secondaryProbeVector != null && secondaryProbeVector.isNotEmpty) {
      toSave['sface_128d_v1'] = secondaryProbeVector;
    }

    try {
      final extracted = await _extractDualEmbeddingsForSingleFace(
        classroomCropBytes,
        activeModelId: activeModelId,
        isAlreadyFaceCrop: true,
      );
      for (final entry in extracted.embeddings.entries) {
        toSave.putIfAbsent(entry.key, () => entry.value);
      }
    } catch (_) {
      if (toSave.isEmpty) rethrow;
    }

    int saved = 0;
    bool sawStorageUnavailable = false;
    for (final entry in toSave.entries) {
      final ok = await _localDb.recordNegativeExclusion(
        scopeStudentId: scopeStudentId,
        namespace: entry.key,
        vector: entry.value,
        label: label,
      );
      if (ok == null) {
        sawStorageUnavailable = true;
      } else if (ok) {
        saved++;
      }
    }
    if (sawStorageUnavailable && saved == 0) {
      throw StateError('Encrypted offline storage is unavailable.');
    }
    debugPrint('[OnDeviceVisionService] Recorded negative exclusion ($scopeStudentId): $saved vector(s).');
    return saved;
  }

  /// Decodes, bakes EXIF orientation, and caps longest edge to [maxDimension] in a worker Isolate
  /// so multi-photo gallery selection stays low-RAM and 1:1 aligned with ML Kit bounding boxes.
  static Future<({Uint8List bytes, Size pixelSize})> prepareDisplayFrame(
    Uint8List rawBytes, {
    int maxDimension = 2000,
    int quality = 92,
  }) async {
    return Isolate.run(() {
      final decodedRaw = img.decodeImage(rawBytes);
      if (decodedRaw == null) {
        throw StateError('Unsupported or corrupt image bytes.');
      }
      var upright = img.bakeOrientation(decodedRaw);
      final int maxSide = max(upright.width, upright.height);
      if (maxSide > maxDimension) {
        final double scale = maxDimension / maxSide;
        upright = img.copyResize(
          upright,
          width: max(1, (upright.width * scale).round()),
          height: max(1, (upright.height * scale).round()),
          interpolation: img.Interpolation.cubic,
        );
      }
      final normalizedBytes = Uint8List.fromList(img.encodeJpg(upright, quality: quality));
      return (
        bytes: normalizedBytes,
        pixelSize: Size(upright.width.toDouble(), upright.height.toDouble()),
      );
    });
  }

  /// Shared Isolate image decode + EXIF bake + max-dimension shrink for speed & 1:1 bbox coords.
  static Future<_PreprocessedFrame> _preprocessInIsolate(
    Uint8List rawBytes, {
    int maxDimension = 2000,
    int highResMaxDimension = 3840,
  }) async {
    final result = await Isolate.run(() {
      final decodedRaw = img.decodeImage(rawBytes);
      if (decodedRaw == null) {
        throw StateError('Unsupported or corrupt image bytes.');
      }
      var highRes = img.bakeOrientation(decodedRaw);
      final int hiMax = max(highRes.width, highRes.height);
      if (hiMax > highResMaxDimension) {
        final double hiScale = highResMaxDimension / hiMax;
        highRes = img.copyResize(
          highRes,
          width: max(1, (highRes.width * hiScale).round()),
          height: max(1, (highRes.height * hiScale).round()),
          interpolation: img.Interpolation.cubic,
        );
      }

      var upright = highRes;
      final int maxSide = max(upright.width, upright.height);
      if (maxSide > maxDimension) {
        final double scale = maxDimension / maxSide;
        final int targetW = max(1, (upright.width * scale).round());
        final int targetH = max(1, (upright.height * scale).round());
        upright = img.copyResize(
          upright,
          width: targetW,
          height: targetH,
          interpolation: img.Interpolation.cubic,
        );
      }
      // Encode crisp upright JPEG once so ML Kit & cropper share exact pixel geometry
      final normalizedJpeg = Uint8List.fromList(img.encodeJpg(upright, quality: 94));
      return (normalizedJpeg, upright, highRes);
    });
    return _PreprocessedFrame(jpegBytes: result.$1, decoded: result.$2, highRes: result.$3);
  }

  /// Deduplicates overlapping/nested face detector boxes for the same physical face.
  /// - Drops tiny false-positive sub-boxes (< 25% of larger overlapping box area)
  /// - When two comparable boxes (ratio >= 0.25) overlap strongly (IoU >= 0.40 or containment >= 0.65),
  ///   keeps the one with more facial landmarks, preferring the tighter crop on tie.
  static List<int> deduplicateFaceIndices(List<({Rect rect, int landmarksCount})> candidates) {
    if (candidates.length <= 1) {
      return List<int>.generate(candidates.length, (i) => i);
    }

    final areas = List<double>.generate(
      candidates.length,
      (i) => max(1.0, candidates[i].rect.width * candidates[i].rect.height),
    );
    final dropped = List<bool>.filled(candidates.length, false);

    bool overlapsStrongly(int i, int j) {
      final a = candidates[i];
      final b = candidates[j];
      final interLeft = max(a.rect.left, b.rect.left);
      final interTop = max(a.rect.top, b.rect.top);
      final interRight = min(a.rect.right, b.rect.right);
      final interBottom = min(a.rect.bottom, b.rect.bottom);
      if (interRight <= interLeft || interBottom <= interTop) return false;

      final interArea = (interRight - interLeft) * (interBottom - interTop);
      final minArea = min(areas[i], areas[j]);
      final unionArea = areas[i] + areas[j] - interArea;
      final iou = interArea / max(1.0, unionArea);
      final containment = interArea / minArea;
      return iou >= 0.40 || containment >= 0.65;
    }

    // Pass 1: drop tiny phantom sub-boxes (< 25% of larger overlapping box area)
    for (int i = 0; i < candidates.length; i++) {
      for (int j = i + 1; j < candidates.length; j++) {
        if (!overlapsStrongly(i, j)) continue;
        final minArea = min(areas[i], areas[j]);
        final maxArea = max(areas[i], areas[j]);
        if ((minArea / maxArea) < 0.25) {
          if (areas[i] < areas[j]) {
            dropped[i] = true;
          } else {
            dropped[j] = true;
          }
        }
      }
    }

    // Pass 2: greedily claim remaining boxes in strict priority order so an eventual loser never drops neighbors
    final order = [for (int i = 0; i < candidates.length; i++) if (!dropped[i]) i]
      ..sort((i, j) {
        final lmCmp = candidates[j].landmarksCount.compareTo(candidates[i].landmarksCount);
        if (lmCmp != 0) return lmCmp;
        final areaCmp = areas[i].compareTo(areas[j]);
        if (areaCmp != 0) return areaCmp;
        return i.compareTo(j);
      });

    final kept = <int>[];
    for (final idx in order) {
      bool conflictsWithKept = false;
      for (final winner in kept) {
        if (overlapsStrongly(idx, winner)) {
          conflictsWithKept = true;
          break;
        }
      }
      if (!conflictsWithKept) {
        kept.add(idx);
      }
    }
    kept.sort();
    return kept;
  }

  Future<List<Face>> _detectFacesOnPreprocessed(Uint8List jpegBytes) async {
    final tempDir = await getTemporaryDirectory();
    final tempFile = File('${tempDir.path}/k2_mlkit_${DateTime.now().microsecondsSinceEpoch}.jpg');
    try {
      await tempFile.writeAsBytes(jpegBytes, flush: false);
      final inputImage = InputImage.fromFilePath(tempFile.path);
      final rawFaces = await _getFaceDetector().processImage(inputImage);
      final keepIdx = deduplicateFaceIndices([
        for (final f in rawFaces)
          (rect: f.boundingBox, landmarksCount: f.landmarks.values.where((v) => v != null).length),
      ]);
      final faces = [for (final idx in keepIdx) rawFaces[idx]];
      // Consistent left-to-right ordering inside group photos
      faces.sort((a, b) => a.boundingBox.left.compareTo(b.boundingBox.left));
      return faces;
    } finally {
      try {
        if (await tempFile.exists()) await tempFile.delete();
      } catch (_) {}
    }
  }

  /// Real-time on-device ML Kit Face Detection + ONNXRuntime Recognition for signed class pack.
  Future<DemoAnalysisResponse> _processRealtimeUploadedImage({
    required Uint8List imageBytes,
    required String filename,
    required String packId,
    required List<Map<String, dynamic>> enrolledList,
    required int totalEnrolled,
    required String modelId,
    required String namespace,
    required double matchThreshold,
    required double marginThreshold,
    String? departmentCode,
  }) async {
    final rawRows = await _localDb.loadMatchingGallery(namespace: namespace, packId: packId);
    final filteredRows = rawRows.where((row) {
      if (departmentCode != null && departmentCode != 'ALL' && row['department'] != departmentCode) {
        return false;
      }
      return true;
    }).toList();

    return _runRealtimePipeline(
      imageBytes: imageBytes,
      filename: filename,
      enrolledList: enrolledList,
      galleryRows: filteredRows,
      modelId: modelId,
      matchThreshold: matchThreshold,
      marginThreshold: marginThreshold,
    );
  }

  /// Unified fast + accurate single-photo recognition pipeline with DSE-FRS pose gate,
  /// cached multi-template lookup, optional Dual-Model Fusion, and adaptive template memory.
  Future<DemoAnalysisResponse> _runRealtimePipeline({
    required Uint8List imageBytes,
    required String filename,
    required List<Map<String, dynamic>> enrolledList,
    List<Map<String, dynamic>> galleryRows = const [],
    List<Map<String, dynamic>>? preloadedGallery,
    List<Map<String, dynamic>>? secondaryGallery,
    List<List<double>>? globalNegativeVectors,
    Map<String, List<List<double>>>? perStudentNegativeVectors,
    List<List<double>>? secondaryGlobalNegativeVectors,
    Map<String, List<List<double>>>? secondaryPerStudentNegativeVectors,
    required String modelId,
    required double matchThreshold,
    required double marginThreshold,
    double? blurThreshold,
    bool enableAdaptiveLearning = false,
    void Function(DemoAnalysisResponse partial, String statusLabel)? onProgress,
  }) async {
    while (_analysisLock != null) {
      await _analysisLock;
    }
    final lockCompleter = Completer<void>();
    _analysisLock = lockCompleter.future;

    final sw = Stopwatch()..start();
    try {
      final frame = await _preprocessInIsolate(imageBytes, maxDimension: 2000);
      final decoded = frame.decoded;
      final highRes = frame.highRes;
      final int imgWidth = decoded.width;
      final int imgHeight = decoded.height;
      final double hiScaleX = highRes.width / imgWidth;
      final double hiScaleY = highRes.height / imgHeight;

      List<Face> mlFaces = [];
      try {
        mlFaces = await _detectFacesOnPreprocessed(frame.jpegBytes);
      } catch (e) {
        debugPrint('[OnDeviceVisionService] ML Kit Face Detection note: $e');
      }

      if (mlFaces.isEmpty) {
        return DemoAnalysisResponse(
          totalDetectedFaces: 0,
          totalEnrolledStudents: enrolledList.length,
          presentCount: 0,
          absentCount: enrolledList.length,
          unknownCount: 0,
          imageWidth: imgWidth,
          imageHeight: imgHeight,
          detectedFaces: const [],
          attendanceGranted: const [],
          attendanceNotGranted: enrolledList
              .map((s) => DemoStudentResult(
                    studentId: s['student_id'] as String,
                    rollNumber: s['roll_number'] as String,
                    fullName: s['full_name'] as String,
                    attendanceGranted: false,
                    status: 'ABSENT',
                    departmentCode: s['department'] as String?,
                    referencePhotoBase64: s['portrait_base64'] as String?,
                  ))
              .toList(),
          unidentifiedFaces: const [],
          modelId: modelId,
          modelName: resolveModelName(modelId),
          embeddingDimension: (modelId == 'option_3' || modelId == 'finetuned_v2') ? 128 : 512,
          inferenceMs: sw.elapsedMilliseconds,
          learnedTemplatesCount: 0,
          engineSummary: '${sw.elapsedMilliseconds}ms • 0 faces',
        );
      }

      if (onProgress != null) {
        final initialBoxes = <DemoFaceBox>[
          for (int k = 0; k < mlFaces.length; k++)
            DemoFaceBox(
              faceIndex: k + 1,
              box: [
                (mlFaces[k].boundingBox.left / imgWidth).clamp(0.0, 1.0),
                (mlFaces[k].boundingBox.top / imgHeight).clamp(0.0, 1.0),
                (mlFaces[k].boundingBox.right / imgWidth).clamp(0.0, 1.0),
                (mlFaces[k].boundingBox.bottom / imgHeight).clamp(0.0, 1.0),
              ],
              detectionScore: 0.95,
              qualityScore: 50.0,
              qualityReason: 'Scanning face...',
              similarityScore: 0.0,
              margin: 0.0,
              faceCropBase64: '',
              status: 'SCANNING',
              attendanceGranted: false,
              studentId: 'scanning_${k + 1}',
              fullName: 'Checking...',
              colorHex: '#3B82F6',
              badgeLabel: 'Checking...',
              faceWidthPx: mlFaces[k].boundingBox.width.toInt(),
              faceHeightPx: mlFaces[k].boundingBox.height.toInt(),
            ),
        ];
        onProgress(
          DemoAnalysisResponse(
            totalDetectedFaces: mlFaces.length,
            totalEnrolledStudents: enrolledList.length,
            presentCount: 0,
            absentCount: enrolledList.length,
            unknownCount: 0,
            imageWidth: imgWidth,
            imageHeight: imgHeight,
            detectedFaces: initialBoxes,
            attendanceGranted: const [],
            attendanceNotGranted: const [],
            unidentifiedFaces: const [],
            modelId: modelId,
            modelName: resolveModelName(modelId),
            embeddingDimension: (modelId == 'option_3' || modelId == 'finetuned_v2') ? 128 : 512,
            inferenceMs: sw.elapsedMilliseconds,
          ),
          'Detected ${mlFaces.length} face${mlFaces.length == 1 ? '' : 's'} · Matching...',
        );
        await Future<void>.delayed(Duration.zero);
      }

      final List<Map<String, dynamic>> gallery = preloadedGallery ??
          [
            for (final row in galleryRows)
              {
                'student_id': row['student_id'],
                'roll_number': row['roll_number'],
                'full_name': row['full_name'],
                'portrait_base64': row['portrait_base64'],
                'department': row['department'],
                'vec': l2Normalize(
                  (json.decode(row['vector_json'] as String) as List).map((v) => (v as num).toDouble()).toList(),
                ),
              }
          ];

      final primaryModelKey = (modelId == 'fusion_dual') ? 'option_1' : modelId;
      final ortSession = await _getSession(primaryModelKey);
      final OrtSession? sfaceSession = (modelId == 'fusion_dual') ? await _getSession('option_3') : null;

      final List<PreEmbeddedProbe> probes = [];
      final List<img.Image> tightCrops = [];
      int lowLightCount = 0;

      final double maxDetectedFaceWidth = mlFaces.isEmpty
          ? 0.0
          : mlFaces.map((f) => f.boundingBox.width).reduce(max);

      int faceIdx = 1;
      for (final mlFace in mlFaces) {
        final rect = mlFace.boundingBox;
        final x1 = (rect.left / imgWidth).clamp(0.0, 1.0);
        final y1 = (rect.top / imgHeight).clamp(0.0, 1.0);
        final x2 = (rect.right / imgWidth).clamp(0.0, 1.0);
        final y2 = (rect.bottom / imgHeight).clamp(0.0, 1.0);

        final cropX = rect.left.clamp(0, imgWidth - 1).toInt();
        final cropY = rect.top.clamp(0, imgHeight - 1).toInt();
        final cropW = rect.width.clamp(1, imgWidth - cropX).toInt();
        final cropH = rect.height.clamp(1, imgHeight - cropY).toInt();
        final tightCrop = img.copyCrop(decoded, x: cropX, y: cropY, width: cropW, height: cropH);
        tightCrops.add(tightCrop);

        final paddedCrop = (primaryModelKey == 'finetuned_v2')
            ? _cropWithMargin(decoded, rect, marginRatio: 0.10)
            : tightCrop;

        final sharpness = computeLaplacianSharpness(tightCrop);
        final meanLuma = computeMeanLuminance(tightCrop);
        final bool isLowLight = meanLuma < 80.0;
        final hiRect = Rect.fromLTRB(
          rect.left * hiScaleX,
          rect.top * hiScaleY,
          rect.right * hiScaleX,
          rect.bottom * hiScaleY,
        );
        final displayCrop = _cropWithMargin(highRes, hiRect, marginRatio: 0.20);
        final faceCropBase64 = _encodeCompactCropBase64(displayCrop, maxSide: 280, quality: 88, enhance: true);
        final yaw = mlFace.headEulerAngleY;
        final pitch = mlFace.headEulerAngleX;
        final rollAngle = mlFace.headEulerAngleZ;
        final bool hasLeftEye = mlFace.landmarks[FaceLandmarkType.leftEye] != null;
        final bool hasRightEye = mlFace.landmarks[FaceLandmarkType.rightEye] != null;
        final bool hasNose = mlFace.landmarks[FaceLandmarkType.noseBase] != null;
        final int landmarkCount = mlFace.landmarks.values.where((v) => v != null).length;

        // Quality-is-routing pre-filter: reject extreme angles, texture micro-artifacts, or unaligned blobs
        final double effBlurFloor = blurThreshold ?? 12.0;
        final double absoluteBlurMin = max(5.0, effBlurFloor * 0.6);
        final bool extremeYaw = (yaw != null && yaw.abs() > 60.0);
        final bool extremeTilt = (pitch != null && pitch.abs() > 45.0) || (rollAngle != null && rollAngle.abs() > 50.0);
        final bool tooTiny = (rect.width < 22 || rect.height < 22);
        final bool microArtifact =
            maxDetectedFaceWidth >= 180.0 && rect.width < maxDetectedFaceWidth * 0.14 && landmarkCount < 3;
        final bool missingFaceLandmarks = !(hasLeftEye && hasRightEye) && !(hasNose && (hasLeftEye || hasRightEye));
        final bool blurryTiny =
            sharpness < absoluteBlurMin || (sharpness < effBlurFloor && min(rect.width, rect.height) < 28);
        final bool skipLowQuality = extremeYaw || extremeTilt || tooTiny || microArtifact || missingFaceLandmarks || blurryTiny;
        String? skipReason;
        if (skipLowQuality) {
          if (extremeYaw || extremeTilt) {
            skipReason = 'Extreme face angle skipped';
          } else if (missingFaceLandmarks || microArtifact) {
            skipReason = 'Partial / unaligned face skipped';
          } else if (blurryTiny) {
            skipReason = 'Blurry & small face (${rect.width.toInt()}x${rect.height.toInt()}px) skipped';
          } else {
            skipReason = 'Face too small (${rect.width.toInt()}x${rect.height.toInt()}px) skipped';
          }
        }

        List<double>? probeVec;
        if (!skipLowQuality) {
          if (isLowLight) lowLightCount++;
          if (ortSession != null) {
            probeVec = _extractEmbeddingOnnx(
              session: ortSession,
              modelId: primaryModelKey,
              fullImage: decoded,
              bboxCrop: paddedCrop,
              face: mlFace,
              applyGammaBoost: isLowLight,
            );
          } else if (gallery.isNotEmpty) {
            throw StateError(
              'ONNXRuntime neural session unavailable for $modelId; neural embedding extraction is required.',
            );
          }
        }

        probes.add(PreEmbeddedProbe(
          faceIndex: faceIdx++,
          box: [x1, y1, x2, y2],
          widthPx: rect.width.toInt(),
          heightPx: rect.height.toInt(),
          sharpnessScore: sharpness,
          faceCropBase64: faceCropBase64,
          embedding: probeVec,
          headYawDeg: yaw,
          lowLightEnhanced: isLowLight && !skipLowQuality,
          skippedLowQuality: skipLowQuality,
          skipReason: skipReason,
          fallbackCrop: tightCrop,
        ));

        if (onProgress != null && ((faceIdx - 1) % 3 == 0 || faceIdx - 1 == mlFaces.length)) {
          onProgress(
            DemoAnalysisResponse(
              totalDetectedFaces: mlFaces.length,
              totalEnrolledStudents: enrolledList.length,
              presentCount: 0,
              absentCount: enrolledList.length,
              unknownCount: 0,
              imageWidth: imgWidth,
              imageHeight: imgHeight,
              detectedFaces: [
                for (int k = 0; k < mlFaces.length; k++)
                  k < probes.length
                      ? DemoFaceBox(
                          faceIndex: probes[k].faceIndex,
                          box: probes[k].box,
                          detectionScore: 0.96,
                          qualityScore: probes[k].sharpnessScore,
                          qualityReason: 'Enhancing & matching...',
                          similarityScore: 0.0,
                          margin: 0.0,
                          faceCropBase64: probes[k].faceCropBase64,
                          status: 'SCANNING',
                          attendanceGranted: false,
                          studentId: 'scanning_${probes[k].faceIndex}',
                          fullName: 'Enhanced...',
                          colorHex: '#3B82F6',
                          badgeLabel: 'Matching...',
                          faceWidthPx: probes[k].widthPx,
                          faceHeightPx: probes[k].heightPx,
                        )
                      : DemoFaceBox(
                          faceIndex: k + 1,
                          box: [
                            (mlFaces[k].boundingBox.left / imgWidth).clamp(0.0, 1.0),
                            (mlFaces[k].boundingBox.top / imgHeight).clamp(0.0, 1.0),
                            (mlFaces[k].boundingBox.right / imgWidth).clamp(0.0, 1.0),
                            (mlFaces[k].boundingBox.bottom / imgHeight).clamp(0.0, 1.0),
                          ],
                          detectionScore: 0.95,
                          qualityScore: 50.0,
                          qualityReason: 'Queued for matching...',
                          similarityScore: 0.0,
                          margin: 0.0,
                          faceCropBase64: '',
                          status: 'SCANNING',
                          attendanceGranted: false,
                          studentId: 'scanning_${k + 1}',
                          fullName: 'Queued...',
                          colorHex: '#64748B',
                          badgeLabel: 'Queued...',
                          faceWidthPx: mlFaces[k].boundingBox.width.toInt(),
                          faceHeightPx: mlFaces[k].boundingBox.height.toInt(),
                        ),
              ],
              attendanceGranted: const [],
              attendanceNotGranted: const [],
              unidentifiedFaces: const [],
              modelId: modelId,
              modelName: resolveModelName(modelId),
              embeddingDimension: (modelId == 'option_3' || modelId == 'finetuned_v2') ? 128 : 512,
              inferenceMs: sw.elapsedMilliseconds,
            ),
            'Enhancing & matching ${probes.length}/${mlFaces.length} faces...',
          );
          await Future<void>.delayed(Duration.zero);
        }
      }

      // Dual-Model Ensemble: cross-verify borderline or blurry ArcFace candidates with OpenCV SFace 128-D
      int dualCheckedCount = 0;
      if (modelId == 'fusion_dual' &&
          sfaceSession != null &&
          secondaryGallery != null &&
          secondaryGallery.isNotEmpty &&
          gallery.isNotEmpty) {
        final quickScores = await _scoreProbesOffIsolate(
          probes: probes,
          gallery: gallery,
        );
        for (int i = 0; i < probes.length; i++) {
          final p = probes[i];
          if (p.skippedLowQuality || p.embedding == null) continue;
          final sList = quickScores[i];
          if (sList.isEmpty) continue;
          final top1 = sList[0].sim;
          final top2 = sList.length > 1 ? sList[1].sim : 0.0;
          final quickMargin = top1 - top2;
          final bool needsEscalation = (top1 < 0.46 || quickMargin < 0.12 || p.sharpnessScore < 26.0);
          if (top1 >= 0.18 && needsEscalation) {
            final secVec = _extractEmbeddingOnnx(
              session: sfaceSession,
              modelId: 'option_3',
              fullImage: decoded,
              bboxCrop: tightCrops[i],
              face: mlFaces[i],
              applyGammaBoost: p.lowLightEnhanced,
            );
            if (secVec != null) {
              dualCheckedCount++;
              probes[i] = PreEmbeddedProbe(
                faceIndex: p.faceIndex,
                box: p.box,
                widthPx: p.widthPx,
                heightPx: p.heightPx,
                sharpnessScore: p.sharpnessScore,
                faceCropBase64: p.faceCropBase64,
                embedding: p.embedding,
                secondaryEmbedding: secVec,
                headYawDeg: p.headYawDeg,
                lowLightEnhanced: p.lowLightEnhanced,
                fallbackCrop: p.fallbackCrop,
              );
            }
          }
        }
      }

      // Global 1-to-1 optimal descending multi-template assignment (offloaded from UI isolate)
      final assignments = await _assignFacesOffIsolate(
        probes: probes,
        gallery: gallery,
        secondaryGallery: secondaryGallery,
        globalNegativeVectors: globalNegativeVectors,
        perStudentNegativeVectors: perStudentNegativeVectors,
        secondaryGlobalNegativeVectors: secondaryGlobalNegativeVectors,
        secondaryPerStudentNegativeVectors: secondaryPerStudentNegativeVectors,
        matchThreshold: matchThreshold,
        marginThreshold: marginThreshold,
      );

      final List<DemoFaceBox> detectedFaces = [];
      final List<DemoStudentResult> grantedStudents = [];
      final Set<String> matchedRolls = {};
      int learnedCount = 0;
      final primaryNs = resolveNamespace(primaryModelKey);

      for (int i = 0; i < probes.length; i++) {
        final probe = probes[i];
        final match = assignments[i];
        final bool isGranted = match != null && match.isGranted;
        final bool isAmbiguous = match != null && match.isAmbiguous;

        // Persistent on-device prototype memory: store genuinely new verified pose/lighting diversity
        if (enableAdaptiveLearning &&
            ortSession != null &&
            isGranted &&
            probe.embedding != null &&
            match.similarityScore >= max(matchThreshold + 0.16, 0.56) &&
            match.margin >= max(marginThreshold, 0.14) &&
            probe.sharpnessScore >= 28.0 &&
            (probe.headYawDeg == null || probe.headYawDeg!.abs() <= 28.0)) {
          final added = await _localDb.recordAdaptiveTemplate(
            studentId: match.studentId,
            namespace: primaryNs,
            vector: probe.embedding!,
            qualityScore: probe.sharpnessScore,
          );
          if (added) learnedCount++;
          if (probe.secondaryEmbedding != null) {
            final secAdded = await _localDb.recordAdaptiveTemplate(
              studentId: match.studentId,
              namespace: 'sface_128d_v1',
              vector: probe.secondaryEmbedding!,
              qualityScore: probe.sharpnessScore,
            );
            if (secAdded) learnedCount++;
          }
        }

        final String status = probe.skippedLowQuality
            ? 'QUALITY_REJECTED'
            : (isGranted ? 'MATCHED' : (isAmbiguous ? 'AMBIGUOUS_LOOKALIKE_CONFLICT' : 'STRANGER'));
        final String badgeLabel = probe.skippedLowQuality
            ? 'LOW QUALITY'
            : (isGranted ? 'MATCHED' : (isAmbiguous ? 'AMBIGUOUS' : 'STRANGER'));
        final String colorHex = probe.skippedLowQuality
            ? '#64748B'
            : (isGranted ? '#10B981' : (isAmbiguous ? '#F59E0B' : '#EF4444'));

        final roll = isGranted ? match.rollNumber : 'UNKNOWN';
        final name = isGranted ? match.fullName : 'Stranger';
        final sid = isGranted ? match.studentId : 'stranger_${probe.faceIndex}';
        final portraitB64 = isGranted ? match.portraitBase64 : null;

        final branchSuffix = probe.lowLightEnhanced ? ' + Low-Light Gamma' : '';
        final reason = probe.skipReason ??
            (match?.blockedAsStranger == true
                ? 'Marked Non-Database Stranger by Teacher'
                : (ortSession != null
                    ? (probe.secondaryEmbedding != null
                        ? 'Dual Fusion (ArcFace + SFace Verified$branchSuffix)'
                        : 'On-Device Neural Inference$branchSuffix')
                    : 'On-Device Fallback Detector'));

        detectedFaces.add(DemoFaceBox(
          faceIndex: probe.faceIndex,
          box: probe.box,
          detectionScore: 0.96,
          qualityScore: probe.sharpnessScore,
          qualityReason: reason,
          faceCropBase64: probe.faceCropBase64,
          status: status,
          attendanceGranted: isGranted,
          studentId: sid,
          rollNumber: roll,
          fullName: name,
          similarityScore: match?.similarityScore ?? 0.0,
          margin: match?.margin ?? 0.0,
          effectiveThreshold: matchThreshold,
          referencePhotoBase64: portraitB64,
          colorHex: colorHex,
          badgeLabel: badgeLabel,
          faceWidthPx: probe.widthPx,
          faceHeightPx: probe.heightPx,
          suggestedStudentId: match?.studentId,
          probeVector: probe.embedding,
          secondaryProbeVector: probe.secondaryEmbedding,
        ));

        if (isGranted && !matchedRolls.contains(roll)) {
          matchedRolls.add(roll);
          grantedStudents.add(
            DemoStudentResult(
              studentId: sid,
              rollNumber: roll,
              fullName: name,
              attendanceGranted: true,
              status: 'PRESENT',
              similarityScore: match.similarityScore,
              faceCropBase64: probe.faceCropBase64,
              referencePhotoBase64: portraitB64,
              departmentCode: match.department,
              probeVector: probe.embedding,
              secondaryProbeVector: probe.secondaryEmbedding,
            ),
          );
        }
      }

      final elapsedMs = sw.elapsedMilliseconds;
      final List<DemoStudentResult> absentStudents = [];
      for (final s in enrolledList) {
        final roll = s['roll_number'] as String;
        if (!matchedRolls.contains(roll)) {
          absentStudents.add(
            DemoStudentResult(
              studentId: s['student_id'] as String,
              rollNumber: roll,
              fullName: s['full_name'] as String,
              attendanceGranted: false,
              status: 'ABSENT',
              departmentCode: s['department'] as String?,
              referencePhotoBase64: s['portrait_base64'] as String?,
            ),
          );
        }
      }

      final unknownCount = max(0, detectedFaces.length - grantedStudents.length);
      final timeStr = elapsedMs >= 1000
          ? '${(elapsedMs / 1000).toStringAsFixed(1)}s'
          : '${elapsedMs}ms';
      final summaryParts = <String>[
        timeStr,
        if (lowLightCount > 0) '$lowLightCount brightened',
        if (dualCheckedCount > 0) '$dualCheckedCount verified',
        if (learnedCount > 0) '+$learnedCount learned',
      ];
      final summary = summaryParts.join(' • ');
      debugPrint(
        '[OnDeviceVisionService] On-device inference finished ($summary): '
        '${detectedFaces.length} faces, ${grantedStudents.length} present, '
        '$unknownCount unknown (${enrolledList.length} enrolled).',
      );

      return DemoAnalysisResponse(
        totalDetectedFaces: detectedFaces.length,
        totalEnrolledStudents: enrolledList.length,
        presentCount: grantedStudents.length,
        absentCount: absentStudents.length,
        unknownCount: unknownCount,
        imageWidth: imgWidth,
        imageHeight: imgHeight,
        detectedFaces: detectedFaces,
        attendanceGranted: grantedStudents,
        attendanceNotGranted: absentStudents,
        unidentifiedFaces: detectedFaces.where((f) => !f.attendanceGranted).toList(),
        modelId: modelId,
        modelName: resolveModelName(modelId),
        embeddingDimension: (modelId == 'option_3' || modelId == 'finetuned_v2') ? 128 : 512,
        inferenceMs: elapsedMs,
        learnedTemplatesCount: learnedCount,
        engineSummary: summary,
      );
    } finally {
      if (identical(_analysisLock, lockCompleter.future)) {
        _analysisLock = null;
      }
      if (!lockCompleter.isCompleted) {
        lockCompleter.complete();
      }
    }
  }

  static img.Image _cropWithMargin(img.Image src, Rect rect, {double marginRatio = 0.10}) {
    final padX = rect.width * marginRatio;
    final padY = rect.height * marginRatio;
    final cropX = (rect.left - padX).clamp(0, src.width - 1).toInt();
    final cropY = (rect.top - padY).clamp(0, src.height - 1).toInt();
    final cropR = (rect.right + padX).clamp(cropX + 1, src.width).toInt();
    final cropB = (rect.bottom + padY).clamp(cropY + 1, src.height).toInt();
    return img.copyCrop(src, x: cropX, y: cropY, width: cropR - cropX, height: cropB - cropY);
  }

  static String _encodeCompactCropBase64(
    img.Image crop, {
    int maxSide = 480,
    int quality = 94,
    bool enhance = true,
  }) {
    final prepared = enhance
        ? ImageEnhancer.enhancePortrait(crop, targetMinSide: maxSide)
        : crop;
    final thumb = (max(prepared.width, prepared.height) > maxSide)
        ? (prepared.width >= prepared.height
            ? img.copyResize(prepared, width: maxSide, interpolation: img.Interpolation.cubic)
            : img.copyResize(prepared, height: maxSide, interpolation: img.Interpolation.cubic))
        : prepared;
    final jpg = img.encodeJpg(thumb, quality: quality);
    return 'data:image/jpeg;base64,${base64Encode(jpg)}';
  }

  /// Estimates focus sharpness (0..100) using fast Laplacian gradient variance on luminance.
  static double computeLaplacianSharpness(img.Image crop) {
    final sample = (crop.width > 64 || crop.height > 64)
        ? img.copyResize(crop, width: 48, height: 48, interpolation: img.Interpolation.nearest)
        : crop;
    final w = sample.width;
    final h = sample.height;
    if (w < 3 || h < 3) return 50.0;

    final lum = List<double>.filled(w * h, 0.0);
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        final p = sample.getPixel(x, y);
        lum[y * w + x] = 0.299 * p.r + 0.587 * p.g + 0.114 * p.b;
      }
    }

    double sum = 0.0;
    double sumSq = 0.0;
    int count = 0;
    for (int y = 1; y < h - 1; y++) {
      for (int x = 1; x < w - 1; x++) {
        final idx = y * w + x;
        final lap = -4.0 * lum[idx] + lum[idx - 1] + lum[idx + 1] + lum[idx - w] + lum[idx + w];
        sum += lap;
        sumSq += lap * lap;
        count++;
      }
    }
    if (count == 0) return 50.0;
    final mean = sum / count;
    final variance = max(0.0, (sumSq / count) - (mean * mean));
    return (sqrt(variance) * 1.4).clamp(5.0, 99.0);
  }

  /// Computes max cosine score across a student's multi-template list (`templates` or `vec`).
  static double _maxTemplateSim(
    List<double> probeVec,
    Map<String, dynamic> studentRow,
  ) {
    final templates = studentRow['templates'] as List<List<double>>?;
    if (templates != null && templates.isNotEmpty) {
      double best = -1.0;
      for (final t in templates) {
        final sim = _dotNormalizedStatic(probeVec, t);
        if (sim > best) best = sim;
      }
      return best.clamp(0.0, 1.0);
    }
    final single = studentRow['vec'] as List<double>;
    final sim = _dotNormalizedStatic(probeVec, single);
    return sim.clamp(0.0, 1.0);
  }

  /// Scores all probes against a multi-template gallery sorted descending per probe.
  static List<List<({int galPos, double sim})>> scoreProbesAgainstGallery({
    required List<PreEmbeddedProbe> probes,
    required List<Map<String, dynamic>> gallery,
  }) {
    final perFaceScores = List<List<({int galPos, double sim})>>.generate(probes.length, (_) => []);
    for (int f = 0; f < probes.length; f++) {
      final probeVec = probes[f].embedding;
      if (probeVec == null) continue;
      for (int g = 0; g < gallery.length; g++) {
        final sim = _maxTemplateSim(probeVec, gallery[g]);
        perFaceScores[f].add((galPos: g, sim: sim));
      }
      perFaceScores[f].sort((a, b) => b.sim.compareTo(a.sim));
    }
    return perFaceScores;
  }

  /// Offloads multi-template gallery scoring from the Flutter UI isolate using lean vector payloads.
  static Future<List<List<({int galPos, double sim})>>> _scoreProbesOffIsolate({
    required List<PreEmbeddedProbe> probes,
    required List<Map<String, dynamic>> gallery,
  }) async {
    final leanProbes = [
      for (final p in probes)
        PreEmbeddedProbe(
          faceIndex: p.faceIndex,
          box: p.box,
          widthPx: p.widthPx,
          heightPx: p.heightPx,
          sharpnessScore: p.sharpnessScore,
          faceCropBase64: '',
          embedding: p.embedding,
        ),
    ];
    final leanGallery = [
      for (final g in gallery)
        <String, dynamic>{
          'student_id': g['student_id'],
          'vec': g['vec'],
          'templates': g['templates'],
        },
    ];
    return Isolate.run(
      () => scoreProbesAgainstGallery(
        probes: leanProbes,
        gallery: leanGallery,
      ),
    );
  }

  /// Offloads 1-to-1 optimal bipartite assignment from the Flutter UI isolate and rehydrates portraits.
  static Future<Map<int, OptimalFaceAssignment>> _assignFacesOffIsolate({
    required List<PreEmbeddedProbe> probes,
    required List<Map<String, dynamic>> gallery,
    List<Map<String, dynamic>>? secondaryGallery,
    List<List<double>>? globalNegativeVectors,
    Map<String, List<List<double>>>? perStudentNegativeVectors,
    List<List<double>>? secondaryGlobalNegativeVectors,
    Map<String, List<List<double>>>? secondaryPerStudentNegativeVectors,
    double negativeExclusionThreshold = 0.74,
    double perStudentExclusionThreshold = 0.65,
    required double matchThreshold,
    required double marginThreshold,
  }) async {
    if (probes.isEmpty || gallery.isEmpty) return <int, OptimalFaceAssignment>{};

    final leanProbes = [
      for (final p in probes)
        PreEmbeddedProbe(
          faceIndex: p.faceIndex,
          box: p.box,
          widthPx: p.widthPx,
          heightPx: p.heightPx,
          sharpnessScore: p.sharpnessScore,
          faceCropBase64: '',
          embedding: p.embedding,
          secondaryEmbedding: p.secondaryEmbedding,
        ),
    ];
    final leanGallery = [
      for (final g in gallery)
        <String, dynamic>{
          'student_id': g['student_id'],
          'roll_number': g['roll_number'],
          'full_name': g['full_name'],
          'department': g['department'],
          'vec': g['vec'],
          'templates': g['templates'],
        },
    ];
    final leanSecondary = secondaryGallery == null
        ? null
        : [
            for (final s in secondaryGallery)
              <String, dynamic>{
                'student_id': s['student_id'],
                'vec': s['vec'],
                'templates': s['templates'],
              },
          ];

    final rawAssignments = await Isolate.run(
      () => assignFacesOptimal(
        probes: leanProbes,
        gallery: leanGallery,
        secondaryGallery: leanSecondary,
        globalNegativeVectors: globalNegativeVectors,
        perStudentNegativeVectors: perStudentNegativeVectors,
        secondaryGlobalNegativeVectors: secondaryGlobalNegativeVectors,
        secondaryPerStudentNegativeVectors: secondaryPerStudentNegativeVectors,
        negativeExclusionThreshold: negativeExclusionThreshold,
        perStudentExclusionThreshold: perStudentExclusionThreshold,
        matchThreshold: matchThreshold,
        marginThreshold: marginThreshold,
      ),
    );

    final portraitsByStudent = <String, String?>{
      for (final g in gallery) g['student_id'] as String: g['portrait_base64'] as String?,
    };
    return {
      for (final entry in rawAssignments.entries)
        entry.key: OptimalFaceAssignment(
          studentId: entry.value.studentId,
          rollNumber: entry.value.rollNumber,
          fullName: entry.value.fullName,
          portraitBase64: portraitsByStudent[entry.value.studentId],
          department: entry.value.department,
          similarityScore: entry.value.similarityScore,
          margin: entry.value.margin,
          isGranted: entry.value.isGranted,
          isAmbiguous: entry.value.isAmbiguous,
          blockedAsStranger: entry.value.blockedAsStranger,
        ),
    };
  }

  /// Global descending 1-to-1 identity assignment across multi-template student memories,
  /// with optional Dual-Model score fusion when `secondaryGallery` & `secondaryEmbedding` exist.
  static Map<int, OptimalFaceAssignment> assignFacesOptimal({
    required List<PreEmbeddedProbe> probes,
    required List<Map<String, dynamic>> gallery,
    List<Map<String, dynamic>>? secondaryGallery,
    List<List<double>>? globalNegativeVectors,
    Map<String, List<List<double>>>? perStudentNegativeVectors,
    List<List<double>>? secondaryGlobalNegativeVectors,
    Map<String, List<List<double>>>? secondaryPerStudentNegativeVectors,
    double negativeExclusionThreshold = 0.74,
    double perStudentExclusionThreshold = 0.65,
    required double matchThreshold,
    required double marginThreshold,
  }) {
    final results = <int, OptimalFaceAssignment>{};
    if (probes.isEmpty || gallery.isEmpty) return results;

    final Map<String, Map<String, dynamic>> secByStudent = {};
    if (secondaryGallery != null) {
      for (final row in secondaryGallery) {
        secByStudent[row['student_id'] as String] = row;
      }
    }

    final candidates = <({int facePos, int galPos, double sim})>[];
    final perFaceScores = List<List<({int galPos, double sim})>>.generate(probes.length, (_) => []);

    for (int f = 0; f < probes.length; f++) {
      final probe = probes[f];
      final probeVec = probe.embedding;
      if (probeVec == null) continue;
      final secVec = probe.secondaryEmbedding;

      // Global negative exclusion check: reject known non-DB strangers immediately without matching
      bool blockedGlobally = false;
      if (globalNegativeVectors != null && globalNegativeVectors.isNotEmpty) {
        for (final neg in globalNegativeVectors) {
          final sim = _dotNormalizedStatic(probeVec, neg);
          if (sim >= negativeExclusionThreshold) {
            blockedGlobally = true;
            break;
          }
        }
      }
      if (!blockedGlobally &&
          secVec != null &&
          secondaryGlobalNegativeVectors != null &&
          secondaryGlobalNegativeVectors.isNotEmpty) {
        for (final neg in secondaryGlobalNegativeVectors) {
          final sim = _dotNormalizedStatic(secVec, neg);
          if (sim >= negativeExclusionThreshold) {
            blockedGlobally = true;
            break;
          }
        }
      }
      if (blockedGlobally) {
        results[f] = const OptimalFaceAssignment(
          studentId: 'stranger_excluded',
          rollNumber: 'UNKNOWN',
          fullName: 'Stranger',
          similarityScore: 0.0,
          margin: 1.0,
          isGranted: false,
          isAmbiguous: false,
          blockedAsStranger: true,
        );
        continue;
      }

      // First pass per-face across all students to discover independent ArcFace & SFace top-1 choices
      final pSims = List<double>.filled(gallery.length, 0.0);
      final sSims = List<double>.filled(gallery.length, -1.0);
      final isStudentExcluded = List<bool>.filled(gallery.length, false);
      int primaryTopIdx = -1;
      double primaryTopVal = -1.0;
      int secTopIdx = -1;
      double secTopVal = -1.0;

      for (int g = 0; g < gallery.length; g++) {
        final row = gallery[g];
        final sid = row['student_id'] as String;
        final negList = perStudentNegativeVectors?[sid];
        if (negList != null && negList.isNotEmpty) {
          for (final neg in negList) {
            final sim = _dotNormalizedStatic(probeVec, neg);
            if (sim >= perStudentExclusionThreshold) {
              isStudentExcluded[g] = true;
              break;
            }
          }
        }
        if (!isStudentExcluded[g] && secVec != null) {
          final secNegList = secondaryPerStudentNegativeVectors?[sid];
          if (secNegList != null && secNegList.isNotEmpty) {
            for (final neg in secNegList) {
              final sim = _dotNormalizedStatic(secVec, neg);
              if (sim >= perStudentExclusionThreshold) {
                isStudentExcluded[g] = true;
                break;
              }
            }
          }
        }
        if (isStudentExcluded[g]) continue;

        final pSim = _maxTemplateSim(probeVec, row);
        pSims[g] = pSim;
        if (pSim > primaryTopVal) {
          primaryTopVal = pSim;
          primaryTopIdx = g;
        }
        if (secVec != null && secByStudent.isNotEmpty) {
          final secRow = secByStudent[sid];
          if (secRow != null) {
            final sSim = _maxTemplateSim(secVec, secRow);
            sSims[g] = sSim;
            if (sSim > secTopVal) {
              secTopVal = sSim;
              secTopIdx = g;
            }
          }
        }
      }

      final bool hasDualConsensus = (secVec != null &&
          gallery.length >= 2 &&
          primaryTopIdx != -1 &&
          primaryTopIdx == secTopIdx &&
          pSims[primaryTopIdx] >= 0.22 &&
          sSims[primaryTopIdx] >= 0.28);

      for (int g = 0; g < gallery.length; g++) {
        if (isStudentExcluded[g]) {
          perFaceScores[f].add((galPos: g, sim: 0.0));
          continue;
        }
        final primarySim = pSims[g];
        final secSim = sSims[g];
        double effectiveSim = primarySim;

        if (secSim >= 0.0) {
          if (hasDualConsensus && g == primaryTopIdx) {
            final fused = 0.60 * primarySim + 0.40 * secSim;
            effectiveSim = (fused + 0.11).clamp(0.0, 1.0);
          } else {
            final bool modelsAgree =
                (primarySim >= 0.28 && secSim >= 0.28) || primarySim >= 0.55 || secSim >= 0.55;
            effectiveSim = modelsAgree
                ? (0.60 * primarySim + 0.40 * secSim).clamp(0.0, 1.0)
                : (min(primarySim, secSim) * 0.85).clamp(0.0, 1.0);
          }
        }

        perFaceScores[f].add((galPos: g, sim: effectiveSim));
        candidates.add((facePos: f, galPos: g, sim: effectiveSim));
      }
      perFaceScores[f].sort((a, b) => b.sim.compareTo(a.sim));
    }

    candidates.sort((a, b) => b.sim.compareTo(a.sim));

    final usedFaces = <int>{};
    final usedStudents = <String>{};

    // First pass: assign highest-confidence non-conflicting 1-to-1 pairs
    for (final cand in candidates) {
      if (cand.sim < matchThreshold) break;
      if (usedFaces.contains(cand.facePos)) continue;
      final gRow = gallery[cand.galPos];
      final sid = gRow['student_id'] as String;
      if (usedStudents.contains(sid)) continue;

      final ranked = perFaceScores[cand.facePos];
      double runnerUpSim = -1.0;
      for (final r in ranked) {
        if (r.galPos != cand.galPos) {
          runnerUpSim = r.sim;
          break;
        }
      }
      final margin = (runnerUpSim > -1.0) ? max(0.0, cand.sim - runnerUpSim) : 1.0;
      final isClearMargin = margin >= (marginThreshold * 0.5);

      usedFaces.add(cand.facePos);
      if (isClearMargin) {
        usedStudents.add(sid);
      }
      results[cand.facePos] = OptimalFaceAssignment(
        studentId: sid,
        rollNumber: gRow['roll_number'] as String,
        fullName: gRow['full_name'] as String,
        portraitBase64: gRow['portrait_base64'] as String?,
        department: gRow['department'] as String?,
        similarityScore: cand.sim,
        margin: margin,
        isGranted: isClearMargin,
        isAmbiguous: !isClearMargin,
      );
    }

    // Populate best similarity telemetry for unmatched faces
    for (int f = 0; f < probes.length; f++) {
      if (results.containsKey(f) || perFaceScores[f].isEmpty) continue;
      final top = perFaceScores[f].first;
      final second = perFaceScores[f].length > 1 ? perFaceScores[f][1].sim : -1.0;
      final gRow = gallery[top.galPos];
      results[f] = OptimalFaceAssignment(
        studentId: gRow['student_id'] as String,
        rollNumber: gRow['roll_number'] as String,
        fullName: gRow['full_name'] as String,
        portraitBase64: gRow['portrait_base64'] as String?,
        department: gRow['department'] as String?,
        similarityScore: top.sim,
        margin: second > -1.0 ? max(0.0, top.sim - second) : 1.0,
        isGranted: false,
        isAmbiguous: false,
      );
    }

    return results;
  }

  /// Aligns face to 112x112 and runs ONNXRuntime embedding extraction.
  List<double>? _extractEmbeddingOnnx({
    required OrtSession session,
    required String modelId,
    required img.Image fullImage,
    required img.Image? bboxCrop,
    required Face? face,
    bool applyGammaBoost = false,
  }) {
    try {
      img.Image? face112;
      if (modelId == 'finetuned_v2') {
        if (bboxCrop != null) {
          face112 = img.copyResize(bboxCrop, width: 112, height: 112, interpolation: img.Interpolation.linear);
        }
      } else {
        if (face != null) {
          face112 = _alignFace5Point(fullImage, face);
        }
        if (face112 == null && bboxCrop != null) {
          face112 = img.copyResize(bboxCrop, width: 112, height: 112, interpolation: img.Interpolation.linear);
        }
      }

      if (face112 == null) return null;
      if (applyGammaBoost) {
        face112 = applyConditionalGammaBoost(face112);
      }

      final inputFloats = buildOnnxInputFloats(face112, modelId);
      final inputName = session.inputNames.first;
      final inputTensor = OrtValueTensor.createTensorWithDataList(inputFloats, [1, 3, 112, 112]);
      final runOptions = OrtRunOptions();
      final outputs = session.run(runOptions, {inputName: inputTensor});

      inputTensor.release();
      runOptions.release();

      final outVal = outputs.first?.value;
      for (final o in outputs) {
        o?.release();
      }

      if (outVal is List && outVal.isNotEmpty) {
        final rawList = outVal[0] is List
            ? (outVal[0] as List).map((v) => (v as num).toDouble()).toList()
            : outVal.map((v) => (v as num).toDouble()).toList();
        return l2Normalize(rawList);
      }
      return null;
    } catch (e) {
      debugPrint('[OnDeviceVisionService] ONNX inference error: $e');
      return null;
    }
  }

  /// Computes fast mean BT.601 luminance (0..255) on a crop to route conditional low-light enhancement.
  static double computeMeanLuminance(img.Image crop) {
    final sample = (crop.width > 48 || crop.height > 48)
        ? img.copyResize(crop, width: 32, height: 32, interpolation: img.Interpolation.nearest)
        : crop;
    final total = sample.width * sample.height;
    if (total == 0) return 128.0;
    double sum = 0.0;
    for (int y = 0; y < sample.height; y++) {
      for (int x = 0; x < sample.width; x++) {
        final p = sample.getPixel(x, y);
        sum += 0.299 * p.r + 0.587 * p.g + 0.114 * p.b;
      }
    }
    return sum / total;
  }

  /// Applies mild gamma lift (gamma=0.65) on an underexposed aligned face crop without mutating the source image.
  static img.Image applyConditionalGammaBoost(img.Image src, {double gamma = 0.65}) {
    final lut = List<int>.generate(
      256,
      (i) => (pow(i / 255.0, gamma) * 255.0).round().clamp(0, 255),
      growable: false,
    );
    final out = img.Image(width: src.width, height: src.height);
    for (int y = 0; y < src.height; y++) {
      for (int x = 0; x < src.width; x++) {
        final p = src.getPixel(x, y);
        out.setPixelRgb(
          x,
          y,
          lut[p.r.toInt().clamp(0, 255)],
          lut[p.g.toInt().clamp(0, 255)],
          lut[p.b.toInt().clamp(0, 255)],
        );
      }
    }
    return out;
  }

  /// Builds NCHW [1, 3, 112, 112] float32 buffer matching exact backend adapter preprocessing:
  /// - option_1 / ml_kit_v1 / finetuned_v2: RGB normalized to [-1.0, 1.0] via (c / 127.5) - 1.0
  /// - option_3 (OpenCV SFace): RGB raw [0.0, 255.0] matching cv2.FaceRecognizerSF (swapRB=true)
  static Float32List buildOnnxInputFloats(img.Image face112, String modelId) {
    const int planeSize = 112 * 112;
    final Float32List inputFloats = Float32List(3 * planeSize);
    // OpenCV Zoo SFace expects RGB [0..255] internally (cv2.FaceRecognizerSF uses swapRB=true).
    final bool isOpenCvRgbRaw = (modelId == 'option_3');

    for (int y = 0; y < 112; y++) {
      for (int x = 0; x < 112; x++) {
        final p = face112.getPixel(x, y);
        final idx = y * 112 + x;
        if (isOpenCvRgbRaw) {
          inputFloats[idx] = p.r.toDouble();
          inputFloats[planeSize + idx] = p.g.toDouble();
          inputFloats[2 * planeSize + idx] = p.b.toDouble();
        } else {
          inputFloats[idx] = (p.r.toDouble() / 127.5) - 1.0;
          inputFloats[planeSize + idx] = (p.g.toDouble() / 127.5) - 1.0;
          inputFloats[2 * planeSize + idx] = (p.b.toDouble() / 127.5) - 1.0;
        }
      }
    }
    return inputFloats;
  }

  /// Computes a 4-DOF 2D Similarity Transform from ML Kit landmarks to standard
  /// 112x112 ArcFace template coordinates and warps via bilinear sampling.
  img.Image? _alignFace5Point(img.Image src, Face face) {
    final leftEye = face.landmarks[FaceLandmarkType.leftEye];
    final rightEye = face.landmarks[FaceLandmarkType.rightEye];
    if (leftEye == null || rightEye == null) return null;

    // Sort eyes by image X coordinate so image-left maps to 38.29 and image-right to 73.53
    final List<Point<double>> srcPts = [];
    final List<Point<double>> dstPts = [];

    if (leftEye.position.x <= rightEye.position.x) {
      srcPts.add(Point(leftEye.position.x.toDouble(), leftEye.position.y.toDouble()));
      srcPts.add(Point(rightEye.position.x.toDouble(), rightEye.position.y.toDouble()));
    } else {
      srcPts.add(Point(rightEye.position.x.toDouble(), rightEye.position.y.toDouble()));
      srcPts.add(Point(leftEye.position.x.toDouble(), leftEye.position.y.toDouble()));
    }
    dstPts.add(const Point(38.2946, 51.6963));
    dstPts.add(const Point(73.5318, 51.5014));

    final nose = face.landmarks[FaceLandmarkType.noseBase];
    if (nose != null) {
      srcPts.add(Point(nose.position.x.toDouble(), nose.position.y.toDouble()));
      dstPts.add(const Point(56.0252, 71.7366));
    }

    final leftMouth = face.landmarks[FaceLandmarkType.leftMouth];
    final rightMouth = face.landmarks[FaceLandmarkType.rightMouth];
    if (leftMouth != null && rightMouth != null) {
      if (leftMouth.position.x <= rightMouth.position.x) {
        srcPts.add(Point(leftMouth.position.x.toDouble(), leftMouth.position.y.toDouble()));
        srcPts.add(Point(rightMouth.position.x.toDouble(), rightMouth.position.y.toDouble()));
      } else {
        srcPts.add(Point(rightMouth.position.x.toDouble(), rightMouth.position.y.toDouble()));
        srcPts.add(Point(leftMouth.position.x.toDouble(), leftMouth.position.y.toDouble()));
      }
      dstPts.add(const Point(41.5493, 92.3655));
      dstPts.add(const Point(70.7299, 92.2041));
    }

    final int n = srcPts.length;
    double meanSx = 0, meanSy = 0, meanDx = 0, meanDy = 0;
    for (int i = 0; i < n; i++) {
      meanSx += srcPts[i].x;
      meanSy += srcPts[i].y;
      meanDx += dstPts[i].x;
      meanDy += dstPts[i].y;
    }
    meanSx /= n;
    meanSy /= n;
    meanDx /= n;
    meanDy /= n;

    double denom = 0, numA = 0, numB = 0;
    for (int i = 0; i < n; i++) {
      final sx = srcPts[i].x - meanSx;
      final sy = srcPts[i].y - meanSy;
      final dx = dstPts[i].x - meanDx;
      final dy = dstPts[i].y - meanDy;
      denom += sx * sx + sy * sy;
      numA += sx * dx + sy * dy;
      numB += sx * dy - sy * dx;
    }
    if (denom < 1e-6) return null;

    final a = numA / denom;
    final b = numB / denom;
    final det = a * a + b * b;
    if (det < 1e-8) return null;

    final invA = a / det;
    final invB = b / det;

    final out = img.Image(width: 112, height: 112);
    final int maxX = src.width - 1;
    final int maxY = src.height - 1;

    for (int v = 0; v < 112; v++) {
      final dv = v - meanDy;
      for (int u = 0; u < 112; u++) {
        final du = u - meanDx;
        final sx = meanSx + invA * du + invB * dv;
        final sy = meanSy - invB * du + invA * dv;

        final x0 = sx.floor().clamp(0, maxX);
        final y0 = sy.floor().clamp(0, maxY);
        final x1 = (x0 + 1).clamp(0, maxX);
        final y1 = (y0 + 1).clamp(0, maxY);
        final wx = (sx - x0).clamp(0.0, 1.0);
        final wy = (sy - y0).clamp(0.0, 1.0);

        final p00 = src.getPixel(x0, y0);
        final p10 = src.getPixel(x1, y0);
        final p01 = src.getPixel(x0, y1);
        final p11 = src.getPixel(x1, y1);

        final r = ((p00.r * (1 - wx) + p10.r * wx) * (1 - wy) + (p01.r * (1 - wx) + p11.r * wx) * wy).round().clamp(0, 255);
        final g = ((p00.g * (1 - wx) + p10.g * wx) * (1 - wy) + (p01.g * (1 - wx) + p11.g * wx) * wy).round().clamp(0, 255);
        final bl = ((p00.b * (1 - wx) + p10.b * wx) * (1 - wy) + (p01.b * (1 - wx) + p11.b * wx) * wy).round().clamp(0, 255);

        out.setPixelRgb(u, v, r, g, bl);
      }
    }
    return out;
  }

  static List<double> l2Normalize(List<double> vec) {
    double sumSq = 0.0;
    for (final v in vec) {
      sumSq += v * v;
    }
    final norm = sqrt(sumSq);
    if (norm < 1e-8) return vec;
    return vec.map((v) => v / norm).toList();
  }

  static double _dotNormalizedStatic(List<double> a, List<double> b) {
    if (a.length != b.length) return -1.0;
    double dot = 0.0;
    for (int i = 0; i < a.length; i++) {
      dot += a[i] * b[i];
    }
    return dot;
  }
}
