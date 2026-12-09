import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_sqlcipher/sqflite.dart';
import '../utils/kucet_roll_parser.dart';

/// Thrown when an encrypted local biometric database exists without its Android Keystore key.
class BiometricKeyLostException implements Exception {
  final String message;
  const BiometricKeyLostException([
    this.message =
        'Device encryption key for offline biometric database is unavailable. Re-authenticate and wipe stale encrypted cache to re-sync.',
  ]);
  @override
  String toString() => 'BiometricKeyLostException: $message';
}

/// Thrown when failing to persist or verify an encryption key in the hardware keystore.
class BiometricKeyPersistenceException implements Exception {
  final String message;
  const BiometricKeyPersistenceException([
    this.message = 'Failed to persist SQLCipher database encryption key to Android Keystore / iOS Keychain.',
  ]);
  @override
  String toString() => 'BiometricKeyPersistenceException: $message';
}

/// Abstract key provider so biometric database key management can be verified cleanly in tests.
abstract class BiometricDbKeyProvider {
  Future<String?> readKey();
  Future<void> writeKey(String key);
  Future<void> deleteKey();
}

/// Default device key provider backed by Android Keystore / iOS Keychain via FlutterSecureStorage.
class SecureStorageDbKeyProvider implements BiometricDbKeyProvider {
  static const String _storageKeyName = 'kucet_frs_sqlcipher_db_key_v1';
  final FlutterSecureStorage _storage;

  const SecureStorageDbKeyProvider([FlutterSecureStorage? storage])
      : _storage = storage ?? const FlutterSecureStorage();

  @override
  Future<String?> readKey() async {
    try {
      return await _storage.read(key: _storageKeyName);
    } catch (e) {
      throw BiometricKeyPersistenceException('Hardware keystore key read failed: $e');
    }
  }

  @override
  Future<void> writeKey(String key) async {
    try {
      await _storage.write(key: _storageKeyName, value: key);
      final verified = await _storage.read(key: _storageKeyName);
      if (verified != key) {
        throw StateError('Keystore verification mismatch: read back key did not match written key.');
      }
    } catch (e) {
      debugPrint('SecureStorageDbKeyProvider write error: $e');
      throw BiometricKeyPersistenceException('Hardware keystore key persistence failed: $e');
    }
  }

  @override
  Future<void> deleteKey() async {
    try {
      await _storage.delete(key: _storageKeyName);
    } catch (e) {
      debugPrint('SecureStorageDbKeyProvider delete error: $e');
      throw BiometricKeyPersistenceException('Hardware keystore key deletion failed: $e');
    }
  }
}

/// Local SQLCipher-encrypted Database & Vector Matcher Service for K² FRS Mobile.
/// Protects cached student portraits and facial embeddings with an Android Keystore-backed key.
class LocalDatabaseService {
  static final LocalDatabaseService _instance = LocalDatabaseService._internal();
  factory LocalDatabaseService() => _instance;
  LocalDatabaseService._internal();

  static const int _schemaVersion = 12;
  static const String globalStrangerScope = '__GLOBAL_STRANGER__';
  static const String _dbFileName = 'kucet_frs_offline.db';
  static final List<int> _sqlitePlaintextMagic = utf8.encode('SQLite format 3\x00');

  BiometricDbKeyProvider _keyProvider = const SecureStorageDbKeyProvider();
  Database? _db;
  bool _isInitialized = false;
  String? _activeAccountId;
  int _standaloneRevision = 0;

  int get standaloneRevision => _standaloneRevision;

  @visibleForTesting
  void configureKeyProviderForTest(BiometricDbKeyProvider provider) {
    _keyProvider = provider;
  }

  Database get db {
    if (_db == null) {
      throw StateError('LocalDatabaseService is not initialized. Call init() first.');
    }
    return _db!;
  }

  bool get isInitialized => _isInitialized;
  String? get activeAccountId => _activeAccountId;

  /// Checks whether the given database file starts with the unencrypted SQLite 3 header.
  static bool isPlaintextSqliteFile(File file) {
    if (!file.existsSync()) return false;
    final len = file.lengthSync();
    if (len < _sqlitePlaintextMagic.length) return false;
    final raf = file.openSync(mode: FileMode.read);
    try {
      final header = raf.readSync(_sqlitePlaintextMagic.length);
      if (header.length < _sqlitePlaintextMagic.length) return false;
      for (int i = 0; i < _sqlitePlaintextMagic.length; i++) {
        if (header[i] != _sqlitePlaintextMagic[i]) return false;
      }
      return true;
    } finally {
      raf.closeSync();
    }
  }

  /// Generates a cryptographically secure 256-bit base64url key using Random.secure().
  static String generateSecurePassphrase() {
    final rng = Random.secure();
    final bytes = Uint8List(32);
    for (int i = 0; i < bytes.length; i++) {
      bytes[i] = rng.nextInt(256);
    }
    return base64UrlEncode(bytes);
  }

  Future<String> _resolveOrProvisionDbKey(File dbFile) async {
    final existingKey = await _keyProvider.readKey();
    final fileExists = dbFile.existsSync();
    final isPlaintext = fileExists && isPlaintextSqliteFile(dbFile);

    if (fileExists && !isPlaintext && (existingKey == null || existingKey.isEmpty)) {
      // Encrypted SQLCipher file exists on disk, but Android Keystore key was lost/cleared.
      // Fail closed cleanly rather than falling back to plaintext or silently deleting data.
      throw const BiometricKeyLostException();
    }

    if (existingKey != null && existingKey.isNotEmpty) {
      return existingKey;
    }

    final freshKey = generateSecurePassphrase();
    await _keyProvider.writeKey(freshKey);
    return freshKey;
  }

  /// Migrates an unencrypted legacy v1-v3 SQLite file into an encrypted SQLCipher v4 copy,
  /// verifies row counts before swapping, and removes the plaintext copy only after confirmation.
  Future<void> _migratePlaintextDatabaseIfNeeded(String path, String dbKey) async {
    final sourceFile = File(path);
    if (!isPlaintextSqliteFile(sourceFile)) {
      return;
    }

    debugPrint('[LocalDatabaseService] Legacy plaintext SQLite detected. Starting verified SQLCipher migration.');
    final stagingEncryptedPath = '$path.enc.tmp';
    final backupPlaintextPath = '$path.plaintext.bak';

    final stagingFile = File(stagingEncryptedPath);
    if (stagingFile.existsSync()) {
      await stagingFile.delete();
    }

    final legacyDb = await openDatabase(path, readOnly: true);
    List<Map<String, Object?>> packs = const [];
    try {
      packs = await legacyDb.query('class_packs');
    } finally {
      await legacyDb.close();
    }

    final encryptedDb = await openDatabase(
      stagingEncryptedPath,
      password: dbKey,
      version: _schemaVersion,
      onCreate: (db, version) async => _createTables(db),
      onUpgrade: (db, oldVersion, newVersion) async {
        await _createTables(db);
        if (oldVersion < 12) {
          await db.execute(
            "DELETE FROM standalone_sync_outbox WHERE payload_json NOT LIKE '%explicit_photo_upload%' AND action = 'UPSERT'",
          );
          await db.delete('sync_metadata', where: 'meta_key = ?', whereArgs: ['last_pull_cursor']);
        }
      },
    );
    try {
      await encryptedDb.transaction((txn) async {
        for (final row in packs) {
          final mutable = Map<String, Object?>.from(row);
          mutable['is_downloaded'] = 0;
          mutable['downloaded_at'] = null;
          await txn.insert('class_packs', mutable);
        }
      });

      final migratedPacks = Sqflite.firstIntValue(await encryptedDb.rawQuery('SELECT COUNT(*) FROM class_packs')) ?? 0;
      if (migratedPacks != packs.length) {
        throw StateError('SQLCipher migration count mismatch; preserving original file without removal.');
      }
    } catch (e) {
      await encryptedDb.close();
      if (stagingFile.existsSync()) {
        await stagingFile.delete();
      }
      rethrow;
    }
    await encryptedDb.close();

    // Atomic backup -> replace -> verify -> purge legacy plaintext
    final backupFile = File(backupPlaintextPath);
    if (backupFile.existsSync()) {
      await backupFile.delete();
    }
    await sourceFile.rename(backupPlaintextPath);
    await stagingFile.rename(path);

    if (isPlaintextSqliteFile(File(path))) {
      throw StateError('Migrated database still exhibits plaintext header; aborting cleanup.');
    }

    if (backupFile.existsSync()) {
      await backupFile.delete();
    }
    debugPrint('[LocalDatabaseService] SQLCipher migration verified (class packs require a fresh signed download).');
  }

  /// Explicit user-triggered recovery if Android Keystore key was invalidated.
  Future<void> wipeUnrecoverableDatabase() async {
    if (_db != null) {
      await _db!.close();
      _db = null;
    }
    _isInitialized = false;
    final dbPath = await getDatabasesPath();
    final dbFile = File(p.join(dbPath, _dbFileName));
    if (dbFile.existsSync()) {
      await dbFile.delete();
    }
    await _keyProvider.deleteKey();
  }

  Future<void> bindAccount(String accountId) async {
    if (accountId.trim().isEmpty) throw StateError('Missing authenticated account');
    if (_activeAccountId != null && _activeAccountId != accountId) {
      await clearAllBiometricCache();
    }
    _activeAccountId = accountId;
  }

  Future<void> init({String? accountId}) async {
    if (accountId != null) await bindAccount(accountId);

    if (_isInitialized) return;

    final dbPath = await getDatabasesPath();
    final path = p.join(dbPath, _dbFileName);
    final dbFile = File(path);
    final dbKey = await _resolveOrProvisionDbKey(dbFile);

    await _migratePlaintextDatabaseIfNeeded(path, dbKey);

    _db = await openDatabase(
      path,
      password: dbKey,
      version: _schemaVersion,
      onCreate: (db, version) async {
        await _createTables(db);
      },
      onUpgrade: (db, oldVersion, newVersion) async {
        if (oldVersion < 6) {
          // Older template rows have no authenticated offering of origin.
          await db.execute('DROP TABLE IF EXISTS student_embeddings');
          await db.execute('DROP TABLE IF EXISTS enrolled_students');
          await db.execute('DROP TABLE IF EXISTS class_packs');
        }
        await _createTables(db);
        if (oldVersion < 12) {
          await db.execute(
            "DELETE FROM standalone_sync_outbox WHERE payload_json NOT LIKE '%explicit_photo_upload%' AND action = 'UPSERT'",
          );
          await db.delete('sync_metadata', where: 'meta_key = ?', whereArgs: ['last_pull_cursor']);
        }
      },
    );

    _isInitialized = true;
    debugPrint('[LocalDatabaseService] SQLCipher encrypted database initialized.');
    await syncBootstrapBundleIfPresent(databaseOverride: _db);
  }

  Future<void> _createTables(Database db) async {
    await db.execute('CREATE TABLE IF NOT EXISTS capture_drafts (owner_id TEXT PRIMARY KEY, document TEXT NOT NULL)');
    await db.execute('CREATE TABLE IF NOT EXISTS capture_draft_frames '
        '(owner_id TEXT NOT NULL, frame_id TEXT NOT NULL, image BLOB NOT NULL, PRIMARY KEY (owner_id, frame_id))');
    await db.execute('''
      CREATE TABLE IF NOT EXISTS class_packs (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        department TEXT NOT NULL,
        academic_year TEXT NOT NULL,
        section TEXT NOT NULL,
        subject_code TEXT NOT NULL,
        subject_name TEXT NOT NULL,
        enrolled_student_count INTEGER NOT NULL,
        embeddings_count INTEGER NOT NULL,
        size_bytes INTEGER NOT NULL,
        is_downloaded INTEGER NOT NULL DEFAULT 0,
        downloaded_at TEXT,
        expires_at TEXT,
        faculty_id TEXT,
        model_artifact_id TEXT,
        embedding_namespace TEXT,
        consent_version TEXT,
        owner_account_id TEXT
      )
    ''');

    await db.execute('''
      CREATE TABLE IF NOT EXISTS enrolled_students (
        student_id TEXT NOT NULL,
        pack_id TEXT NOT NULL,
        roll_number TEXT NOT NULL,
        full_name TEXT NOT NULL,
        department TEXT NOT NULL,
        academic_year TEXT NOT NULL,
        section TEXT NOT NULL,
        portrait_base64 TEXT,
        is_active INTEGER NOT NULL DEFAULT 1,
        owner_account_id TEXT NOT NULL,
        PRIMARY KEY (pack_id, student_id)
      )
    ''');

    await db.execute('''
      CREATE TABLE IF NOT EXISTS student_embeddings (
        pack_id TEXT NOT NULL,
        student_id TEXT NOT NULL,
        namespace TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        vector_json TEXT NOT NULL,
        PRIMARY KEY (pack_id, student_id, namespace),
        FOREIGN KEY (pack_id, student_id) REFERENCES enrolled_students (pack_id, student_id) ON DELETE CASCADE
      )
    ''');

    await db.execute('CREATE INDEX IF NOT EXISTS idx_emb_ns ON student_embeddings (namespace)');
    await db.execute('CREATE INDEX IF NOT EXISTS idx_emb_student ON student_embeddings (student_id)');

    // Standalone on-device gallery tables (for zero-server local enrollment & single-photo testing)
    await db.execute('''
      CREATE TABLE IF NOT EXISTS standalone_students (
        student_id TEXT PRIMARY KEY,
        roll_number TEXT NOT NULL UNIQUE,
        full_name TEXT NOT NULL,
        department TEXT NOT NULL DEFAULT 'ALL',
        academic_year TEXT NOT NULL DEFAULT '1',
        portrait_base64 TEXT,
        created_at TEXT NOT NULL
      )
    ''');

    await db.execute('''
      CREATE TABLE IF NOT EXISTS standalone_embeddings (
        student_id TEXT NOT NULL,
        namespace TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        vector_json TEXT NOT NULL,
        PRIMARY KEY (student_id, namespace),
        FOREIGN KEY (student_id) REFERENCES standalone_students (student_id) ON DELETE CASCADE
      )
    ''');

    await db.execute('CREATE INDEX IF NOT EXISTS idx_standalone_emb_ns ON standalone_embeddings (namespace)');

    // Multi-template continual prototype bank for on-device adaptive learning
    await db.execute('''
      CREATE TABLE IF NOT EXISTS standalone_template_bank (
        template_id TEXT PRIMARY KEY,
        student_id TEXT NOT NULL,
        namespace TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        vector_json TEXT NOT NULL,
        source_kind TEXT NOT NULL DEFAULT 'ADAPTIVE',
        quality_score REAL NOT NULL DEFAULT 0.0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (student_id) REFERENCES standalone_students (student_id) ON DELETE CASCADE
      )
    ''');

    await db.execute('CREATE INDEX IF NOT EXISTS idx_tpl_ns ON standalone_template_bank (namespace, student_id)');

    // Hard-negative exclusions for non-DB strangers and rejected false student matches
    await db.execute('''
      CREATE TABLE IF NOT EXISTS standalone_negative_exclusions (
        exclusion_id TEXT PRIMARY KEY,
        student_id TEXT NOT NULL,
        namespace TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        vector_json TEXT NOT NULL,
        label TEXT,
        created_at TEXT NOT NULL
      )
    ''');

    await db.execute('CREATE INDEX IF NOT EXISTS idx_neg_excl_ns ON standalone_negative_exclusions (namespace, student_id)');

    // Encrypted outbox & cursor tables for automatic bidirectional E2EE sync
    await db.execute('''
      CREATE TABLE IF NOT EXISTS standalone_sync_outbox (
        op_id TEXT PRIMARY KEY,
        entity_type TEXT NOT NULL,
        student_id TEXT NOT NULL,
        roll_number TEXT NOT NULL,
        action TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
      )
    ''');
    await db.execute('CREATE INDEX IF NOT EXISTS idx_outbox_updated ON standalone_sync_outbox (updated_at)');

    await db.execute('''
      CREATE TABLE IF NOT EXISTS standalone_sync_rejected_ops (
        op_id TEXT PRIMARY KEY,
        student_id TEXT NOT NULL,
        roll_number TEXT NOT NULL,
        action TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        error_message TEXT NOT NULL,
        rejected_at TEXT NOT NULL
      )
    ''');

    await db.execute('''
      CREATE TABLE IF NOT EXISTS sync_metadata (
        meta_key TEXT PRIMARY KEY,
        meta_value TEXT NOT NULL
      )
    ''');
  }

  /// Clears cached student portraits and templates on logout / consent purge / account switch.
  Future<void> clearAllBiometricCache() async {
    _activeAccountId = null;
    if (_db == null) return;
    await _db!.transaction((txn) async {
      await txn.delete('student_embeddings');
      await txn.delete('enrolled_students');
      await txn.delete('class_packs');
    });
  }

  /// Purges cached biometric vectors & portrait for a single student upon DPDP consent withdrawal.
  Future<void> purgeStudentBiometrics(String studentId) async {
    if (_db == null) return;
    await _db!.transaction((txn) async {
      await txn.delete('student_embeddings', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.update(
        'enrolled_students',
        {'portrait_base64': '', 'is_active': 0},
        where: 'student_id = ?',
        whereArgs: [studentId],
      );
    });
  }



  /// Installs or updates a class database pack into encrypted SQLCipher storage.
  Future<void> installPackFromJson(Map<String, dynamic> packData) async {
    final database = db;
    final packId = packData['pack_id'] as String;
    final owner = _activeAccountId;
    if (owner == null || owner != packData['faculty_id'] || packId != packData['offering_id']) {
      throw StateError('Class pack does not belong to the authenticated account or offering.');
    }
    final students = packData['students'] as List<dynamic>? ?? [];

    await database.transaction((txn) async {
      if (_activeAccountId != owner) throw StateError('Account changed during class pack installation.');
      await txn.delete('student_embeddings', where: 'pack_id = ?', whereArgs: [packId]);
      await txn.delete('enrolled_students', where: 'pack_id = ?', whereArgs: [packId]);
      await txn.insert(
        'class_packs',
        {
          'id': packId,
          'title': packData['title'] ?? 'B.Tech CSE — First Year',
          'department': packData['department'] ?? 'CSE',
          'academic_year': packData['academic_year'] ?? 'First Year',
          'section': packData['section'] ?? 'Section A',
          'subject_code': packData['subject_code'] ?? 'CS101',
          'subject_name': packData['subject_name'] ?? 'Programming & Problem Solving',
          'enrolled_student_count': students.length,
          'embeddings_count': packData['embeddings_count'] ?? 0,
          'size_bytes': packData['size_bytes'] ?? utf8.encode(jsonEncode(packData)).length,
          'is_downloaded': 1,
          'downloaded_at': DateTime.now().toIso8601String(),
          'expires_at': packData['expires_at'],
          'faculty_id': packData['faculty_id'],
          'model_artifact_id': packData['model_artifact_id'],
          'embedding_namespace': packData['embedding_namespace'],
          'consent_version': packData['consent_version'],
          'owner_account_id': owner,
        },
        conflictAlgorithm: ConflictAlgorithm.replace,
      );

      for (final s in students) {
        final studentMap = s as Map<String, dynamic>;
        final sid = studentMap['student_id'] as String;
        final roll = studentMap['roll_number'] as String;
        final name = studentMap['full_name'] as String;
        final dept = studentMap['department'] as String? ?? 'CSE';
        final yr = studentMap['academic_year'] as String? ?? 'First Year';
        final sec = studentMap['section'] as String? ?? 'Section A';
        // Avoid storing unnecessary raw portrait base64 blobs on disk if absent
        final portrait = studentMap['portrait_base64'] as String? ?? '';

        await txn.insert(
          'enrolled_students',
          {
            'student_id': sid,
            'pack_id': packId,
            'roll_number': roll,
            'full_name': name,
            'department': dept,
            'academic_year': yr,
            'section': sec,
            'portrait_base64': portrait,
            'is_active': 1,
            'owner_account_id': owner,
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );

        final embeddings = studentMap['embeddings'] as Map<String, dynamic>? ?? {};
        for (final entry in embeddings.entries) {
          final ns = entry.key;
          final embObj = entry.value;
          List<dynamic> vector = [];
          int dim = 128;

          if (embObj is Map<String, dynamic>) {
            vector = embObj['vector'] as List<dynamic>? ?? [];
            dim = embObj['dimension'] as int? ?? vector.length;
          } else if (embObj is List) {
            vector = embObj;
            dim = vector.length;
          }

          if (vector.isNotEmpty) {
            await txn.insert(
              'student_embeddings',
              {
                'pack_id': packId,
                'student_id': sid,
                'namespace': ns,
                'dimension': dim,
                'vector_json': json.encode(vector),
              },
              conflictAlgorithm: ConflictAlgorithm.replace,
            );
          }
        }
      }
    });

    debugPrint('[LocalDatabaseService] Installed encrypted pack $packId (${students.length} records).');
  }

  /// Removes a downloaded class pack from the local database.
  Future<void> removePack(String packId, {String? expectedOwner}) async {
    final owner = expectedOwner ?? _activeAccountId;
    if (owner == null || owner != _activeAccountId) {
      throw StateError('The active account changed before the class pack could be removed.');
    }
    final database = db;
    await database.transaction((txn) async {
      final matching = await txn.query(
        'class_packs', columns: ['id'], where: 'id = ? AND owner_account_id = ?',
        whereArgs: [packId, owner], limit: 1,
      );
      if (matching.isEmpty) return;
      await txn.delete('student_embeddings', where: 'pack_id = ?', whereArgs: [packId]);
      await txn.delete('enrolled_students', where: 'pack_id = ?', whereArgs: [packId]);
      await txn.update(
        'class_packs',
        {
          'is_downloaded': 0,
          'downloaded_at': null,
        },
        where: 'id = ? AND owner_account_id = ?',
        whereArgs: [packId, owner],
      );
    });
  }

  /// Builds the expiry- and account-enforced query for cached student rosters (NEW-50).
  static Map<String, dynamic> buildEnrolledStudentsQuerySpec({
    String? activeAccountId,
    String? departmentCode,
    String? academicYear,
    String? packId,
  }) {
    final conditions = <String>[
      's.is_active = 1',
      'cp.is_downloaded = 1',
      "julianday(cp.expires_at) > julianday('now')",
      'cp.faculty_id = cp.owner_account_id',
    ];
    final args = <dynamic>[];

    conditions.addAll(['cp.owner_account_id = ?', 's.owner_account_id = ?']);
    args.addAll([activeAccountId, activeAccountId]);

    if (packId != null && packId.isNotEmpty) {
      conditions.add('s.pack_id = ?');
      args.add(packId);
    } else if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      conditions.add('s.academic_year = ?');
      args.add(academicYear);
    }

    if (departmentCode != null && departmentCode.isNotEmpty && departmentCode != 'ALL') {
      conditions.add('s.department = ?');
      args.add(departmentCode);
    }

    final sql = '''
      SELECT s.student_id, s.roll_number, s.full_name, s.department, s.academic_year, s.portrait_base64, cp.expires_at
      FROM enrolled_students s
      JOIN class_packs cp ON s.pack_id = cp.id
      WHERE ${conditions.join(' AND ')}
      ORDER BY s.roll_number ASC
    ''';
    return {'sql': sql, 'args': args};
  }

  /// Builds the expiry- and account-enforced query for on-device face matching (NEW-50).
  static Map<String, dynamic> buildVectorMatchQuerySpec({
    required String namespace,
    String? academicYear,
    required String? activeAccountId,
    required String packId,
  }) {
    final conditions = [
      'e.namespace = ?',
      'cp.embedding_namespace = e.namespace',
      's.is_active = 1',
      'cp.is_downloaded = 1',
      "julianday(cp.expires_at) > julianday('now')",
      'cp.owner_account_id = ?',
      'cp.faculty_id = cp.owner_account_id',
      's.owner_account_id = ?',
      's.pack_id = ?',
    ];
    final args = <dynamic>[namespace, activeAccountId, activeAccountId, packId];
    if (academicYear != null && academicYear != 'ALL') {
      conditions.add('s.academic_year = ?');
      args.add(academicYear);
    }
    final sql = '''
      SELECT e.student_id, e.vector_json, s.roll_number, s.full_name, s.department, s.portrait_base64, cp.expires_at
      FROM student_embeddings e
      JOIN enrolled_students s ON e.student_id = s.student_id AND e.pack_id = s.pack_id
      JOIN class_packs cp ON s.pack_id = cp.id
      WHERE ${conditions.join(' AND ')}
    ''';
    return {'sql': sql, 'args': args};
  }

  static bool _isRowFromUnexpiredPack(Map<String, dynamic> row, {DateTime? nowUtc}) {
    final rawExp = row['expires_at'] as String?;
    if (rawExp == null || rawExp.trim().isEmpty) return false;
    final exp = DateTime.tryParse(rawExp.trim());
    if (exp == null) return false;
    final now = nowUtc ?? DateTime.now().toUtc();
    return exp.toUtc().isAfter(now);
  }

  /// Retrieves enrolled students from local encrypted storage, enforcing pack expiry and account isolation.
  Future<List<Map<String, dynamic>>> getLocalEnrolledStudents({
    String? departmentCode,
    String? academicYear,
    String? packId,
    String? modelNamespace,
  }) async {
    final database = db;
    final spec = buildEnrolledStudentsQuerySpec(
      activeAccountId: _activeAccountId,
      departmentCode: departmentCode,
      academicYear: academicYear,
      packId: packId,
    );
    final rows = await database.rawQuery(spec['sql'] as String, spec['args'] as List<dynamic>);
    final now = DateTime.now().toUtc();

    return rows
        .where((r) => _isRowFromUnexpiredPack(r, nowUtc: now))
        .map((r) => {
              'student_id': r['student_id'],
              'roll_number': r['roll_number'],
              'full_name': r['full_name'],
              'department': r['department'],
              'academic_year': r['academic_year'],
              'portrait_base64': r['portrait_base64'],
              'portrait_url': null,
            })
        .toList();
  }

  /// Identifies the exact signed pack installation for a recognition run.
  Future<String> matchingLease(String packId, String namespace, String owner) async {
    final rows = await db.query(
      'class_packs',
      columns: ['downloaded_at'],
      where: "id = ? AND owner_account_id = ? AND faculty_id = ? AND embedding_namespace = ? "
          "AND is_downloaded = 1 AND julianday(expires_at) > julianday('now')",
      whereArgs: [packId, owner, owner, namespace],
    );
    if (_activeAccountId != owner || rows.isEmpty || rows.single['downloaded_at'] == null) {
      throw StateError('Download a current class pack for the selected account, offering and model.');
    }
    return rows.single['downloaded_at'] as String;
  }

  Future<List<Map<String, dynamic>>> loadMatchingGallery({
    required String namespace,
    required String packId,
    String? academicYear,
  }) async {
    final owner = _activeAccountId;
    if (owner == null || owner.isEmpty || packId.trim().isEmpty) {
      throw StateError('Sign in and select a course offering for offline recognition.');
    }
    final spec = buildVectorMatchQuerySpec(
      namespace: namespace, activeAccountId: owner, packId: packId, academicYear: academicYear,
    );
    final rows = await db.rawQuery(spec['sql'] as String, spec['args'] as List<dynamic>);
    if (_activeAccountId != owner) throw StateError('Offline recognition account changed.');
    return rows;
  }

  /// Performs vector search across templates from the selected offering.
  Future<Map<String, dynamic>?> matchVector({
    required List<double> queryVector,
    required String namespace,
    required String packId,
    String? academicYear,
    double matchThreshold = 0.380,
    double marginThreshold = 0.080,
  }) async {
    final rows = await loadMatchingGallery(namespace: namespace, packId: packId, academicYear: academicYear);
    if (rows.isEmpty) return null;

    double bestSim = -1.0;
    Map<String, dynamic>? bestMatch;
    double runnerUpSim = -1.0;

    for (final row in rows) {
      final vecList = (json.decode(row['vector_json'] as String) as List)
          .map((v) => (v as num).toDouble())
          .toList();

      final sim = computeCosineSimilarity(queryVector, vecList);

      if (sim > bestSim) {
        runnerUpSim = bestSim;
        bestSim = sim;
        bestMatch = row;
      } else if (sim > runnerUpSim) {
        runnerUpSim = sim;
      }
    }

    if (bestMatch == null) return null;

    final margin = (runnerUpSim > -1.0) ? (bestSim - runnerUpSim) : 1.0;
    final isMatch = bestSim >= matchThreshold && margin >= marginThreshold;
    final isAmbiguous = bestSim >= matchThreshold && margin < marginThreshold;

    String status = 'STRANGER';
    String badge = 'STRANGER';

    if (isMatch) {
      status = 'PRESENT';
      badge = 'MATCHED';
    } else if (isAmbiguous) {
      status = 'AMBIGUOUS_LOOKALIKE_CONFLICT';
      badge = 'AMBIGUOUS';
    }

    return {
      'attendance_granted': isMatch,
      'status': status,
      'badge_label': badge,
      'student_id': bestMatch['student_id'],
      'roll_number': bestMatch['roll_number'],
      'full_name': bestMatch['full_name'],
      'portrait_base64': bestMatch['portrait_base64'],
      'similarity_score': bestSim,
      'margin': margin,
      'runner_up_similarity': runnerUpSim,
    };
  }

  /// Calculates Angular Cosine Similarity between two L2-normalized vectors.
  static double computeCosineSimilarity(List<double> a, List<double> b) {
    if (a.length != b.length) return 0.0;
    double dot = 0.0;
    double normA = 0.0;
    double normB = 0.0;

    for (int i = 0; i < a.length; i++) {
      dot += a[i] * b[i];
      normA += a[i] * a[i];
      normB += b[i] * b[i];
    }

    if (normA == 0.0 || normB == 0.0) return 0.0;
    return dot / (sqrt(normA) * sqrt(normB));
  }

  // Restrict bootstrap ingestion strictly to app-private sandbox paths (never shared /sdcard storage).
  static const List<String> _bootstrapSyncPaths = [
    '/data/user/0/com.kucet.frs.frs_teacher_app/files/offline_gallery_sync.json',
    '/data/user/0/com.kucet.frs.frs_teacher_app/app_flutter/offline_gallery_sync.json',
  ];

  bool _isSyncingBootstrap = false;

  /// Ensures encrypted SQLCipher DB is open for standalone offline gallery operations,
  /// and automatically ingests + deletes any staged `offline_gallery_sync.json` bundle.
  Future<Database?> _ensureStandaloneDb() async {
    try {
      if (!_isInitialized) {
        await init();
      }
      if (_db != null && !_isSyncingBootstrap) {
        await syncBootstrapBundleIfPresent(databaseOverride: _db);
        await backfillOutboxIfNeeded(databaseOverride: _db);
      }
      return _db;
    } catch (e) {
      debugPrint('[LocalDatabaseService] Standalone DB unavailable: $e');
      return null;
    }
  }

  /// Returns true when the standalone encrypted database can be opened cleanly.
  Future<bool> hasStandaloneStorage() async => (await _ensureStandaloneDb()) != null;

  /// Imports a serialized offline gallery bundle into encrypted SQLCipher tables
  /// and removes plaintext staging files only after a non-empty commit.
  Future<int> syncBootstrapBundleIfPresent({
    Database? databaseOverride,
    List<String>? candidatePaths,
  }) async {
    if (_isSyncingBootstrap) return 0;
    _isSyncingBootstrap = true;
    try {
      final paths = candidatePaths ?? _bootstrapSyncPaths;
      for (final filePath in paths) {
        final file = File(filePath);
        if (!file.existsSync()) continue;
        try {
          final raw = await file.readAsString();
          if (raw.trim().isEmpty) continue;
          final decoded = jsonDecode(raw) as Map<String, dynamic>;
          final importedCount = await importStandaloneGalleryBundle(
            decoded,
            databaseOverride: databaseOverride,
          );
          if (importedCount <= 0) {
            debugPrint('[LocalDatabaseService] Rejected empty or invalid bootstrap bundle at $filePath; keeping file.');
            continue;
          }
          try {
            if (file.existsSync()) await file.delete();
          } catch (delErr) {
            debugPrint('[LocalDatabaseService] Could not remove staging file $filePath: $delErr');
          }
          debugPrint('[LocalDatabaseService] Imported $importedCount PostgreSQL students into SQLCipher from $filePath.');
          return importedCount;
        } catch (fileErr) {
          debugPrint('[LocalDatabaseService] Skipping malformed staging file $filePath: $fileErr');
          continue;
        }
      }
    } finally {
      _isSyncingBootstrap = false;
    }
    return 0;
  }

  /// Bulk-inserts students and their multi-model embeddings into encrypted SQLCipher storage.
  Future<int> importStandaloneGalleryBundle(
    Map<String, dynamic> bundle, {
    Database? databaseOverride,
  }) async {
    final students = bundle['students'] as List<dynamic>? ?? const [];
    if (students.isEmpty) return 0;

    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) {
      throw StateError('Encrypted local storage is unavailable on this platform.');
    }

    int count = 0;
    final nowIso = DateTime.now().toIso8601String();
    await database.transaction((txn) async {
      for (final rawStudent in students) {
        if (rawStudent is! Map<String, dynamic>) continue;
        final roll = (rawStudent['roll_number'] as String? ?? '').trim();
        final fullName = (rawStudent['full_name'] as String? ?? '').trim();
        if (roll.isEmpty || fullName.isEmpty) continue;

        final sid = (rawStudent['student_id'] as String? ?? '').trim().isNotEmpty
            ? (rawStudent['student_id'] as String).trim()
            : 'pg_$roll';
        final dept = (rawStudent['department'] as String? ?? 'ALL').trim();
        final year = (rawStudent['academic_year']?.toString() ?? 'ALL').trim();
        final portrait = rawStudent['portrait_base64'] as String?;

        // Reconcile any existing identity sharing this roll number before replacing
        // so embeddings, adaptive templates, and exclusion rules are never orphaned.
        final existingByRoll = await txn.query(
          'standalone_students',
          columns: ['student_id'],
          where: 'roll_number = ?',
          whereArgs: [roll],
          limit: 1,
        );
        if (existingByRoll.isNotEmpty) {
          final oldSid = existingByRoll.first['student_id'] as String;
          if (oldSid != sid) {
            await txn.rawUpdate(
              'UPDATE OR IGNORE standalone_embeddings SET student_id = ? WHERE student_id = ?',
              [sid, oldSid],
            );
            await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [oldSid]);
            await txn.rawUpdate(
              'UPDATE OR IGNORE standalone_template_bank SET student_id = ? WHERE student_id = ?',
              [sid, oldSid],
            );
            await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [oldSid]);
            await txn.rawUpdate(
              'UPDATE OR IGNORE standalone_negative_exclusions SET student_id = ? WHERE student_id = ?',
              [sid, oldSid],
            );
            await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [oldSid]);
            await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [oldSid]);
          }
        }

        await txn.insert(
          'standalone_students',
          {
            'student_id': sid,
            'roll_number': roll,
            'full_name': fullName,
            'department': dept.isEmpty ? 'ALL' : dept,
            'academic_year': year.isEmpty ? 'ALL' : year,
            'portrait_base64': portrait,
            'created_at': nowIso,
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );

        final embMap = rawStudent['embeddings'] as Map<String, dynamic>? ?? const {};
        for (final entry in embMap.entries) {
          final rawVec = entry.value;
          if (rawVec is! List || rawVec.isEmpty) continue;
          final vec = rawVec.map((v) => (v as num).toDouble()).toList();
          await txn.insert(
            'standalone_embeddings',
            {
              'student_id': sid,
              'namespace': entry.key,
              'dimension': vec.length,
              'vector_json': jsonEncode(vec),
            },
            conflictAlgorithm: ConflictAlgorithm.replace,
          );
        }
        count++;
      }
    });
    if (count > 0) _standaloneRevision++;
    return count;
  }

  /// Saves or updates a locally enrolled student and their multi-model embeddings in SQLCipher.
  Future<String> saveStandaloneIdentity({
    required String rollNumber,
    required String fullName,
    String department = 'ALL',
    String academicYear = '1',
    String? portraitBase64,
    required Map<String, List<double>> embeddingsByNamespace,
    bool replacePrimaryEmbeddings = false,
  }) async {
    final cleanRoll = rollNumber.trim().toUpperCase();
    final cleanName = fullName.trim();
    if (cleanRoll.isEmpty || cleanName.isEmpty) {
      throw ArgumentError('Roll number and full name are required.');
    }
    if (embeddingsByNamespace.isEmpty) {
      throw ArgumentError('At least one embedding vector is required.');
    }

    final database = await _ensureStandaloneDb();
    if (database == null) {
      throw StateError('Encrypted local storage is unavailable on this platform.');
    }

    final existing = await database.query(
      'standalone_students',
      columns: ['student_id', 'portrait_base64'],
      where: 'UPPER(TRIM(roll_number)) = ?',
      whereArgs: [cleanRoll],
      limit: 1,
    );
    final studentId = existing.isNotEmpty
        ? existing.first['student_id'] as String
        : 'local_${DateTime.now().microsecondsSinceEpoch}';
    final hadNoPortraitBefore = existing.isEmpty ||
        ((existing.first['portrait_base64'] as String?) ?? '').trim().isEmpty;
    final shouldReplacePrimary = replacePrimaryEmbeddings || hadNoPortraitBefore;
    final hasPortrait = portraitBase64 != null && portraitBase64.trim().isNotEmpty;

    final parsedRoll = KucetRollParser.parse(cleanRoll);
    final cleanDeptRaw = department.trim();
    final resolvedDept = (cleanDeptRaw.isEmpty || cleanDeptRaw.toUpperCase() == 'ALL')
        ? (parsedRoll?.departmentCode ?? 'ALL')
        : cleanDeptRaw;

    final cleanYearRaw = academicYear.trim();
    final resolvedYear = (cleanYearRaw.isEmpty || cleanYearRaw.toUpperCase() == 'ALL')
        ? (parsedRoll?.batchRange ?? 'ALL')
        : cleanYearRaw;

    await database.transaction((txn) async {
      final nowIso = DateTime.now().toUtc().toIso8601String();
      await txn.insert(
        'standalone_students',
        {
          'student_id': studentId,
          'roll_number': cleanRoll,
          'full_name': cleanName,
          'department': resolvedDept,
          'academic_year': resolvedYear,
          'portrait_base64': portraitBase64,
          'created_at': nowIso,
        },
        conflictAlgorithm: ConflictAlgorithm.replace,
      );

      if (shouldReplacePrimary) {
        await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [studentId]);
        await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [studentId]);
      }

      for (final entry in embeddingsByNamespace.entries) {
        final existingPrimary = await txn.query(
          'standalone_embeddings',
          columns: ['namespace'],
          where: 'student_id = ? AND namespace = ?',
          whereArgs: [studentId, entry.key],
          limit: 1,
        );
        if (existingPrimary.isEmpty || shouldReplacePrimary) {
          await txn.insert(
            'standalone_embeddings',
            {
              'student_id': studentId,
              'namespace': entry.key,
              'dimension': entry.value.length,
              'vector_json': jsonEncode(entry.value),
            },
            conflictAlgorithm: ConflictAlgorithm.replace,
          );
        } else {
          // Preserve existing primary template for this namespace and append new pose
          await txn.insert(
            'standalone_template_bank',
            {
              'template_id': '${studentId}_${entry.key}_${DateTime.now().microsecondsSinceEpoch}',
              'student_id': studentId,
              'namespace': entry.key,
              'dimension': entry.value.length,
              'vector_json': jsonEncode(entry.value),
              'source_kind': 'ENROLLED_POSE',
              'quality_score': 90.0,
              'created_at': nowIso,
            },
            conflictAlgorithm: ConflictAlgorithm.replace,
          );
        }
      }

      await _enqueueStudentUpsertTxn(
        txn,
        studentId: studentId,
        nowIso: nowIso,
        explicitPhotoUpload: hasPortrait,
      );
    });

    _standaloneRevision++;
    return studentId;
  }

  static String? _buildYearFilterClause(String column, String? academicYear, List<dynamic> args) {
    final yr = (academicYear ?? '').trim().toUpperCase();
    if (yr.isEmpty || yr == 'ALL') return null;
    if (yr == '1' || yr == '1ST' || yr == 'FIRST YEAR' || yr == '2026-2030') {
      return "($column = 'ALL' OR $column = '1' OR LOWER($column) LIKE '%first%' OR LOWER($column) LIKE '%1st%' OR $column LIKE '%2026-2030%' OR $column LIKE '%2030%')";
    }
    if (yr == '2' || yr == '2ND' || yr == 'SECOND YEAR' || yr == '2025-2029') {
      return "($column = 'ALL' OR $column = '2' OR LOWER($column) LIKE '%second%' OR LOWER($column) LIKE '%2nd%' OR $column LIKE '%2025-2029%' OR $column LIKE '%2029%')";
    }
    if (yr == '3' || yr == '3RD' || yr == 'THIRD YEAR' || yr == '2024-2028') {
      return "($column = 'ALL' OR $column = '3' OR $column LIKE '%2024-2028%' OR $column LIKE '%2028%' OR ((LOWER($column) LIKE '%3rd%' OR LOWER($column) LIKE '%third%') AND $column NOT LIKE '%2027%'))";
    }
    if (yr == '4' || yr == '4TH' || yr == 'FINAL YEAR' || yr == '2023-2027') {
      return "($column = 'ALL' OR $column = '4' OR LOWER($column) LIKE '%4th%' OR LOWER($column) LIKE '%fourth%' OR LOWER($column) LIKE '%final%' OR $column LIKE '%2023-2027%' OR $column LIKE '%2027%')";
    }
    args.add(academicYear!.trim());
    return "($column = ? OR $column = 'ALL')";
  }

  /// Returns locally enrolled standalone identities for offline recognition.
  Future<List<Map<String, dynamic>>> listStandaloneEnrolledStudents({
    String? department,
    String? academicYear,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null) return const [];

    final whereClauses = <String>[];
    final args = <dynamic>[];
    if (department != null && department.isNotEmpty && department != 'ALL') {
      whereClauses.add("(department = ? OR department = 'ALL')");
      args.add(department);
    }
    final yearClause = _buildYearFilterClause('academic_year', academicYear, args);
    if (yearClause != null) {
      whereClauses.add(yearClause);
    }

    return database.query(
      'standalone_students',
      where: whereClauses.isEmpty ? null : whereClauses.join(' AND '),
      whereArgs: args.isEmpty ? null : args,
      orderBy: 'roll_number ASC',
    );
  }

  /// Loads standalone student embeddings for the requested model namespace.
  Future<List<Map<String, dynamic>>> loadStandaloneEmbeddings({
    required String namespace,
    String? department,
    String? academicYear,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null) return const [];

    final whereClauses = <String>['se.namespace = ?'];
    final args = <dynamic>[namespace];
    if (department != null && department.isNotEmpty && department != 'ALL') {
      whereClauses.add("(ss.department = ? OR ss.department = 'ALL')");
      args.add(department);
    }
    final yearClause = _buildYearFilterClause('ss.academic_year', academicYear, args);
    if (yearClause != null) {
      whereClauses.add(yearClause);
    }

    return database.rawQuery(
      '''
      SELECT ss.student_id, ss.roll_number, ss.full_name, ss.department, ss.academic_year,
             ss.portrait_base64, se.namespace, se.dimension, se.vector_json
      FROM standalone_students ss
      JOIN standalone_embeddings se ON se.student_id = ss.student_id
      WHERE ${whereClauses.join(' AND ')}
      ORDER BY ss.roll_number ASC
      ''',
      args,
    );
  }

  /// Counts locally enrolled identities having an embedding in the given namespace.
  Future<int> countStandaloneEnrolledStudents({
    required String namespace,
    String? department,
    String? academicYear,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null) return 0;

    final whereClauses = <String>['se.namespace = ?'];
    final args = <dynamic>[namespace];
    if (department != null && department.isNotEmpty && department != 'ALL') {
      whereClauses.add("(ss.department = ? OR ss.department = 'ALL')");
      args.add(department);
    }
    if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      whereClauses.add("(ss.academic_year = ? OR ss.academic_year = 'ALL')");
      args.add(academicYear);
    }

    return Sqflite.firstIntValue(
          await database.rawQuery(
            '''
            SELECT COUNT(DISTINCT ss.student_id)
            FROM standalone_students ss
            JOIN standalone_embeddings se ON se.student_id = ss.student_id
            WHERE ${whereClauses.join(' AND ')}
            ''',
            args,
          ),
        ) ??
        0;
  }

  /// Loads all learned multi-template prototypes for the given namespace.
  Future<List<Map<String, dynamic>>> loadStandaloneAdaptiveTemplates({
    required String namespace,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null) return const [];
    return database.query(
      'standalone_template_bank',
      where: 'namespace = ?',
      whereArgs: [namespace],
      orderBy: 'quality_score DESC, created_at DESC',
    );
  }

  /// Evaluates whether a candidate vector adds genuine pose/lighting diversity (not a duplicate frame).
  static bool shouldAddAdaptiveTemplate(
    List<double> candidate,
    List<List<double>> existingVectors, {
    double maxRedundancyCosine = 0.94,
  }) {
    if (candidate.isEmpty) return false;
    for (final existing in existingVectors) {
      if (existing.length != candidate.length) continue;
      if (computeCosineSimilarity(candidate, existing) >= maxRedundancyCosine) {
        return false;
      }
    }
    return true;
  }

  /// Stores a newly verified high-confidence pose/lighting template into encrypted SQLCipher memory,
  /// ignoring redundant duplicates (`cos >= 0.94`) and capping at [maxTemplatesPerStudent].
  Future<bool> recordAdaptiveTemplate({
    required String studentId,
    required String namespace,
    required List<double> vector,
    required double qualityScore,
    String sourceKind = 'ADAPTIVE',
    int maxTemplatesPerStudent = 5,
    double maxRedundancyCosine = 0.94,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null || vector.isEmpty) return false;

    final primaryRows = await database.query(
      'standalone_embeddings',
      columns: ['vector_json'],
      where: 'student_id = ? AND namespace = ?',
      whereArgs: [studentId, namespace],
    );
    final bankRows = await database.query(
      'standalone_template_bank',
      columns: ['template_id', 'vector_json', 'quality_score', 'created_at'],
      where: 'student_id = ? AND namespace = ?',
      whereArgs: [studentId, namespace],
      orderBy: 'quality_score ASC, created_at ASC',
    );

    final existingVecs = <List<double>>[];
    for (final r in [...primaryRows, ...bankRows]) {
      try {
        existingVecs.add(
          (jsonDecode(r['vector_json'] as String) as List).map((v) => (v as num).toDouble()).toList(),
        );
      } catch (_) {}
    }

    if (!shouldAddAdaptiveTemplate(vector, existingVecs, maxRedundancyCosine: maxRedundancyCosine)) {
      return false;
    }

    await database.transaction((txn) async {
      final excessCount = bankRows.length - maxTemplatesPerStudent + 1;
      if (excessCount > 0) {
        for (int i = 0; i < excessCount && i < bankRows.length; i++) {
          final evictId = bankRows[i]['template_id'] as String;
          await txn.delete('standalone_template_bank', where: 'template_id = ?', whereArgs: [evictId]);
        }
      }
      await txn.insert(
        'standalone_template_bank',
        {
          'template_id': '${studentId}_${namespace}_${DateTime.now().microsecondsSinceEpoch}',
          'student_id': studentId,
          'namespace': namespace,
          'dimension': vector.length,
          'vector_json': jsonEncode(vector),
          'source_kind': sourceKind,
          'quality_score': qualityScore,
          'created_at': DateTime.now().toIso8601String(),
        },
        conflictAlgorithm: ConflictAlgorithm.replace,
      );
    });

    _standaloneRevision++;
    return true;
  }

  /// Returns counts of enrolled students and adaptively learned pose templates on device.
  Future<Map<String, int>> getStandaloneLearningStats({String? namespace}) async {
    final database = await _ensureStandaloneDb();
    if (database == null) {
      return const {'students': 0, 'learned_templates': 0};
    }
    final sCount = Sqflite.firstIntValue(
          await database.rawQuery('SELECT COUNT(*) FROM standalone_students'),
        ) ??
        0;
    final tCount = namespace == null
        ? (Sqflite.firstIntValue(
              await database.rawQuery('SELECT COUNT(*) FROM standalone_template_bank'),
            ) ??
            0)
        : (Sqflite.firstIntValue(
              await database.rawQuery(
                'SELECT COUNT(*) FROM standalone_template_bank WHERE namespace = ?',
                [namespace],
              ),
            ) ??
            0);
    final negCount = Sqflite.firstIntValue(
          await database.rawQuery('SELECT COUNT(*) FROM standalone_negative_exclusions'),
        ) ??
        0;
    return {'students': sCount, 'learned_templates': tCount, 'negative_exclusions': negCount};
  }

  /// Records a teacher-verified false match or non-DB stranger exclusion vector in SQLCipher.
  /// Prunes any colliding adaptive pose templates if correcting a specific student mismatch.
  /// Returns `true` when newly saved, `false` when already covered by an existing rule,
  /// and `null` when encrypted storage is unavailable.
  Future<bool?> recordNegativeExclusion({
    required String scopeStudentId,
    required String namespace,
    required List<double> vector,
    String? label,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null) return null;
    if (vector.isEmpty) return false;

    final existingRows = await database.query(
      'standalone_negative_exclusions',
      columns: ['vector_json'],
      where: 'student_id = ? AND namespace = ?',
      whereArgs: [scopeStudentId, namespace],
    );
    final existingVecs = <List<double>>[];
    for (final r in existingRows) {
      try {
        existingVecs.add(
          (jsonDecode(r['vector_json'] as String) as List).map((v) => (v as num).toDouble()).toList(),
        );
      } catch (_) {}
    }

    // Avoid saving duplicate near-identical negative clones (cos >= 0.96)
    final shouldInsert = shouldAddAdaptiveTemplate(vector, existingVecs, maxRedundancyCosine: 0.96);

    await database.transaction((txn) async {
      // Prune colliding adaptive templates on that mis-matched student so positive memory won't fight exclusion
      if (scopeStudentId != globalStrangerScope) {
        final bankRows = await txn.query(
          'standalone_template_bank',
          columns: ['template_id', 'vector_json', 'source_kind'],
          where: 'student_id = ? AND namespace = ?',
          whereArgs: [scopeStudentId, namespace],
        );
        for (final row in bankRows) {
          final kind = row['source_kind']?.toString() ?? '';
          if (kind == 'ADAPTIVE' || kind == 'TEACHER_RECORRECT') {
            try {
              final v = (jsonDecode(row['vector_json'] as String) as List).map((x) => (x as num).toDouble()).toList();
              if (computeCosineSimilarity(vector, v) >= 0.72) {
                await txn.delete('standalone_template_bank', where: 'template_id = ?', whereArgs: [row['template_id']]);
              }
            } catch (_) {}
          }
        }
      }

      if (shouldInsert) {
        await txn.insert(
          'standalone_negative_exclusions',
          {
            'exclusion_id': 'neg_${scopeStudentId}_${namespace}_${DateTime.now().microsecondsSinceEpoch}',
            'student_id': scopeStudentId,
            'namespace': namespace,
            'dimension': vector.length,
            'vector_json': jsonEncode(vector),
            'label': label,
            'created_at': DateTime.now().toIso8601String(),
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );
      }
    });

    _standaloneRevision++;
    return shouldInsert;
  }

  /// Loads negative exclusion vectors partitioned into global non-DB strangers and per-student rejections.
  Future<({List<List<double>> global, Map<String, List<List<double>>> perStudent})> loadNegativeExclusions({
    required String namespace,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null) {
      return (global: <List<double>>[], perStudent: <String, List<List<double>>>{});
    }

    final rows = await database.query(
      'standalone_negative_exclusions',
      columns: ['student_id', 'vector_json'],
      where: 'namespace = ?',
      whereArgs: [namespace],
    );

    final global = <List<double>>[];
    final perStudent = <String, List<List<double>>>{};
    for (final row in rows) {
      try {
        final sid = row['student_id'] as String;
        final vec = (jsonDecode(row['vector_json'] as String) as List).map((v) => (v as num).toDouble()).toList();
        if (sid == globalStrangerScope) {
          global.add(vec);
        } else {
          perStudent.putIfAbsent(sid, () => []).add(vec);
        }
      } catch (_) {}
    }
    return (global: global, perStudent: perStudent);
  }

  /// Clears any stored negative exclusion rules that match [vector] for [globalStrangerScope]
  /// or [targetStudentId] so a teacher's explicit Verify & Train override immediately takes effect.
  Future<int> clearMatchingNegativeExclusions({
    String? targetStudentId,
    required String namespace,
    required List<double> vector,
    double cosineThreshold = 0.65,
  }) async {
    final database = await _ensureStandaloneDb();
    if (database == null || vector.isEmpty) return 0;

    final scopes = <String>{globalStrangerScope};
    if (targetStudentId != null && targetStudentId.isNotEmpty) {
      scopes.add(targetStudentId);
    }
    final placeholders = List.filled(scopes.length, '?').join(', ');
    final rows = await database.query(
      'standalone_negative_exclusions',
      columns: ['exclusion_id', 'vector_json'],
      where: 'namespace = ? AND student_id IN ($placeholders)',
      whereArgs: [namespace, ...scopes],
    );

    final toDelete = <String>[];
    for (final row in rows) {
      try {
        final v = (jsonDecode(row['vector_json'] as String) as List).map((x) => (x as num).toDouble()).toList();
        if (computeCosineSimilarity(vector, v) >= cosineThreshold) {
          toDelete.add(row['exclusion_id'] as String);
        }
      } catch (_) {}
    }
    if (toDelete.isEmpty) return 0;

    await database.transaction((txn) async {
      for (final id in toDelete) {
        await txn.delete('standalone_negative_exclusions', where: 'exclusion_id = ?', whereArgs: [id]);
      }
    });
    _standaloneRevision++;
    return toDelete.length;
  }

  /// Clears stored negative exclusion rules. Returns `false` if storage is unavailable.
  Future<bool> clearNegativeExclusions() async {
    final database = await _ensureStandaloneDb();
    if (database == null) return false;
    await database.delete('standalone_negative_exclusions');
    _standaloneRevision++;
    return true;
  }

  /// Clears adaptively learned templates while keeping enrolled primary portraits intact.
  Future<bool> clearAdaptiveTemplates() async {
    final database = await _ensureStandaloneDb();
    if (database == null) return false;
    await database.delete('standalone_template_bank');
    _standaloneRevision++;
    return true;
  }

  /// Removes a standalone local student identity, embeddings, and student-scoped exclusions.
  /// Enqueues an encrypted sync tombstone so the server also removes the record on next sync.
  Future<bool> deleteStandaloneIdentity(String studentId, {Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return false;
    await database.transaction((txn) async {
      final rows = await txn.query(
        'standalone_students',
        columns: ['roll_number'],
        where: 'student_id = ?',
        whereArgs: [studentId],
        limit: 1,
      );
      final roll = rows.isNotEmpty ? (rows.first['roll_number'] as String? ?? '') : '';
      await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_sync_outbox', where: 'student_id = ?', whereArgs: [studentId]);
      if (roll.isNotEmpty) {
        await txn.delete('standalone_sync_outbox', where: 'UPPER(TRIM(roll_number)) = ?', whereArgs: [roll.trim().toUpperCase()]);
        final nowIso = DateTime.now().toUtc().toIso8601String();
        final opId = 'del_${studentId}_${DateTime.now().microsecondsSinceEpoch}';
        await txn.insert(
          'standalone_sync_outbox',
          {
            'op_id': opId,
            'entity_type': 'STUDENT',
            'student_id': studentId,
            'roll_number': roll,
            'action': 'DELETE',
            'payload_json': jsonEncode({
              'op_id': opId,
              'action': 'DELETE',
              'student_id': studentId,
              'roll_number': roll,
            }),
            'updated_at': nowIso,
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );
      }
    });
    _standaloneRevision++;
    return true;
  }

  /// Loads every student photo record saved in on-device storage (both phone-saved photos and offline packs).
  Future<List<Map<String, dynamic>>> loadAllLocalPhotoRecords({Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return const [];

    final standaloneRows = await database.rawQuery('''
      SELECT
        ss.student_id,
        ss.roll_number,
        ss.full_name,
        ss.department,
        ss.academic_year,
        ss.portrait_base64,
        ss.created_at,
        (SELECT COUNT(*) FROM standalone_template_bank stb WHERE stb.student_id = ss.student_id) AS pose_count,
        (SELECT COUNT(*) FROM standalone_embeddings se WHERE se.student_id = ss.student_id) AS model_count
      FROM standalone_students ss
      ORDER BY UPPER(TRIM(ss.roll_number)) ASC, ss.created_at DESC
    ''');

    final packRows = await database.rawQuery('''
      SELECT
        es.student_id,
        es.pack_id,
        es.roll_number,
        es.full_name,
        es.department,
        es.academic_year,
        es.portrait_base64,
        cp.title AS pack_title
      FROM enrolled_students es
      LEFT JOIN class_packs cp ON cp.id = es.pack_id
      WHERE es.is_active = 1
      ORDER BY UPPER(TRIM(es.roll_number)) ASC
    ''');

    final records = <Map<String, dynamic>>[];
    for (final r in standaloneRows) {
      records.add({
        ...r,
        'storage_kind': 'standalone',
        'source_label': 'Saved on Phone',
      });
    }
    for (final r in packRows) {
      records.add({
        ...r,
        'pose_count': 1,
        'model_count': 1,
        'storage_kind': 'pack',
        'source_label': (r['pack_title']?.toString().isNotEmpty ?? false)
            ? r['pack_title'].toString()
            : 'Offline Class Pack',
      });
    }
    return records;
  }

  /// Plans duplicate student & template cleanup without side effects.
  @visibleForTesting
  static ({
    List<({String keepId, String dropId, String normRoll, String? fallbackPortrait})> duplicatePairs,
    List<String> duplicateTemplateIds,
    List<({String packId, String studentId})> duplicatePackRows,
  }) planLocalDatabaseDeduplication({
    required List<Map<String, dynamic>> standaloneRows,
    required List<Map<String, dynamic>> templateRows,
    required List<Map<String, dynamic>> packRows,
  }) {
    final byNormRoll = <String, List<Map<String, dynamic>>>{};
    for (final row in standaloneRows) {
      final normRoll = (row['roll_number'] as String? ?? '').trim().toUpperCase();
      if (normRoll.isEmpty) continue;
      byNormRoll.putIfAbsent(normRoll, () => []).add(row);
    }

    final duplicatePairs = <({String keepId, String dropId, String normRoll, String? fallbackPortrait})>[];
    for (final entry in byNormRoll.entries) {
      if (entry.value.length <= 1) continue;
      final sorted = List<Map<String, dynamic>>.from(entry.value)
        ..sort((a, b) {
          final aHasImg = (a['portrait_base64'] as String? ?? '').trim().isNotEmpty ? 1 : 0;
          final bHasImg = (b['portrait_base64'] as String? ?? '').trim().isNotEmpty ? 1 : 0;
          if (aHasImg != bHasImg) return bHasImg.compareTo(aHasImg);
          final aPg = (a['student_id'] as String? ?? '').startsWith('pg_') ? 1 : 0;
          final bPg = (b['student_id'] as String? ?? '').startsWith('pg_') ? 1 : 0;
          if (aPg != bPg) return bPg.compareTo(aPg);
          return (b['created_at'] as String? ?? '').compareTo(a['created_at'] as String? ?? '');
        });
      final keepId = sorted.first['student_id'] as String;
      for (int i = 1; i < sorted.length; i++) {
        duplicatePairs.add((
          keepId: keepId,
          dropId: sorted[i]['student_id'] as String,
          normRoll: entry.key,
          fallbackPortrait: sorted[i]['portrait_base64'] as String?,
        ));
      }
    }

    final duplicateTemplateIds = <String>[];
    final seenByStudentNs = <String, List<List<double>>>{};
    final seenJson = <String>{};

    for (final row in templateRows) {
      final tid = row['template_id'] as String;
      final sid = row['student_id'] as String;
      final ns = row['namespace'] as String;
      final vJson = (row['vector_json'] as String? ?? '').trim();
      final exactKey = '$sid|$ns|$vJson';
      if (!seenJson.add(exactKey)) {
        duplicateTemplateIds.add(tid);
        continue;
      }
      try {
        final vec = (jsonDecode(vJson) as List).map((e) => (e as num).toDouble()).toList();
        final bucketKey = '$sid|$ns';
        final existingVecs = seenByStudentNs.putIfAbsent(bucketKey, () => []);
        final isNearDup = existingVecs.any((e) => computeCosineSimilarity(e, vec) >= 0.995);
        if (isNearDup) {
          duplicateTemplateIds.add(tid);
        } else {
          existingVecs.add(vec);
        }
      } catch (_) {}
    }

    final seenPackRoll = <String>{};
    final duplicatePackRows = <({String packId, String studentId})>[];
    for (final row in packRows) {
      final packId = row['pack_id'] as String? ?? '';
      final sid = row['student_id'] as String? ?? '';
      final normRoll = (row['roll_number'] as String? ?? '').trim().toUpperCase();
      if (normRoll.isEmpty) continue;
      if (!seenPackRoll.add('$packId|$normRoll')) {
        duplicatePackRows.add((packId: packId, studentId: sid));
      }
    }

    return (
      duplicatePairs: duplicatePairs,
      duplicateTemplateIds: duplicateTemplateIds,
      duplicatePackRows: duplicatePackRows,
    );
  }

  /// Removes all extra learned angles (keeping only primary enrolled embeddings) for a student.
  Future<int> clearExtraTemplatesForStudent(String studentId, {Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return 0;
    final deleted = await database.delete(
      'standalone_template_bank',
      where: 'student_id = ?',
      whereArgs: [studentId],
    );
    await database.delete(
      'standalone_negative_exclusions',
      where: 'student_id = ?',
      whereArgs: [studentId],
    );
    if (deleted > 0) _standaloneRevision++;
    return deleted;
  }

  /// Counts (dryRun: true) or merges & deletes (dryRun: false) duplicate local student records
  /// and duplicate/near-identical saved face poses in on-device encrypted storage.
  Future<({int duplicateStudents, int duplicatePoses, int removedRecords})> inspectAndDeduplicateLocalDatabase({
    bool dryRun = true,
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) {
      return (duplicateStudents: 0, duplicatePoses: 0, removedRecords: 0);
    }

    final standaloneRows = await database.query(
      'standalone_students',
      orderBy: 'created_at DESC',
    );
    final templates = await database.query(
      'standalone_template_bank',
      orderBy: 'student_id ASC, namespace ASC, created_at DESC',
    );
    final packRows = await database.query(
      'enrolled_students',
      columns: ['pack_id', 'student_id', 'roll_number', 'portrait_base64'],
      orderBy: 'pack_id ASC, roll_number ASC, student_id ASC',
    );

    final plan = planLocalDatabaseDeduplication(
      standaloneRows: standaloneRows,
      templateRows: templates,
      packRows: packRows,
    );
    final duplicatePairs = plan.duplicatePairs;
    final duplicateTemplateIds = plan.duplicateTemplateIds;
    final duplicatePackRows = plan.duplicatePackRows;
    final dupStudents = duplicatePairs.length + duplicatePackRows.length;

    if (dryRun) {
      return (
        duplicateStudents: dupStudents,
        duplicatePoses: duplicateTemplateIds.length,
        removedRecords: 0,
      );
    }

    int removed = 0;
    await database.transaction((txn) async {
      for (final dup in duplicatePairs) {
        final keepRow = await txn.query(
          'standalone_students',
          columns: ['portrait_base64'],
          where: 'student_id = ?',
          whereArgs: [dup.keepId],
          limit: 1,
        );
        final keepPortrait = (keepRow.isNotEmpty ? keepRow.first['portrait_base64'] as String? : null) ?? '';
        if (keepPortrait.trim().isEmpty && (dup.fallbackPortrait ?? '').trim().isNotEmpty) {
          await txn.update(
            'standalone_students',
            {'portrait_base64': dup.fallbackPortrait, 'roll_number': dup.normRoll},
            where: 'student_id = ?',
            whereArgs: [dup.keepId],
          );
        } else {
          await txn.update(
            'standalone_students',
            {'roll_number': dup.normRoll},
            where: 'student_id = ?',
            whereArgs: [dup.keepId],
          );
        }
        await txn.rawUpdate(
          'UPDATE OR IGNORE standalone_embeddings SET student_id = ? WHERE student_id = ?',
          [dup.keepId, dup.dropId],
        );
        await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [dup.dropId]);
        await txn.rawUpdate(
          'UPDATE OR IGNORE standalone_template_bank SET student_id = ? WHERE student_id = ?',
          [dup.keepId, dup.dropId],
        );
        await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [dup.dropId]);
        await txn.rawUpdate(
          'UPDATE OR IGNORE standalone_negative_exclusions SET student_id = ? WHERE student_id = ?',
          [dup.keepId, dup.dropId],
        );
        await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [dup.dropId]);
        // Reconcile pending sync outbox entries before deleting the dropped row so its stale snapshot
        // cannot upload while any valid local edits on the merged survivor are preserved.
        final dropOutbox = await txn.query(
          'standalone_sync_outbox',
          columns: ['action', 'payload_json'],
          where: 'student_id = ?',
          whereArgs: [dup.dropId],
        );
        bool dropHadPendingUpsert = false;
        bool dropHadExplicitPhoto = false;
        for (final row in dropOutbox) {
          if (row['action']?.toString() == 'UPSERT') {
            dropHadPendingUpsert = true;
            try {
              final decoded = jsonDecode(row['payload_json'] as String) as Map<String, dynamic>;
              if (decoded['explicit_photo_upload'] == true) {
                dropHadExplicitPhoto = true;
              }
            } catch (_) {}
          }
        }
        await txn.delete('standalone_sync_outbox', where: 'student_id = ?', whereArgs: [dup.dropId]);
        if (dropHadPendingUpsert) {
          final keepOutbox = await txn.query(
            'standalone_sync_outbox',
            columns: ['op_id'],
            where: 'student_id = ? AND action = ?',
            whereArgs: [dup.keepId, 'UPSERT'],
            limit: 1,
          );
          if (keepOutbox.isEmpty || dropHadExplicitPhoto) {
            await _enqueueStudentUpsertTxn(
              txn,
              studentId: dup.keepId,
              nowIso: DateTime.now().toUtc().toIso8601String(),
              explicitPhotoUpload: dropHadExplicitPhoto,
            );
          }
        }
        removed += await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [dup.dropId]);
      }

      for (final tid in duplicateTemplateIds) {
        removed += await txn.delete('standalone_template_bank', where: 'template_id = ?', whereArgs: [tid]);
      }

      for (final pdup in duplicatePackRows) {
        await txn.delete(
          'student_embeddings',
          where: 'pack_id = ? AND student_id = ?',
          whereArgs: [pdup.packId, pdup.studentId],
        );
        removed += await txn.delete(
          'enrolled_students',
          where: 'pack_id = ? AND student_id = ?',
          whereArgs: [pdup.packId, pdup.studentId],
        );
      }
    });

    if (removed > 0) _standaloneRevision++;
    return (
      duplicateStudents: dupStudents,
      duplicatePoses: duplicateTemplateIds.length,
      removedRecords: removed,
    );
  }

  /// Finds different student entries (`roll_number` differs) that appear to be the SAME person:
  /// either identical saved portrait bytes or very high face similarity (`>= minSimilarity`).
  Future<
      List<
          ({
            Map<String, dynamic> studentA,
            Map<String, dynamic> studentB,
            double similarity,
            bool exactPhotoMatch,
            String reason,
          })>> findCrossStudentDuplicateFaces({
    double minSimilarity = 0.72,
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return const [];

    final students = await database.query(
      'standalone_students',
      orderBy: 'roll_number ASC',
    );
    if (students.length < 2) return const [];

    final embRows = await database.query(
      'standalone_embeddings',
      columns: ['student_id', 'namespace', 'vector_json'],
    );
    final embByStudent = <String, Map<String, List<double>>>{};
    for (final row in embRows) {
      final sid = row['student_id'] as String? ?? '';
      final ns = row['namespace'] as String? ?? '';
      final raw = row['vector_json'] as String? ?? '';
      if (sid.isEmpty || ns.isEmpty || raw.isEmpty) continue;
      try {
        final vec = (jsonDecode(raw) as List).map((e) => (e as num).toDouble()).toList();
        if (vec.isNotEmpty) {
          embByStudent.putIfAbsent(sid, () => {})[ns] = vec;
        }
      } catch (_) {}
    }

    String cleanB64(String? raw) {
      if (raw == null) return '';
      final t = raw.trim();
      final comma = t.indexOf(',');
      return comma >= 0 ? t.substring(comma + 1).trim() : t;
    }

    final cleanPhotoBySid = <String, String>{};
    for (final s in students) {
      final sid = s['student_id'] as String? ?? '';
      cleanPhotoBySid[sid] = cleanB64(s['portrait_base64'] as String?);
    }

    final conflicts = <({
      Map<String, dynamic> studentA,
      Map<String, dynamic> studentB,
      double similarity,
      bool exactPhotoMatch,
      String reason,
    })>[];

    const preferredNamespaces = ['mobilefacenet_512d_v1', 'sface_128d_v1'];
    for (int i = 0; i < students.length; i++) {
      final a = students[i];
      final sidA = a['student_id'] as String? ?? '';
      final rollA = (a['roll_number'] as String? ?? '').trim().toUpperCase();
      final photoA = cleanPhotoBySid[sidA] ?? '';
      final embMapA = embByStudent[sidA];

      for (int j = i + 1; j < students.length; j++) {
        final b = students[j];
        final sidB = b['student_id'] as String? ?? '';
        final rollB = (b['roll_number'] as String? ?? '').trim().toUpperCase();
        if (rollA.isNotEmpty && rollB.isNotEmpty && rollA == rollB) continue;

        final photoB = cleanPhotoBySid[sidB] ?? '';
        if (photoA.length > 32 && photoB.length > 32 && photoA == photoB) {
          conflicts.add((
            studentA: Map<String, dynamic>.from(a),
            studentB: Map<String, dynamic>.from(b),
            similarity: 1.0,
            exactPhotoMatch: true,
            reason: 'Identical photo saved under two names',
          ));
          continue;
        }

        final embMapB = embByStudent[sidB];
        if (embMapA == null || embMapB == null) continue;
        double bestSim = -1.0;
        for (final ns in preferredNamespaces) {
          final va = embMapA[ns];
          final vb = embMapB[ns];
          if (va != null && vb != null && va.length == vb.length) {
            final sim = computeCosineSimilarity(va, vb);
            if (sim > bestSim) bestSim = sim;
          }
        }
        if (bestSim >= minSimilarity) {
          conflicts.add((
            studentA: Map<String, dynamic>.from(a),
            studentB: Map<String, dynamic>.from(b),
            similarity: bestSim,
            exactPhotoMatch: false,
            reason: 'Same person face (${(bestSim * 100).round()}% match)',
          ));
        }
      }
    }

    conflicts.sort((x, y) => y.similarity.compareTo(x.similarity));
    return conflicts;
  }

  /// Removes a phone-saved student record cleanly and queues a cloud sync DELETE if applicable.
  Future<bool> deleteStandaloneStudentRecord({
    required String studentId,
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return false;
    final rows = await database.query(
      'standalone_students',
      columns: ['roll_number'],
      where: 'student_id = ?',
      whereArgs: [studentId],
      limit: 1,
    );
    final roll = rows.isNotEmpty ? (rows.first['roll_number'] as String? ?? '').trim().toUpperCase() : '';
    final nowIso = DateTime.now().toUtc().toIso8601String();
    int removed = 0;
    await database.transaction((txn) async {
      await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [studentId]);
      removed = await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [studentId]);
      if (removed > 0 && roll.isNotEmpty) {
        await txn.delete('standalone_sync_outbox', where: 'student_id = ?', whereArgs: [studentId]);
        final opId = 'del_${studentId}_${DateTime.now().microsecondsSinceEpoch}';
        await txn.insert(
          'standalone_sync_outbox',
          {
            'op_id': opId,
            'entity_type': 'STUDENT',
            'student_id': studentId,
            'roll_number': roll,
            'action': 'DELETE',
            'payload_json': jsonEncode({
              'op_id': opId,
              'action': 'DELETE',
              'student_id': studentId,
              'roll_number': roll,
            }),
            'updated_at': nowIso,
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );
      }
    });
    if (removed > 0) _standaloneRevision++;
    return removed > 0;
  }

  /// Updates a student's saved local name, roll number, department, or year and queues sync push.
  Future<bool> updateStandaloneStudentRecord({
    required String studentId,
    required String rollNumber,
    required String fullName,
    String? department,
    String? academicYear,
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return false;
    await database.transaction((txn) async {
      await txn.update(
        'standalone_students',
        {
          'roll_number': rollNumber.trim().toUpperCase(),
          'full_name': fullName.trim(),
          if (department != null) 'department': department.trim(),
          if (academicYear != null) 'academic_year': academicYear.trim(),
        },
        where: 'student_id = ?',
        whereArgs: [studentId],
      );
      await _enqueueStudentUpsertTxn(txn, studentId: studentId, nowIso: DateTime.now().toUtc().toIso8601String());
    });
    _standaloneRevision++;
    return true;
  }

  /// Replaces or removes the displayed thumbnail portrait on a phone-saved student record and queues sync push.
  Future<bool> updateStandalonePortrait({
    required String studentId,
    String? portraitBase64,
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return false;
    await database.transaction((txn) async {
      await txn.update(
        'standalone_students',
        {'portrait_base64': portraitBase64},
        where: 'student_id = ?',
        whereArgs: [studentId],
      );
      await _enqueueStudentUpsertTxn(
        txn,
        studentId: studentId,
        nowIso: DateTime.now().toUtc().toIso8601String(),
        clearPortrait: portraitBase64 == null || portraitBase64.trim().isEmpty,
        explicitPhotoUpload: portraitBase64 != null && portraitBase64.trim().isNotEmpty,
      );
    });
    _standaloneRevision++;
    return true;
  }

  Future<void> _enqueueStudentUpsertTxn(
    Transaction txn, {
    required String studentId,
    required String nowIso,
    bool clearPortrait = false,
    bool explicitPhotoUpload = false,
  }) async {
    final rows = await txn.query(
      'standalone_students',
      where: 'student_id = ?',
      whereArgs: [studentId],
      limit: 1,
    );
    if (rows.isEmpty) return;
    final row = rows.first;
    final roll = (row['roll_number'] as String? ?? '').trim().toUpperCase();
    final fullName = (row['full_name'] as String? ?? '').trim();
    if (roll.isEmpty || fullName.isEmpty) return;

    final embRows = await txn.query(
      'standalone_embeddings',
      columns: ['namespace', 'vector_json'],
      where: 'student_id = ?',
      whereArgs: [studentId],
    );
    final embeddings = <String, dynamic>{};
    for (final er in embRows) {
      try {
        embeddings[er['namespace'] as String] = jsonDecode(er['vector_json'] as String);
      } catch (_) {}
    }

    final existingOutbox = await txn.query(
      'standalone_sync_outbox',
      columns: ['payload_json'],
      where: 'student_id = ? AND action = ?',
      whereArgs: [studentId, 'UPSERT'],
      limit: 1,
    );
    bool preservedExplicitPhoto = explicitPhotoUpload;
    if (!preservedExplicitPhoto && !clearPortrait && existingOutbox.isNotEmpty) {
      try {
        final prevPayload = jsonDecode(existingOutbox.first['payload_json'] as String) as Map<String, dynamic>;
        preservedExplicitPhoto = prevPayload['explicit_photo_upload'] == true;
      } catch (_) {}
    }

    await txn.delete('standalone_sync_outbox', where: 'student_id = ?', whereArgs: [studentId]);
    final opId = 'ups_${studentId}_${DateTime.now().microsecondsSinceEpoch}';
    await txn.insert(
      'standalone_sync_outbox',
      {
        'op_id': opId,
        'entity_type': 'STUDENT',
        'student_id': studentId,
        'roll_number': roll,
        'action': 'UPSERT',
        'payload_json': jsonEncode({
          'op_id': opId,
          'action': 'UPSERT',
          'student_id': studentId,
          'roll_number': roll,
          'full_name': fullName,
          'department': row['department'],
          'academic_year': row['academic_year'],
          'portrait_base64': row['portrait_base64'],
          if (clearPortrait) 'clear_portrait': true,
          if (preservedExplicitPhoto) 'explicit_photo_upload': true,
          'embeddings': embeddings,
        }),
        'updated_at': nowIso,
      },
      conflictAlgorithm: ConflictAlgorithm.replace,
    );
  }

  Future<List<Map<String, dynamic>>> loadPendingSyncOutbox({int limit = 40, Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return const [];
    final rows = await database.query(
      'standalone_sync_outbox',
      orderBy: 'updated_at ASC',
      limit: limit,
    );
    final ops = <Map<String, dynamic>>[];
    for (final r in rows) {
      try {
        ops.add(jsonDecode(r['payload_json'] as String) as Map<String, dynamic>);
      } catch (_) {}
    }
    return ops;
  }

  Future<int> getStandaloneStudentCount({Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return 0;
    return Sqflite.firstIntValue(await database.rawQuery('SELECT COUNT(*) FROM standalone_students')) ?? 0;
  }

  Future<int> getPendingOutboxCount({Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return 0;
    return Sqflite.firstIntValue(await database.rawQuery('SELECT COUNT(*) FROM standalone_sync_outbox')) ?? 0;
  }

  Future<void> markOutboxSynced(List<String> opIds, {Database? databaseOverride}) async {
    if (opIds.isEmpty) return;
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return;
    await database.transaction((txn) async {
      for (final id in opIds) {
        await txn.delete('standalone_sync_outbox', where: 'op_id = ?', whereArgs: [id]);
      }
    });
  }

  /// Moves a permanently rejected outbox operation (e.g., HTTP 400/403/422) out of the runnable queue
  /// into an inspectable table so later valid uploads proceed without discarding audit evidence.
  Future<void> markOutboxPermanentlyRejected(
    String opId,
    String errorMessage, {
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return;
    await database.transaction((txn) async {
      await txn.execute('''
        CREATE TABLE IF NOT EXISTS standalone_sync_rejected_ops (
          op_id TEXT PRIMARY KEY,
          student_id TEXT NOT NULL,
          roll_number TEXT NOT NULL,
          action TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          error_message TEXT NOT NULL,
          rejected_at TEXT NOT NULL
        )
      ''');
      final rows = await txn.query(
        'standalone_sync_outbox',
        where: 'op_id = ?',
        whereArgs: [opId],
        limit: 1,
      );
      if (rows.isNotEmpty) {
        final r = rows.first;
        await txn.insert(
          'standalone_sync_rejected_ops',
          {
            'op_id': r['op_id'],
            'student_id': r['student_id'],
            'roll_number': r['roll_number'],
            'action': r['action'],
            'payload_json': r['payload_json'],
            'error_message': errorMessage,
            'rejected_at': DateTime.now().toUtc().toIso8601String(),
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );
        await txn.delete('standalone_sync_outbox', where: 'op_id = ?', whereArgs: [opId]);
      }
    });
  }

  Future<List<Map<String, dynamic>>> loadPermanentlyRejectedOutbox({Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return const [];
    try {
      return await database.query('standalone_sync_rejected_ops', orderBy: 'rejected_at DESC');
    } catch (_) {
      return const [];
    }
  }

  Future<String?> getSyncCursor({Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return null;
    final rows = await database.query(
      'sync_metadata',
      columns: ['meta_value'],
      where: 'meta_key = ?',
      whereArgs: ['last_pull_cursor'],
      limit: 1,
    );
    return rows.isEmpty ? null : rows.first['meta_value'] as String?;
  }

  Future<void> setSyncCursor(String cursor, {Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return;
    await database.insert(
      'sync_metadata',
      {'meta_key': 'last_pull_cursor', 'meta_value': cursor},
      conflictAlgorithm: ConflictAlgorithm.replace,
    );
  }

  /// Applies server-pulled updates & deletions into encrypted SQLCipher without echoing back to outbox.
  Future<({int upserted, int deleted})> applyServerDeltaToLocal({
    required List<dynamic> upserts,
    required List<dynamic> deletes,
    required String serverCursor,
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return (upserted: 0, deleted: 0);

    int upsertedCount = 0;
    int deletedCount = 0;
    final nowIso = DateTime.now().toUtc().toIso8601String();

    await database.transaction((txn) async {
      for (final rawDel in deletes) {
        if (rawDel is! Map) continue;
        final delSid = rawDel['student_id']?.toString().trim() ?? '';
        final delRoll = rawDel['roll_number']?.toString().trim().toUpperCase() ?? '';
        final matchingIds = <String>{if (delSid.isNotEmpty) delSid};
        if (delRoll.isNotEmpty) {
          final byRoll = await txn.query(
            'standalone_students',
            columns: ['student_id'],
            where: 'UPPER(TRIM(roll_number)) = ?',
            whereArgs: [delRoll],
          );
          for (final r in byRoll) {
            matchingIds.add(r['student_id'] as String);
          }
        }
        for (final sid in matchingIds) {
          await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [sid]);
          await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [sid]);
          await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [sid]);
          deletedCount += await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [sid]);
        }
      }

      final pendingOutboxRows = await txn.query(
        'standalone_sync_outbox',
        columns: ['student_id', 'roll_number'],
      );
      final pendingSids = <String>{
        for (final r in pendingOutboxRows)
          if ((r['student_id']?.toString() ?? '').isNotEmpty) r['student_id'].toString(),
      };
      final pendingRolls = <String>{
        for (final r in pendingOutboxRows)
          if ((r['roll_number']?.toString() ?? '').trim().isNotEmpty) r['roll_number'].toString().trim().toUpperCase(),
      };

      for (final rawUp in upserts) {
        if (rawUp is! Map) continue;
        final roll = (rawUp['roll_number']?.toString() ?? '').trim().toUpperCase();
        final fullName = (rawUp['full_name']?.toString() ?? '').trim();
        if (roll.isEmpty || fullName.isEmpty) continue;
        final sid = (rawUp['student_id']?.toString() ?? '').trim().isNotEmpty
            ? rawUp['student_id'].toString().trim()
            : 'pg_$roll';
        final portraitDeleted = rawUp['portrait_deleted'] == true;
        if (pendingRolls.contains(roll) || pendingSids.contains(sid)) {
          // Even when a local metadata edit is pending, apply authoritative server biometric removals
          // and strip purged portrait/template data from any queued outbox snapshot while keeping local metadata edits.
          if (portraitDeleted) {
            final matchingLocal = await txn.query(
              'standalone_students',
              columns: ['student_id'],
              where: 'student_id = ? OR UPPER(TRIM(roll_number)) = ?',
              whereArgs: [sid, roll],
            );
            for (final mr in matchingLocal) {
              final mSid = mr['student_id'] as String?;
              if (mSid == null || mSid.isEmpty) continue;
              await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [mSid]);
              await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [mSid]);
              await txn.update(
                'standalone_students',
                {'portrait_base64': null},
                where: 'student_id = ?',
                whereArgs: [mSid],
              );
            }
            final queuedRows = await txn.query(
              'standalone_sync_outbox',
              columns: ['op_id', 'payload_json'],
              where: 'student_id = ? OR UPPER(TRIM(roll_number)) = ?',
              whereArgs: [sid, roll],
            );
            for (final qr in queuedRows) {
              try {
                final payload = jsonDecode(qr['payload_json'] as String) as Map<String, dynamic>;
                payload['portrait_base64'] = null;
                payload['embeddings'] = <String, dynamic>{};
                payload.remove('explicit_photo_upload');
                await txn.update(
                  'standalone_sync_outbox',
                  {'payload_json': jsonEncode(payload)},
                  where: 'op_id = ?',
                  whereArgs: [qr['op_id']],
                );
              } catch (_) {}
            }
            upsertedCount++;
          }
          // Preserve un-pushed local metadata edits until the pending outbox commits them to the server.
          continue;
        }

        final existing = await txn.query(
          'standalone_students',
          columns: ['student_id', 'portrait_base64'],
          where: 'UPPER(TRIM(roll_number)) = ?',
          whereArgs: [roll],
          limit: 1,
        );
        String? preservedPortrait;
        if (existing.isNotEmpty) {
          final oldSid = existing.first['student_id'] as String;
          preservedPortrait = existing.first['portrait_base64'] as String?;
          if (oldSid != sid) {
            await txn.rawUpdate('UPDATE OR IGNORE standalone_embeddings SET student_id = ? WHERE student_id = ?', [sid, oldSid]);
            await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [oldSid]);
            await txn.rawUpdate('UPDATE OR IGNORE standalone_template_bank SET student_id = ? WHERE student_id = ?', [sid, oldSid]);
            await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [oldSid]);
            await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [oldSid]);
          }
        }

        final incomingPortrait = rawUp['portrait_base64'] as String?;
        final effectivePortrait = portraitDeleted
            ? null
            : ((incomingPortrait != null && incomingPortrait.trim().isNotEmpty)
                ? incomingPortrait
                : preservedPortrait);

        await txn.insert(
          'standalone_students',
          {
            'student_id': sid,
            'roll_number': roll,
            'full_name': fullName,
            'department': (rawUp['department']?.toString() ?? 'ALL').trim(),
            'academic_year': (rawUp['academic_year']?.toString() ?? 'ALL').trim(),
            'portrait_base64': effectivePortrait,
            'created_at': rawUp['updated_at']?.toString() ?? nowIso,
          },
          conflictAlgorithm: ConflictAlgorithm.replace,
        );

        final embMap = rawUp['embeddings'];
        if (embMap is Map) {
          if (portraitDeleted && embMap.isEmpty) {
            await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [sid]);
            await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [sid]);
          }
          for (final entry in embMap.entries) {
            final vec = entry.value;
            if (vec is List && vec.isNotEmpty) {
              final primaryDoubles = vec.map((v) => (v as num).toDouble()).toList();
              final nsKey = entry.key.toString();
              await txn.insert(
                'standalone_embeddings',
                {
                  'student_id': sid,
                  'namespace': nsKey,
                  'dimension': vec.length,
                  'vector_json': jsonEncode(vec),
                },
                conflictAlgorithm: ConflictAlgorithm.replace,
              );
              // Sweep any mismatched/corrupted local extra angles (sim < 0.25 to canonical server vector)
              final extraRows = await txn.query(
                'standalone_template_bank',
                columns: ['template_id', 'vector_json'],
                where: 'student_id = ? AND namespace = ?',
                whereArgs: [sid, nsKey],
              );
              for (final er in extraRows) {
                try {
                  final ev = (jsonDecode(er['vector_json'] as String) as List)
                      .map((v) => (v as num).toDouble())
                      .toList();
                  if (computeCosineSimilarity(primaryDoubles, ev) < 0.25) {
                    await txn.delete(
                      'standalone_template_bank',
                      where: 'template_id = ?',
                      whereArgs: [er['template_id']],
                    );
                  }
                } catch (_) {}
              }
            }
          }
        }
        // Only push a phone-only portrait to PostgreSQL/Cloudinary if server didn't explicitly mark it deleted or fail fetch.
        final portraitFetchFailed = rawUp['portrait_fetch_failed'] == true;
        if (!portraitDeleted &&
            !portraitFetchFailed &&
            (incomingPortrait == null || incomingPortrait.trim().isEmpty) &&
            (preservedPortrait != null && preservedPortrait.trim().isNotEmpty)) {
          await _enqueueStudentUpsertTxn(txn, studentId: sid, nowIso: nowIso);
        }
        upsertedCount++;
      }

      if (serverCursor.isNotEmpty) {
        await txn.insert(
          'sync_metadata',
          {'meta_key': 'last_pull_cursor', 'meta_value': serverCursor},
          conflictAlgorithm: ConflictAlgorithm.replace,
        );
      }
    });

    if (upsertedCount > 0 || deletedCount > 0) {
      _standaloneRevision++;
    }
    return (upserted: upsertedCount, deleted: deletedCount);
  }

  /// Ensures only phone-created students absent from server (or all when forceAll: true)
  /// are queued for encrypted upload without overwriting server HD photos on first sync.
  Future<int> queueLocalOnlyStudentsNotOnServer({
    required Set<String> serverRolls,
    Set<String> deletedRolls = const {},
    Database? databaseOverride,
  }) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return 0;
    final normalizedServerRolls = serverRolls.map((r) => r.trim().toUpperCase()).where((r) => r.isNotEmpty).toSet();
    final normalizedDeletedRolls = deletedRolls.map((r) => r.trim().toUpperCase()).where((r) => r.isNotEmpty).toSet();
    int queued = 0;
    final nowIso = DateTime.now().toUtc().toIso8601String();
    await database.transaction((txn) async {
      final students = await txn.query('standalone_students', columns: ['student_id', 'roll_number']);
      for (final s in students) {
        final sid = s['student_id'] as String?;
        final roll = (s['roll_number'] as String? ?? '').trim().toUpperCase();
        if (sid == null || sid.isEmpty || roll.isEmpty) continue;
        if (normalizedDeletedRolls.contains(roll)) {
          await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [sid]);
          await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [sid]);
          await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [sid]);
          await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [sid]);
          await txn.delete('standalone_sync_outbox', where: 'student_id = ?', whereArgs: [sid]);
          continue;
        }
        if (normalizedServerRolls.contains(roll)) continue;
        await _enqueueStudentUpsertTxn(txn, studentId: sid, nowIso: nowIso, explicitPhotoUpload: true);
        queued++;
      }
      await txn.insert(
        'sync_metadata',
        {'meta_key': 'v11_outbox_backfilled', 'meta_value': '1'},
        conflictAlgorithm: ConflictAlgorithm.replace,
      );
    });
    return queued;
  }

  /// Ensures pre-existing standalone students created before schema v11 are queued for initial cloud sync.
  Future<int> backfillOutboxIfNeeded({bool forceAll = false, Database? databaseOverride}) async {
    final database = databaseOverride ?? await _ensureStandaloneDb();
    if (database == null) return 0;

    if (!forceAll) {
      final flag = await database.query(
        'sync_metadata',
        columns: ['meta_value'],
        where: 'meta_key = ?',
        whereArgs: ['v11_outbox_backfilled'],
        limit: 1,
      );
      if (flag.isNotEmpty && flag.first['meta_value'] == '1') {
        return 0;
      }
    }

    int queued = 0;
    final nowIso = DateTime.now().toUtc().toIso8601String();
    await database.transaction((txn) async {
      final students = await txn.query('standalone_students', columns: ['student_id']);
      for (final s in students) {
        final sid = s['student_id'] as String?;
        if (sid == null || sid.isEmpty) continue;
        await _enqueueStudentUpsertTxn(txn, studentId: sid, nowIso: nowIso);
        queued++;
      }
      await txn.insert(
        'sync_metadata',
        {'meta_key': 'v11_outbox_backfilled', 'meta_value': '1'},
        conflictAlgorithm: ConflictAlgorithm.replace,
      );
    });
    return queued;
  }
}
