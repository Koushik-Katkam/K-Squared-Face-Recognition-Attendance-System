import 'package:crypto/crypto.dart';
import '../core/database/session_draft_store.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:uuid/uuid.dart';
import '../core/network/api_service.dart';
import '../core/network/bidirectional_sync_service.dart';
import '../core/network/offline_sync_journal.dart';
import '../core/hardware/device_hardware_checker.dart';
import '../data/models/domain_contracts.dart';

class SessionWorkflowState {
  final String sessionId;
  final String batchId;
  final bool isServerRegistered;
  final Map<String, dynamic>? selectedOffering;
  final int conductedUnitsCount;
  final List<Map<String, dynamic>> capturedFrames;
  final SessionState state;
  final List<CandidateProposalItem> candidates;
  final List<UnassignedFaceObservation> unassignedObservations;
  final CommitReceiptResponse? receipt;
  final String? errorMessage;
  final String? uploadProgress;

  const SessionWorkflowState({
    this.sessionId = '',
    this.batchId = '',
    this.isServerRegistered = false,
    this.selectedOffering,
    this.conductedUnitsCount = 2,
    this.capturedFrames = const [],
    this.state = SessionState.draft,
    this.candidates = const [],
    this.unassignedObservations = const [],
    this.receipt,
    this.errorMessage,
    this.uploadProgress,
  });

  SessionWorkflowState copyWith({
    String? sessionId,
    String? batchId,
    bool? isServerRegistered,
    Map<String, dynamic>? selectedOffering,
    int? conductedUnitsCount,
    List<Map<String, dynamic>>? capturedFrames,
    SessionState? state,
    List<CandidateProposalItem>? candidates,
    List<UnassignedFaceObservation>? unassignedObservations,
    CommitReceiptResponse? receipt,
    String? errorMessage,
    String? uploadProgress,
  }) {
    return SessionWorkflowState(
      sessionId: sessionId ?? this.sessionId,
      batchId: batchId ?? this.batchId,
      isServerRegistered: isServerRegistered ?? this.isServerRegistered,
      selectedOffering: selectedOffering ?? this.selectedOffering,
      conductedUnitsCount: conductedUnitsCount ?? this.conductedUnitsCount,
      capturedFrames: capturedFrames ?? this.capturedFrames,
      state: state ?? this.state,
      candidates: candidates ?? this.candidates,
      unassignedObservations: unassignedObservations ?? this.unassignedObservations,
      receipt: receipt ?? this.receipt,
      errorMessage: errorMessage,
      uploadProgress: uploadProgress,
    );
  }
}

final sessionDraftStoreProvider = Provider<SessionDraftStore>((ref) => SessionDraftStore());
final apiProvider = Provider<FrsApiService>((ref) => FrsApiService());
final journalKeyProvider = Provider<JournalKeyProvider>((ref) => SecureStorageJournalKeyProvider());
final offlineSyncJournalProvider = ChangeNotifierProvider<OfflineSyncJournal>((ref) {
  final file = OfflineSyncJournal.defaultJournalFile();
  final keyProvider = ref.watch(journalKeyProvider);
  final storage = EncryptedFileJournalStorage(file, keyProvider: keyProvider);
  return OfflineSyncJournal(storage: storage);
});

class SessionNotifier extends Notifier<SessionWorkflowState> {
  FrsApiService get _api => ref.read(apiProvider);
  OfflineSyncJournal get _journal => ref.read(offlineSyncJournalProvider);

  @override
  SessionWorkflowState build() {
    return const SessionWorkflowState();
  }

  static const maxFrames = 12;
  static const maxFrameBytes = 15 * 1024 * 1024;
  bool _captureBusy = false;
  bool _pauseUpload = false;
  Future<void> _pendingWrite = Future.value();

  Future<void> _save(SessionWorkflowState next, {List<int>? image, String? imageId}) {
    final owner = _api.currentUserId;
    if (owner == null || owner.isEmpty) throw StateError('Sign in before saving attendance.');
    final store = ref.read(sessionDraftStoreProvider);
    final document = <String, dynamic>{
      'session_id': next.sessionId, 'batch_id': next.batchId,
      'registered': next.isServerRegistered, 'offering': next.selectedOffering,
      'units': next.conductedUnitsCount, 'state': next.state.name, 'frames': next.capturedFrames,
      'candidates': next.candidates.map((c) => c.toJson()).toList(),
      'unknowns': next.unassignedObservations.map((f) => f.toJson()).toList(),
    };
    final write = _pendingWrite.then((_) => store.save(owner, document, image: image, imageId: imageId));
    _pendingWrite = write.catchError((Object _) {});
    return write;
  }

  Future<void> _saveReview() async {
    if (state.sessionId.isEmpty) return;
    try {
      await _save(state);
    } catch (e) {
      state = state.copyWith(errorMessage: 'Draft changes could not be saved: $e');
    }
  }

  Future<void> restoreDraft() async {
    final owner = _api.currentUserId;
    if (owner == null || state.sessionId.isNotEmpty) return;
    try {
      final d = await ref.read(sessionDraftStoreProvider).read(owner);
      if (d == null || state.sessionId.isNotEmpty || _api.currentUserId != owner) return;
      final phase = SessionState.values.byName(d['state'] as String);
      state = SessionWorkflowState(
        sessionId: d['session_id'] as String, batchId: d['batch_id'] as String,
        isServerRegistered: d['registered'] == true, selectedOffering: d['offering'] as Map<String, dynamic>,
        conductedUnitsCount: d['units'] as int,
        capturedFrames: (d['frames'] as List).cast<Map<String, dynamic>>(),
        candidates: (d['candidates'] as List).cast<Map<String, dynamic>>().map(CandidateProposalItem.fromJson).toList(),
        unassignedObservations: (d['unknowns'] as List).cast<Map<String, dynamic>>().map(UnassignedFaceObservation.fromJson).toList(),
        state: phase == SessionState.processing ? SessionState.capturing : phase,
      );
    } catch (e) {
      state = state.copyWith(errorMessage: 'Saved attendance draft could not be opened: $e');
      rethrow;
    }
  }

  Future<void> selectOffering(Map<String, dynamic> offering, {bool register = true}) async {
    final offeringId = offering['offering_id'] ?? offering['id'] ?? offering['offeringId'];
    if (offeringId is! String || offeringId.isEmpty) throw StateError('A course offering is required.');
    await restoreDraft();
    if (state.sessionId.isNotEmpty && state.state != SessionState.finalized) {
      throw StateError('Resume or discard the current attendance draft before starting another.');
    }
    final draft = SessionWorkflowState(
      sessionId: 'DRAFT-LOCAL-${const Uuid().v4()}', batchId: 'BAT-${const Uuid().v4().substring(0, 8)}',
      selectedOffering: {...offering, 'id': offeringId,
        'scheduled_date': offering['scheduled_date'] ?? DateTime.now().toIso8601String().split('T').first,
        'client_request_id': const Uuid().v4()},
    );
    await _save(draft);
    state = draft;
    if (!register) return;
    try {
      await _registerSession();
    } catch (e) {
      state = state.copyWith(errorMessage: 'Pending offline draft: $e');
    }
  }

  Future<void> _registerSession() async {
    final offering = state.selectedOffering!;
    final batch = state.batchId;
    final owner = _api.currentUserId;
    final serverId = await _api.createSession(
      offeringId: offering['id'] as String, plannedUnits: state.conductedUnitsCount,
      slotId: offering['slot_id'] as String?, sessionDate: offering['scheduled_date'] as String?,
      clientRequestId: offering['client_request_id'] as String?,
    );
    if (serverId == null || serverId.isEmpty) throw StateError('Server registration did not return a session.');
    if (state.batchId != batch || owner != _api.currentUserId) throw StateError('Session changed during registration.');
    final next = state.copyWith(sessionId: serverId, isServerRegistered: true, state: SessionState.rosterFrozen);
    await _save(next);
    state = next;
  }

  Future<HardwareReadinessResult> checkHardwareReadiness({DeviceHardwareChecker? checker}) async {
    final activeChecker = checker ?? const DeviceHardwareChecker();
    final result = await activeChecker.checkReadiness();
    if (!result.isReady) {
      state = state.copyWith(errorMessage: result.warningMessage);
    }
    return result;
  }

  void setConductedUnits(int count) {
    if (count < 1 || count > 4 || state.isServerRegistered) return;
    state = state.copyWith(conductedUnitsCount: count);
    _saveReview();
  }

  Future<void> addCapturedFrame({
    required String frameId, required String hash, String? path, List<int>? bytes,
  }) async {
    if (_captureBusy || state.state == SessionState.processing) throw StateError('Capture is busy.');
    if (state.selectedOffering?['manual_mode'] == true) throw StateError('This session uses manual roll call.');
    if (state.selectedOffering == null || bytes == null || bytes.isEmpty) throw StateError('Select a class and capture a nonempty photo.');
    if (bytes.length > maxFrameBytes || state.capturedFrames.length >= maxFrames) {
      throw StateError('Each session supports up to $maxFrames photos of at most 15 MB each.');
    }
    final digest = sha256.convert(bytes).toString();
    if (digest != hash) throw StateError('Photo integrity check failed.');
    if (state.capturedFrames.any((f) => f['hash'] == hash)) throw StateError('This photo was already added.');
    _captureBusy = true;
    try {
      final nextIndex = state.capturedFrames.fold<int>(0, (v, f) => (f['index'] as int) >= v ? (f['index'] as int) + 1 : v);
      final next = state.copyWith(capturedFrames: [...state.capturedFrames, {
        'frameId': frameId, 'hash': hash, 'index': nextIndex, 'uploaded': false,
      }], state: SessionState.capturing);
      await _save(next, image: bytes, imageId: frameId);
      state = next;
    } finally {
      _captureBusy = false;
    }
  }

  Future<List<int>> framePreview(String frameId) =>
      ref.read(sessionDraftStoreProvider).image(_api.currentUserId!, frameId);

  Future<void> removeFrame(int index) async {
    if (_captureBusy || state.state == SessionState.processing || state.capturedFrames[index]['attempted'] == true) {
      throw StateError('An upload in progress or awaiting acknowledgement must be retried.');
    }
    _captureBusy = true;
    try {
      final updated = [...state.capturedFrames]..removeAt(index);
      final next = state.copyWith(capturedFrames: updated);
      await _save(next);
      state = next;
    } finally {
      _captureBusy = false;
    }
  }

  void pauseUpload() => _pauseUpload = true;

  Future<void> submitBatchForProcessing() async {
    if (_captureBusy || state.state == SessionState.processing) throw StateError('Upload is already running.');
    if (state.capturedFrames.isEmpty) throw StateError('Capture at least one photograph.');
    _pauseUpload = false;
    state = state.copyWith(
      state: SessionState.processing,
      uploadProgress: state.capturedFrames.isNotEmpty
          ? 'Preparing ${state.capturedFrames.length} photos for upload...'
          : 'Processing classroom proposal...',
      errorMessage: null,
    );

    try {
      if (!state.isServerRegistered || state.sessionId.startsWith('DRAFT-LOCAL-')) {
        await _registerSession();
        state = state.copyWith(state: SessionState.processing);
      }

      final owner = _api.currentUserId!;
      for (int i = 0; i < state.capturedFrames.length; i++) {
        final frame = state.capturedFrames[i];
        if (frame['uploaded'] == true) continue;
        if (_pauseUpload) throw StateError('Upload paused. Resume when ready.');
        final bytes = await ref.read(sessionDraftStoreProvider).image(owner, frame['frameId'] as String);
        if (sha256.convert(bytes).toString() != frame['hash']) throw StateError('Stored photo failed its integrity check.');
        final frames = [...state.capturedFrames];
        frames[i] = {...frame, 'attempted': true};
        final next = state.copyWith(capturedFrames: frames, uploadProgress: 'Uploading photo ${i + 1} of ${frames.length}…');
        await _save(next);
        state = next;
        final success = await _api.uploadFrame(
          sessionId: state.sessionId, batchId: state.batchId, frameIndex: frame['index'] as int,
          imageBytes: bytes, filename: 'frame_${frame['index']}.jpg',
          onBytesSent: (sent, total) {
            if (_api.currentUserId == owner && state.state == SessionState.processing) {
              state = state.copyWith(uploadProgress: 'Sending photo ${i + 1} · ${sent ~/ 1024}/${(total + 1023) ~/ 1024} KiB');
            }
          },
        );
        if (!success || owner != _api.currentUserId) throw StateError('Upload did not receive an acknowledgement.');
        final confirmed = [...frames];
        confirmed[i] = {...frames[i], 'uploaded': true};
        final acknowledged = state.copyWith(capturedFrames: confirmed);
        await _save(acknowledged);
        state = acknowledged;
      }
      if (_pauseUpload) throw StateError('Upload paused. Resume when ready.');

      // 2. Poll proposal for live worker reconciliation
      state = state.copyWith(
        uploadProgress: 'Vision worker analyzing classroom faces (YuNet + SFace)...',
      );

      final proposalData = await _api.pollProposalData(
        sessionId: state.sessionId,
        maxAttempts: 6,
        interval: const Duration(seconds: 1),
      );

      final List<dynamic> rawCandidates = proposalData['candidates'] ?? [];
      final candidates = rawCandidates.cast<Map<String, dynamic>>().map(CandidateProposalItem.fromJson).toList();

      final List<dynamic> rawUnknowns = proposalData['unknown_faces'] ?? [];
      final unknowns = rawUnknowns
          .map((item) => UnassignedFaceObservation.fromJson(item as Map<String, dynamic>))
          .toList();

      final reviewed = state.copyWith(
        state: SessionState.inReview,
        candidates: candidates,
        unassignedObservations: unknowns,
        uploadProgress: null,
        errorMessage: null,
      );
      await _save(reviewed);
      state = reviewed;
    } catch (e) {
      state = state.copyWith(
        state: SessionState.capturing,
        uploadProgress: null,
        errorMessage: e.toString().replaceFirst('Exception: ', ''),
      );
      rethrow;
    }
  }

  Future<void> startManualRollCall() async {
    if (_captureBusy || state.state == SessionState.processing || state.capturedFrames.isNotEmpty) {
      throw StateError('Manual roll call requires a session without photos.');
    }
    _captureBusy = true;
    try {
      if (!state.isServerRegistered) await _registerSession();
      final session = state.sessionId;
      final owner = _api.currentUserId;
      final preparing = state.copyWith(
        selectedOffering: {...state.selectedOffering!, 'manual_mode': true},
      );
      await _save(preparing);
      state = preparing;
      final proposal = await _api.startManualReview(session);
      if (owner != _api.currentUserId || session != state.sessionId) throw StateError('Session changed.');
      final roster = (proposal['candidates'] as List).cast<Map<String, dynamic>>()
          .map(CandidateProposalItem.fromJson).toList();
      if (roster.isEmpty) throw StateError('The server returned an empty frozen roster.');
      final next = state.copyWith(state: SessionState.inReview, candidates: roster);
      await _save(next);
      state = next;
    } finally {
      _captureBusy = false;
    }
  }

  void updateStudentUnitAttendance(String studentId, int unitIdx, AttendanceStatus status) {
    final updatedCandidates = state.candidates.map((c) {
      if (c.studentId == studentId) {
        final updatedUnits = Map<int, AttendanceStatus>.from(c.unitAttendance);
        updatedUnits[unitIdx] = status;
        return c.copyWith(unitAttendance: updatedUnits);
      }
      return c;
    }).toList();

    state = state.copyWith(candidates: updatedCandidates);
    _saveReview();
  }

  void resolveCandidateState(String studentId, AttendanceStatus status) {
    final updatedCandidates = state.candidates.map((c) {
      if (c.studentId == studentId) {
        final updatedUnits = <int, AttendanceStatus>{};
        for (int i = 1; i <= state.conductedUnitsCount; i++) {
          updatedUnits[i] = status;
        }
        return c.copyWith(
          proposalStatus: status,
          evidenceState: status == AttendanceStatus.presentConfirmed
              ? EvidenceState.candidate
              : EvidenceState.unknown,
          uncertaintyReason: 'Resolved by faculty instructor',
          unitAttendance: updatedUnits,
          requiresManualAttention: false,
        );
      }
      return c;
    }).toList();

    state = state.copyWith(candidates: updatedCandidates);
    _saveReview();
  }

  /// Explicit faculty action: Deliberately records ABSENT_CONFIRMED for all unadjudicated candidate units.
  void markAllUnadjudicatedAsAbsent() {
    final updated = state.candidates.map((c) {
      final units = Map<int, AttendanceStatus>.from(c.unitAttendance);
      for (int i = 1; i <= state.conductedUnitsCount; i++) {
        units[i] ??= AttendanceStatus.absentConfirmed;
      }
      return c.copyWith(unitAttendance: units);
    }).toList();
    state = state.copyWith(candidates: updated, errorMessage: null);
    _saveReview();
  }

  /// Records faculty review adjudications to the backend audit ledger.
  Future<void> syncAdjudications() async {
    if (state.sessionId.isEmpty) return;
    final adjudications = <Map<String, dynamic>>[];
    for (final c in state.candidates) {
      if (c.unitAttendance.isNotEmpty) {
        final primaryStatus = c.unitAttendance[1] ?? c.proposalStatus;
        if (primaryStatus != null) {
          adjudications.add({
            'student_id': c.studentId,
            'status': primaryStatus.toWire(),
            'reason': c.uncertaintyReason ?? 'FACULTY_ADJUDICATED',
          });
        }
      }
    }
    if (adjudications.isEmpty) return;
    try {
      await _api.adjudicateSession(
        sessionId: state.sessionId,
        adjudications: adjudications,
      );
    } catch (_) {
      // Non-blocking offline resilience; commit carries authoritative ledger state
    }
  }

  Future<CommitReceiptResponse?> commitFinalAttendance() async {
    if (state.state != SessionState.inReview || !state.isServerRegistered || state.candidates.isEmpty) {
      state = state.copyWith(errorMessage: 'Review the registered session roster before final attendance confirmation.');
      return null;
    }
    const uuid = Uuid();
    final idempotencyKey = 'IDEMP-${state.batchId}-${state.sessionId}';

    // Invariant FR-08 / P0-G: Strict faculty adjudication. Zero silent defaults to absentConfirmed.
    // Verify every candidate has an explicit decision for every conducted unit.
    final unadjudicatedRolls = <String>[];
    for (final c in state.candidates) {
      for (int i = 1; i <= state.conductedUnitsCount; i++) {
        if (c.unitAttendance[i] == null) {
          unadjudicatedRolls.add(c.rollNumber);
          break;
        }
      }
    }

    if (unadjudicatedRolls.isNotEmpty) {
      final err = 'Adjudication incomplete: ${unadjudicatedRolls.length} student(s) require explicit faculty decision across all conducted units.';
      state = state.copyWith(errorMessage: err);
      return null;
    }

    // Persist faculty adjudication audit log
    await syncAdjudications();

    final activeAccountId = _api.currentUserId;
    String failure = 'No server receipt received';
    try {
      final serverReceipt = await _api.commitSession(
        sessionId: state.sessionId,
        idempotencyKey: idempotencyKey,
        conductedUnitsCount: state.conductedUnitsCount,
        candidates: state.candidates,
      );

      if (serverReceipt != null && serverReceipt.sessionId == state.sessionId &&
          serverReceipt.idempotencyKey == idempotencyKey) {
        if (activeAccountId != null) await _clearDraft(activeAccountId);
        state = state.copyWith(
          state: SessionState.finalized,
          receipt: serverReceipt,
          errorMessage: null,
        );
        return serverReceipt;
      }
    } on CommitRejectedException catch (e) {
      state = state.copyWith(errorMessage: e.toString());
      return null;
    } on SessionExpiredException catch (e) {
      state = state.copyWith(errorMessage: e.toString());
      return null;
    } catch (e) {
      failure = e.toString().replaceFirst('Exception: ', '');
    }

    if (activeAccountId == null || activeAccountId.isEmpty || activeAccountId != _api.currentUserId) {
      state = state.copyWith(errorMessage: 'Attendance could not be queued without the original faculty account.');
      return null;
    }
    final candidatesPayload = state.candidates.map((c) => c.toJson()).toList();

    final queued = _journal.enqueueMutation(
      QueuedMutation(
        id: 'MUT-${uuid.v4().substring(0, 8).toUpperCase()}',
        mutationType: 'SESSION_COMMIT',
        accountId: activeAccountId,
        sessionId: state.sessionId,
        idempotencyKey: idempotencyKey,
        payload: {
          'session_id': state.sessionId,
          'conducted_units_count': state.conductedUnitsCount,
          'candidates': candidatesPayload,
        },
        createdAt: DateTime.now(),
      ),
    );

    state = state.copyWith(
      errorMessage: queued
          ? 'Commit failed: $failure. Mutation queued in offline journal.'
          : 'Commit failed: $failure. Offline journal write failed or queue is full. Attendance was not queued.',
    );
    return null;
  }

  Future<int>? _syncInFlight;

  Future<int> syncOfflineJournal() {
    return _syncInFlight ??= _replayJournal().whenComplete(() {
      _syncInFlight = null;
    });
  }

  Future<int> _replayJournal() async {
    final api = _api;
    final journal = _journal;
    final activeAccountId = api.currentUserId;
    if (activeAccountId == null || activeAccountId.isEmpty) return 0;
    final pending = journal.getPendingMutationsForAccount(activeAccountId);
    int syncedCount = 0;
    for (final mutation in pending) {
      if (api.currentUserId != activeAccountId || api.authToken == null) break;
      final attempted = mutation.lastAttemptedAt;
      if (attempted != null &&
          DateTime.now().difference(attempted).inMilliseconds < journal.calculateBackoffMs(mutation.attemptCount)) {
        continue;
      }
      if (mutation.mutationType == 'SESSION_COMMIT') {
        try {
          final commitCandidates = (mutation.payload['candidates'] as List)
              .map((item) => CandidateProposalItem.fromJson(item as Map<String, dynamic>))
              .toList();
          final serverReceipt = await api.commitSession(
            sessionId: mutation.sessionId,
            idempotencyKey: mutation.idempotencyKey,
            conductedUnitsCount: mutation.payload['conducted_units_count'] as int,
            candidates: commitCandidates,
          );
          if (serverReceipt != null && serverReceipt.sessionId == mutation.sessionId &&
              serverReceipt.idempotencyKey == mutation.idempotencyKey) {
            if (!journal.markSynced(mutation.id)) break;
            syncedCount++;
            if (api.currentUserId == activeAccountId && mutation.sessionId == state.sessionId) {
              await _clearDraft(activeAccountId);
              state = state.copyWith(
                state: SessionState.finalized,
                receipt: serverReceipt,
                errorMessage: null,
              );
            }
          } else {
            journal.recordFailure(mutation.id, 'Connection unreachable during background sync');
          }
        } on CommitRejectedException catch (e) {
          journal.recordFailure(mutation.id, e.toString(), isTerminal: true);
        } on SessionExpiredException {
          break; // Resume after this account signs in again.
        } catch (e) {
          journal.recordFailure(mutation.id, e.toString().replaceFirst('Exception: ', ''));
        }
      }
    }
    try {
      await ref.read(bidirectionalSyncProvider).syncNow();
    } catch (_) {}
    return syncedCount;
  }

  Future<CommitReceiptResponse?> checkCommitReceiptStatus() async {
    if (state.sessionId.isEmpty) return null;
    try {
      final serverReceipt = await _api.getSessionReceipt(state.sessionId);
      if (serverReceipt != null) {
        state = state.copyWith(
          state: SessionState.finalized,
          receipt: serverReceipt,
          errorMessage: null,
        );
        return serverReceipt;
      }
    } catch (e) {
      state = state.copyWith(
        errorMessage: 'Receipt status check failed: ${e.toString().replaceFirst('Exception: ', '')}',
      );
    }
    return null;
  }

  Future<void> _clearDraft(String owner) async {
    await _pendingWrite;
    await ref.read(sessionDraftStoreProvider).clear(owner);
  }

  Future<void> resetSession() async {
    final owner = _api.currentUserId;
    if (owner != null) await _clearDraft(owner);
    state = const SessionWorkflowState();
  }
}

final sessionProvider = NotifierProvider<SessionNotifier, SessionWorkflowState>(SessionNotifier.new);

final bidirectionalSyncProvider = Provider<BidirectionalSyncService>((ref) {
  final api = ref.watch(apiProvider);
  return BidirectionalSyncService(api: api);
});

final assignedOfferingsProvider = FutureProvider<List<Map<String, dynamic>>>((ref) async {
  final api = ref.watch(apiProvider);
  return api.getAssignedOfferings();
});
