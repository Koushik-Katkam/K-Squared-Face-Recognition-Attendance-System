import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:pointycastle/export.dart' as pc;

/// Thrown when persistent hardware secure storage / Android Keystore is inaccessible.
class SecureStorageUnavailableException implements Exception {
  final String message;
  const SecureStorageUnavailableException([
    this.message = 'Persistent hardware secure storage is unavailable or keystore access failed.',
  ]);
  @override
  String toString() => 'SecureStorageUnavailableException: $message';
}

/// Thrown when the encrypted offline journal cannot be decrypted, verified, or safely written.
class JournalStorageException implements Exception {
  final String message;
  const JournalStorageException(this.message);
  @override
  String toString() => 'JournalStorageException: $message';
}

/// Lifecycle state of a queued offline mutation.
enum MutationSyncStatus {
  pending,
  syncing,
  synced,
  failedRetryable,
  failedTerminal,
}

/// Strongly-typed offline mutation record adhering to Checklist Controls 20-N001 & 20-N002.
class QueuedMutation {
  final String id;
  final String mutationType; // e.g. "MANUAL_ATTENDANCE", "SESSION_COMMIT"
  final String accountId; // Bound teacher user ID (Checklist 20-N006)
  final String sessionId;
  final String idempotencyKey;
  final Map<String, dynamic> payload;
  final DateTime createdAt;
  DateTime? lastAttemptedAt;
  int attemptCount;
  MutationSyncStatus status;
  String? lastErrorMessage;

  QueuedMutation({
    required this.id,
    required this.mutationType,
    required this.accountId,
    required this.sessionId,
    required this.idempotencyKey,
    required this.payload,
    required this.createdAt,
    this.lastAttemptedAt,
    this.attemptCount = 0,
    this.status = MutationSyncStatus.pending,
    this.lastErrorMessage,
  });

  Map<String, dynamic> toJson() => {
        'id': id,
        'mutation_type': mutationType,
        'account_id': accountId,
        'session_id': sessionId,
        'idempotency_key': idempotencyKey,
        'payload': payload,
        'created_at': createdAt.toIso8601String(),
        'last_attempted_at': lastAttemptedAt?.toIso8601String(),
        'attempt_count': attemptCount,
        'status': status.name,
        'last_error_message': lastErrorMessage,
      };

  factory QueuedMutation.fromJson(Map<String, dynamic> json) => QueuedMutation(
        id: json['id'] as String,
        mutationType: json['mutation_type'] as String,
        accountId: json['account_id'] as String,
        sessionId: json['session_id'] as String,
        idempotencyKey: json['idempotency_key'] as String,
        payload: json['payload'] as Map<String, dynamic>,
        createdAt: DateTime.parse(json['created_at'] as String),
        lastAttemptedAt: json['last_attempted_at'] != null
            ? DateTime.parse(json['last_attempted_at'] as String)
            : null,
        attemptCount: json['attempt_count'] as int? ?? 0,
        status: MutationSyncStatus.values.firstWhere(
          (s) => s.name == json['status'],
          orElse: () => MutationSyncStatus.pending,
        ),
        lastErrorMessage: json['last_error_message'] as String?,
      );
}

/// Storage interface for durable mutation persistence across app lifecycles.
abstract class JournalStorage {
  String? readJournalSync();
  void writeJournalSync(String data);
  void clearJournalSync();
}

/// Durable, atomic file storage using atomic rename to prevent corruption on sudden kills.
class FileJournalStorage implements JournalStorage {
  final File file;

  FileJournalStorage(this.file);

  @override
  String? readJournalSync() {
    try {
      if (file.existsSync()) {
        return file.readAsStringSync();
      }
    } catch (e) {
      debugPrint('FileJournalStorage read error: $e');
    }
    return null;
  }

  @override
  void writeJournalSync(String data) {
    try {
      final parentDir = file.parent;
      if (!parentDir.existsSync()) {
        parentDir.createSync(recursive: true);
      }
      final tmpFile = File('${file.path}.tmp');
      tmpFile.writeAsStringSync(data, flush: true);
      if (tmpFile.existsSync()) {
        tmpFile.renameSync(file.path);
      }
    } catch (e) {
      debugPrint('FileJournalStorage atomic write error: $e');
    }
  }

  @override
  void clearJournalSync() {
    try {
      if (file.existsSync()) {
        file.deleteSync();
      }
      final tmpFile = File('${file.path}.tmp');
      if (tmpFile.existsSync()) {
        tmpFile.deleteSync();
      }
    } catch (e) {
      debugPrint('FileJournalStorage clear error: $e');
    }
  }
}

/// Key provider interface for hardware keystore / secure storage key isolation (NEW-19).
abstract class JournalKeyProvider {
  Future<String?> readKey();
  Future<void> writeKey(String key);
  Future<void> deleteKey();
  String? readKeySync();
}

/// Keystore/SecureStorage-backed key provider storing journal encryption keys in
/// Android Keystore / iOS Keychain via FlutterSecureStorage.
class SecureStorageJournalKeyProvider implements JournalKeyProvider {
  static const String _storageKey = 'kucet_frs_journal_key_v1';
  final FlutterSecureStorage _storage;
  String? _cachedKey;

  SecureStorageJournalKeyProvider({FlutterSecureStorage? storage, String? initialKey})
      : _storage = storage ?? const FlutterSecureStorage(),
        _cachedKey = initialKey;

  static Future<SecureStorageJournalKeyProvider> create({FlutterSecureStorage? storage}) async {
    final provider = SecureStorageJournalKeyProvider(storage: storage);
    await provider.initialize();
    return provider;
  }

  Future<void> initialize() async {
    try {
      var key = await _storage.read(key: _storageKey);
      if (key == null || key.length < 32) {
        final existingJournal = OfflineSyncJournal.defaultJournalFile();
        if (existingJournal.existsSync() && existingJournal.lengthSync() > 0) {
          throw const SecureStorageUnavailableException(
            'Encrypted offline journal exists on disk without a matching Android Keystore / iOS Keychain key.',
          );
        }
        key = EncryptedFileJournalStorage.generateEphemeralSecureKey();
        await writeKey(key);
      }
      _cachedKey = key;
    } catch (e) {
      debugPrint('SecureStorageJournalKeyProvider.create secure storage access error: $e');
      throw SecureStorageUnavailableException(
        'Failed to initialize journal encryption key from Android Keystore / iOS Keychain: $e',
      );
    }
  }

  Future<bool> isKeyMissing() async {
    final key = await _storage.read(key: _storageKey);
    return key == null || key.length < 32;
  }

  @override
  String? readKeySync() => _cachedKey;

  @override
  Future<String?> readKey() async {
    if (_cachedKey != null && _cachedKey!.length >= 32) {
      return _cachedKey;
    }
    try {
      _cachedKey = await _storage.read(key: _storageKey);
      if (_cachedKey == null || _cachedKey!.length < 32) {
        throw const SecureStorageUnavailableException(
          'Encrypted journal key missing from hardware keystore. Refusing to generate temporary key to prevent unrecoverable data state.',
        );
      }
    } catch (e) {
      debugPrint('SecureStorageJournalKeyProvider readKey error: $e');
      if (e is SecureStorageUnavailableException) rethrow;
      throw SecureStorageUnavailableException('Secure storage read error: $e');
    }
    return _cachedKey;
  }

  @override
  Future<void> writeKey(String key) async {
    try {
      await _storage.write(key: _storageKey, value: key);
      if (await _storage.read(key: _storageKey) != key) {
        throw const SecureStorageUnavailableException('Journal key read-back verification failed.');
      }
      _cachedKey = key;
    } catch (e) {
      debugPrint('Secure storage writeKey error: $e');
      throw SecureStorageUnavailableException('Failed to persist journal key to hardware keystore: $e');
    }
  }

  @override
  Future<void> deleteKey() async {
    try {
      await _storage.delete(key: _storageKey);
      _cachedKey = null;
    } catch (e) {
      throw SecureStorageUnavailableException('Failed to delete journal key from hardware keystore: $e');
    }
  }
}

/// Authenticated, tamper-evident encrypted file storage using HMAC-SHA256 authenticated envelope.
/// Protects sensitive offline biometric mutation journals against local tampering or physical extraction.
class EncryptedFileJournalStorage implements JournalStorage {
  final File file;
  String secretKey;
  final File? keyFile;
  final JournalKeyProvider? keyProvider;

  static String generateEphemeralSecureKey() {
    final random = Random.secure();
    final bytes = Uint8List(32);
    for (int i = 0; i < 32; i++) {
      bytes[i] = random.nextInt(256);
    }
    return base64UrlEncode(bytes);
  }

  static String _resolveOrGeneratePersistentKey(
    File journalFile,
    File? customKeyFile,
    JournalKeyProvider? provider, {
    bool allowKeyFileFallback = false,
  }) {
    // 1. Prefer Hardware Keystore Key Provider if available (NEW-19)
    if (provider != null) {
      final existingFromProvider = provider.readKeySync();
      if (existingFromProvider != null && existingFromProvider.length >= 32) {
        return existingFromProvider;
      }
      if (journalFile.existsSync() && journalFile.lengthSync() > 0) {
        throw const SecureStorageUnavailableException(
          'Encrypted journal exists on disk but hardware keystore returned no key. Refusing to generate temporary key to prevent unrecoverable data state.',
        );
      }
      throw const SecureStorageUnavailableException(
        'Initialize and persist the journal key before opening encrypted storage.',
      );
    }

    // 2. Custom companion key file strictly when explicitly requested
    if (customKeyFile != null || allowKeyFileFallback) {
      final kFile = customKeyFile ?? File('${journalFile.path}.key');
      try {
        if (kFile.existsSync()) {
          final existing = kFile.readAsStringSync().trim();
          if (existing.isNotEmpty && existing.length >= 32) {
            return existing;
          }
        }
        final newKey = generateEphemeralSecureKey();
        final parentDir = kFile.parent;
        if (!parentDir.existsSync()) {
          parentDir.createSync(recursive: true);
        }
        kFile.writeAsStringSync(newKey, flush: true);
        return newKey;
      } catch (e) {
        debugPrint('Failed to resolve test harness custom key: $e');
      }
    }

    // 3. In-memory ephemeral key: Plaintext companion key files on disk are strictly eliminated by default
    return generateEphemeralSecureKey();
  }

  EncryptedFileJournalStorage(
    this.file, {
    String? secretKey,
    this.keyFile,
    this.keyProvider,
    bool allowKeyFileFallback = false,
  }) : secretKey = (secretKey != null && secretKey.isNotEmpty)
            ? secretKey
            : _resolveOrGeneratePersistentKey(
                file,
                keyFile,
                keyProvider,
                allowKeyFileFallback: allowKeyFileFallback || keyFile != null,
              );

  static final Uint8List _gcmMagic = Uint8List.fromList(utf8.encode('K2G2'));
  static final Uint8List _gcmAad = Uint8List.fromList(utf8.encode('K2_JOURNAL_AES256GCM_V2'));

  Uint8List _deriveAes256Key() {
    final keyBytes = utf8.encode(secretKey);
    return Uint8List.fromList(sha256.convert(keyBytes).bytes);
  }

  void _preserveBackupFile(String suffix, Uint8List rawBytes) {
    try {
      final backupFile = File('${file.path}.$suffix');
      if (!backupFile.existsSync()) {
        backupFile.writeAsBytesSync(rawBytes, flush: true);
      }
    } catch (e) {
      debugPrint('EncryptedFileJournalStorage: failed to write backup ${file.path}.$suffix: $e');
    }
  }

  String? _tryMigrateLegacyEnvelope(String raw, Uint8List rawBytes) {
    // Legacy format 1: "<64-hex HMAC-SHA256>:<base64 plaintext JSON>"
    final sepIdx = raw.indexOf(':');
    if (sepIdx == 64 && sepIdx + 1 < raw.length) {
      final hexMac = raw.substring(0, 64).toLowerCase();
      final payloadB64 = raw.substring(sepIdx + 1);
      final isHex = RegExp(r'^[0-9a-f]{64}$').hasMatch(hexMac);
      if (isHex) {
        final hmacAlgo = Hmac(sha256, utf8.encode(secretKey));
        final expectedMac = hmacAlgo.convert(utf8.encode(payloadB64)).toString().toLowerCase();
        if (hexMac != expectedMac) {
          _preserveBackupFile('corrupt.bak', rawBytes);
          throw const JournalStorageException(
            'Legacy offline journal HMAC verification failed; quarantined backup written.',
          );
        }
        final decodedPlaintext = utf8.decode(base64Decode(payloadB64));
        _preserveBackupFile('legacy.bak', rawBytes);
        writeJournalSync(decodedPlaintext);
        return decodedPlaintext;
      }
    }
    return null;
  }

  @override
  String? readJournalSync() {
    if (!file.existsSync()) return null;
    final bytes = file.readAsBytesSync();
    if (bytes.isEmpty) return null;
    final raw = utf8.decode(bytes, allowMalformed: true).trim();
    if (raw.isEmpty) return null;

    // 1. Check and migrate legacy authenticated journal format before failing (NEW-52)
    final migrated = _tryMigrateLegacyEnvelope(raw, bytes);
    if (migrated != null) {
      return migrated;
    }

    try {
      final packed = base64Decode(raw);
      // Format: magic (4) + nonce (12) + ciphertext + gcm_tag (16) => minimum 32 bytes
      if (packed.length < 32) {
        _preserveBackupFile('corrupt.bak', bytes);
        throw const JournalStorageException('Encrypted journal payload too short (< 32 bytes).');
      }

      for (int i = 0; i < 4; i++) {
        if (packed[i] != _gcmMagic[i]) {
          _preserveBackupFile('corrupt.bak', bytes);
          throw const JournalStorageException('Invalid AES-256-GCM journal header magic.');
        }
      }

      final nonce = Uint8List.sublistView(packed, 4, 16);
      final ciphertextAndTag = Uint8List.sublistView(packed, 16);

      final aesKey = _deriveAes256Key();
      final cipher = pc.GCMBlockCipher(pc.AESEngine());
      final params = pc.AEADParameters(pc.KeyParameter(aesKey), 128, nonce, _gcmAad);
      cipher.init(false, params);

      final plaintext = cipher.process(ciphertextAndTag);
      return utf8.decode(plaintext);
    } on JournalStorageException {
      rethrow;
    } catch (e) {
      _preserveBackupFile('corrupt.bak', bytes);
      throw JournalStorageException('AES-256-GCM read/authentication error: $e');
    }
  }

  @override
  void writeJournalSync(String data) {
    final parentDir = file.parent;
    if (!parentDir.existsSync()) {
      parentDir.createSync(recursive: true);
    }

    final plaintext = Uint8List.fromList(utf8.encode(data));
    final random = Random.secure();
    final nonce = Uint8List(12);
    for (int i = 0; i < 12; i++) {
      nonce[i] = random.nextInt(256);
    }

    final aesKey = _deriveAes256Key();
    final cipher = pc.GCMBlockCipher(pc.AESEngine());
    final params = pc.AEADParameters(pc.KeyParameter(aesKey), 128, nonce, _gcmAad);
    cipher.init(true, params);

    final ciphertextAndTag = cipher.process(plaintext);
    final packed = Uint8List(_gcmMagic.length + nonce.length + ciphertextAndTag.length);
    packed.setRange(0, _gcmMagic.length, _gcmMagic);
    packed.setRange(_gcmMagic.length, _gcmMagic.length + nonce.length, nonce);
    packed.setRange(_gcmMagic.length + nonce.length, packed.length, ciphertextAndTag);

    final encoded = base64Encode(packed);

    final tmpFile = File('${file.path}.tmp');
    tmpFile.writeAsStringSync(encoded, flush: true);
    if (!tmpFile.existsSync()) {
      throw const JournalStorageException('Temporary journal file missing after write.');
    }
    tmpFile.renameSync(file.path);
  }

  @override
  void clearJournalSync() {
    try {
      if (file.existsSync()) {
        file.deleteSync();
      }
      final tmpFile = File('${file.path}.tmp');
      if (tmpFile.existsSync()) {
        tmpFile.deleteSync();
      }
    } catch (e) {
      debugPrint('EncryptedFileJournalStorage clear error: $e');
    }
  }
}

/// Durable, bounded Offline Sync Operation Journal (Checklist Controls 20-N001 to 20-N016).
class OfflineSyncJournal extends ChangeNotifier {
  static const int maxQueueCapacity = 500; // Bounded storage (20-N005)
  static const int maxRetryAttempts = 5;

  static Directory _directory = Directory('.kucet_offline');

  static void useApplicationDirectory(Directory supportDirectory) {
    final dir = Directory('${supportDirectory.path}/.kucet_offline');
    final legacy = File('.kucet_offline/kucet_offline_journal.enc');
    final target = File('${dir.path}/kucet_offline_journal.enc');
    if (legacy.absolute.path != target.absolute.path && legacy.existsSync()) {
      if (target.existsSync()) {
        throw const JournalStorageException('Two offline journals require recovery.');
      }
      dir.createSync(recursive: true);
      legacy.renameSync(target.path);
    }
    _directory = dir;
  }

  static File defaultJournalFile({String? filename}) {
    final name = filename ?? 'kucet_offline_journal.enc';
    return File('${_directory.path}/$name');
  }

  final Map<String, QueuedMutation> _queue = {};
  final JournalStorage? storage;
  DateTime? _lastSuccessfulSyncAt;
  String? _storageError;

  DateTime? get lastSuccessfulSyncAt => _lastSuccessfulSyncAt;
  int get queueLength => _queue.length;
  bool get isStorageAvailable => _storageError == null;
  String? get storageError => _storageError;

  int get pendingCount => _queue.values
      .where((m) =>
          m.status == MutationSyncStatus.pending ||
          m.status == MutationSyncStatus.failedRetryable)
      .length;

  int get syncedCount =>
      _queue.values.where((m) => m.status == MutationSyncStatus.synced).length;

  OfflineSyncJournal({
    JournalStorage? storage,
    File? file,
    String? secretKey,
    File? keyFile,
    JournalKeyProvider? keyProvider,
  }) : storage = storage ??
            (file != null
                ? EncryptedFileJournalStorage(
                    file,
                    secretKey: secretKey,
                    keyFile: keyFile,
                    keyProvider: keyProvider,
                  )
                : null) {
    if (this.storage != null) {
      try {
        final raw = this.storage!.readJournalSync();
        if (raw != null && raw.trim().isNotEmpty) {
          try {
            deserialize(raw);
          } catch (e) {
            _storageError = 'CORRUPTED_PAYLOAD: $e';
            debugPrint('Failed to deserialize offline journal: $e');
          }
        }
      } catch (e) {
        _storageError = 'STORAGE_READ_FAILED: $e';
        debugPrint('OfflineSyncJournal storage read error: $e');
      }
    }
  }

  bool _persist() {
    if (storage != null) {
      if (_storageError != null) {
        debugPrint('[OfflineSyncJournal] Refusing to overwrite journal in error state: $_storageError');
        return false;
      }
      try {
        final data = serialize();
        storage!.writeJournalSync(data);
        return true;
      } catch (e) {
        _storageError = 'STORAGE_WRITE_FAILED: $e';
        debugPrint('Failed to persist offline journal: $e');
        return false;
      }
    }
    return true;
  }

  /// Enqueue an offline mutation bound to the active teacher account (20-N002, 20-N006).
  bool enqueueMutation(QueuedMutation mutation) {
    if (_storageError != null) {
      return false;
    }
    if (_queue.length >= maxQueueCapacity) {
      // Reject when queue capacity is reached to prevent unbounded memory growth
      return false;
    }
    _queue[mutation.id] = mutation;
    final persisted = _persist();
    if (!persisted) {
      _queue.remove(mutation.id);
      notifyListeners();
      return false;
    }
    notifyListeners();
    return true;
  }

  /// Retrieve mutations eligible for synchronization for the given account.
  List<QueuedMutation> getPendingMutationsForAccount(String currentAccountId) {
    return _queue.values
        .where((m) =>
            m.accountId == currentAccountId &&
            (m.status == MutationSyncStatus.pending ||
                m.status == MutationSyncStatus.failedRetryable))
        .toList();
  }

  List<QueuedMutation> getFailedMutationsForAccount(String accountId) => _queue.values
      .where((m) => m.accountId == accountId && m.status == MutationSyncStatus.failedTerminal)
      .toList();

  /// Computes exponential backoff with jitter in milliseconds (20-N012).
  int calculateBackoffMs(int attemptCount, {int baseMs = 500, int maxMs = 30000}) {
    if (attemptCount <= 0) return 0;
    final exp = min(attemptCount, 6);
    final ceiling = min(baseMs * pow(2, exp).toInt(), maxMs);
    // Add 20% random jitter
    final randomJitter = Random().nextInt(max(1, (ceiling * 0.2).toInt()));
    return ceiling + randomJitter;
  }

  /// Mark mutation as successfully synced and update sync timestamp (20-N007, 20-N015).
  bool markSynced(String mutationId) {
    final mutation = _queue[mutationId];
    if (mutation != null) {
      final previous = mutation.status;
      mutation.status = MutationSyncStatus.synced;
      if (!_persist()) {
        mutation.status = previous;
        notifyListeners();
        return false;
      }
      _lastSuccessfulSyncAt = DateTime.now();
      notifyListeners();
      return true;
    }
    return false;
  }

  /// Mark mutation as failed with error details (20-N005, 20-N012).
  void recordFailure(String mutationId, String errorMessage, {bool isTerminal = false}) {
    final mutation = _queue[mutationId];
    if (mutation != null) {
      mutation.attemptCount += 1;
      mutation.lastAttemptedAt = DateTime.now();
      mutation.lastErrorMessage = errorMessage;
      if (isTerminal || mutation.attemptCount >= maxRetryAttempts) {
        mutation.status = MutationSyncStatus.failedTerminal;
      } else {
        mutation.status = MutationSyncStatus.failedRetryable;
      }
      _persist();
      notifyListeners();
    }
  }

  /// Purges all local data and mutations on teacher logout (20-N016).
  void purgeOnLogout() {
    _queue.clear();
    _lastSuccessfulSyncAt = null;
    if (storage != null) {
      storage!.clearJournalSync();
    }
    notifyListeners();
  }

  /// Export queue state to JSON string for persistent disk storage.
  String serialize() {
    final list = _queue.values.map((m) => m.toJson()).toList();
    return jsonEncode(list);
  }

  /// Restore queue state from persisted JSON string.
  void deserialize(String jsonStr) {
    _queue.clear();
    final list = jsonDecode(jsonStr) as List<dynamic>;
    for (final item in list) {
      final mutation = QueuedMutation.fromJson(item as Map<String, dynamic>);
      _queue[mutation.id] = mutation;
    }
    notifyListeners();
  }
}
