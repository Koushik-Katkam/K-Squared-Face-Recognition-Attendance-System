import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Thrown when persistent hardware secure storage / Android Keystore is inaccessible.
class SecureStorageUnavailableException implements Exception {
  final String message;
  const SecureStorageUnavailableException([
    this.message = 'Persistent hardware secure storage is unavailable or keystore access failed.',
  ]);
  @override
  String toString() => 'SecureStorageUnavailableException: $message';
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
  void writeKeySync(String key);
  void deleteKeySync();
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
    final s = storage ?? const FlutterSecureStorage();
    try {
      var key = await s.read(key: _storageKey);
      if (key == null || key.length < 32) {
        key = EncryptedFileJournalStorage.generateEphemeralSecureKey();
        await s.write(key: _storageKey, value: key);
      }
      return SecureStorageJournalKeyProvider(storage: s, initialKey: key);
    } catch (e) {
      debugPrint('SecureStorageJournalKeyProvider.create secure storage access error: $e');
      throw SecureStorageUnavailableException(
        'Failed to initialize journal encryption key from Android Keystore / iOS Keychain: $e',
      );
    }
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
  void writeKeySync(String key) {
    _cachedKey = key;
    try {
      _storage.write(key: _storageKey, value: key).catchError((e) {
        debugPrint('Secure storage writeKeySync error: $e');
      });
    } catch (e) {
      debugPrint('Secure storage writeKeySync synchronous error: $e');
    }
  }

  @override
  Future<void> writeKey(String key) async {
    _cachedKey = key;
    try {
      await _storage.write(key: _storageKey, value: key);
    } catch (e) {
      debugPrint('Secure storage writeKey error: $e');
      throw SecureStorageUnavailableException('Failed to persist journal key to hardware keystore: $e');
    }
  }

  @override
  void deleteKeySync() {
    _cachedKey = null;
    try {
      _storage.delete(key: _storageKey).catchError((e) {
        debugPrint('Secure storage deleteKeySync error: $e');
      });
    } catch (e) {
      debugPrint('Secure storage deleteKeySync synchronous error: $e');
    }
  }

  @override
  Future<void> deleteKey() async {
    _cachedKey = null;
    try {
      await _storage.delete(key: _storageKey);
    } catch (e) {
      debugPrint('Secure storage deleteKey error: $e');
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
      final newKey = generateEphemeralSecureKey();
      provider.writeKeySync(newKey);
      return newKey;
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

  List<int> _deriveKeyStream(List<int> nonce, int length) {
    final keyBytes = utf8.encode(secretKey);
    final keyDigest = sha256.convert(keyBytes).bytes;
    final hmac = Hmac(sha256, keyDigest);
    final subKey = hmac.convert(nonce).bytes;

    final stream = <int>[];
    int counter = 0;
    while (stream.length < length) {
      final counterBytes = Uint8List(4)..buffer.asByteData().setUint32(0, counter);
      final block = sha256.convert([...subKey, ...counterBytes]).bytes;
      stream.addAll(block);
      counter++;
    }
    return stream.sublist(0, length);
  }

  @override
  String? readJournalSync() {
    try {
      if (!file.existsSync()) return null;
      final bytes = file.readAsBytesSync();
      if (bytes.isEmpty) return null;
      final raw = utf8.decode(bytes, allowMalformed: true).trim();
      if (raw.isEmpty) return null;

      final packed = base64Decode(raw);
      if (packed.length < 48) {
        debugPrint('EncryptedFileJournalStorage: payload too short');
        return null;
      }

      final nonce = packed.sublist(0, 16);
      final expectedHmac = packed.sublist(16, 48);
      final ciphertext = packed.sublist(48);

      final keyBytes = utf8.encode(secretKey);
      final keyDigest = sha256.convert(keyBytes).bytes;
      final actualHmac = Hmac(sha256, keyDigest).convert([...nonce, ...ciphertext]).bytes;

      var diff = 0;
      for (int i = 0; i < 32; i++) {
        diff |= (expectedHmac[i] ^ actualHmac[i]);
      }
      if (diff != 0) {
        debugPrint('EncryptedFileJournalStorage: HMAC verification failed (tampered data)');
        return null;
      }

      final keystream = _deriveKeyStream(nonce, ciphertext.length);
      final plaintext = Uint8List(ciphertext.length);
      for (int i = 0; i < ciphertext.length; i++) {
        plaintext[i] = ciphertext[i] ^ keystream[i];
      }
      return utf8.decode(plaintext);
    } catch (e) {
      debugPrint('EncryptedFileJournalStorage read error: $e');
      return null;
    }
  }

  @override
  void writeJournalSync(String data) {
    try {
      final parentDir = file.parent;
      if (!parentDir.existsSync()) {
        parentDir.createSync(recursive: true);
      }

      final plaintext = utf8.encode(data);
      final random = Random.secure();
      final nonce = Uint8List(16);
      for (int i = 0; i < 16; i++) {
        nonce[i] = random.nextInt(256);
      }

      final keystream = _deriveKeyStream(nonce, plaintext.length);
      final ciphertext = Uint8List(plaintext.length);
      for (int i = 0; i < plaintext.length; i++) {
        ciphertext[i] = plaintext[i] ^ keystream[i];
      }

      final keyBytes = utf8.encode(secretKey);
      final keyDigest = sha256.convert(keyBytes).bytes;
      final hmac = Hmac(sha256, keyDigest).convert([...nonce, ...ciphertext]).bytes;

      final packed = <int>[...nonce, ...hmac, ...ciphertext];
      final encoded = base64Encode(packed);

      final tmpFile = File('${file.path}.tmp');
      tmpFile.writeAsStringSync(encoded, flush: true);
      if (tmpFile.existsSync()) {
        tmpFile.renameSync(file.path);
      }
    } catch (e) {
      debugPrint('EncryptedFileJournalStorage atomic write error: $e');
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
      debugPrint('EncryptedFileJournalStorage clear error: $e');
    }
  }
}

/// Durable, bounded Offline Sync Operation Journal (Checklist Controls 20-N001 to 20-N016).
class OfflineSyncJournal extends ChangeNotifier {
  static const int maxQueueCapacity = 500; // Bounded storage (20-N005)
  static const int maxRetryAttempts = 5;

  static File defaultJournalFile({String? filename}) {
    final name = filename ?? 'kucet_offline_journal.enc';
    final directory = Directory('.kucet_offline');
    return File('${directory.path}/$name');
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

  void _persist() {
    if (storage != null) {
      if (_storageError != null) {
        debugPrint('[OfflineSyncJournal] Refusing to overwrite journal in error state: $_storageError');
        return;
      }
      try {
        final data = serialize();
        storage!.writeJournalSync(data);
      } catch (e) {
        debugPrint('Failed to persist offline journal: $e');
      }
    }
  }

  /// Enqueue an offline mutation bound to the active teacher account (20-N002, 20-N006).
  bool enqueueMutation(QueuedMutation mutation) {
    if (_queue.length >= maxQueueCapacity) {
      // Reject when queue capacity is reached to prevent unbounded memory growth
      return false;
    }
    _queue[mutation.id] = mutation;
    _persist();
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
  void markSynced(String mutationId) {
    final mutation = _queue[mutationId];
    if (mutation != null) {
      mutation.status = MutationSyncStatus.synced;
      _lastSuccessfulSyncAt = DateTime.now();
      _persist();
      notifyListeners();
    }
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
