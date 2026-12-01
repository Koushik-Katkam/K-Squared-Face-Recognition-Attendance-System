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

  static const int _schemaVersion = 7;
  static const String _dbFileName = 'kucet_frs_offline.db';
  static final List<int> _sqlitePlaintextMagic = utf8.encode('SQLite format 3\x00');

  BiometricDbKeyProvider _keyProvider = const SecureStorageDbKeyProvider();
  Database? _db;
  bool _isInitialized = false;
  String? _activeAccountId;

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
}
