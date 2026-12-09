import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart';
import '../database/local_database_service.dart';
import '../security/sync_e2ee.dart';
import 'api_service.dart';

class SyncStatusSnapshot {
  final bool isSyncing;
  final int pendingLocalChanges;
  final String label;
  final DateTime? lastSyncedAt;

  const SyncStatusSnapshot({
    this.isSyncing = false,
    this.pendingLocalChanges = 0,
    this.label = 'Encrypted sync ready',
    this.lastSyncedAt,
  });
}

class BigSyncPrompt {
  final int pendingCount;
  final String summaryText;

  const BigSyncPrompt({
    required this.pendingCount,
    required this.summaryText,
  });
}

class BidirectionalSyncResult {
  final int pushedCount;
  final int pulledUpserts;
  final int pulledDeletes;
  final bool skipped;

  const BidirectionalSyncResult({
    this.pushedCount = 0,
    this.pulledUpserts = 0,
    this.pulledDeletes = 0,
    this.skipped = false,
  });
}

/// Coordinates end-to-end encrypted (ECDH-P256 + HKDF-SHA256 + AES-256-GCM)
/// two-way synchronization between phone SQLCipher storage and the online server.
class BidirectionalSyncService {
  final FrsApiService _api;
  final LocalDatabaseService _localDb;

  Future<BidirectionalSyncResult>? _inFlight;
  Future<void>? _autoCheckInFlight;
  DateTime? _lastAutoCheckAt;
  bool _sseActive = false;
  StreamSubscription<String>? _sseSub;
  final ValueNotifier<SyncStatusSnapshot> status = ValueNotifier<SyncStatusSnapshot>(
    const SyncStatusSnapshot(),
  );
  final ValueNotifier<BigSyncPrompt?> bigUpdatePrompt = ValueNotifier<BigSyncPrompt?>(null);
  bool _bigPromptDismissedThisRun = false;
  int? _lastPromptedPendingCount;

  BidirectionalSyncService({
    required FrsApiService api,
    LocalDatabaseService? localDb,
  })  : _api = api,
        _localDb = localDb ?? LocalDatabaseService();

  bool get _canSyncWithServer {
    if ((_api.authToken ?? '').isEmpty) return false;
    final role = (_api.currentUserRole ?? '').toUpperCase();
    return role != 'STUDENT' && role.isNotEmpty;
  }

  /// Silent startup / resume check:
  /// - Pushes any local changes in background without blocking.
  /// - Small server updates (<= 8 changes) apply silently in background without notifying user.
  /// - Large server updates (> 8 changes) publish [bigUpdatePrompt] so UI informs user first.
  Future<void> checkAndAutoSync({bool force = false}) async {
    if (!_canSyncWithServer) return;
    if (_inFlight != null) return;
    if (_autoCheckInFlight != null) return _autoCheckInFlight!;
    final now = DateTime.now();
    if (!force && _lastAutoCheckAt != null && now.difference(_lastAutoCheckAt!).inSeconds < 4) {
      return;
    }
    _lastAutoCheckAt = now;
    final checkFuture = _runAutoSyncCheck().whenComplete(() {
      _autoCheckInFlight = null;
    });
    _autoCheckInFlight = checkFuture;
    return checkFuture;
  }

  Future<void> _runAutoSyncCheck() async {
    try {
      final sinceCursor = await _localDb.getSyncCursor();
      // Always push pending phone uploads first regardless of pull cursor or big-download prompt.
      final pending = await _localDb.getPendingOutboxCount();
      if (pending > 0) {
        await _pushPendingOutboxSilently();
      }
      final summary = await _api.getStudentSyncStatus(sinceCursor: sinceCursor);
      final pendingServer = (summary['pending_changes'] as num?)?.toInt() ?? 0;
      final serverActiveCount = (summary['server_active_count'] as num?)?.toInt();
      final requiresPrompt = summary['requires_prompt'] == true;
      final text = summary['summary_text']?.toString() ??
          '$pendingServer student photo update(s) ready from the college server.';
      final localCount = await _localDb.getStandaloneStudentCount();
      final countMismatch = serverActiveCount != null && localCount != serverActiveCount;

      if (pendingServer == 0 && !countMismatch) {
        _lastPromptedPendingCount = null;
        final remaining = await _localDb.getPendingOutboxCount();
        if (sinceCursor == null && remaining > 0) {
          await syncNow();
          return;
        }
        if (sinceCursor != null) {
          status.value = SyncStatusSnapshot(
            isSyncing: false,
            pendingLocalChanges: remaining,
            label: 'Synced automatically',
            lastSyncedAt: status.value.lastSyncedAt ?? DateTime.now(),
          );
        }
        return;
      }

      if (!requiresPrompt || (sinceCursor == null && pendingServer <= 8)) {
        await syncNow();
      } else {
        if (!_bigPromptDismissedThisRun && _lastPromptedPendingCount != pendingServer) {
          _lastPromptedPendingCount = pendingServer;
          bigUpdatePrompt.value = BigSyncPrompt(
            pendingCount: pendingServer,
            summaryText: text,
          );
        }
        // Even if server download needs confirmation, upload missing local-only students using metadata-only pull
        // so portraits are never downloaded pre-prompt and a metadata timeout never hides the confirmation prompt.
        if (countMismatch) {
          try {
            await _reconcileAndPushMissingLocalOnly();
          } catch (_) {}
        }
      }
    } catch (_) {
      // Background auto-check fails quietly when server is offline.
    }
  }

  void dismissBigUpdatePrompt() {
    _bigPromptDismissedThisRun = true;
    bigUpdatePrompt.value = null;
  }

  /// Fetches the live decrypted student directory directly from PostgreSQL + Cloudinary
  /// without mixing in unsynced phone-only rows.
  Future<List<Map<String, dynamic>>> fetchServerStudentsSnapshot() async {
    final userId = _api.currentUserId ?? '';
    if ((_api.authToken ?? '').isEmpty || userId.isEmpty) {
      throw StateError('Please sign in first to view records stored on your college server.');
    }
    final clientEph = SyncE2ee.generateEphemeralKeyPair();
    final clientPointB64 = SyncE2ee.encodePublicPointB64(clientEph.publicKey);
    final sealedResp = await _api.pullEncryptedSyncEnvelope(
      clientPointB64: clientPointB64,
      sinceCursor: null,
      metadataOnly: true,
    );
    final bundle = SyncE2ee.decryptEnvelope(
      clientPrivateKey: clientEph.privateKey,
      envelope: sealedResp,
      expectedAad: 'sync-pull:$userId',
    );
    final upserts = List<dynamic>.from(bundle['upserts'] as List? ?? const []);
    final list = <Map<String, dynamic>>[];
    for (final raw in upserts) {
      if (raw is Map) {
        list.add(Map<String, dynamic>.from(raw));
      }
    }
    return list;
  }

  Future<int> _pushOutboxWithIsolation({
    void Function(int totalPushed, int remaining)? onProgress,
  }) async {
    final userId = _api.currentUserId ?? '';
    if (userId.isEmpty) return 0;
    final keyDesc = await _api.getSyncPublicKey();
    final keyId = keyDesc['key_id']?.toString() ?? '';
    final serverPointB64 = keyDesc['public_key_point_b64']?.toString() ?? '';
    if (keyId.isEmpty || serverPointB64.isEmpty) return 0;

    int totalPushed = 0;
    while (true) {
      final ops = await _localDb.loadPendingSyncOutbox(limit: 5);
      if (ops.isEmpty) break;
      try {
        final envelope = SyncE2ee.encryptEnvelope(
          keyId: keyId,
          serverPointB64: serverPointB64,
          payload: {'operations': ops},
          aad: 'sync-push:$userId',
        );
        final ack = await _api.pushEncryptedSyncEnvelope(envelope);
        final applied = List<String>.from(ack['applied_op_ids'] as List? ?? const []);
        final skipped = List<String>.from(ack['skipped_op_ids'] as List? ?? const []);
        final processed = [...applied, ...skipped];
        if (processed.isEmpty) break;
        await _localDb.markOutboxSynced(processed);
        totalPushed += applied.length;
      } catch (batchErr) {
        if (ops.length <= 1) {
          final onlyOpId = ops.length == 1 ? (ops.first['op_id']?.toString() ?? '') : '';
          if (batchErr is ApiHttpException && batchErr.isPermanentClientRejection && onlyOpId.isNotEmpty) {
            await _localDb.markOutboxPermanentlyRejected(onlyOpId, batchErr.message);
            debugPrint('[BidirectionalSync] Quarantined permanently rejected outbox op $onlyOpId: ${batchErr.statusCode}');
            continue;
          }
          rethrow;
        }
        // Isolate failing operation in mixed batch so valid local updates still upload to Cloudinary.
        int singleSuccess = 0;
        int permanentRejected = 0;
        for (final op in ops) {
          final opId = op['op_id']?.toString() ?? '';
          try {
            final singleEnv = SyncE2ee.encryptEnvelope(
              keyId: keyId,
              serverPointB64: serverPointB64,
              payload: {'operations': [op]},
              aad: 'sync-push:$userId',
            );
            final ack = await _api.pushEncryptedSyncEnvelope(singleEnv);
            final applied = List<String>.from(ack['applied_op_ids'] as List? ?? const []);
            final skipped = List<String>.from(ack['skipped_op_ids'] as List? ?? const []);
            final processed = [...applied, ...skipped];
            if (processed.isNotEmpty) {
              await _localDb.markOutboxSynced(processed);
              totalPushed += applied.length;
              singleSuccess += processed.length;
            }
          } on ApiHttpException catch (singleErr) {
            if (singleErr.isPermanentClientRejection && opId.isNotEmpty) {
              await _localDb.markOutboxPermanentlyRejected(opId, singleErr.message);
              permanentRejected++;
              debugPrint('[BidirectionalSync] Quarantined permanently rejected outbox op $opId: ${singleErr.statusCode}');
            }
          } catch (_) {
            if (opId.isNotEmpty) {
              debugPrint('[BidirectionalSync] Transiently deferred outbox op $opId after batch error: $batchErr');
            }
          }
        }
        if (singleSuccess == 0 && permanentRejected == 0) rethrow;
      }
      if (onProgress != null) {
        final rem = await _localDb.getPendingOutboxCount();
        onProgress(totalPushed, rem);
      }
    }
    return totalPushed;
  }

  Future<void> _reconcileAndPushMissingLocalOnly() async {
    final userId = _api.currentUserId ?? '';
    if (userId.isEmpty) return;
    final clientEph = SyncE2ee.generateEphemeralKeyPair();
    final clientPointB64 = SyncE2ee.encodePublicPointB64(clientEph.publicKey);
    final sealedResp = await _api.pullEncryptedSyncEnvelope(
      clientPointB64: clientPointB64,
      sinceCursor: null,
      metadataOnly: true,
    );
    final bundle = SyncE2ee.decryptEnvelope(
      clientPrivateKey: clientEph.privateKey,
      envelope: sealedResp,
      expectedAad: 'sync-pull:$userId',
    );
    final upserts = List<dynamic>.from(bundle['upserts'] as List? ?? const []);
    final deletes = List<dynamic>.from(bundle['deletes'] as List? ?? const []);
    final serverRolls = <String>{
      for (final raw in upserts)
        if (raw is Map && (raw['roll_number']?.toString() ?? '').trim().isNotEmpty)
          raw['roll_number'].toString().trim().toUpperCase(),
    };
    final deletedRolls = <String>{
      for (final raw in deletes)
        if (raw is Map && (raw['roll_number']?.toString() ?? '').trim().isNotEmpty)
          raw['roll_number'].toString().trim().toUpperCase(),
    };
    await _localDb.queueLocalOnlyStudentsNotOnServer(
      serverRolls: serverRolls,
      deletedRolls: deletedRolls,
    );
    await _pushPendingOutboxSilently();
  }

  Future<int> _pushPendingOutboxSilently() => _pushOutboxWithIsolation();

  /// Runs a serialized push + pull encrypted sync cycle. Safe to call after any local edit or connectivity change.
  Future<BidirectionalSyncResult> syncNow({bool allowFullReconcile = false}) {
    bigUpdatePrompt.value = null;
    if (_inFlight != null) return _inFlight!;
    final future = _executeSync(allowFullReconcile: allowFullReconcile).whenComplete(() {
      _inFlight = null;
    });
    _inFlight = future;
    return future;
  }

  Future<BidirectionalSyncResult> _executeSync({bool allowFullReconcile = false}) async {
    final pendingBefore = await _localDb.getPendingOutboxCount();
    if (!_canSyncWithServer) {
      final isSignedOut = (_api.authToken ?? '').isEmpty;
      status.value = SyncStatusSnapshot(
        isSyncing: false,
        pendingLocalChanges: pendingBefore,
        label: isSignedOut
            ? 'Sign in as Staff to sync photos online'
            : 'Saved privately on phone',
        lastSyncedAt: status.value.lastSyncedAt,
      );
      return const BidirectionalSyncResult(skipped: true);
    }

    status.value = SyncStatusSnapshot(
      isSyncing: true,
      pendingLocalChanges: pendingBefore,
      label: 'Syncing encrypted changes...',
      lastSyncedAt: status.value.lastSyncedAt,
    );

    try {
      final userId = _api.currentUserId ?? '';
      if (userId.isEmpty) {
        return const BidirectionalSyncResult(skipped: true);
      }

      final sinceCursor = await _localDb.getSyncCursor();
      int pulledUpserts = 0;
      int pulledDeletes = 0;
      Set<String> pulledRolls = <String>{};
      Set<String> pulledDeletedRolls = <String>{};

      bool forceFullReconcile = sinceCursor == null;
      if (!forceFullReconcile && allowFullReconcile) {
        try {
          final statusSummary = await _api.getStudentSyncStatus(sinceCursor: sinceCursor);
          final serverActiveCount = (statusSummary['server_active_count'] as num?)?.toInt();
          final localCount = await _localDb.getStandaloneStudentCount();
          if (serverActiveCount != null && localCount != serverActiveCount) {
            forceFullReconcile = true;
          }
        } catch (_) {}
      }

      Future<void> pullStep({required bool fullReconcile}) async {
        final clientEph = SyncE2ee.generateEphemeralKeyPair();
        final clientPointB64 = SyncE2ee.encodePublicPointB64(clientEph.publicKey);
        final sealedResp = await _api.pullEncryptedSyncEnvelope(
          clientPointB64: clientPointB64,
          sinceCursor: fullReconcile ? null : sinceCursor,
        );
        final bundle = SyncE2ee.decryptEnvelope(
          clientPrivateKey: clientEph.privateKey,
          envelope: sealedResp,
          expectedAad: 'sync-pull:$userId',
        );
        final upserts = List<dynamic>.from(bundle['upserts'] as List? ?? const []);
        final deletes = List<dynamic>.from(bundle['deletes'] as List? ?? const []);
        final nextCursor = bundle['server_cursor']?.toString() ?? '';
        for (final item in upserts) {
          if (item is Map) {
            final r = (item['roll_number']?.toString() ?? '').trim().toUpperCase();
            if (r.isNotEmpty) pulledRolls.add(r);
          }
        }
        for (final item in deletes) {
          if (item is Map) {
            final r = (item['roll_number']?.toString() ?? '').trim().toUpperCase();
            if (r.isNotEmpty) pulledDeletedRolls.add(r);
          }
        }
        final applied = await _localDb.applyServerDeltaToLocal(
          upserts: upserts,
          deletes: deletes,
          serverCursor: nextCursor,
        );
        pulledUpserts += applied.upserted;
        pulledDeletes += applied.deleted;
      }

      if (forceFullReconcile) {
        await pullStep(fullReconcile: true);
        // Queue only phone-only students that did not exist on the server yet (and remove server-withdrawn ones).
        await _localDb.queueLocalOnlyStudentsNotOnServer(
          serverRolls: pulledRolls,
          deletedRolls: pulledDeletedRolls,
        );
      }

      // Push pending local SQLCipher outbox operations in bounded batches of 5.
      final totalPushed = await _pushOutboxWithIsolation(
        onProgress: (pushedSoFar, remainingOutbox) {
          status.value = SyncStatusSnapshot(
            isSyncing: true,
            pendingLocalChanges: remainingOutbox,
            label: 'Uploading updates ($pushedSoFar synced)...',
            lastSyncedAt: status.value.lastSyncedAt,
          );
        },
      );

      if (!forceFullReconcile) {
        await pullStep(fullReconcile: false);
      }

      final remaining = await _localDb.getPendingOutboxCount();
      final summaryParts = <String>[
        if (totalPushed > 0) '$totalPushed uploaded',
        if (pulledUpserts > 0) '$pulledUpserts updated',
        if (pulledDeletes > 0) '$pulledDeletes removed',
      ];
      status.value = SyncStatusSnapshot(
        isSyncing: false,
        pendingLocalChanges: remaining,
        label: summaryParts.isEmpty
            ? 'Encrypted sync up to date'
            : 'Synced (${summaryParts.join(', ')})',
        lastSyncedAt: DateTime.now(),
      );
      return BidirectionalSyncResult(
        pushedCount: totalPushed,
        pulledUpserts: pulledUpserts,
        pulledDeletes: pulledDeletes,
      );
    } catch (e) {
      final remaining = await _localDb.getPendingOutboxCount();
      final rawErr = e.toString().replaceFirst('Exception: ', '');
      final isOffline = rawErr.contains('SocketException') ||
          rawErr.contains('Connection refused') ||
          rawErr.contains('TimeoutException') ||
          rawErr.contains('Failed host lookup');
      status.value = SyncStatusSnapshot(
        isSyncing: false,
        pendingLocalChanges: remaining,
        label: isOffline
            ? (remaining > 0 ? 'Server offline — $remaining photo(s) queued for upload' : 'Server offline — changes stay safe on phone')
            : 'Sync issue: $rawErr',
        lastSyncedAt: status.value.lastSyncedAt,
      );
      return const BidirectionalSyncResult(skipped: true);
    }
  }

  int _sseGeneration = 0;

  /// Opens an authenticated SSE channel listening for online DB updates and triggering instant sync.
  void startRealtimeSseStream({String? departmentId}) {
    if (!_canSyncWithServer || _sseActive) return;
    _sseActive = true;
    final gen = ++_sseGeneration;
    unawaited(_runSseLoop(departmentId: departmentId, generation: gen));
  }

  Future<void> _runSseLoop({String? departmentId, required int generation}) async {
    int backoffSeconds = 2;
    while (_sseActive && _canSyncWithServer && generation == _sseGeneration) {
      try {
        final channels = <String>[
          'global:sync',
          if (departmentId != null && departmentId.isNotEmpty) 'department:$departmentId',
        ];
        final streamed = await _api.openEventsSseStream(channels);
        if (!_sseActive || generation != _sseGeneration) {
          return;
        }
        if (streamed.statusCode == 200) {
          backoffSeconds = 2;
          final completer = Completer<void>();
          _sseSub = streamed.stream
              .transform(utf8.decoder)
              .transform(const LineSplitter())
              .listen(
                (line) {
                  if (line.startsWith('event:') &&
                      line.contains('STUDENT_DIRECTORY_SYNC_REQUIRED')) {
                    unawaited(checkAndAutoSync(force: true));
                  }
                },
                onError: (_) {
                  if (!completer.isCompleted) completer.complete();
                },
                onDone: () {
                  if (!completer.isCompleted) completer.complete();
                },
                cancelOnError: true,
              );
          await completer.future;
          await _sseSub?.cancel();
          _sseSub = null;
        }
      } catch (_) {}
      if (!_sseActive || !_canSyncWithServer) break;
      await Future.delayed(Duration(seconds: backoffSeconds));
      backoffSeconds = (backoffSeconds * 2).clamp(2, 60);
    }
  }

  Future<void> stopRealtimeSseStream() async {
    _sseActive = false;
    _sseGeneration++;
    await _sseSub?.cancel();
    _sseSub = null;
  }
}
