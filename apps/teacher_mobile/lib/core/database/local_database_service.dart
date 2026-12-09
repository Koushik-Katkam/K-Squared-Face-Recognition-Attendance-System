import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_sqlcipher/sqflite.dart';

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

  static const int _schemaVersion = 10;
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

  static const List<String> _bootstrapSyncPaths = [
    '/data/user/0/com.kucet.frs.frs_teacher_app/files/offline_gallery_sync.json',
    '/data/user/0/com.kucet.frs.frs_teacher_app/app_flutter/offline_gallery_sync.json',
    '/sdcard/Android/data/com.kucet.frs.frs_teacher_app/files/offline_gallery_sync.json',
    '/storage/emulated/0/Android/data/com.kucet.frs.frs_teacher_app/files/offline_gallery_sync.json',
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
  }) async {
    final cleanRoll = rollNumber.trim();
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
      columns: ['student_id'],
      where: 'roll_number = ?',
      whereArgs: [cleanRoll],
      limit: 1,
    );
    final studentId = existing.isNotEmpty
        ? existing.first['student_id'] as String
        : 'local_${DateTime.now().microsecondsSinceEpoch}';

    await database.transaction((txn) async {
      await txn.insert(
        'standalone_students',
        {
          'student_id': studentId,
          'roll_number': cleanRoll,
          'full_name': cleanName,
          'department': department.trim().isEmpty ? 'ALL' : department.trim(),
          'academic_year': academicYear.trim().isEmpty ? '1' : academicYear.trim(),
          'portrait_base64': portraitBase64,
          'created_at': DateTime.now().toIso8601String(),
        },
        conflictAlgorithm: ConflictAlgorithm.replace,
      );

      for (final entry in embeddingsByNamespace.entries) {
        final existingPrimary = await txn.query(
          'standalone_embeddings',
          columns: ['namespace'],
          where: 'student_id = ? AND namespace = ?',
          whereArgs: [studentId, entry.key],
          limit: 1,
        );
        if (existingPrimary.isEmpty) {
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
              'created_at': DateTime.now().toIso8601String(),
            },
            conflictAlgorithm: ConflictAlgorithm.replace,
          );
        }
      }
    });

    _standaloneRevision++;
    return studentId;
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
    if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      whereClauses.add("(academic_year = ? OR academic_year = 'ALL')");
      args.add(academicYear);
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
    if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      whereClauses.add("(ss.academic_year = ? OR ss.academic_year = 'ALL')");
      args.add(academicYear);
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
          if (row['source_kind'] == 'ADAPTIVE') {
            try {
              final v = (jsonDecode(row['vector_json'] as String) as List).map((x) => (x as num).toDouble()).toList();
              if (computeCosineSimilarity(vector, v) >= 0.85) {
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
  /// Preserves globalStrangerScope exclusion rules. Returns `false` if storage is unavailable.
  Future<bool> deleteStandaloneIdentity(String studentId) async {
    final database = await _ensureStandaloneDb();
    if (database == null) return false;
    await database.transaction((txn) async {
      await txn.delete('standalone_template_bank', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_embeddings', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_negative_exclusions', where: 'student_id = ?', whereArgs: [studentId]);
      await txn.delete('standalone_students', where: 'student_id = ?', whereArgs: [studentId]);
    });
    _standaloneRevision++;
    return true;
  }
}
