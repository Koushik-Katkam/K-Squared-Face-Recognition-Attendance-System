import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:pointycastle/export.dart' as pc;
import '../database/local_database_service.dart';
import '../ai/model_pack_manager.dart';
import '../network/api_service.dart';
import 'class_pack.dart';

/// Verifies canonical ECDSA P-256 (SHA-256) signatures on class-pack payloads (NEW-32).
/// Never embeds server signing secrets in the APK; uses only an asymmetric public key.
class ClassPackSignatureVerifier {
  static const String _envPublicKeyB64 = String.fromEnvironment(
    'CLASS_PACK_PUBLIC_KEY_B64',
    defaultValue: '',
  );

  /// Development ECDSA P-256 uncompressed SEC1 public key matching backend dev/test SECRET_KEY.
  /// Strictly disabled in release builds (kReleaseMode) unless CLASS_PACK_PUBLIC_KEY_B64 is injected (NEW-47).
  static const String _devPublicKeyB64 =
      'BEjT9T753ZV/1j4Yd87efTPzkUm8kpYgcia/D1t7HzcudOe4t0hyvaBMEx3dRnoxJ6hzrMySt8jvquTBJcLtxwY=';

  static String get defaultPublicKeyB64 {
    if (_envPublicKeyB64.trim().isNotEmpty) {
      return _envPublicKeyB64.trim();
    }
    if (kReleaseMode) {
      return '';
    }
    return _devPublicKeyB64;
  }

  static const Set<String> _excludedKeys = {
    'signature',
    'signature_algorithm',
    'integrity_hmac_sha256',
  };

  final String trustedPublicKeyB64;

  ClassPackSignatureVerifier({
    String? trustedPublicKeyB64,
  }) : trustedPublicKeyB64 = trustedPublicKeyB64 ?? defaultPublicKeyB64;

  static dynamic _canonicalize(dynamic value) {
    if (value is Map) {
      final sortedKeys = value.keys.map((k) => k.toString()).toList()..sort();
      final result = <String, dynamic>{};
      for (final k in sortedKeys) {
        result[k] = _canonicalize(value[k]);
      }
      return result;
    }
    if (value is List) {
      return value.map(_canonicalize).toList();
    }
    return value;
  }

  /// Produces deterministic UTF-8 JSON bytes matching backend `canonical_pack_bytes`.
  static Uint8List canonicalPackBytes(Map<String, dynamic> packData) {
    final signable = <String, dynamic>{};
    for (final entry in packData.entries) {
      if (!_excludedKeys.contains(entry.key)) {
        signable[entry.key] = entry.value;
      }
    }
    final canonicalJson = json.encode(_canonicalize(signable));
    return Uint8List.fromList(utf8.encode(canonicalJson));
  }

  static BigInt _bytesToBigInt(Uint8List bytes) {
    var result = BigInt.zero;
    for (final b in bytes) {
      result = (result << 8) | BigInt.from(b);
    }
    return result;
  }

  /// Verifies the Base64-encoded 64-byte IEEE P1363 ECDSA P-256 signature over the canonical pack.
  bool verify(Map<String, dynamic> packData) {
    final alg = packData['signature_algorithm'] as String?;
    final sigB64 = packData['signature'] as String?;
    if (alg != 'ECDSA-P256-SHA256' || sigB64 == null || sigB64.trim().isEmpty) {
      return false;
    }

    try {
      final rawSig = base64Decode(sigB64.trim());
      if (rawSig.length != 64) return false;

      final r = _bytesToBigInt(Uint8List.sublistView(rawSig, 0, 32));
      final s = _bytesToBigInt(Uint8List.sublistView(rawSig, 32, 64));
      if (r <= BigInt.zero || s <= BigInt.zero) return false;

      final pubBytes = base64Decode(trustedPublicKeyB64.trim());
      final domain = pc.ECDomainParameters('secp256r1');
      final point = domain.curve.decodePoint(pubBytes);
      if (point == null || point.isInfinity) return false;

      final pubKey = pc.ECPublicKey(point, domain);
      final signer = pc.ECDSASigner(pc.SHA256Digest());
      signer.init(false, pc.PublicKeyParameter<pc.ECPublicKey>(pubKey));

      final msgBytes = canonicalPackBytes(packData);
      return signer.verifySignature(msgBytes, pc.ECSignature(r, s));
    } catch (e) {
      debugPrint('[ClassPackSignatureVerifier] Verification error: $e');
      return false;
    }
  }
}

/// Manages authorized downloadable class database packs.
/// Caches authorized student rosters and vector templates in SQLCipher encrypted storage.
class ClassPackManager extends ChangeNotifier {
  static final ClassPackManager _instance = ClassPackManager._internal();
  factory ClassPackManager() => _instance;
  ClassPackManager._internal();

  List<ClassDataPack> _packs = [];
  bool _isLoading = false;
  String? _error;
  final LocalDatabaseService _localDb = LocalDatabaseService();
  ClassPackSignatureVerifier _signatureVerifier = ClassPackSignatureVerifier();

  @visibleForTesting
  void configureSignatureVerifier(ClassPackSignatureVerifier verifier) {
    _signatureVerifier = verifier;
  }

  List<ClassDataPack> get packs => List.unmodifiable(_packs);
  int get downloadedCount => _packs.where((p) => p.isDownloaded && !isPackExpired(p.expiresAt)).length;
  bool get isLoading => _isLoading;
  String? get error => _error;

  static bool isPackExpired(DateTime? expiresAt, {DateTime? now}) {
    if (expiresAt == null) return true;
    return !expiresAt.toUtc().isAfter((now ?? DateTime.now()).toUtc());
  }

  /// Validates mandatory metadata, lease expiry, faculty/model binding, and asymmetric signature (NEW-32, NEW-33, NEW-48).
  void validatePackPayload(
    String expectedPackId,
    Map<String, dynamic> packData, {
    String? expectedFacultyId,
    String? expectedModelArtifactId,
    bool requireAccountAndModelBinding = false,
  }) {
    if (_signatureVerifier.trustedPublicKeyB64.trim().isEmpty) {
      throw StateError(
        'Security violation: CLASS_PACK_PUBLIC_KEY_B64 is not configured for this build.',
      );
    }

    const requiredTextFields = [
      'pack_id',
      'offering_id',
      'faculty_id',
      'model_artifact_id',
      'embedding_namespace',
      'consent_version',
      'issued_at',
      'expires_at',
    ];
    for (final field in requiredTextFields) {
      final val = packData[field];
      if (val is! String || val.trim().isEmpty) {
        throw FormatException('Security violation: Class pack "$expectedPackId" is missing mandatory field "$field".');
      }
    }

    if (packData['pack_id'] != expectedPackId || packData['offering_id'] != expectedPackId) {
      throw FormatException('Security violation: Class pack identifier mismatch for "$expectedPackId".');
    }

    if (requireAccountAndModelBinding && (expectedFacultyId == null || expectedFacultyId.trim().isEmpty)) {
      throw StateError('Security violation: Authenticated faculty binding is required to install class pack "$expectedPackId".');
    }
    if (expectedFacultyId != null && packData['faculty_id'] != expectedFacultyId) {
      throw StateError('Security violation: Class pack faculty binding mismatch.');
    }

    if (requireAccountAndModelBinding && (expectedModelArtifactId == null || expectedModelArtifactId.trim().isEmpty)) {
      throw StateError('Security violation: Active model artifact binding is required to install class pack "$expectedPackId".');
    }
    if (expectedModelArtifactId != null && packData['model_artifact_id'] != expectedModelArtifactId) {
      throw StateError('Security violation: Class pack model artifact revision mismatch.');
    }

    // Strict expiration & issuance window parsing (reject missing or malformed dates)
    final issuedAt = DateTime.tryParse(packData['issued_at'] as String);
    final expiresAt = DateTime.tryParse(packData['expires_at'] as String);
    if (issuedAt == null || expiresAt == null) {
      throw FormatException('Security violation: Class pack "$expectedPackId" has malformed issued_at/expires_at timestamps.');
    }
    if (!expiresAt.toUtc().isAfter(issuedAt.toUtc())) {
      throw StateError('Security violation: Class pack "$expectedPackId" expires_at must be strictly after issued_at.');
    }
    if (isPackExpired(expiresAt)) {
      throw StateError(
        'Security error: Class pack "$expectedPackId" has expired at ${expiresAt.toIso8601String()}. Please re-download.',
      );
    }

    // Genuine ECDSA P-256 verification over canonical complete payload
    if (!_signatureVerifier.verify(packData)) {
      throw FormatException(
        'Security violation: Class pack "$expectedPackId" failed ECDSA-P256 cryptographic signature verification.',
      );
    }
  }

  /// Loads locally installed packs from SQLCipher database into memory and purges expired leases.
  Future<void> _syncWithLocalDatabase() async {
    try {
      await _localDb.init();
      final rows = await _localDb.db.query(
          'class_packs', where: 'owner_account_id = ?', whereArgs: [_localDb.activeAccountId]);
      final localPacks = <ClassDataPack>[];
      for (final r in rows) {
        final pid = r['id'] as String;
        final expiresAt = r['expires_at'] != null ? DateTime.tryParse(r['expires_at'] as String) : null;
        if (isPackExpired(expiresAt)) {
          // Purge expired offline biometric cache automatically (NEW-33)
          await _localDb.removePack(pid);
          continue;
        }
        localPacks.add(ClassDataPack.fromLocalDbRow(r));
      }
      _packs = localPacks;
      notifyListeners();
    } catch (e) {
      debugPrint('[ClassPackManager] Local sync note: $e');
    }
  }

  /// Fetches assigned course offerings dynamically from backend and merges with local storage.
  Future<void> fetchAssignedPacks(FrsApiService apiService) async {
    final owner = _localDb.activeAccountId;
    _packs = [];
    _isLoading = true;
    _error = null;
    notifyListeners();

    try {
      final localDownloadStatus = <String, Map<String, dynamic>>{};
      try {
        await _localDb.init();
        final localRows = await _localDb.db.query(
          'class_packs', where: 'owner_account_id = ?', whereArgs: [owner]);
        for (final r in localRows) {
          final pid = r['id'] as String;
          final expiresAt = r['expires_at'] != null ? DateTime.tryParse(r['expires_at'] as String) : null;
          if (isPackExpired(expiresAt)) {
            await _localDb.removePack(pid, expectedOwner: owner);
            continue;
          }
          localDownloadStatus[pid] = {
            'expires_at': expiresAt,
            'is_downloaded': (r['is_downloaded'] as int? ?? 0) == 1,
            'downloaded_at': r['downloaded_at'] != null ? DateTime.tryParse(r['downloaded_at'] as String) : null,
          };
        }
      } catch (dbErr) {
        debugPrint('[ClassPackManager] Local DB offline or uninitialized: $dbErr');
      }

      final offerings = await apiService.getAssignedOfferings();
      if (_localDb.activeAccountId != owner ||
          (owner != null && apiService.currentUserId != owner)) {
        throw StateError('The active account changed while refreshing class packs.');
      }
      final fetchedPacks = <ClassDataPack>[];

      for (final off in offerings) {
        final pack = ClassDataPack.fromOffering(off);
        if (localDownloadStatus.containsKey(pack.id)) {
          pack.isDownloaded = localDownloadStatus[pack.id]!['is_downloaded'] as bool;
          pack.expiresAt = localDownloadStatus[pack.id]!['expires_at'] as DateTime?;
          pack.downloadedAt = localDownloadStatus[pack.id]!['downloaded_at'] as DateTime?;
        }
        fetchedPacks.add(pack);
      }

      // A successful server response is authoritative for this account's
      // offering list. A failed or offline request retains unexpired packs.
      if (owner != null) {
        final assignedIds = fetchedPacks.map((pack) => pack.id).toSet();
        for (final packId in localDownloadStatus.keys.where((id) => !assignedIds.contains(id))) {
          await _localDb.removePack(packId, expectedOwner: owner);
        }
      }
      _packs = fetchedPacks;
      _isLoading = false;
      notifyListeners();
    } catch (e) {
      _error = e.toString();
      _isLoading = false;
      await _syncWithLocalDatabase();
      notifyListeners();
    }
  }

  /// Downloads, cryptographically verifies, and caches an authorized class pack in SQLCipher storage.
  Future<void> downloadClassPack(
    String packId, {
    FrsApiService? apiService,
    String? expectedFacultyId,
    String? expectedModelArtifactId,
  }) async {
    final pack = _packs.firstWhere((p) => p.id == packId);

    try {
      Map<String, dynamic> packData;

      if (pack.assetPath != null) {
        final jsonStr = await rootBundle.loadString(pack.assetPath!);
        packData = json.decode(jsonStr) as Map<String, dynamic>;
      } else if (apiService != null) {
        packData = await apiService.getClassPack(packId, embeddingNamespace: ModelPackManager().activePack.embeddingNamespace);
      } else {
        throw UnsupportedError(
          'Class pack "$packId" requires an active backend connection to download. Please ensure you are logged in.',
        );
      }

      // Enforce mandatory metadata, lease expiry, account/model binding, and asymmetric ECDSA verification
      validatePackPayload(
        packId,
        packData,
        expectedFacultyId: expectedFacultyId,
        expectedModelArtifactId: expectedModelArtifactId,
        requireAccountAndModelBinding: true,
      );
      await _localDb.installPackFromJson(packData);

      pack.expiresAt = DateTime.parse(packData['expires_at'] as String);
      pack.isDownloaded = true;
      pack.downloadedAt = DateTime.now();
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
