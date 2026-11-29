import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import '../database/local_database_service.dart';
import '../network/api_service.dart';
import 'class_pack.dart';

/// Manages authorized downloadable class database packs.
/// Caches authorized student rosters and vector templates for offline recognition.
class ClassPackManager extends ChangeNotifier {
  static final ClassPackManager _instance = ClassPackManager._internal();
  factory ClassPackManager() => _instance;
  ClassPackManager._internal() {
    _packs = ClassDataPack.sampleAuthorizedPacks;
    _syncWithLocalDatabase();
  }

  late List<ClassDataPack> _packs;
  final LocalDatabaseService _localDb = LocalDatabaseService();

  List<ClassDataPack> get packs => List.unmodifiable(_packs);
  int get downloadedCount => _packs.where((p) => p.isDownloaded).length;

  Future<void> _syncWithLocalDatabase() async {
    try {
      await _localDb.init();
      final rows = await _localDb.db.query('class_packs');
      for (final r in rows) {
        final pid = r['id'] as String;
        final isDown = (r['is_downloaded'] as int? ?? 0) == 1;
        final match = _packs.where((p) => p.id == pid);
        if (match.isNotEmpty) {
          match.first.isDownloaded = isDown;
          if (r['downloaded_at'] != null) {
            match.first.downloadedAt = DateTime.tryParse(r['downloaded_at'] as String);
          }
        }
      }
      notifyListeners();
    } catch (e) {
      debugPrint('[ClassPackManager] Local sync note: $e');
    }
  }

  /// Loads authorized class roster and embeddings from bundled packs or backend API into encrypted SQLCipher storage.
  Future<void> downloadClassPack(
    String packId, {
    void Function(double progress)? onProgress,
    FrsApiService? apiService,
  }) async {
    final pack = _packs.firstWhere((p) => p.id == packId);

    try {
      onProgress?.call(0.15);
      Map<String, dynamic> packData;

      if (pack.assetPath != null) {
        onProgress?.call(0.45);
        final jsonStr = await rootBundle.loadString(pack.assetPath!);
        packData = json.decode(jsonStr) as Map<String, dynamic>;
      } else if (apiService != null) {
        onProgress?.call(0.40);
        packData = await apiService.getClassPack(packId);
      } else {
        throw UnsupportedError(
          'Class pack "$packId" requires an active backend connection to download. Please ensure you are logged in.',
        );
      }

      onProgress?.call(0.75);
      await _localDb.installPackFromJson(packData);

      pack.isDownloaded = true;
      pack.downloadedAt = DateTime.now();
      onProgress?.call(1.0);
      notifyListeners();
    } catch (e) {
      debugPrint('[ClassPackManager] Failed to load pack $packId: ${e.runtimeType}');
      rethrow;
    }
  }

  /// Removes an offline class pack to free local device space.
  Future<void> removeClassPack(String packId) async {
    final pack = _packs.firstWhere((p) => p.id == packId);
    await _localDb.removePack(packId);
    pack.isDownloaded = false;
    pack.downloadedAt = null;
    notifyListeners();
  }
}
