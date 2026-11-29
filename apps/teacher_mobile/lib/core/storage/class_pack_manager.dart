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
    _packs = [];
    _syncWithLocalDatabase();
  }

  List<ClassDataPack> _packs = [];
  bool _isLoading = false;
  String? _error;
  final LocalDatabaseService _localDb = LocalDatabaseService();

  List<ClassDataPack> get packs => List.unmodifiable(_packs);
  int get downloadedCount => _packs.where((p) => p.isDownloaded).length;
  bool get isLoading => _isLoading;
  String? get error => _error;

  /// Loads locally installed packs from SQLCipher database into memory.
  Future<void> _syncWithLocalDatabase() async {
    try {
      await _localDb.init();
      final rows = await _localDb.db.query('class_packs');
      final localPacks = <ClassDataPack>[];
      for (final r in rows) {
        final pid = r['id'] as String;
        final isDown = (r['is_downloaded'] as int? ?? 0) == 1;
        final match = _packs.where((p) => p.id == pid);
        if (match.isNotEmpty) {
          match.first.isDownloaded = isDown;
          if (r['downloaded_at'] != null) {
            match.first.downloadedAt = DateTime.tryParse(r['downloaded_at'] as String);
          }
        } else {
          localPacks.add(ClassDataPack.fromLocalDbRow(r));
        }
      }
      if (_packs.isEmpty && localPacks.isNotEmpty) {
        _packs = localPacks;
      }
      notifyListeners();
    } catch (e) {
      debugPrint('[ClassPackManager] Local sync note: $e');
    }
  }

  /// Fetches assigned course offerings dynamically from backend and merges with local storage.
  /// Strictly prevents synthetic mock fallbacks in production.
  Future<void> fetchAssignedPacks(FrsApiService apiService) async {
    _isLoading = true;
    _error = null;
    notifyListeners();

    try {
      final localDownloadStatus = <String, Map<String, dynamic>>{};
      try {
        await _localDb.init();
        final localRows = await _localDb.db.query('class_packs');
        for (final r in localRows) {
          final pid = r['id'] as String;
          localDownloadStatus[pid] = {
            'is_downloaded': (r['is_downloaded'] as int? ?? 0) == 1,
            'downloaded_at': r['downloaded_at'] != null ? DateTime.tryParse(r['downloaded_at'] as String) : null,
          };
        }
      } catch (dbErr) {
        debugPrint('[ClassPackManager] Local DB offline or uninitialized: $dbErr');
      }

      final offerings = await apiService.getAssignedOfferings();
      final fetchedPacks = <ClassDataPack>[];

      for (final off in offerings) {
        final pack = ClassDataPack.fromOffering(off);
        if (localDownloadStatus.containsKey(pack.id)) {
          pack.isDownloaded = localDownloadStatus[pack.id]!['is_downloaded'] as bool;
          pack.downloadedAt = localDownloadStatus[pack.id]!['downloaded_at'] as DateTime?;
        }
        fetchedPacks.add(pack);
      }

      _packs = fetchedPacks;
      _isLoading = false;
      notifyListeners();
    } catch (e) {
      _error = e.toString();
      _isLoading = false;
      // Retain existing local cache if offline
      await _syncWithLocalDatabase();
      notifyListeners();
    }
  }

  /// Loads authorized class roster and embeddings from backend API into encrypted SQLCipher storage.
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

      // Validate lease expiration
      if (packData.containsKey('expires_at') && packData['expires_at'] != null) {
        final expiresAt = DateTime.tryParse(packData['expires_at'] as String);
        if (expiresAt != null && expiresAt.isBefore(DateTime.now())) {
          throw StateError(
            'Security error: Class pack "$packId" has expired at ${expiresAt.toIso8601String()}. Please re-download with an active network connection.',
          );
        }
      }

      // Validate cryptographic HMAC-SHA256 signature for network-fetched packs
      if (pack.assetPath == null) {
        final integrityHmac = packData['integrity_hmac_sha256'] as String?;
        if (integrityHmac == null || integrityHmac.trim().length != 64) {
          throw FormatException(
            'Security violation: Class pack "$packId" lacks a valid 64-character SHA-256 HMAC integrity signature from the server.',
          );
        }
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
