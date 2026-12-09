import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';
import '../../core/ai/on_device_vision_service.dart';
import '../../core/database/local_database_service.dart';
import '../../core/theme/app_theme.dart';
import '../../core/utils/kucet_roll_parser.dart';
import '../../data/models/domain_contracts.dart';
import '../../logic/session_provider.dart';
import 'model_manager_screen.dart';
import 'developer_student_manager_screen.dart';
import 'demo_visualizer/face_boxes_painter.dart';
import 'demo_visualizer/sweep_models.dart';
import '../widgets/full_screen_image_viewer.dart';
import '../widgets/ui_formatters.dart';

class DemoVisualizerScreen extends ConsumerStatefulWidget {
  const DemoVisualizerScreen({super.key});

  @override
  ConsumerState<DemoVisualizerScreen> createState() => _DemoVisualizerScreenState();
}

class _DemoVisualizerScreenState extends ConsumerState<DemoVisualizerScreen> with SingleTickerProviderStateMixin {
  final ImagePicker _picker = ImagePicker();
  final List<SweepFrame> _sweepFrames = [];
  int _activeFrameIndex = 0;
  OverlayDisplayMode _overlayMode = OverlayDisplayMode.clean;
  final TransformationController _transformController = TransformationController();

  int? _selectedFaceIndex;
  late TabController _tabController;

  double _matchThreshold = 0.410;
  double _marginThreshold = 0.10;
  double _blurThreshold = 20.0;
  int _totalEnrolledStudents = 0;
  String _selectedDepartment = 'ALL';
  final List<String> _departmentOptions = const ['ALL', 'CSD', 'CSE', 'ECE', 'MECH', 'EEE', 'CIVIL', 'IT'];

  String _selectedYear = 'ALL';
  final List<String> _yearOptions = const ['ALL', '1', '2', '3', '4'];

  String _selectedPoolMode = 'ALL';
  final List<String> _poolModeOptions = const ['ALL', 'STANDARD', 'MIXED'];

  String _selectedModel = 'fusion_dual';
  bool _isRosterExpanded = false;
  int _analysisRequestGeneration = 0;
  bool _preferOnDevice = true;
  String _inferenceEngineLabel = 'On-Device';
  int _learnedTemplatesCount = 0;
  final OnDeviceVisionService _onDeviceVision = OnDeviceVisionService();
  final LocalDatabaseService _localDb = LocalDatabaseService();

  final List<Map<String, String>> _modelOptions = const [
    {
      'id': 'fusion_dual',
      'title': 'Smart Dual Match',
      'label': 'Best Accuracy (Recommended)',
      'detector': 'Auto Face Finder',
      'recognizer': 'Smart Dual Match',
      'dim': 'Best',
      'desc': 'Runs a quick classroom scan first and double-checks harder faces automatically using saved angles.',
      'badge': 'Smart Dual',
    },
    {
      'id': 'option_1',
      'title': 'Fast Group Mode',
      'label': 'Fast Group Scan',
      'detector': 'Fast Face Finder',
      'recognizer': 'Fast Group Match',
      'dim': 'Fast',
      'desc': 'Quick matching designed for large classroom group photos.',
      'badge': 'Fast Mode',
    },
    {
      'id': 'option_3',
      'title': 'Detailed Match',
      'label': 'Detailed Face Match',
      'detector': 'Aligned Face Finder',
      'recognizer': 'Detailed Match',
      'dim': 'Detailed',
      'desc': 'Careful alignment and matching for side angles or lower light.',
      'badge': 'Detailed',
    },
  ];

  List<Map<String, String>> get _visibleModelOptions =>
      _preferOnDevice ? _modelOptions : _modelOptions.where((m) => m['id'] != 'fusion_dual').toList();

  Map<String, String> get _currentModelOption => _visibleModelOptions.firstWhere(
        (m) => m['id'] == _selectedModel,
        orElse: () => _visibleModelOptions.first,
      );

  @override
  void initState() {
    super.initState();
    _tabController = TabController(length: 3, vsync: this);
    _initModels();
  }

  static double _defaultThresholdFor(String modelId) {
    switch (modelId) {
      case 'option_1':
        return 0.390;
      case 'option_3':
        return 0.425;
      case 'fusion_dual':
      default:
        return 0.410;
    }
  }

  Future<void> _initModels() async {
    // Pre-warm active ONNX model in the background for fast first-photo analysis
    Future.microtask(() async {
      try {
        await _onDeviceVision.warmupModel(_selectedModel);
      } catch (_) {}
    });

    if (!_preferOnDevice) {
      if (_selectedModel == 'fusion_dual') {
        _selectedModel = 'option_1';
        _matchThreshold = _defaultThresholdFor('option_1');
      }
      try {
        final res = await ref.read(apiProvider).getDemoModels();
        final activeId = res['active_model_id'] as String?;
        if (activeId != null && _visibleModelOptions.any((m) => m['id'] == activeId)) {
          if (mounted) {
            setState(() {
              _selectedModel = activeId;
              _matchThreshold = _defaultThresholdFor(activeId);
              _marginThreshold = 0.10;
            });
          }
        }
      } catch (_) {}
    }
    await _loadEnrolledGalleryCount();
  }

  Future<void> _switchModel(String modelId) async {
    if (_selectedModel == modelId && _totalEnrolledStudents > 0) return;
    final gen = ++_analysisRequestGeneration;
    setState(() {
      _selectedModel = modelId;
      _selectedFaceIndex = null;
      for (final frame in _sweepFrames) {
        frame.analysis = null; // Clear old detection boxes and names immediately
        frame.isAnalyzing = true;
        frame.error = null;
      }
      _matchThreshold = _defaultThresholdFor(modelId);
      _marginThreshold = 0.10;
    });
    if (!_preferOnDevice) {
      try {
        await ref.read(apiProvider).selectDemoModel(modelId);
      } catch (_) {}
    } else {
      try {
        await _onDeviceVision.warmupModel(modelId);
      } catch (_) {}
    }
    if (!mounted || gen != _analysisRequestGeneration) return;
    await _loadEnrolledGalleryCount();
    if (!mounted || gen != _analysisRequestGeneration) return;
    if (_sweepFrames.isNotEmpty) {
      await _reanalyzeAllFrames(generation: gen);
    }
  }

  void _showModelPickerSheet() {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) {
        return ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.of(ctx).size.height * 0.85),
          child: SafeArea(
            child: SingleChildScrollView(
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 20),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(
                        color: AppTheme.primaryNavy.withValues(alpha: 0.1),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: const Icon(Icons.psychology_outlined, color: AppTheme.primaryNavy, size: 22),
                    ),
                    const SizedBox(width: 12),
                    const Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Select Recognition Model',
                            style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                          ),
                          Text(
                            'Switch active detector & embedding architecture',
                            style: TextStyle(fontSize: 11, color: Colors.grey),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      icon: const Icon(Icons.close, size: 20),
                      onPressed: () => Navigator.pop(ctx),
                    ),
                  ],
                ),
                const SizedBox(height: 16),
                ..._visibleModelOptions.map((opt) {
                  final isSelected = _selectedModel == opt['id'];
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: InkWell(
                      onTap: () {
                        Navigator.pop(ctx);
                        _switchModel(opt['id']!);
                      },
                      borderRadius: BorderRadius.circular(12),
                      child: Container(
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: isSelected ? const Color(0xFF10B981).withValues(alpha: 0.1) : Colors.grey.shade50,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(
                            color: isSelected ? const Color(0xFF10B981) : Colors.grey.shade300,
                            width: isSelected ? 1.8 : 1,
                          ),
                        ),
                        child: Row(
                          children: [
                            Container(
                              width: 20,
                              height: 20,
                              margin: const EdgeInsets.symmetric(horizontal: 4),
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: isSelected ? const Color(0xFF10B981) : Colors.transparent,
                                border: Border.all(
                                  color: isSelected ? const Color(0xFF10B981) : Colors.grey.shade400,
                                  width: isSelected ? 5 : 2,
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Flexible(
                                        child: Text(
                                          opt['title']!,
                                          style: TextStyle(
                                            fontSize: 14,
                                            fontWeight: FontWeight.bold,
                                            color: isSelected ? const Color(0xFF065F46) : Colors.black87,
                                          ),
                                          overflow: TextOverflow.ellipsis,
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                        decoration: BoxDecoration(
                                          color: isSelected ? const Color(0xFF10B981) : Colors.grey.shade300,
                                          borderRadius: BorderRadius.circular(4),
                                        ),
                                        child: Text(
                                          opt['dim']!,
                                          style: TextStyle(
                                            fontSize: 9.5,
                                            fontWeight: FontWeight.bold,
                                            color: isSelected ? Colors.white : Colors.black87,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 3),
                                  Text(
                                    '${opt['detector']} + ${opt['recognizer']}',
                                    style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w600,
                                      color: isSelected ? const Color(0xFF047857) : Colors.grey.shade700,
                                    ),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    opt['desc']!,
                                    style: TextStyle(fontSize: 10, color: Colors.grey.shade600),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  );
                }),
                const SizedBox(height: 8),
                SizedBox(
                  width: double.infinity,
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppTheme.primaryNavy,
                      side: const BorderSide(color: AppTheme.primaryNavy),
                      padding: const EdgeInsets.symmetric(vertical: 12),
                    ),
                    icon: const Icon(Icons.tune_rounded, size: 18),
                    label: const Text(
                      'Manage & Download Vision Model Packs',
                      style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                    ),
                    onPressed: () {
                      Navigator.pop(ctx);
                      Navigator.push(
                        context,
                        MaterialPageRoute(
                          builder: (_) => const ModelManagerScreen(),
                        ),
                      );
                    },
                  ),
                ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  @override
  void dispose() {
    _tabController.dispose();
    _transformController.dispose();
    super.dispose();
  }

  SweepFrame? get _currentFrame =>
      _sweepFrames.isNotEmpty && _activeFrameIndex < _sweepFrames.length ? _sweepFrames[_activeFrameIndex] : null;

  Future<void> _loadEnrolledGalleryCount() async {
    if (!_preferOnDevice) {
      try {
        final students = await ref.read(apiProvider).getDemoEnrolledStudents(
          departmentCode: _selectedDepartment,
          academicYear: _selectedYear,
          cohortMode: _selectedPoolMode,
          modelId: _selectedModel,
        );
        if (mounted) {
          setState(() {
            _totalEnrolledStudents = students.length;
            _inferenceEngineLabel = 'Remote Server';
          });
        }
        return;
      } catch (_) {
        // Seamlessly fall back to standalone on-device SQLCipher gallery
      }
    }

    try {
      final ns = OnDeviceVisionService.resolveNamespace(_selectedModel);
      final localCount = await _localDb.countStandaloneEnrolledStudents(
        namespace: ns,
        department: _selectedDepartment,
        academicYear: _selectedYear,
      );
      final stats = await _localDb.getStandaloneLearningStats(namespace: ns);
      if (mounted) {
        setState(() {
          _totalEnrolledStudents = localCount;
          _learnedTemplatesCount = stats['learned_templates'] ?? 0;
          _inferenceEngineLabel = 'On-Device';
        });
      }
    } catch (_) {
      if (mounted) setState(() => _totalEnrolledStudents = 0);
    }
  }

  Future<void> _pickImage(ImageSource source) async {
    if (source == ImageSource.camera) {
      await _captureCameraPhoto();
    } else {
      await _pickGalleryImages();
    }
  }

  Future<void> _captureCameraPhoto() async {
    try {
      final XFile? file = await _picker.pickImage(
        source: ImageSource.camera,
        imageQuality: 100,
      );
      if (file == null) return;

      final rawBytes = await file.readAsBytes();
      final prepared = await OnDeviceVisionService.prepareDisplayFrame(rawBytes);
      final frame = SweepFrame(
        bytes: prepared.bytes,
        name: 'Sweep #${_sweepFrames.length + 1} (${file.name})',
        pixelSize: prepared.pixelSize,
        isAnalyzing: true,
      );

      setState(() {
        _sweepFrames.add(frame);
        _activeFrameIndex = _sweepFrames.length - 1;
        _selectedFaceIndex = null;
      });

      await _analyzeFrame(frame);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Failed to capture photo: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Future<void> _pickGalleryImages() async {
    try {
      final List<XFile> pickedFiles = await _picker.pickMultiImage(
        imageQuality: 100,
      );
      if (pickedFiles.isEmpty) return;

      final newFrames = <SweepFrame>[];
      int skippedCount = 0;
      for (final file in pickedFiles) {
        try {
          final rawBytes = await file.readAsBytes();
          final prepared = await OnDeviceVisionService.prepareDisplayFrame(rawBytes);
          newFrames.add(
            SweepFrame(
              bytes: prepared.bytes,
              name: 'Sweep #${_sweepFrames.length + newFrames.length + 1} (${file.name})',
              pixelSize: prepared.pixelSize,
              isAnalyzing: true,
            ),
          );
        } catch (_) {
          skippedCount++;
        }
      }
      if (newFrames.isEmpty) {
        if (mounted && skippedCount > 0) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Could not read the selected image files.'),
              backgroundColor: AppTheme.errorRed,
            ),
          );
        }
        return;
      }
      if (!mounted) return;

      final startIndex = _sweepFrames.length;
      setState(() {
        _sweepFrames.addAll(newFrames);
        _activeFrameIndex = startIndex;
        _selectedFaceIndex = null;
      });

      // Process frames sequentially to avoid saturating HTTP sockets and backend thread pool
      for (final frame in newFrames) {
        await _analyzeFrame(frame);
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Failed to load gallery images: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Future<void> _loadClassroomSweeps() async {
    final candidatePaths = [
      '/sdcard/Android/data/com.kucet.frs.frs_teacher_app/files/boys1.jpeg',
      '/sdcard/Android/data/com.kucet.frs.frs_teacher_app/files/boys2.jpeg',
      '/sdcard/DCIM/Camera/boys1.jpeg',
      '/sdcard/DCIM/Camera/boys2.jpeg',
    ];

    final newFrames = <SweepFrame>[];
    for (final p in candidatePaths) {
      try {
        final f = File(p);
        if (await f.exists()) {
          final rawBytes = await f.readAsBytes();
          final prepared = await OnDeviceVisionService.prepareDisplayFrame(rawBytes);
          final name = p.contains('boys1')
              ? 'Classroom Sweep Shot #1 (boys1.jpeg)'
              : 'Classroom Sweep Shot #2 (boys2.jpeg)';
          if (!newFrames.any((fr) => fr.name == name)) {
            newFrames.add(
              SweepFrame(
                bytes: prepared.bytes,
                name: name,
                pixelSize: prepared.pixelSize,
                isAnalyzing: true,
              ),
            );
          }
        }
      } catch (_) {}
    }

    if (newFrames.isNotEmpty) {
      setState(() {
        _sweepFrames.clear();
        _sweepFrames.addAll(newFrames);
        _activeFrameIndex = 0;
        _selectedFaceIndex = null;
      });

      for (final frame in newFrames) {
        await _analyzeFrame(frame);
      }
    } else {
      await _pickGalleryImages();
    }
  }

  Future<void> _analyzeFrame(SweepFrame frame, {int? generation}) async {
    if (!_preferOnDevice) {
      try {
        final remoteModelId = _selectedModel == 'fusion_dual' ? 'option_1' : _selectedModel;
        final result = await ref.read(apiProvider).analyzeDemoImageStream(
          imageBytes: frame.bytes,
          filename: frame.name,
          matchThreshold: _matchThreshold,
          marginThreshold: _marginThreshold,
          blurThreshold: _blurThreshold,
          departmentCode: _selectedDepartment,
          academicYear: _selectedYear,
          cohortMode: _selectedPoolMode,
          modelId: remoteModelId,
          onStatus: (statusLabel) {
            if (mounted && (generation == null || generation == _analysisRequestGeneration)) {
              setState(() => frame.analysisStatus = statusLabel);
            }
          },
        );

        if (mounted && (generation == null || generation == _analysisRequestGeneration)) {
          setState(() {
            frame.analysis = result;
            frame.isAnalyzing = false;
            frame.analysisStatus = null;
            frame.error = null;
            _totalEnrolledStudents = result.totalEnrolledStudents;
            _inferenceEngineLabel = 'Remote Server';
          });
        }
        return;
      } catch (_) {
        // Automatic zero-fail failover to offline on-device streaming pipeline
      }
    }

    try {
      final result = await _onDeviceVision.analyzeStandalonePhoto(
        imageBytes: frame.bytes,
        filename: frame.name,
        modelId: _selectedModel,
        matchThreshold: _matchThreshold,
        marginThreshold: _marginThreshold,
        blurThreshold: _blurThreshold,
        departmentCode: _selectedDepartment,
        academicYear: _selectedYear,
        onProgress: (partial, statusLabel) {
          if (mounted && (generation == null || generation == _analysisRequestGeneration)) {
            setState(() {
              frame.analysis = partial;
              frame.analysisStatus = statusLabel;
            });
          }
        },
      );

      if (mounted && (generation == null || generation == _analysisRequestGeneration)) {
        final newLearned = result.learnedTemplatesCount ?? 0;
        setState(() {
          frame.analysis = result;
          frame.isAnalyzing = false;
          frame.analysisStatus = null;
          frame.error = null;
          _totalEnrolledStudents = result.totalEnrolledStudents;
          if (newLearned > 0) {
            _learnedTemplatesCount += newLearned;
          }
          _inferenceEngineLabel = 'On-Device';
        });
      }
    } catch (e) {
      if (mounted && (generation == null || generation == _analysisRequestGeneration)) {
        setState(() {
          frame.analysis = null;
          frame.error = 'On-device inference failed. $e';
          frame.isAnalyzing = false;
          frame.analysisStatus = null;
        });
      }
    }
  }

  void _toggleExecutionMode() {
    final gen = ++_analysisRequestGeneration;
    setState(() {
      _preferOnDevice = !_preferOnDevice;
      _inferenceEngineLabel = _preferOnDevice ? 'On-Device' : 'Server';
      if (!_preferOnDevice && _selectedModel == 'fusion_dual') {
        _selectedModel = 'option_1';
        _matchThreshold = _defaultThresholdFor('option_1');
      }
    });
    _loadEnrolledGalleryCount();
    if (_sweepFrames.isNotEmpty) {
      _reanalyzeAllFrames(generation: gen);
    }
  }

  Future<void> _enrollFromPhotoSource(ImageSource source) async {
    try {
      final file = await _picker.pickImage(
        source: source,
        imageQuality: 100,
      );
      if (file == null || !mounted) return;
      final bytes = await file.readAsBytes();
      if (!mounted) return;
      await _promptEnrollIdentity(
        imageBytes: bytes,
        isAlreadyFaceCrop: false,
      );
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Portrait capture failed: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  static String _inferBatchForRoll(String rollNumber, String selectedYear) {
    final cleanSelected = selectedYear.trim();
    if (cleanSelected.isNotEmpty && cleanSelected.toUpperCase() != 'ALL') {
      return cleanSelected;
    }
    return KucetRollParser.parse(rollNumber)?.batchRange ?? 'ALL';
  }

  static String _inferDepartmentForRoll(String rollNumber, String selectedDept) {
    final cleanDept = selectedDept.trim();
    if (cleanDept.isNotEmpty && cleanDept.toUpperCase() != 'ALL') {
      return cleanDept;
    }
    return KucetRollParser.parse(rollNumber)?.departmentCode ?? 'ALL';
  }

  Future<void> _promptEnrollIdentity({
    required Uint8List imageBytes,
    required bool isAlreadyFaceCrop,
  }) async {
    final nameController = TextEditingController();
    final rollController = TextEditingController();

    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Enroll Face on Device', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
        contentPadding: const EdgeInsets.fromLTRB(20, 12, 20, 8),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ClipRRect(
                borderRadius: BorderRadius.circular(10),
                child: Image.memory(imageBytes, width: 84, height: 84, fit: BoxFit.cover),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: nameController,
                textCapitalization: TextCapitalization.words,
                decoration: const InputDecoration(
                  labelText: 'Full Name',
                  hintText: 'e.g. Bairi Ganesh',
                  isDense: true,
                ),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: rollController,
                textCapitalization: TextCapitalization.characters,
                inputFormatters: [UpperCaseTextInputFormatter()],
                autocorrect: false,
                enableSuggestions: false,
                decoration: const InputDecoration(
                  labelText: 'Roll / ID Number',
                  hintText: 'e.g. 24567T0906 or 255673069L',
                  isDense: true,
                ),
              ),
              ValueListenableBuilder<TextEditingValue>(
                valueListenable: rollController,
                builder: (_, value, __) {
                  final parsed = KucetRollParser.parse(value.text);
                  if (parsed == null) return const SizedBox.shrink();
                  final previewParts = <String>[
                    if (parsed.departmentCode != null) parsed.departmentCode!,
                    '${parsed.yearFilterLabel} (${parsed.batchRange})',
                    if (parsed.isLateral) 'Lateral Entry (${parsed.degreeWindow})',
                  ];
                  return Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                      decoration: BoxDecoration(
                        color: const Color(0xFFEFF6FF),
                        borderRadius: BorderRadius.circular(8),
                        border: Border.all(color: const Color(0xFFBFDBFE)),
                      ),
                      child: Text(
                        previewParts.join(' · '),
                        style: const TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: Color(0xFF1E3A8A),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton.icon(
            onPressed: () {
              if (nameController.text.trim().isEmpty || rollController.text.trim().isEmpty) return;
              Navigator.pop(ctx, true);
            },
            icon: const Icon(Icons.save_alt, size: 16),
            label: const Text('Save Student'),
          ),
        ],
      ),
    );

    if (confirmed != true || !mounted) return;

    final rollUpper = rollController.text.trim().toUpperCase();
    final fullName = nameController.text.trim();
    final effectiveDept = _inferDepartmentForRoll(rollUpper, _selectedDepartment);
    final effectiveYear = _inferBatchForRoll(rollUpper, _selectedYear);

    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('Saving photo & syncing with college server...')),
    );

    try {
      await _onDeviceVision.enrollStandaloneFace(
        imageBytes: imageBytes,
        rollNumber: rollUpper,
        fullName: fullName,
        department: effectiveDept,
        academicYear: effectiveYear,
        activeModelId: _selectedModel,
        isAlreadyFaceCrop: isAlreadyFaceCrop,
        replacePrimaryEmbeddings: true,
      );
      bool syncedOnline = false;
      try {
        final syncRes = await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 25));
        syncedOnline = !syncRes.skipped;
      } catch (_) {}
      await _loadEnrolledGalleryCount();
      if (_sweepFrames.isNotEmpty) {
        await _reanalyzeAllFrames();
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              syncedOnline
                  ? 'Saved ${nameController.text.trim()} photo & face templates to phone and server!'
                  : 'Saved ${nameController.text.trim()} on this phone (will sync online automatically).',
            ),
            backgroundColor: const Color(0xFF10B981),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Enrollment failed: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Uint8List? _decodeDataUriBytes(String? dataUri) {
    if (dataUri == null || dataUri.isEmpty) return null;
    try {
      final raw = dataUri.contains(',') ? dataUri.split(',').last : dataUri;
      return base64Decode(raw);
    } catch (_) {
      return null;
    }
  }

  Future<void> _startRecorrectWorkflow({
    Uint8List? classroomCropBytes,
    List<double>? probeVector,
    List<double>? secondaryProbeVector,
    String? currentPredictedLabel,
    String? preselectedStudentId,
  }) async {
    ImageSource? source;

    if (classroomCropBytes != null) {
      // Offer both instant rejection rules (for people NOT in database) AND reference-image training
      final action = await showModalBottomSheet<String>(
        context: context,
        isScrollControlled: true,
        backgroundColor: Colors.white,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
        ),
        builder: (ctx) => ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.of(ctx).size.height * 0.85),
          child: SafeArea(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(20),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      ClipRRect(
                        borderRadius: BorderRadius.circular(10),
                        child: Image.memory(classroomCropBytes, width: 52, height: 52, fit: BoxFit.cover),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text(
                              'Recorrect Face Match',
                              style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                            ),
                            if (currentPredictedLabel != null)
                              Text(
                                'Currently: $currentPredictedLabel',
                                style: TextStyle(fontSize: 11.5, color: Colors.grey.shade700),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                              ),
                          ],
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 16),
                  const Text(
                    '1. Person is NOT in database (No Photo Needed)',
                    style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.bold, color: Color(0xFF991B1B)),
                  ),
                  const SizedBox(height: 8),
                  OutlinedButton.icon(
                    onPressed: () => Navigator.pop(ctx, 'non_db_stranger'),
                    icon: const Icon(Icons.person_off_outlined, size: 18, color: Colors.redAccent),
                    label: const Text('Not in Database — Always Mark Stranger'),
                    style: OutlinedButton.styleFrom(
                      foregroundColor: Colors.red.shade800,
                      side: BorderSide(color: Colors.red.shade300),
                      padding: const EdgeInsets.symmetric(vertical: 11, horizontal: 12),
                    ),
                  ),
                  if (preselectedStudentId != null) ...[
                    const SizedBox(height: 8),
                    OutlinedButton.icon(
                      onPressed: () => Navigator.pop(ctx, 'block_student'),
                      icon: const Icon(Icons.block, size: 18, color: Colors.deepOrange),
                      label: Text(
                        'Wrong Match — Not ${currentPredictedLabel ?? "This Student"}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      style: OutlinedButton.styleFrom(
                        foregroundColor: Colors.deepOrange.shade800,
                        side: BorderSide(color: Colors.deepOrange.shade300),
                        padding: const EdgeInsets.symmetric(vertical: 11, horizontal: 12),
                      ),
                    ),
                  ],
                  const SizedBox(height: 16),
                  const Text(
                    '2. Enrolled Student — Train with 1 Reference Photo',
                    style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.bold, color: Color(0xFF065F46)),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: ElevatedButton.icon(
                          onPressed: () => Navigator.pop(ctx, 'ref_camera'),
                          icon: const Icon(Icons.camera_alt, size: 18),
                          label: const Text('Take Photo'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: () => Navigator.pop(ctx, 'ref_gallery'),
                          icon: const Icon(Icons.photo_library_outlined, size: 18),
                          label: const Text('Pick Photo'),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ),
      );

      if (action == null || !mounted) return;
      if (action == 'non_db_stranger' || action == 'block_student') {
        final scopeId = (action == 'non_db_stranger')
            ? LocalDatabaseService.globalStrangerScope
            : preselectedStudentId!;
        try {
          final saved = await _onDeviceVision.markFaceAsNegativeExclusion(
            classroomCropBytes: classroomCropBytes,
            scopeStudentId: scopeId,
            probeVector: probeVector,
            secondaryProbeVector: secondaryProbeVector,
            label: currentPredictedLabel,
            activeModelId: _selectedModel,
          );
          final switchedToOffline = !_preferOnDevice;
          if (switchedToOffline && mounted) {
            setState(() {
              _preferOnDevice = true;
              _inferenceEngineLabel = 'On-Device';
            });
          }
          await _loadEnrolledGalleryCount();
          if (_sweepFrames.isNotEmpty) {
            final gen = ++_analysisRequestGeneration;
            await _reanalyzeAllFrames(generation: gen);
          }
          if (mounted) {
            final ruleText = saved > 0
                ? (action == 'non_db_stranger'
                    ? 'Marked as Non-Database Stranger ($saved exclusion rule saved offline).'
                    : 'Blocked false match against $currentPredictedLabel ($saved rule saved offline).')
                : 'Already covered by an existing offline exclusion rule.';
            final modeNote = switchedToOffline ? ' Switched to on-device mode to apply.' : '';
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(
                content: Text('$ruleText$modeNote'),
                backgroundColor: Colors.orange.shade800,
              ),
            );
          }
        } catch (e) {
          if (mounted) {
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(content: Text('Could not save exclusion rule: $e'), backgroundColor: AppTheme.errorRed),
            );
          }
        }
        return;
      }
      source = (action == 'ref_camera') ? ImageSource.camera : ImageSource.gallery;
    } else {
      source = await showModalBottomSheet<ImageSource>(
        context: context,
        backgroundColor: Colors.white,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
        ),
        builder: (ctx) => SafeArea(
          child: Padding(
            padding: const EdgeInsets.all(20),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text(
                  'Verify & Train Absent Student',
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                ),
                const SizedBox(height: 6),
                Text(
                  'Choose one clear photo of this student to verify their roll number and update local matching.',
                  style: TextStyle(fontSize: 12, color: Colors.grey.shade700),
                ),
                const SizedBox(height: 16),
                Row(
                  children: [
                    Expanded(
                      child: ElevatedButton.icon(
                        onPressed: () => Navigator.pop(ctx, ImageSource.camera),
                        icon: const Icon(Icons.camera_alt, size: 18),
                        label: const Text('Take Photo'),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () => Navigator.pop(ctx, ImageSource.gallery),
                        icon: const Icon(Icons.photo_library_outlined, size: 18),
                        label: const Text('Pick Photo'),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      );
      if (source == null || !mounted) return;
    }

    XFile? picked;
    Uint8List? refBytes;
    try {
      picked = await _picker.pickImage(
        source: source,
        imageQuality: 100,
      );
      if (picked != null) {
        refBytes = await picked.readAsBytes();
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not read reference image: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
      return;
    }
    if (refBytes == null || !mounted) return;

    final dialogNav = Navigator.of(context, rootNavigator: true);
    bool progressDialogOpen = true;
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const PopScope(
        canPop: false,
        child: AlertDialog(
          content: Row(
            children: [
              CircularProgressIndicator(),
              SizedBox(width: 16),
              Expanded(child: Text('Verifying reference image against enrolled database...')),
            ],
          ),
        ),
      ),
    ).whenComplete(() => progressDialogOpen = false);

    ReferenceVerificationResult? verification;
    List<Map<String, dynamic>> roster = const [];
    try {
      verification = await _onDeviceVision.inspectReferencePhoto(
        referenceImageBytes: refBytes,
        activeModelId: _selectedModel,
      );
      roster = await _localDb.listStandaloneEnrolledStudents();
    } catch (e) {
      if (progressDialogOpen && dialogNav.mounted && dialogNav.canPop()) {
        dialogNav.pop();
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Reference verification failed: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
      return;
    }

    if (progressDialogOpen && dialogNav.mounted && dialogNav.canPop()) {
      dialogNav.pop();
    }
    if (!mounted) return;

    String? selectedStudentId =
        (verification.isConfidentMatch ? verification.matchedStudentId : null) ?? preselectedStudentId;

    final confirmedStudentId = await showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialogState) {
          final currentEntry = roster.where((r) => r['student_id'] == selectedStudentId).firstOrNull;
          final dbPortrait = (selectedStudentId == verification!.matchedStudentId && verification.portraitBase64 != null)
              ? verification.portraitBase64
              : currentEntry?['portrait_base64'] as String?;

          return AlertDialog(
            title: const Text('Verify Reference Identity', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
            content: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 380),
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                      children: [
                        if (classroomCropBytes != null) ...[
                          Column(
                            children: [
                              ClipRRect(
                                borderRadius: BorderRadius.circular(10),
                                child: Image.memory(classroomCropBytes, width: 64, height: 64, fit: BoxFit.cover),
                              ),
                              const SizedBox(height: 4),
                              const Text('Classroom', style: TextStyle(fontSize: 10, color: Colors.grey)),
                            ],
                          ),
                          const Icon(Icons.arrow_forward, size: 16, color: Colors.grey),
                        ],
                        Column(
                          children: [
                            _buildBase64Thumbnail(verification.faceCropBase64, size: 64),
                            const SizedBox(height: 4),
                            const Text('Reference', style: TextStyle(fontSize: 10, color: Colors.grey)),
                          ],
                        ),
                        const Icon(Icons.compare_arrows, size: 16, color: Color(0xFF10B981)),
                        Column(
                          children: [
                            _buildBase64Thumbnail(dbPortrait, size: 64),
                            const SizedBox(height: 4),
                            const Text('Enrolled Photo', style: TextStyle(fontSize: 10, color: Colors.grey)),
                          ],
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: verification.isConfidentMatch
                            ? const Color(0xFFECFDF5)
                            : Colors.amber.shade50,
                        borderRadius: BorderRadius.circular(8),
                        border: Border.all(
                          color: verification.isConfidentMatch
                              ? const Color(0xFF10B981).withValues(alpha: 0.4)
                              : Colors.amber.shade400,
                        ),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            verification.isConfidentMatch && verification.matchedStudentId != null
                                ? 'Matched: ${verification.fullName} (${verification.rollNumber})'
                                : (verification.matchedStudentId != null
                                    ? 'Unconfirmed candidate: ${verification.fullName} (${verification.rollNumber}) — please select explicitly'
                                    : 'No confident DB match (Sim: ${verification.similarity.toStringAsFixed(3)}) — select student'),
                            style: TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.bold,
                              color: verification.isConfidentMatch
                                  ? const Color(0xFF065F46)
                                  : Colors.amber.shade900,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            'Reference Confidence: ${verification.similarity.toStringAsFixed(3)} • Margin: ${verification.margin.toStringAsFixed(3)}',
                            style: const TextStyle(fontSize: 10.5, color: Colors.black54),
                          ),
                        ],
                      ),
                    ),
                    if (roster.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      DropdownButtonFormField<String>(
                        value: roster.any((r) => r['student_id'] == selectedStudentId) ? selectedStudentId : null,
                        isExpanded: true,
                        decoration: const InputDecoration(
                          labelText: 'Confirmed Student (Override if needed)',
                          isDense: true,
                          border: OutlineInputBorder(),
                        ),
                        items: roster.map((s) {
                          return DropdownMenuItem<String>(
                            value: s['student_id'] as String,
                            child: Text(
                              '${s['roll_number']} — ${s['full_name']}',
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 12),
                            ),
                          );
                        }).toList(),
                        onChanged: (val) => setDialogState(() => selectedStudentId = val),
                      ),
                    ],
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
              ElevatedButton.icon(
                onPressed: selectedStudentId == null ? null : () => Navigator.pop(ctx, selectedStudentId),
                icon: const Icon(Icons.model_training, size: 16),
                label: const Text('Verify & Train'),
              ),
            ],
          );
        },
      ),
    );

    if (confirmedStudentId == null || !mounted) return;

    try {
      final learned = await _onDeviceVision.applyTeacherRecorrection(
        targetStudentId: confirmedStudentId,
        classroomCropBytes: classroomCropBytes,
        probeVector: probeVector,
        secondaryProbeVector: secondaryProbeVector,
        verifiedReferenceEmbeddings: verification.embeddingsByNamespace,
        referenceSharpness: verification.sharpnessScore,
        activeModelId: _selectedModel,
      );
      final switchedToOffline = !_preferOnDevice;
      if (switchedToOffline && mounted) {
        setState(() {
          _preferOnDevice = true;
          _inferenceEngineLabel = 'On-Device';
        });
      }
      await _loadEnrolledGalleryCount();
      try {
        await ref.read(bidirectionalSyncProvider).syncNow().timeout(const Duration(seconds: 20));
      } catch (_) {}
      if (_sweepFrames.isNotEmpty) {
        final gen = ++_analysisRequestGeneration;
        await _reanalyzeAllFrames(generation: gen);
      }
      final targetRow = roster.where((r) => r['student_id'] == confirmedStudentId).firstOrNull;
      final label = targetRow != null
          ? '${targetRow['full_name']} (${targetRow['roll_number']})'
          : confirmedStudentId;
      if (mounted) {
        final modeNote = switchedToOffline ? ' Switched to on-device mode to apply.' : '';
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Trained $label (+$learned templates saved offline) & updated matches!$modeNote'),
            backgroundColor: const Color(0xFF10B981),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Recorrection failed: $e'), backgroundColor: AppTheme.errorRed),
        );
      }
    }
  }

  Future<void> _showLocalGalleryDialog() async {
    await Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => const DeveloperStudentManagerScreen()),
    );
    if (!mounted) return;
    await _loadEnrolledGalleryCount();
    if (_sweepFrames.isNotEmpty) {
      final gen = ++_analysisRequestGeneration;
      await _reanalyzeAllFrames(generation: gen);
    }
  }

  Future<void> _reanalyzeAllFrames({int? generation}) async {
    for (final frame in _sweepFrames) {
      if (generation != null && generation != _analysisRequestGeneration) return;
      if (mounted) {
        setState(() {
          frame.isAnalyzing = true;
          frame.error = null;
        });
      }
      await _analyzeFrame(frame, generation: generation);
    }
  }

  // Multi-frame Consolidated Attendance Calculations
  List<DemoStudentResult> get _consolidatedGranted {
    final Map<String, DemoStudentResult> best = {};
    for (final frame in _sweepFrames) {
      if (frame.analysis == null) continue;
      for (final g in frame.analysis!.attendanceGranted) {
        if (!best.containsKey(g.studentId) || (g.similarityScore ?? 0) > (best[g.studentId]!.similarityScore ?? 0)) {
          best[g.studentId] = g;
        }
      }
    }
    final list = best.values.toList();
    list.sort((a, b) => a.rollNumber.compareTo(b.rollNumber));
    return list;
  }

  List<DemoStudentResult> get _consolidatedAbsent {
    if (_sweepFrames.isEmpty) return [];
    final grantedIds = _consolidatedGranted.map((g) => g.studentId).toSet();
    final Map<String, DemoStudentResult> absents = {};
    for (final frame in _sweepFrames) {
      if (frame.analysis == null) continue;
      for (final a in frame.analysis!.attendanceNotGranted) {
        if (!grantedIds.contains(a.studentId)) {
          absents[a.studentId] = a;
        }
      }
    }
    final list = absents.values.toList();
    list.sort((a, b) => a.rollNumber.compareTo(b.rollNumber));
    return list;
  }

  static double _boxIoU(List<double> a, List<double> b) {
    if (a.length < 4 || b.length < 4) return 0.0;
    final interX1 = a[0] > b[0] ? a[0] : b[0];
    final interY1 = a[1] > b[1] ? a[1] : b[1];
    final interX2 = a[2] < b[2] ? a[2] : b[2];
    final interY2 = a[3] < b[3] ? a[3] : b[3];
    if (interX2 <= interX1 || interY2 <= interY1) return 0.0;
    final inter = (interX2 - interX1) * (interY2 - interY1);
    final areaA = ((a[2] - a[0]).clamp(0.0, 1.0)) * ((a[3] - a[1]).clamp(0.0, 1.0));
    final areaB = ((b[2] - b[0]).clamp(0.0, 1.0)) * ((b[3] - b[1]).clamp(0.0, 1.0));
    final unionArea = areaA + areaB - inter;
    return unionArea > 0 ? inter / unionArea : 0.0;
  }

  /// Resolves unmatched/ambiguous faces in the active shot when another shot in the same
  /// multi-shot capture already verified that student as PRESENT (e.g. partial occlusion in one frame).
  List<DemoFaceBox> _resolvedDetectedFaces(DemoAnalysisResponse? analysis) {
    if (analysis == null) return const [];
    if (_sweepFrames.length <= 1) return analysis.detectedFaces;

    final grantedById = <String, DemoStudentResult>{
      for (final g in _consolidatedGranted) g.studentId: g,
    };
    final alreadyMatchedHere = <String>{
      for (final f in analysis.detectedFaces)
        if ((f.attendanceGranted || f.status == 'MATCHED' || f.status == 'PRESENT') &&
            (f.studentId ?? '').isNotEmpty)
          f.studentId!,
    };
    final otherFrameMatchedBoxes = <DemoFaceBox>[];
    for (final frame in _sweepFrames) {
      final a = frame.analysis;
      if (a == null || a == analysis) continue;
      for (final f in a.detectedFaces) {
        if ((f.attendanceGranted || f.status == 'MATCHED' || f.status == 'PRESENT') &&
            (f.studentId ?? '').isNotEmpty &&
            !alreadyMatchedHere.contains(f.studentId)) {
          otherFrameMatchedBoxes.add(f);
        }
      }
    }

    final resolved = <DemoFaceBox>[];
    for (final f in analysis.detectedFaces) {
      final isAlreadyMatched = f.attendanceGranted || f.status == 'MATCHED' || f.status == 'PRESENT';
      if (isAlreadyMatched) {
        resolved.add(f);
        continue;
      }

      DemoStudentResult? promotedStudent;
      // 1) Candidate top match is already PRESENT from another shot in this sweep
      final sid = f.suggestedStudentId;
      if (sid != null &&
          grantedById.containsKey(sid) &&
          !alreadyMatchedHere.contains(sid) &&
          f.similarityScore >= 0.25) {
        promotedStudent = grantedById[sid];
      }

      // 2) Or spatial face box closely aligns with a student matched in another shot
      if (promotedStudent == null) {
        double bestIoU = 0.0;
        for (final ob in otherFrameMatchedBoxes) {
          final obSid = ob.studentId ?? '';
          if (obSid.isEmpty || alreadyMatchedHere.contains(obSid)) continue;
          final iou = _boxIoU(f.box, ob.box);
          if (iou >= 0.30 && iou > bestIoU) {
            bestIoU = iou;
            promotedStudent = grantedById[obSid];
          }
        }
      }

      if (promotedStudent != null) {
        alreadyMatchedHere.add(promotedStudent.studentId);
        resolved.add(DemoFaceBox(
          faceIndex: f.faceIndex,
          box: f.box,
          detectionScore: f.detectionScore,
          qualityScore: f.qualityScore,
          qualityReason: 'Confirmed as ${promotedStudent.fullName} across multi-shot sweep',
          faceCropBase64: f.faceCropBase64,
          status: 'MATCHED',
          attendanceGranted: true,
          studentId: promotedStudent.studentId,
          rollNumber: promotedStudent.rollNumber,
          fullName: promotedStudent.fullName,
          similarityScore: promotedStudent.similarityScore ?? f.similarityScore,
          margin: f.margin,
          referencePhotoBase64: promotedStudent.referencePhotoBase64,
          colorHex: '#10B981',
          badgeLabel: 'MATCHED',
          effectiveThreshold: f.effectiveThreshold,
          faceWidthPx: f.faceWidthPx,
          faceHeightPx: f.faceHeightPx,
          suggestedStudentId: promotedStudent.studentId,
          probeVector: f.probeVector,
          secondaryProbeVector: f.secondaryProbeVector,
        ));
      } else {
        resolved.add(f);
      }
    }
    return resolved;
  }

  List<DemoFaceBox> get _activeFrameUnidentified {
    final resolved = _resolvedDetectedFaces(_currentFrame?.analysis);
    return resolved
        .where((f) => !(f.attendanceGranted || f.status == 'MATCHED' || f.status == 'PRESENT'))
        .toList();
  }

  Color _parseHexColor(String hex) {
    try {
      final clean = hex.replaceAll('#', '');
      return Color(int.parse('FF$clean', radix: 16));
    } catch (_) {
      return Colors.blue;
    }
  }

  Widget _buildBase64Thumbnail(
    String? dataUri, {
    double size = 52,
    double radius = 8,
    VoidCallback? onTap,
    String? tooltip,
    String? previewTitle,
    String? previewSubtitle,
  }) {
    final hasImage = dataUri != null && dataUri.isNotEmpty;
    Widget content;
    if (!hasImage) {
      content = Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: Colors.grey.shade200,
          borderRadius: BorderRadius.circular(radius),
        ),
        child: Icon(Icons.person, size: size * 0.5, color: Colors.grey.shade400),
      );
    } else {
      try {
        final base64Str = dataUri.contains(',') ? dataUri.split(',').last : dataUri;
        final bytes = base64Decode(base64Str.trim());
        content = ClipRRect(
          borderRadius: BorderRadius.circular(radius),
          child: Image.memory(
            bytes,
            width: size,
            height: size,
            fit: BoxFit.cover,
            filterQuality: FilterQuality.high,
            alignment: Alignment.topCenter,
            errorBuilder: (_, __, ___) => Container(
              width: size,
              height: size,
              color: Colors.grey.shade200,
              child: Icon(Icons.broken_image, size: size * 0.4, color: Colors.grey),
            ),
          ),
        );
      } catch (_) {
        content = Container(
          width: size,
          height: size,
          decoration: BoxDecoration(
            color: Colors.grey.shade200,
            borderRadius: BorderRadius.circular(radius),
          ),
          child: Icon(Icons.person, size: size * 0.5, color: Colors.grey.shade400),
        );
      }
    }

    final effectiveTap = onTap ??
        (hasImage
            ? () => openFullScreenImageViewer(
                  context,
                  title: previewTitle ?? 'Student Photo',
                  subtitle: previewSubtitle,
                  base64Data: dataUri,
                )
            : null);

    if (effectiveTap != null) {
      return InkWell(
        onTap: effectiveTap,
        borderRadius: BorderRadius.circular(radius),
        child: tooltip != null ? Tooltip(message: tooltip, child: content) : content,
      );
    }
    return content;
  }

  void _showPhotoComparisonDialog({
    required String title,
    required String rollNumber,
    required String? faceCropBase64,
    required String? referencePhotoBase64,
    required double? similarityScore,
    required double? effectiveThreshold,
    required double? margin,
    required bool isPresent,
  }) {
    showDialog(
      context: context,
      builder: (ctx) {
        return Dialog(
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          backgroundColor: Colors.white,
          insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
          child: Padding(
            padding: const EdgeInsets.all(20),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.all(6),
                      decoration: BoxDecoration(
                        color: (isPresent ? const Color(0xFF10B981) : Colors.amber.shade700).withValues(alpha: 0.12),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: Icon(
                        isPresent ? Icons.verified_user_outlined : Icons.person_search_outlined,
                        color: isPresent ? const Color(0xFF059669) : Colors.amber.shade800,
                        size: 20,
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            title,
                            style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: Color(0xFF0F172A)),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                          Text(
                            rollNumber,
                            style: const TextStyle(fontSize: 12, color: Color(0xFF64748B)),
                          ),
                        ],
                      ),
                    ),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                      decoration: BoxDecoration(
                        color: isPresent ? const Color(0xFFECFDF5) : Colors.red.shade50,
                        borderRadius: BorderRadius.circular(6),
                        border: Border.all(
                          color: isPresent ? const Color(0xFF10B981) : Colors.red.shade300,
                          width: 1,
                        ),
                      ),
                      child: Text(
                        isPresent ? 'PRESENT' : 'ABSENT',
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                          color: isPresent ? const Color(0xFF065F46) : Colors.red.shade700,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 16),
                const Divider(height: 1),
                const SizedBox(height: 16),

                // Side by Side High-Res Comparison Box
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                  children: [
                    // Classroom Observation Crop
                    Column(
                      children: [
                        Container(
                          decoration: BoxDecoration(
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: Colors.blueGrey.shade200, width: 1.5),
                            boxShadow: [
                              BoxShadow(color: Colors.black.withValues(alpha: 0.05), blurRadius: 6, offset: const Offset(0, 2)),
                            ],
                          ),
                          child: _buildBase64Thumbnail(
                            faceCropBase64,
                            size: 96,
                            radius: 11,
                            previewTitle: title,
                            previewSubtitle: 'Detected face in class photo',
                            tooltip: 'Tap to zoom photo',
                          ),
                        ),
                        const SizedBox(height: 6),
                        const Text(
                          'Detected Face',
                          style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: Color(0xFF334155)),
                        ),
                        const Text(
                          'From Photo',
                          style: TextStyle(fontSize: 9.5, color: Color(0xFF94A3B8)),
                        ),
                      ],
                    ),

                    // Directional Biometric Match Arrow & Metric
                    Column(
                      children: [
                        Container(
                          padding: const EdgeInsets.all(8),
                          decoration: const BoxDecoration(
                            color: Color(0xFFF1F5F9),
                            shape: BoxShape.circle,
                          ),
                          child: Icon(
                            Icons.compare_arrows_rounded,
                            size: 26,
                            color: isPresent ? const Color(0xFF10B981) : Colors.grey.shade600,
                          ),
                        ),
                        const SizedBox(height: 4),
                        if (similarityScore != null) ...[
                          Text(
                            'Sim: ${similarityScore.toStringAsFixed(3)}',
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.bold,
                              color: isPresent ? const Color(0xFF065F46) : Colors.black87,
                            ),
                          ),
                          Text(
                            'Req: ${(effectiveThreshold ?? _matchThreshold).toStringAsFixed(3)}',
                            style: const TextStyle(fontSize: 9, color: Color(0xFF64748B)),
                          ),
                        ],
                      ],
                    ),

                    // Database Registered Reference Portrait
                    Column(
                      children: [
                        Container(
                          decoration: BoxDecoration(
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: const Color(0xFF10B981), width: 1.5),
                            boxShadow: [
                              BoxShadow(color: Colors.black.withValues(alpha: 0.05), blurRadius: 6, offset: const Offset(0, 2)),
                            ],
                          ),
                          child: _buildBase64Thumbnail(
                            referencePhotoBase64,
                            size: 96,
                            radius: 11,
                            previewTitle: title,
                            previewSubtitle: '$rollNumber · Saved Reference Photo',
                            tooltip: 'Tap to zoom photo',
                          ),
                        ),
                        const SizedBox(height: 6),
                        const Text(
                          'Saved Photo',
                          style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: Color(0xFF334155)),
                        ),
                        const Text(
                          '(Reference)',
                          style: TextStyle(fontSize: 9.5, color: Color(0xFF94A3B8)),
                        ),
                      ],
                    ),
                  ],
                ),

                const SizedBox(height: 16),
                // Biometric Evidence Details Card
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFFF8FAFC),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: const Color(0xFFE2E8F0)),
                  ),
                  child: Column(
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text('Matching Mode:', style: TextStyle(fontSize: 11, color: Color(0xFF64748B))),
                          Text(_currentModelOption['title'] ?? _selectedModel, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFF0F172A))),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text('Cosine Similarity:', style: TextStyle(fontSize: 11, color: Color(0xFF64748B))),
                          Text(
                            similarityScore != null ? similarityScore.toStringAsFixed(4) : 'Unobserved / N/A',
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.bold,
                              color: isPresent ? const Color(0xFF059669) : const Color(0xFF64748B),
                            ),
                          ),
                        ],
                      ),
                      if (margin != null) ...[
                        const SizedBox(height: 4),
                        Row(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            const Text('Margin to Second Match:', style: TextStyle(fontSize: 11, color: Color(0xFF64748B))),
                            Text(margin.toStringAsFixed(4), style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: Color(0xFF0F172A))),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(height: 16),

                ElevatedButton(
                  onPressed: () => Navigator.pop(ctx),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppTheme.primaryNavy,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    padding: const EdgeInsets.symmetric(vertical: 10),
                  ),
                  child: const Text('Close Inspection', style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold, fontSize: 13)),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  void _showSettingsModal() {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
      ),
      builder: (ctx) {
        return StatefulBuilder(
          builder: (context, setModalState) {
            return ConstrainedBox(
              constraints: BoxConstraints(maxHeight: MediaQuery.of(ctx).size.height * 0.88),
              child: SafeArea(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.all(20),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                  const Text(
                    'Calibration & Inference Parameters',
                    style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                  ),
                  const SizedBox(height: 14),
                  const Text('Recognition Model Architecture:', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                  const SizedBox(height: 6),
                  SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: Row(
                      children: _visibleModelOptions.map((opt) {
                        final isSelected = _selectedModel == opt['id'];
                        return Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            label: Text(opt['label']!),
                            selected: isSelected,
                            selectedColor: const Color(0xFF10B981).withValues(alpha: 0.15),
                            labelStyle: TextStyle(
                              fontSize: 11,
                              fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                              color: isSelected ? const Color(0xFF065F46) : Colors.black87,
                            ),
                            onSelected: (selected) {
                              if (selected) {
                                setModalState(() => _selectedModel = opt['id']!);
                                _switchModel(opt['id']!);
                              }
                            },
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                  const SizedBox(height: 14),
                  const Text('Roster Department Scope:', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                  const SizedBox(height: 6),
                  SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: Row(
                      children: _departmentOptions.map((dept) {
                        final isSelected = _selectedDepartment == dept;
                        return Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            label: Text(dept == 'ALL' ? 'All (Universal)' : dept),
                            selected: isSelected,
                            selectedColor: AppTheme.primaryNavy.withValues(alpha: 0.15),
                            labelStyle: TextStyle(
                              fontSize: 11,
                              fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                              color: isSelected ? AppTheme.primaryNavy : Colors.black87,
                            ),
                            onSelected: (selected) {
                              if (selected) {
                                setModalState(() => _selectedDepartment = dept);
                                setState(() => _selectedDepartment = dept);
                                _loadEnrolledGalleryCount();
                              }
                            },
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                  const SizedBox(height: 14),
                  const Text('Academic Year Scope:', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                  const SizedBox(height: 6),
                  SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: Row(
                      children: _yearOptions.map((yr) {
                        final isSelected = _selectedYear == yr;
                        final label = yr == 'ALL' ? 'All Years (I-IV)' : 'Year $yr';
                        return Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            label: Text(label),
                            selected: isSelected,
                            selectedColor: AppTheme.primaryNavy.withValues(alpha: 0.15),
                            labelStyle: TextStyle(
                              fontSize: 11,
                              fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                              color: isSelected ? AppTheme.primaryNavy : Colors.black87,
                            ),
                            onSelected: (selected) {
                              if (selected) {
                                setModalState(() => _selectedYear = yr);
                                setState(() => _selectedYear = yr);
                                _loadEnrolledGalleryCount();
                              }
                            },
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                  if (!_preferOnDevice) ...[
                    const SizedBox(height: 14),
                    const Text('Candidate Pool Mode:', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                    const SizedBox(height: 6),
                    SingleChildScrollView(
                      scrollDirection: Axis.horizontal,
                      child: Row(
                        children: _poolModeOptions.map((mode) {
                          final isSelected = _selectedPoolMode == mode;
                          final label = mode == 'ALL'
                              ? 'Open Pool (Universal)'
                              : mode == 'STANDARD'
                                  ? 'Single Cohort'
                                  : 'Mixed / Joint Elective';
                          return Padding(
                            padding: const EdgeInsets.only(right: 6),
                            child: ChoiceChip(
                              label: Text(label),
                              selected: isSelected,
                              selectedColor: AppTheme.primaryNavy.withValues(alpha: 0.15),
                              labelStyle: TextStyle(
                                fontSize: 11,
                                fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                                color: isSelected ? AppTheme.primaryNavy : Colors.black87,
                              ),
                              onSelected: (selected) {
                                if (selected) {
                                  setModalState(() => _selectedPoolMode = mode);
                                  setState(() => _selectedPoolMode = mode);
                                  _loadEnrolledGalleryCount();
                                }
                              },
                            ),
                          );
                        }).toList(),
                      ),
                    ),
                  ],
                  const SizedBox(height: 12),
                  Text('Cosine Match Threshold (\u03c4): ${_matchThreshold.toStringAsFixed(3)} (Resolution-Adaptive)'),
                  Slider(
                    value: _matchThreshold,
                    min: 0.25,
                    max: 0.65,
                    divisions: 40,
                    label: _matchThreshold.toStringAsFixed(3),
                    onChanged: (v) {
                      setModalState(() => _matchThreshold = v);
                      setState(() => _matchThreshold = v);
                    },
                  ),
                  Text('Separation Margin (\u0394s): ${_marginThreshold.toStringAsFixed(3)}'),
                  Slider(
                    value: _marginThreshold.clamp(0.005, 0.25),
                    min: 0.005,
                    max: 0.25,
                    divisions: 49,
                    label: _marginThreshold.toStringAsFixed(3),
                    onChanged: (v) {
                      setModalState(() => _marginThreshold = v);
                      setState(() => _marginThreshold = v);
                    },
                  ),
                  Text('Laplacian Blur Rejection Threshold: ${_blurThreshold.toStringAsFixed(0)}'),
                  Slider(
                    value: _blurThreshold,
                    min: 10.0,
                    max: 100.0,
                    divisions: 18,
                    label: _blurThreshold.toStringAsFixed(0),
                    onChanged: (v) {
                      setModalState(() => _blurThreshold = v);
                      setState(() => _blurThreshold = v);
                    },
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton(
                      onPressed: () {
                        Navigator.pop(ctx);
                        final gen = ++_analysisRequestGeneration;
                        _reanalyzeAllFrames(generation: gen);
                      },
                      child: const Text('Apply & Re-analyze All Frames'),
                    ),
                  ),
                    ],
                  ),
                ),
              ),
            );
          },
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.grey.shade50,
      appBar: AppBar(
        leadingWidth: 40,
        titleSpacing: 4,
        title: InkWell(
          onTap: _showModelPickerSheet,
          borderRadius: BorderRadius.circular(8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                mainAxisSize: MainAxisSize.min,
                children: const [
                  Flexible(
                    child: Text(
                      'Face Visualizer',
                      style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: Colors.white),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  SizedBox(width: 2),
                  Icon(Icons.arrow_drop_down, size: 16, color: Colors.white70),
                ],
              ),
              Text(
                '${_currentModelOption['title']} (${_currentModelOption['dim']})',
                style: const TextStyle(fontSize: 10.5, fontWeight: FontWeight.w600, color: Color(0xFF34D399)),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ),
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.photo_library_outlined, size: 21),
            tooltip: 'Student Photos & Duplicates',
            visualDensity: VisualDensity.compact,
            padding: const EdgeInsets.all(6),
            constraints: const BoxConstraints(),
            onPressed: _showLocalGalleryDialog,
          ),
          IconButton(
            icon: const Icon(Icons.refresh, size: 21),
            tooltip: 'Refresh Gallery & Re-Analyze',
            visualDensity: VisualDensity.compact,
            padding: const EdgeInsets.all(6),
            constraints: const BoxConstraints(),
            onPressed: () {
              _loadEnrolledGalleryCount();
              _reanalyzeAllFrames();
            },
          ),
          IconButton(
            icon: const Icon(Icons.tune, size: 21),
            tooltip: 'Calibration Settings',
            visualDensity: VisualDensity.compact,
            padding: const EdgeInsets.all(6),
            constraints: const BoxConstraints(),
            onPressed: _showSettingsModal,
          ),
          const SizedBox(width: 4),
        ],
      ),
      body: _buildBody(),
    );
  }

  Widget _buildBody() {
    if (_sweepFrames.isEmpty) {
      return _buildEmptyState();
    }

    final currentFrame = _currentFrame;
    if (currentFrame == null) return const SizedBox.shrink();

    final result = currentFrame.analysis;

    return Column(
      children: [
        // Multi-Frame Sweep Strip (Filmstrip)
        if (_sweepFrames.length > 1) _buildSweepFilmstrip(),

        // Photo Canvas with Uncluttered Bounding Boxes
        Expanded(
          flex: _isRosterExpanded ? 1 : 4,
          child: Container(
            color: Colors.black,
            child: Stack(
              children: [
                LayoutBuilder(
                  builder: (context, constraints) {
                    final Rect imageRect;
                    if (currentFrame.pixelSize != null &&
                        currentFrame.pixelSize!.width > 0 &&
                        currentFrame.pixelSize!.height > 0) {
                      final fitted = applyBoxFit(
                        BoxFit.contain,
                        currentFrame.pixelSize!,
                        Size(constraints.maxWidth, constraints.maxHeight),
                      );
                      final dx = (constraints.maxWidth - fitted.destination.width) / 2.0;
                      final dy = (constraints.maxHeight - fitted.destination.height) / 2.0;
                      imageRect = Rect.fromLTWH(dx, dy, fitted.destination.width, fitted.destination.height);
                    } else {
                      imageRect = Rect.fromLTWH(0, 0, constraints.maxWidth, constraints.maxHeight);
                    }

                    return InteractiveViewer(
                      transformationController: _transformController,
                      minScale: 1.0,
                      maxScale: 4.5,
                      clipBehavior: Clip.none,
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          Center(
                            child: Image.memory(
                              currentFrame.bytes,
                              key: ValueKey(currentFrame),
                              fit: BoxFit.contain,
                            ),
                          ),
                          if (result != null)
                            GestureDetector(
                              behavior: HitTestBehavior.translucent,
                              onTapUp: (details) {
                                final pos = details.localPosition;
                                int? tappedIdx;
                                for (final face in _resolvedDetectedFaces(result)) {
                                  final box = face.box;
                                  final x1 = imageRect.left + box[0] * imageRect.width;
                                  final y1 = imageRect.top + box[1] * imageRect.height;
                                  final x2 = imageRect.left + box[2] * imageRect.width;
                                  final y2 = imageRect.top + box[3] * imageRect.height;
                                  final hitRect = Rect.fromLTRB(x1 - 8, y1 - 8, x2 + 8, y2 + 8);
                                  if (hitRect.contains(pos)) {
                                    tappedIdx = face.faceIndex;
                                    break;
                                  }
                                }
                                setState(() {
                                  _selectedFaceIndex = tappedIdx == _selectedFaceIndex ? null : tappedIdx;
                                });
                              },
                              child: CustomPaint(
                                size: Size(constraints.maxWidth, constraints.maxHeight),
                                painter: FaceBoxesPainter(
                                  detectedFaces: _resolvedDetectedFaces(result),
                                  selectedFaceIndex: _selectedFaceIndex,
                                  imageRect: imageRect,
                                  displayMode: _overlayMode,
                                  onFaceTap: (idx) {
                                    setState(() {
                                      _selectedFaceIndex = idx;
                                    });
                                  },
                                ),
                              ),
                            ),
                        ],
                      ),
                    );
                  },
                ),

                // Floating Overlay Mode Switcher Pill (Clean, Boxes Only, Raw Photo)
                Positioned(
                  top: 10,
                  right: 10,
                  child: Container(
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.75),
                      borderRadius: BorderRadius.circular(20),
                      border: Border.all(color: Colors.white24),
                    ),
                    padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        _buildModeButton(OverlayDisplayMode.clean, 'Pills', Icons.filter_center_focus),
                        _buildModeButton(OverlayDisplayMode.boxesOnly, 'Boxes', Icons.crop_free),
                        _buildModeButton(OverlayDisplayMode.rawPhoto, 'Photo', Icons.visibility_off_outlined),
                      ],
                    ),
                  ),
                ),

                // Selected Face Floating Inspector Card (Tap-to-Inspect)
                if (_selectedFaceIndex != null && result != null)
                  Positioned(
                    bottom: 10,
                    left: 12,
                    right: 12,
                    child: _buildSelectedFaceInspectionCard(result),
                  ),

                // Sleek non-blocking streaming indicator (keeps photo 100% clear & visible)
                if (currentFrame.isAnalyzing) ...[
                  const Positioned(
                    top: 0,
                    left: 0,
                    right: 0,
                    child: LinearProgressIndicator(
                      minHeight: 3,
                      backgroundColor: Colors.transparent,
                      valueColor: AlwaysStoppedAnimation<Color>(Color(0xFF10B981)),
                    ),
                  ),
                  Positioned(
                    bottom: 10,
                    left: 10,
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                      decoration: BoxDecoration(
                        color: Colors.black.withValues(alpha: 0.72),
                        borderRadius: BorderRadius.circular(16),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const SizedBox(
                            width: 11,
                            height: 11,
                            child: CircularProgressIndicator(
                              strokeWidth: 1.8,
                              valueColor: AlwaysStoppedAnimation<Color>(Color(0xFF34D399)),
                            ),
                          ),
                          const SizedBox(width: 7),
                          Text(
                            currentFrame.analysisStatus ?? 'Detecting faces...',
                            style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.w600),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),

        // Direct 1-Tap Model Switcher Strip
        Container(
          color: Colors.white,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          child: Row(
            children: [
              const Icon(Icons.memory, size: 16, color: AppTheme.primaryNavy),
              const SizedBox(width: 6),
              const Text(
                'Model:',
                style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  child: Row(
                    children: _visibleModelOptions.map((opt) {
                      final isSelected = _selectedModel == opt['id'];
                      return Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          label: Text('${opt['title']} (${opt['dim']})'),
                          selected: isSelected,
                          selectedColor: const Color(0xFF10B981).withValues(alpha: 0.2),
                          backgroundColor: Colors.grey.shade100,
                          labelStyle: TextStyle(
                            fontSize: 10.5,
                            fontWeight: isSelected ? FontWeight.bold : FontWeight.w600,
                            color: isSelected ? const Color(0xFF065F46) : Colors.black87,
                          ),
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 0),
                          onSelected: (_) => _switchModel(opt['id']!),
                        ),
                      );
                    }).toList(),
                  ),
                ),
              ),
            ],
          ),
        ),

        // Metrics Summary Bar (Single Frame or Multi-Frame Consolidated)
        _buildMetricsSummaryBar(),

        // Reconciled Breakdown Tabs with Roster Fullscreen Toggle
        Container(
          color: Colors.white,
          child: Row(
            children: [
              Expanded(
                child: TabBar(
                  controller: _tabController,
                  isScrollable: true,
                  tabAlignment: TabAlignment.start,
                  labelColor: AppTheme.primaryNavy,
                  unselectedLabelColor: Colors.grey,
                  indicatorColor: AppTheme.primaryNavy,
                  labelPadding: const EdgeInsets.symmetric(horizontal: 10),
                  tabs: [
                    Tab(
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Text('Granted', style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold)),
                          const SizedBox(width: 5),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                            decoration: BoxDecoration(
                              color: const Color(0xFF10B981).withValues(alpha: 0.15),
                              borderRadius: BorderRadius.circular(10),
                            ),
                            child: Text(
                              '${_consolidatedGranted.length}',
                              style: const TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFF065F46)),
                            ),
                          ),
                        ],
                      ),
                    ),
                    Tab(
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Text('Absent', style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold)),
                          const SizedBox(width: 5),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                            decoration: BoxDecoration(
                              color: Colors.grey.shade200,
                              borderRadius: BorderRadius.circular(10),
                            ),
                            child: Text(
                              '${_consolidatedAbsent.length}',
                              style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Colors.grey.shade700),
                            ),
                          ),
                        ],
                      ),
                    ),
                    Tab(
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Text('Strangers', style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold)),
                          const SizedBox(width: 5),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                            decoration: BoxDecoration(
                              color: Colors.red.shade50,
                              borderRadius: BorderRadius.circular(10),
                            ),
                            child: Text(
                              '${_activeFrameUnidentified.length}',
                              style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Colors.red.shade700),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              IconButton(
                icon: Icon(_isRosterExpanded ? Icons.fullscreen_exit : Icons.fullscreen, size: 22),
                tooltip: _isRosterExpanded ? 'Collapse Roster' : 'Expand Roster (View 8-10 Students)',
                color: AppTheme.primaryNavy,
                onPressed: () {
                  setState(() {
                    _isRosterExpanded = !_isRosterExpanded;
                  });
                },
              ),
              const SizedBox(width: 4),
            ],
          ),
        ),
        Expanded(
          flex: _isRosterExpanded ? 8 : 5,
          child: TabBarView(
            controller: _tabController,
            children: [
              _buildAttendanceGrantedList(),
              _buildAttendanceNotGrantedList(),
              _buildUnidentifiedFacesList(),
            ],
          ),
        ),

        if (currentFrame.error != null)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
            color: Colors.red.shade50,
            child: Row(
              children: [
                const Icon(Icons.error_outline, color: Colors.red, size: 20),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(currentFrame.error!, style: const TextStyle(color: Colors.red, fontSize: 12)),
                ),
                TextButton.icon(
                  onPressed: () {
                    setState(() {
                      currentFrame.isAnalyzing = true;
                      currentFrame.error = null;
                    });
                    _analyzeFrame(currentFrame);
                  },
                  icon: const Icon(Icons.refresh, size: 16, color: Colors.red),
                  label: const Text('Retry', style: TextStyle(color: Colors.red, fontSize: 12, fontWeight: FontWeight.bold)),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildModeButton(OverlayDisplayMode mode, String label, IconData icon) {
    final isSelected = _overlayMode == mode;
    return GestureDetector(
      onTap: () {
        setState(() {
          _overlayMode = mode;
        });
      },
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: isSelected ? AppTheme.primaryNavy : Colors.transparent,
          borderRadius: BorderRadius.circular(16),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 12, color: isSelected ? Colors.white : Colors.white70),
            const SizedBox(width: 4),
            Text(
              label,
              style: TextStyle(
                fontSize: 10,
                fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                color: isSelected ? Colors.white : Colors.white70,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSweepFilmstrip() {
    return Container(
      color: Colors.grey.shade900,
      height: 48,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      child: Row(
        children: [
          Expanded(
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              itemCount: _sweepFrames.length,
              separatorBuilder: (_, __) => const SizedBox(width: 8),
              itemBuilder: (context, idx) {
                final frame = _sweepFrames[idx];
                final isSelected = idx == _activeFrameIndex;
                final faceCount = frame.analysis?.totalDetectedFaces ?? 0;

                return GestureDetector(
                  onTap: () {
                    setState(() {
                      _activeFrameIndex = idx;
                      _selectedFaceIndex = null;
                      _transformController.value = Matrix4.identity();
                    });
                  },
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: isSelected ? AppTheme.primaryNavy : Colors.grey.shade800,
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(
                        color: isSelected ? const Color(0xFF10B981) : Colors.transparent,
                        width: 1.5,
                      ),
                    ),
                    child: Row(
                      children: [
                        if (frame.isAnalyzing)
                          const SizedBox(
                            width: 12,
                            height: 12,
                            child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                          )
                        else
                          Icon(
                            Icons.photo_camera,
                            size: 13,
                            color: isSelected ? const Color(0xFF10B981) : Colors.white70,
                          ),
                        const SizedBox(width: 6),
                        Text(
                          'Shot #${idx + 1}',
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                            color: Colors.white,
                          ),
                        ),
                        if (frame.analysis != null) ...[
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
                            decoration: BoxDecoration(
                              color: const Color(0xFF10B981).withValues(alpha: 0.3),
                              borderRadius: BorderRadius.circular(4),
                            ),
                            child: Text(
                              '$faceCount faces',
                              style: const TextStyle(fontSize: 9, fontWeight: FontWeight.bold, color: Color(0xFF6EE7B7)),
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
          const SizedBox(width: 8),
          IconButton(
            icon: const Icon(Icons.add_a_photo_outlined, size: 18, color: Colors.white70),
            tooltip: 'Add camera sweep frame',
            onPressed: () => _captureCameraPhoto(),
          ),
          IconButton(
            icon: const Icon(Icons.close, size: 18, color: Colors.redAccent),
            tooltip: 'Clear All Sweep Frames',
            onPressed: () {
              setState(() {
                _sweepFrames.clear();
                _activeFrameIndex = 0;
                _selectedFaceIndex = null;
              });
            },
          ),
        ],
      ),
    );
  }

  Widget _buildSelectedFaceInspectionCard(DemoAnalysisResponse result) {
    final resolvedFaces = _resolvedDetectedFaces(result);
    final face = resolvedFaces.firstWhere(
      (f) => f.faceIndex == _selectedFaceIndex,
      orElse: () => resolvedFaces.first,
    );

    final isMatched = face.status == 'MATCHED';
    final color = _parseHexColor(face.colorHex);

    return Card(
      elevation: 6,
      color: Colors.white.withValues(alpha: 0.95),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: BorderSide(color: color, width: 2),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        child: Row(
          children: [
            Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                _buildBase64Thumbnail(
                  face.faceCropBase64,
                  size: 44,
                  onTap: () => _showPhotoComparisonDialog(
                    title: isMatched ? (face.fullName ?? 'Face #${face.faceIndex}') : 'Face #${face.faceIndex}',
                    rollNumber: face.rollNumber ?? '',
                    faceCropBase64: face.faceCropBase64,
                    referencePhotoBase64: face.referencePhotoBase64,
                    similarityScore: face.similarityScore,
                    effectiveThreshold: face.effectiveThreshold ?? _matchThreshold,
                    margin: face.margin,
                    isPresent: isMatched,
                  ),
                  tooltip: 'Tap to inspect face crop',
                ),
                const SizedBox(height: 2),
                const Text('Face Crop', style: TextStyle(fontSize: 8, color: Colors.grey)),
              ],
            ),
            if (isMatched && face.referencePhotoBase64 != null) ...[
              const SizedBox(width: 8),
              const Icon(Icons.sync_alt, size: 16, color: Color(0xFF10B981)),
              const SizedBox(width: 8),
              Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _buildBase64Thumbnail(
                    face.referencePhotoBase64,
                    size: 44,
                    onTap: () => _showPhotoComparisonDialog(
                      title: face.fullName ?? 'Student Portrait',
                      rollNumber: face.rollNumber ?? '',
                      faceCropBase64: face.faceCropBase64,
                      referencePhotoBase64: face.referencePhotoBase64,
                      similarityScore: face.similarityScore,
                      effectiveThreshold: face.effectiveThreshold ?? _matchThreshold,
                      margin: face.margin,
                      isPresent: true,
                    ),
                    tooltip: 'Tap to inspect reference portrait',
                  ),
                  const SizedBox(height: 2),
                  const Text('Enrolled Photo', style: TextStyle(fontSize: 8, color: Colors.grey)),
                ],
              ),
            ],
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 6,
                    runSpacing: 2,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                        decoration: BoxDecoration(
                          color: color.withValues(alpha: 0.15),
                          borderRadius: BorderRadius.circular(4),
                        ),
                        child: Text(
                          'Face #${face.faceIndex}',
                          style: TextStyle(fontSize: 9.5, fontWeight: FontWeight.bold, color: color),
                        ),
                      ),
                      Text(
                        isMatched ? 'Matched' : _friendlyFaceStatus(face.status),
                        style: TextStyle(fontSize: 10, fontWeight: FontWeight.bold, color: color),
                      ),
                    ],
                  ),
                  const SizedBox(height: 2),
                  Text(
                    isMatched ? '${face.fullName} (${face.rollNumber})' : _friendlyFaceStatus(face.badgeLabel),
                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold, color: Colors.black87),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                  const SizedBox(height: 2),
                  Text(
                    'Similarity: ${face.similarityScore.toStringAsFixed(3)} · Threshold: ${(face.effectiveThreshold ?? _matchThreshold).toStringAsFixed(3)}',
                    style: const TextStyle(fontSize: 9.5, color: Colors.black54),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                ],
              ),
            ),
            if (face.faceCropBase64.isNotEmpty)
              TextButton.icon(
                onPressed: () {
                  final cropBytes = _decodeDataUriBytes(face.faceCropBase64);
                  _startRecorrectWorkflow(
                    classroomCropBytes: cropBytes,
                    probeVector: face.probeVector,
                    secondaryProbeVector: face.secondaryProbeVector,
                    currentPredictedLabel: isMatched ? '${face.fullName} (${face.rollNumber})' : 'Not Enrolled',
                    preselectedStudentId: isMatched ? face.studentId : null,
                  );
                },
                icon: const Icon(Icons.auto_fix_high, size: 14),
                label: const Text('Recorrect', style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.bold)),
                style: TextButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 4),
                  minimumSize: Size.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
              ),
            IconButton(
              icon: const Icon(Icons.close, size: 18),
              visualDensity: VisualDensity.compact,
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 28, minHeight: 28),
              onPressed: () {
                setState(() {
                  _selectedFaceIndex = null;
                });
              },
            ),
          ],
        ),
      ),
    );
  }

  static String _friendlyFaceStatus(String raw) {
    switch (raw.trim().toUpperCase()) {
      case 'MATCHED':
      case 'PRESENT':
        return 'Matched';
      case 'AMBIGUOUS_LOOKALIKE_CONFLICT':
        return 'Lookalike Conflict';
      case 'STRANGER':
      case 'UNKNOWN':
        return 'Not Enrolled';
      case 'LOW_QUALITY':
        return 'Low Clarity';
      default:
        return raw;
    }
  }

  Widget _buildEmptyState() {
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: AppTheme.primaryNavy.withValues(alpha: 0.08),
                shape: BoxShape.circle,
              ),
              child: const Icon(Icons.camera_enhance_rounded, size: 64, color: AppTheme.primaryNavy),
            ),
            const SizedBox(height: 24),
            const Text(
              'Ground-Truth Face Visualizer',
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
            ),
            const SizedBox(height: 8),
            Text(
              'Take a group photo or add multiple angles. The app finds faces and matches them against saved student photos.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 13, color: Colors.grey.shade700, height: 1.4),
            ),
            const SizedBox(height: 16),
            // Model Selector Segmented Control
            Container(
              padding: const EdgeInsets.all(4),
              decoration: BoxDecoration(
                color: Colors.grey.shade200,
                borderRadius: BorderRadius.circular(12),
              ),
              child: SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: _visibleModelOptions.map((opt) {
                    final isSelected = _selectedModel == opt['id'];
                    return GestureDetector(
                      onTap: () => _switchModel(opt['id']!),
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 200),
                        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                        decoration: BoxDecoration(
                          color: isSelected ? AppTheme.primaryNavy : Colors.transparent,
                          borderRadius: BorderRadius.circular(9),
                          boxShadow: isSelected
                              ? [
                                  BoxShadow(
                                    color: Colors.black.withValues(alpha: 0.1),
                                    blurRadius: 4,
                                    offset: const Offset(0, 2),
                                  )
                                ]
                              : null,
                        ),
                        child: Text(
                          opt['title']!,
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: isSelected ? FontWeight.bold : FontWeight.w600,
                            color: isSelected ? Colors.white : Colors.grey.shade700,
                          ),
                        ),
                      ),
                    );
                  }).toList(),
                ),
              ),
            ),
            const SizedBox(height: 6),
            Text(
              '${_currentModelOption['detector']} + ${_currentModelOption['recognizer']}',
              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w500, color: Colors.grey.shade600),
            ),
            const SizedBox(height: 12),
            InkWell(
              onTap: _showLocalGalleryDialog,
              borderRadius: BorderRadius.circular(8),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                decoration: BoxDecoration(
                  color: const Color(0xFFECFDF5),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: const Color(0xFF10B981).withValues(alpha: 0.3)),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    const Icon(Icons.verified_user_outlined, size: 16, color: Color(0xFF10B981)),
                    const SizedBox(width: 6),
                    Flexible(
                      child: Text(
                        _preferOnDevice
                            ? '$_totalEnrolledStudents Students Ready${_learnedTemplatesCount > _totalEnrolledStudents ? ' · $_learnedTemplatesCount poses' : ''}'
                            : '$_totalEnrolledStudents Students (${_currentModelOption['dim']})',
                        style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.bold, color: Color(0xFF065F46)),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    const SizedBox(width: 6),
                    const Icon(Icons.edit_outlined, size: 14, color: Color(0xFF065F46)),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 10),
            ActionChip(
              avatar: Icon(
                _preferOnDevice ? Icons.offline_bolt : Icons.cloud_sync,
                size: 16,
                color: _preferOnDevice ? const Color(0xFF065F46) : AppTheme.primaryNavy,
              ),
              label: Text(
                _preferOnDevice ? 'Mode: On This Phone' : 'Mode: College Server',
                style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600),
                overflow: TextOverflow.ellipsis,
              ),
              onPressed: _toggleExecutionMode,
            ),
            const SizedBox(height: 24),
            Wrap(
              alignment: WrapAlignment.center,
              spacing: 12,
              runSpacing: 12,
              children: [
                ElevatedButton.icon(
                  onPressed: () => _pickImage(ImageSource.camera),
                  icon: const Icon(Icons.camera_alt),
                  label: const Text('Take Photo'),
                  style: ElevatedButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
                  ),
                ),
                OutlinedButton.icon(
                  onPressed: () => _pickImage(ImageSource.gallery),
                  icon: const Icon(Icons.photo_library_outlined),
                  label: const Text('Pick Gallery'),
                  style: OutlinedButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
                  ),
                ),
                OutlinedButton.icon(
                  onPressed: () => _enrollFromPhotoSource(ImageSource.gallery),
                  icon: const Icon(Icons.person_add_alt_1),
                  label: const Text('Enroll Local Face'),
                  style: OutlinedButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
                  ),
                ),
                ElevatedButton.icon(
                  onPressed: _loadClassroomSweeps,
                  icon: const Icon(Icons.groups_rounded),
                  label: const Text('Test Sweeps (boys1 / boys2)'),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF10B981),
                    foregroundColor: Colors.white,
                    padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildMetricsSummaryBar() {
    final granted = _consolidatedGranted;
    final absent = _consolidatedAbsent;
    final unknown = _activeFrameUnidentified;
    final totalSightings = _currentFrame?.analysis?.totalDetectedFaces ?? 0;

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      color: Colors.white,
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: Row(
          children: [
            InkWell(
              onTap: _toggleExecutionMode,
              borderRadius: BorderRadius.circular(8),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                decoration: BoxDecoration(
                  color: _preferOnDevice
                      ? const Color(0xFFECFDF5)
                      : AppTheme.primaryNavy.withValues(alpha: 0.1),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(
                    color: _preferOnDevice
                        ? const Color(0xFF10B981).withValues(alpha: 0.4)
                        : AppTheme.primaryNavy.withValues(alpha: 0.3),
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      _preferOnDevice ? Icons.offline_bolt : Icons.cloud_done,
                      size: 13,
                      color: _preferOnDevice ? const Color(0xFF065F46) : AppTheme.primaryNavy,
                    ),
                    const SizedBox(width: 4),
                    Text(
                      _inferenceEngineLabel,
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.bold,
                        color: _preferOnDevice ? const Color(0xFF065F46) : AppTheme.primaryNavy,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(width: 8),
            InkWell(
              onTap: _showModelPickerSheet,
              borderRadius: BorderRadius.circular(8),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                decoration: BoxDecoration(
                  color: const Color(0xFF10B981).withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: const Color(0xFF10B981).withValues(alpha: 0.4)),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Icon(Icons.memory, size: 13, color: Color(0xFF065F46)),
                    const SizedBox(width: 4),
                    Text(
                      _currentModelOption['badge']!,
                      style: const TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF065F46),
                      ),
                    ),
                    const SizedBox(width: 2),
                    const Icon(Icons.arrow_drop_down, size: 14, color: Color(0xFF065F46)),
                  ],
                ),
              ),
            ),
            const SizedBox(width: 8),
            if (_currentFrame?.analysis?.engineSummary != null) ...[
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                decoration: BoxDecoration(
                  color: Colors.indigo.shade50,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.indigo.shade200),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.speed, size: 13, color: Colors.indigo.shade800),
                    const SizedBox(width: 4),
                    Text(
                      _currentFrame!.analysis!.engineSummary!,
                      style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.bold, color: Colors.indigo.shade900),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
            ],
            if (_sweepFrames.length > 1) ...[
              MetricPill(label: 'Sweep Frames', count: _sweepFrames.length, color: AppTheme.primaryNavy),
              const SizedBox(width: 8),
            ],
            MetricPill(label: 'Faces in Frame', count: totalSightings, color: Colors.blueGrey),
            const SizedBox(width: 8),
            MetricPill(label: 'Granted', count: granted.length, color: const Color(0xFF10B981)),
            const SizedBox(width: 8),
            MetricPill(label: 'Absent', count: absent.length, color: Colors.orange.shade800),
            const SizedBox(width: 8),
            MetricPill(label: 'Strangers', count: unknown.length, color: const Color(0xFFEF4444)),
          ],
        ),
      ),
    );
  }

  Widget _buildAttendanceGrantedList() {
    final granted = _consolidatedGranted;
    if (granted.isEmpty) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text('No enrolled students were recognized in this sweep.'),
        ),
      );
    }

    return ListView.separated(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      itemCount: granted.length,
      separatorBuilder: (_, __) => const SizedBox(height: 6),
      itemBuilder: (context, index) {
        final item = granted[index];
        return Card(
          elevation: 0,
          color: Colors.white,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(10),
            side: BorderSide(color: const Color(0xFF10B981).withValues(alpha: 0.35)),
          ),
          child: InkWell(
            onTap: () => _showPhotoComparisonDialog(
              title: item.fullName,
              rollNumber: item.rollNumber,
              faceCropBase64: item.faceCropBase64,
              referencePhotoBase64: item.referencePhotoBase64,
              similarityScore: item.similarityScore,
              effectiveThreshold: _matchThreshold,
              margin: null,
              isPresent: true,
            ),
            borderRadius: BorderRadius.circular(10),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
              child: Row(
                children: [
                  Column(
                    children: [
                      _buildBase64Thumbnail(
                        item.faceCropBase64,
                        size: 38,
                        onTap: () => _showPhotoComparisonDialog(
                          title: item.fullName,
                          rollNumber: item.rollNumber,
                          faceCropBase64: item.faceCropBase64,
                          referencePhotoBase64: item.referencePhotoBase64,
                          similarityScore: item.similarityScore,
                          effectiveThreshold: _matchThreshold,
                          margin: null,
                          isPresent: true,
                        ),
                        tooltip: 'Tap to inspect classroom observation face crop',
                      ),
                      const SizedBox(height: 2),
                      const Text('Observed', style: TextStyle(fontSize: 8, color: Colors.grey)),
                    ],
                  ),
                  const SizedBox(width: 4),
                  const Icon(Icons.compare_arrows, size: 14, color: Color(0xFF10B981)),
                  const SizedBox(width: 4),
                  Column(
                    children: [
                      _buildBase64Thumbnail(
                        item.referencePhotoBase64,
                        size: 38,
                        onTap: () => _showPhotoComparisonDialog(
                          title: item.fullName,
                          rollNumber: item.rollNumber,
                          faceCropBase64: item.faceCropBase64,
                          referencePhotoBase64: item.referencePhotoBase64,
                          similarityScore: item.similarityScore,
                          effectiveThreshold: _matchThreshold,
                          margin: null,
                          isPresent: true,
                        ),
                        tooltip: 'Tap to inspect enrolled reference portrait',
                      ),
                      const SizedBox(height: 2),
                      const Text('Enrolled', style: TextStyle(fontSize: 8, color: Colors.grey)),
                    ],
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          item.fullName,
                          style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 12.5),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        Text(
                          item.rollNumber,
                          style: const TextStyle(fontSize: 10.5, color: Colors.grey),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        const SizedBox(height: 3),
                        Wrap(
                          spacing: 5,
                          runSpacing: 2,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1.5),
                              decoration: BoxDecoration(
                                color: const Color(0xFFECFDF5),
                                borderRadius: BorderRadius.circular(4),
                              ),
                              child: Text(
                                'Sim: ${item.similarityScore?.toStringAsFixed(3) ?? "N/A"}',
                                style: const TextStyle(fontSize: 9.5, fontWeight: FontWeight.bold, color: Color(0xFF065F46)),
                              ),
                            ),
                            const Text(
                              'PRESENT',
                              style: TextStyle(fontSize: 9.5, fontWeight: FontWeight.bold, color: Color(0xFF10B981)),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 6),
                  OutlinedButton.icon(
                    onPressed: () {
                      final cropBytes = _decodeDataUriBytes(item.faceCropBase64);
                      _startRecorrectWorkflow(
                        classroomCropBytes: cropBytes,
                        probeVector: item.probeVector,
                        secondaryProbeVector: item.secondaryProbeVector,
                        currentPredictedLabel: '${item.fullName} (${item.rollNumber})',
                        preselectedStudentId: item.studentId,
                      );
                    },
                    icon: const Icon(Icons.auto_fix_high, size: 12.5),
                    label: const Text('Recorrect', style: TextStyle(fontSize: 10)),
                    style: OutlinedButton.styleFrom(
                      visualDensity: VisualDensity.compact,
                      minimumSize: Size.zero,
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 5),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildAttendanceNotGrantedList() {
    final absent = _consolidatedAbsent;
    if (absent.isEmpty) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text('All enrolled students in this cohort were observed and present!'),
        ),
      );
    }

    return ListView.separated(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      itemCount: absent.length,
      separatorBuilder: (_, __) => const SizedBox(height: 6),
      itemBuilder: (context, index) {
        final item = absent[index];
        return Card(
          elevation: 0,
          color: Colors.white,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(10),
            side: BorderSide(color: Colors.grey.shade300),
          ),
          child: InkWell(
            onTap: () => _showPhotoComparisonDialog(
              title: item.fullName,
              rollNumber: item.rollNumber,
              faceCropBase64: null,
              referencePhotoBase64: item.referencePhotoBase64,
              similarityScore: null,
              effectiveThreshold: _matchThreshold,
              margin: null,
              isPresent: false,
            ),
            borderRadius: BorderRadius.circular(10),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
              child: Row(
                children: [
                  _buildBase64Thumbnail(
                    item.referencePhotoBase64,
                    size: 42,
                    onTap: () => _showPhotoComparisonDialog(
                      title: item.fullName,
                      rollNumber: item.rollNumber,
                      faceCropBase64: null,
                      referencePhotoBase64: item.referencePhotoBase64,
                      similarityScore: null,
                      effectiveThreshold: _matchThreshold,
                      margin: null,
                      isPresent: false,
                    ),
                    tooltip: 'Tap to inspect reference portrait',
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(item.fullName, style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13)),
                        Text(item.rollNumber, style: const TextStyle(fontSize: 11, color: Colors.grey)),
                        if (item.departmentCode != null)
                          Text(item.departmentCode!, style: const TextStyle(fontSize: 10, color: Colors.blueGrey)),
                      ],
                    ),
                  ),
                  Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: Colors.red.shade50,
                          borderRadius: BorderRadius.circular(6),
                        ),
                        child: Text(
                          'ABSENT',
                          style: TextStyle(fontSize: 10, fontWeight: FontWeight.bold, color: Colors.red.shade700),
                        ),
                      ),
                      const SizedBox(height: 4),
                      OutlinedButton.icon(
                        onPressed: () => _startRecorrectWorkflow(
                          preselectedStudentId: item.studentId,
                        ),
                        icon: const Icon(Icons.auto_fix_high, size: 13),
                        label: const Text('Recorrect', style: TextStyle(fontSize: 10.5)),
                        style: OutlinedButton.styleFrom(
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildUnidentifiedFacesList() {
    final unknown = _activeFrameUnidentified;
    if (unknown.isEmpty) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text('Zero unknown persons or rejected faces detected in this photograph.'),
        ),
      );
    }

    return ListView.separated(
      padding: const EdgeInsets.all(12),
      itemCount: unknown.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (context, index) {
        final item = unknown[index];
        final color = _parseHexColor(item.colorHex);
        final isSelected = _selectedFaceIndex == item.faceIndex;

        return GestureDetector(
          onTap: () {
            setState(() {
              _selectedFaceIndex = item.faceIndex;
            });
          },
          child: Card(
            elevation: 0,
            color: isSelected ? Colors.red.shade50 : Colors.white,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(10),
              side: BorderSide(color: color.withValues(alpha: isSelected ? 0.8 : 0.3), width: isSelected ? 2 : 1),
            ),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Row(
                children: [
                  _buildBase64Thumbnail(item.faceCropBase64, size: 48),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Face #${item.faceIndex} — ${_friendlyFaceStatus(item.status)}',
                          style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12, color: color),
                        ),
                        Text(
                          _friendlyFaceStatus(item.badgeLabel),
                          style: const TextStyle(fontSize: 11, color: Colors.grey),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          'Not matched to enrolled student',
                          style: TextStyle(fontSize: 10, fontWeight: FontWeight.bold, color: Colors.red.shade800),
                        ),
                      ],
                    ),
                  ),
                  if (item.faceCropBase64.isNotEmpty)
                    Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        OutlinedButton.icon(
                          onPressed: () {
                            final cropBytes = _decodeDataUriBytes(item.faceCropBase64);
                            _startRecorrectWorkflow(
                              classroomCropBytes: cropBytes,
                              probeVector: item.probeVector,
                              secondaryProbeVector: item.secondaryProbeVector,
                              currentPredictedLabel: 'Face #${item.faceIndex} (Stranger)',
                            );
                          },
                          icon: const Icon(Icons.auto_fix_high, size: 13),
                          label: const Text('Recorrect', style: TextStyle(fontSize: 11)),
                          style: OutlinedButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                          ),
                        ),
                        const SizedBox(height: 4),
                        OutlinedButton.icon(
                          onPressed: () {
                            final cropBytes = _decodeDataUriBytes(item.faceCropBase64);
                            if (cropBytes != null) {
                              _promptEnrollIdentity(
                                imageBytes: cropBytes,
                                isAlreadyFaceCrop: true,
                              );
                            }
                          },
                          icon: const Icon(Icons.person_add_alt_1, size: 13),
                          label: const Text('Enroll', style: TextStyle(fontSize: 11)),
                          style: OutlinedButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                          ),
                        ),
                      ],
                    ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}
