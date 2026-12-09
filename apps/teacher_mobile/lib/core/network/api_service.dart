import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import '../../data/models/domain_contracts.dart';

/// FRS API Service connecting Flutter Teacher Client to FastAPI Control Plane.
/// Conforms to canonical OpenAPI contracts and unwraps ResponseEnvelope wrappers.
/// In live-demo mode, fails closed rather than returning mock proposals or fake receipts.
class SessionExpiredException implements Exception {
  final String message;
  const SessionExpiredException([this.message = 'Session expired. Please log in again.']);
  @override
  String toString() => message;
}

class CommitRejectedException implements Exception {
  final int statusCode;
  const CommitRejectedException(this.statusCode);

  @override
  String toString() => 'Attendance commit rejected (HTTP $statusCode). Refresh and review the session.';
}

class ApiHttpException implements Exception {
  final int statusCode;
  final String message;
  const ApiHttpException(this.statusCode, this.message);

  bool get isPermanentClientRejection =>
      statusCode >= 400 &&
      statusCode < 500 &&
      statusCode != 401 &&
      statusCode != 408 &&
      statusCode != 429;

  @override
  String toString() => message;
}

class SignInRejectedException implements Exception {
  final String message;
  final String? reason;
  const SignInRejectedException(this.message, this.reason);

  bool get requestAuthenticatorCode =>
      reason == 'MFA_CODE_REQUIRED' || reason == 'MFA_CODE_INVALID';

  @override
  String toString() => message;
}

class FrsApiService {
  static const String defaultBaseUrl = String.fromEnvironment(
    'API_URL',
    defaultValue: 'http://127.0.0.1:8000/api/v1',
  );

  String baseUrl;
  final http.Client _client;
  String? authToken;
  String? currentUserId;
  String? currentUserEmail;
  String? currentUserRole;
  bool liveDemoMode;
  String? lastConnectionError;
  void Function()? onSessionExpired;

  String get activeUserId => currentUserId ?? 'FACULTY-KUCET';

  static String _validateBaseUrl(String url) {
    if (kReleaseMode) {
      final uri = Uri.tryParse(url);
      if (uri != null) {
        if (uri.scheme == 'http') {
          throw UnsupportedError('Production release builds strictly prohibit cleartext HTTP. Base URL must use HTTPS.');
        }
        if (uri.host == 'localhost' || uri.host == '127.0.0.1' || uri.host == '0.0.0.0') {
          throw UnsupportedError('Production release builds strictly prohibit loopback hostnames.');
        }
      }
    }
    return url;
  }

  void updateBaseUrl(String newUrl) {
    if (kReleaseMode) {
      throw UnsupportedError('Dynamic endpoint switching is disabled in production release builds.');
    }
    baseUrl = _validateBaseUrl(newUrl);
  }

  FrsApiService({
    String? baseUrl,
    http.Client? client,
    this.authToken,
    this.currentUserId,
    this.currentUserEmail,
    this.currentUserRole,
    this.liveDemoMode = true,
    this.onSessionExpired,
  })  : baseUrl = _validateBaseUrl(baseUrl ?? defaultBaseUrl),
        _client = client ?? http.Client();

  Map<String, String> _headers({Map<String, String>? extra}) {
    final headers = <String, String>{
      'Accept': 'application/json',
      'Content-Type': 'application/json',
    };
    if (authToken != null && authToken!.isNotEmpty) {
      headers['Authorization'] = 'Bearer $authToken';
    }
    if (extra != null) {
      headers.addAll(extra);
    }
    return headers;
  }

  void _checkAuthError(http.Response res) {
    if (res.statusCode == 401) {
      authToken = null;
      onSessionExpired?.call();
      throw const SessionExpiredException();
    }
  }

  dynamic _unwrap(http.Response res) {
    final decoded = jsonDecode(res.body);
    if (decoded is Map<String, dynamic> && decoded.containsKey('data')) {
      return decoded['data'];
    }
    return decoded;
  }

  /// Verifies connectivity to the FastAPI control plane endpoint.
  Future<bool> checkConnection() async {
    lastConnectionError = null;
    try {
      final res = await _client.get(
        Uri.parse('$baseUrl/health/liveness'),
        headers: _headers(),
      ).timeout(const Duration(seconds: 4));
      if (res.statusCode == 200) return true;
      lastConnectionError = 'Liveness probe returned HTTP ${res.statusCode}: ${res.body}';
    } catch (e) {
      lastConnectionError = 'Liveness probe failed: ${e.toString().replaceFirst("Exception: ", "")}';
    }

    try {
      final resAlt = await _client.get(
        Uri.parse('$baseUrl/health/readiness'),
        headers: {'Accept': 'application/json'},
      ).timeout(const Duration(seconds: 4));
      if (resAlt.statusCode == 200) return true;
      lastConnectionError = 'Readiness probe returned HTTP ${resAlt.statusCode}: ${resAlt.body}';
      return false;
    } catch (eAlt) {
      lastConnectionError = eAlt.toString().replaceFirst("Exception: ", "");
      return false;
    }
  }

  /// POST /auth/login
  /// Authenticates faculty credentials against FastAPI control plane.
  Future<Map<String, dynamic>?> login({
    required String email,
    required String password,
    String? oneTimeCode,
  }) async {
    final code = oneTimeCode?.trim();
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/login'),
      headers: _headers(),
      body: jsonEncode({
        'email': email,
        'password': password,
        if (code != null && code.isNotEmpty) 'one_time_code': code,
      }),
    ).timeout(const Duration(seconds: 8));

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        authToken = payload['access_token'] as String?;
        currentUserId = payload['user_id'] as String?;
        currentUserEmail = payload['email'] as String?;
        currentUserRole = payload['role'] as String?;
        return payload;
      }
    }

    throw _signInError(res);
  }

  /// POST /auth/firebase (or /auth/firebase/signup when rollNumber provided)
  /// Exchanges a verified Firebase ID token for an institutional JWT access token.
  Future<Map<String, dynamic>?> loginWithFirebase({
    required String firebaseIdToken,
    String? rollNumber,
    String? oneTimeCode,
  }) async {
    final code = oneTimeCode?.trim();
    final roll = rollNumber?.trim();
    final endpoint = (roll != null && roll.isNotEmpty) ? '$baseUrl/auth/firebase/signup' : '$baseUrl/auth/firebase';
    final res = await _client.post(
      Uri.parse(endpoint),
      headers: _headers(),
      body: jsonEncode({
        'id_token': firebaseIdToken,
        if (roll != null && roll.isNotEmpty) 'roll_number': roll,
        if (code != null && code.isNotEmpty) 'one_time_code': code,
      }),
    ).timeout(const Duration(seconds: 10));

    return _handleAuthExchangeResponse(res);
  }

  /// POST /auth/google
  /// Exchanges a verified Google ID token for a scoped app session.
  Future<Map<String, dynamic>?> loginWithGoogle({
    required String googleIdToken,
    String? rollNumber,
    String? oneTimeCode,
  }) async {
    final roll = rollNumber?.trim();
    final code = oneTimeCode?.trim();
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/google'),
      headers: _headers(),
      body: jsonEncode({
        'id_token': googleIdToken,
        if (roll != null && roll.isNotEmpty) 'roll_number': roll,
        if (code != null && code.isNotEmpty) 'one_time_code': code,
      }),
    ).timeout(const Duration(seconds: 10));

    return _handleAuthExchangeResponse(res);
  }

  /// POST /auth/clerk
  /// Exchanges a verified Clerk session JWT for a scoped institutional JWT.
  Future<Map<String, dynamic>?> loginWithClerk({
    required String clerkSessionToken,
    String? oneTimeCode,
  }) async {
    final code = oneTimeCode?.trim();
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/clerk'),
      headers: _headers(),
      body: jsonEncode({
        'session_token': clerkSessionToken,
        if (code != null && code.isNotEmpty) 'one_time_code': code,
      }),
    ).timeout(const Duration(seconds: 10));

    return _handleAuthExchangeResponse(res);
  }

  Map<String, dynamic>? _handleAuthExchangeResponse(http.Response res) {
    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        authToken = payload['access_token'] as String?;
        currentUserId = payload['user_id'] as String?;
        currentUserEmail = payload['email'] as String?;
        currentUserRole = payload['role'] as String?;
        return payload;
      }
    }
    throw _signInError(res);
  }

  /// GET /auth/providers — Non-secret Clerk + Firebase client config.
  Future<Map<String, dynamic>> getAuthProviders() async {
    final res = await _client.get(Uri.parse('$baseUrl/auth/providers'), headers: {'Accept': 'application/json'}).timeout(const Duration(seconds: 6));
    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) return payload;
    }
    return {};
  }

  SignInRejectedException _signInError(http.Response response) {
    final fallback = 'Sign-in rejected (HTTP ${response.statusCode}).';
    try {
      final body = jsonDecode(response.body);
      final error = body is Map ? body['error'] : null;
      if (error is Map) {
        final message = error['message'];
        final reason = error['reason_code'];
        return SignInRejectedException(
          message is String ? message : fallback,
          reason is String ? reason : null,
        );
      }
    } on FormatException {
      // A gateway may return HTML or an empty response body.
    }
    return SignInRejectedException(fallback, null);
  }

  /// POST /auth/refresh
  /// Refreshes the institutional JWT access token.
  Future<Map<String, dynamic>?> refreshToken() async {
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/refresh'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 8));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        authToken = payload['access_token'] as String?;
        currentUserId = payload['user_id'] as String?;
        currentUserEmail = payload['email'] as String?;
        currentUserRole = payload['role'] as String?;
        return payload;
      }
    }
    return null;
  }

  /// Revokes active server-side session token (best-effort) and clears local context.
  Future<void> logout() async {
    final token = authToken;
    if (token != null && token.isNotEmpty) {
      try {
        await _client
            .post(
              Uri.parse('$baseUrl/auth/logout'),
              headers: _headers(),
            )
            .timeout(const Duration(seconds: 3));
      } catch (_) {
        // Offline or unreachable backend: local session purge still proceeds.
      }
    }
    authToken = null;
    currentUserId = null;
    currentUserEmail = null;
    currentUserRole = null;
  }

  /// GET /academic/offerings
  Future<List<Map<String, dynamic>>> getAssignedOfferings() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/academic/offerings'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 8));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is List) {
        return payload.cast<Map<String, dynamic>>();
      }
    }
    throw Exception('Failed to load assigned subject offerings from $baseUrl (HTTP ${res.statusCode}): ${res.body}');
  }

  /// GET /academic/offerings/{offering_id}/class-pack
  Future<Map<String, dynamic>> getClassPack(String offeringId, {String? embeddingNamespace}) async {
    final res = await _client.get(
      Uri.parse('$baseUrl/academic/offerings/$offeringId/class-pack').replace(
        queryParameters: embeddingNamespace == null ? null : {'embedding_namespace': embeddingNamespace},
      ),
      headers: _headers(),
    ).timeout(const Duration(seconds: 15));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Failed to load class pack for $offeringId (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /sessions
  Future<String?> createSession({
    required String offeringId,
    required int plannedUnits,
    String? slotId,
    String? sessionDate,
    String? clientRequestId,
  }) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/sessions'),
      headers: _headers(),
      body: jsonEncode({
        'offering_id': offeringId,
        'planned_units': plannedUnits,
        if (slotId != null) 'slot_id': slotId,
        if (sessionDate != null) 'session_date': sessionDate,
        if (clientRequestId != null) 'client_request_id': clientRequestId,
      }),
    ).timeout(const Duration(seconds: 8));
    _checkAuthError(res);

    if (res.statusCode == 200 || res.statusCode == 201) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload['id'] as String?;
      }
    }
    throw Exception('Server session registration failed on $baseUrl (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /sessions/{session_id}/batches/{batch_id}/frames
  /// P0-A: Real multipart/form-data upload of camera image bytes.
  Future<bool> uploadFrame({
    required String sessionId,
    required String batchId,
    required int frameIndex,
    required List<int> imageBytes,
    required String filename,
    void Function(int sent, int total)? onBytesSent,
  }) async {
    final uri = Uri.parse('$baseUrl/sessions/$sessionId/batches/$batchId/frames');
    final request = http.MultipartRequest('POST', uri);
    if (authToken != null && authToken!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $authToken';
    }
    request.headers['Accept'] = 'application/json';
    request.fields['frame_index'] = frameIndex.toString();
    Stream<List<int>> chunks() async* {
      const chunkSize = 64 * 1024;
      for (var start = 0; start < imageBytes.length; start += chunkSize) {
        final end = (start + chunkSize).clamp(0, imageBytes.length);
        yield imageBytes.sublist(start, end);
        onBytesSent?.call(end, imageBytes.length);
      }
    }
    request.files.add(http.MultipartFile('file', chunks(), imageBytes.length, filename: filename));

    final streamedResponse = await _client.send(request).timeout(const Duration(seconds: 20));
    final res = await http.Response.fromStream(streamedResponse);
    _checkAuthError(res);
    if (res.statusCode == 200 || res.statusCode == 201) {
      final frame = _unwrap(res);
      if (frame is! Map || frame['id'] is! String || (frame['id'] as String).isEmpty ||
          frame['frame_index'] != frameIndex || frame['content_sha256'] is! String) {
        throw StateError('Server did not acknowledge this frame.');
      }
      return true;
    }
    throw Exception('Photo upload rejected by server on $uri (HTTP ${res.statusCode}): ${res.body}');
  }

  Future<Map<String, dynamic>> startManualReview(String sessionId) async {
    final response = await _client.post(Uri.parse('$baseUrl/sessions/$sessionId/manual-review'),
      headers: _headers(), body: '{}').timeout(const Duration(seconds: 8));
    _checkAuthError(response);
    if (response.statusCode == 200) {
      final proposal = _unwrap(response);
      if (proposal is Map<String, dynamic> && proposal['session_id'] == sessionId &&
          proposal['candidates'] is List) {
        return proposal;
      }
    }
    throw StateError('Manual roster unavailable (HTTP ${response.statusCode}).');
  }

  /// GET /sessions/{id}/proposal
  /// Retrieves live vision worker candidate proposals and unknown observations.
  Future<Map<String, dynamic>> getSessionProposalData(String sessionId) async {
    final res = await _client.get(
      Uri.parse('$baseUrl/sessions/$sessionId/proposal'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 8));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Proposal retrieval failed on $baseUrl/sessions/$sessionId/proposal (HTTP ${res.statusCode}): ${res.body}');
  }

  /// Explicit completion contract polling for vision worker processing.
  Future<Map<String, dynamic>> pollProposalData({
    required String sessionId,
    int maxAttempts = 12,
    Duration interval = const Duration(milliseconds: 800),
  }) async {
    Object? lastError;
    for (int i = 0; i < maxAttempts; i++) {
      try {
        final res = await _client.get(
          Uri.parse('$baseUrl/sessions/$sessionId/proposal'),
          headers: _headers(),
        ).timeout(const Duration(seconds: 5));
        _checkAuthError(res);

        if (res.statusCode == 200) {
          final payload = _unwrap(res);
          if (payload is Map<String, dynamic>) {
            final bool isComplete = payload['is_processing_complete'] == true;
            final String? jobState = payload['job_state'] as String?;
            if (isComplete && (jobState == 'PROPOSAL_READY' || jobState == 'COMPLETED')) {
              return payload;
            }
          }
        } else {
          lastError = 'HTTP ${res.statusCode}: ${res.body}';
        }
      } catch (e) {
        lastError = e;
        if (i == maxAttempts - 1) rethrow;
      }
      if (i < maxAttempts - 1) {
        await Future.delayed(interval);
      }
    }
    final detail = lastError != null ? ' ($lastError)' : '';
    throw Exception('Vision worker processing timed out for session $sessionId on $baseUrl$detail.');
  }

  /// POST /sessions/{id}/adjudicate
  /// Records faculty manual review adjudications in the backend audit ledger.
  Future<Map<String, dynamic>?> adjudicateSession({
    required String sessionId,
    required List<Map<String, dynamic>> adjudications,
  }) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/sessions/$sessionId/adjudicate'),
      headers: _headers(),
      body: jsonEncode({
        'adjudications': adjudications,
      }),
    ).timeout(const Duration(seconds: 8));
    _checkAuthError(res);

    if (res.statusCode == 200 || res.statusCode == 201) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Session adjudication failed on $baseUrl (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /sessions/{id}/commit
  /// P0-G: Strict faculty adjudication. Zero silent defaults to absentConfirmed.
  Future<CommitReceiptResponse?> commitSession({
    required String sessionId,
    required String idempotencyKey,
    required int conductedUnitsCount,
    required List<CandidateProposalItem> candidates,
  }) async {
    final decisions = <Map<String, dynamic>>[];
    for (final c in candidates) {
      for (int i = 1; i <= conductedUnitsCount; i++) {
        final status = c.unitAttendance[i];
        if (status == null) {
          throw Exception('Cannot commit: Student ${c.rollNumber} has no explicit attendance decision for conducted unit $i.');
        }
        decisions.add({
          'student_id': c.studentId,
          'unit_index': i,
          'status': status.toWire(),
          'reason_code': 'FACULTY_COMMIT',
        });
      }
    }

    final res = await _client.post(
      Uri.parse('$baseUrl/sessions/$sessionId/commit'),
      headers: _headers(),
      body: jsonEncode({
        'idempotency_key': idempotencyKey,
        'conducted_unit_indices': List.generate(conductedUnitsCount, (i) => i + 1),
        'decisions': decisions,
      }),
    ).timeout(const Duration(seconds: 10));
    _checkAuthError(res);

    if (res.statusCode == 200 || res.statusCode == 201) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return CommitReceiptResponse.fromJson(payload);
      }
    }
    if (res.statusCode >= 400 && res.statusCode < 500 && res.statusCode != 408 && res.statusCode != 429) {
      throw CommitRejectedException(res.statusCode);
    }
    throw Exception('Session commit failed (HTTP ${res.statusCode})');
  }

  /// GET /sessions/{id}/receipt
  /// Queries the authoritative commit receipt from the server.
  Future<CommitReceiptResponse?> getSessionReceipt(String sessionId) async {
    final res = await _client.get(
      Uri.parse('$baseUrl/sessions/$sessionId/receipt'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return CommitReceiptResponse.fromJson(payload);
      }
    }
    throw Exception('Receipt query failed on $baseUrl (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /sessions/{id}/receipt/verify
  Future<Map<String, dynamic>?> verifySessionReceipt(String sessionId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/sessions/$sessionId/receipt/verify'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    return null;
  }

  /// GET /sessions?limit=...
  Future<List<Map<String, dynamic>>> getRecentSessions({int limit = 20}) async {
    final res = await _client.get(
      Uri.parse('$baseUrl/sessions?limit=$limit'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is List) {
        return payload.cast<Map<String, dynamic>>();
      }
    }
    return [];
  }

  /// GET /academic/faculty/me/schedule?days=...
  Future<List<Map<String, dynamic>>> getFacultySchedule({int days = 7}) async {
    final res = await _client.get(
      Uri.parse('$baseUrl/academic/faculty/me/schedule?days=$days'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is List) {
        return payload.cast<Map<String, dynamic>>();
      }
    }
    return [];
  }

  /// POST /demo/analyze
  /// Universal demo photo analysis with visual bounding boxes, resolution-adaptive thresholding, and optional department/year/model scoping.
  Future<DemoAnalysisResponse> analyzeDemoImage({
    required List<int> imageBytes,
    required String filename,
    double matchThreshold = 0.460,
    double marginThreshold = 0.10,
    double blurThreshold = 50.0,
    String? departmentCode,
    String? academicYear,
    String? cohortMode,
    String? modelId,
  }) async {
    final uri = Uri.parse('$baseUrl/demo/analyze');
    final request = http.MultipartRequest('POST', uri);
    request.headers['Accept'] = 'application/json';
    if (authToken != null && authToken!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $authToken';
    }
    request.fields['match_threshold'] = matchThreshold.toString();
    request.fields['margin_threshold'] = marginThreshold.toString();
    request.fields['blur_threshold'] = blurThreshold.toString();
    if (departmentCode != null && departmentCode.isNotEmpty && departmentCode != 'ALL') {
      request.fields['department_code'] = departmentCode;
    }
    if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      request.fields['academic_year'] = academicYear;
    }
    if (cohortMode != null && cohortMode.isNotEmpty && cohortMode != 'ALL') {
      request.fields['cohort_mode'] = cohortMode.toLowerCase();
    }
    if (modelId != null && modelId.isNotEmpty) {
      request.fields['model_id'] = modelId;
    }
    request.files.add(
      http.MultipartFile.fromBytes('file', imageBytes, filename: filename),
    );

    final streamed = await _client.send(request).timeout(const Duration(seconds: 90));
    final res = await http.Response.fromStream(streamed);
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return DemoAnalysisResponse.fromJson(payload);
      }
    }
    throw Exception('Demo photo analysis failed on $baseUrl (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /demo/analyze/stream — Server-Sent Events realtime analysis stream
  Future<DemoAnalysisResponse> analyzeDemoImageStream({
    required List<int> imageBytes,
    required String filename,
    double matchThreshold = 0.460,
    double marginThreshold = 0.10,
    double blurThreshold = 50.0,
    String? departmentCode,
    String? academicYear,
    String? cohortMode,
    String? modelId,
    void Function(String statusLabel)? onStatus,
  }) async {
    final uri = Uri.parse('$baseUrl/demo/analyze/stream');
    final request = http.MultipartRequest('POST', uri);
    request.headers['Accept'] = 'text/event-stream';
    if (authToken != null && authToken!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $authToken';
    }
    request.fields['match_threshold'] = matchThreshold.toString();
    request.fields['margin_threshold'] = marginThreshold.toString();
    request.fields['blur_threshold'] = blurThreshold.toString();
    if (departmentCode != null && departmentCode.isNotEmpty && departmentCode != 'ALL') {
      request.fields['department_code'] = departmentCode;
    }
    if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      request.fields['academic_year'] = academicYear;
    }
    if (cohortMode != null && cohortMode.isNotEmpty && cohortMode != 'ALL') {
      request.fields['cohort_mode'] = cohortMode.toLowerCase();
    }
    if (modelId != null && modelId.isNotEmpty) {
      request.fields['model_id'] = modelId;
    }
    request.files.add(
      http.MultipartFile.fromBytes('file', imageBytes, filename: filename),
    );

    final streamed = await _client.send(request).timeout(const Duration(seconds: 95));
    if (streamed.statusCode >= 400) {
      final errBody = await streamed.stream.bytesToString();
      throw Exception('Stream analysis rejected (HTTP ${streamed.statusCode}): $errBody');
    }

    DemoAnalysisResponse? completed;
    await for (final line in streamed.stream.transform(utf8.decoder).transform(const LineSplitter())) {
      if (!line.startsWith('data:')) continue;
      final jsonStr = line.substring(5).trim();
      if (jsonStr.isEmpty) continue;
      final evt = jsonDecode(jsonStr);
      if (evt is! Map<String, dynamic>) continue;
      final stage = evt['stage']?.toString();
      if (stage == 'detecting') {
        onStatus?.call(evt['message']?.toString() ?? 'Detecting faces...');
      } else if (stage == 'complete' && evt['data'] is Map<String, dynamic>) {
        completed = DemoAnalysisResponse.fromJson(evt['data'] as Map<String, dynamic>);
      } else if (stage == 'error') {
        throw Exception(evt['detail']?.toString() ?? 'Remote analysis failed');
      }
    }
    if (completed != null) return completed;
    throw Exception('Analysis stream ended without a completed result.');
  }

  /// Issues a short-lived SSE ticket and opens an authenticated event stream.
  Future<http.StreamedResponse> openEventsSseStream(List<String> channels) async {
    final ticketData = await _requestJson(
      'POST',
      '/events/ticket',
      body: {'channels': channels},
      errorPrefix: 'Failed to request live event ticket',
    );
    final ticket = (ticketData as Map<String, dynamic>)['ticket']?.toString() ?? '';
    final chQuery = Uri.encodeQueryComponent(channels.join(','));
    final uri = Uri.parse('$baseUrl/events/stream?channels=$chQuery&ticket=${Uri.encodeQueryComponent(ticket)}');
    final req = http.Request('GET', uri)..headers['Accept'] = 'text/event-stream';
    return _client.send(req);
  }

  /// GET /demo/enrolled-students
  Future<List<Map<String, dynamic>>> getDemoEnrolledStudents({
    String? departmentCode,
    String? academicYear,
    String? cohortMode,
    String? modelId,
  }) async {
    final params = <String>[];
    if (departmentCode != null && departmentCode.isNotEmpty && departmentCode != 'ALL') {
      params.add('department_code=$departmentCode');
    }
    if (academicYear != null && academicYear.isNotEmpty && academicYear != 'ALL') {
      params.add('academic_year=$academicYear');
    }
    if (cohortMode != null && cohortMode.isNotEmpty && cohortMode != 'ALL') {
      params.add('cohort_mode=${cohortMode.toLowerCase()}');
    }
    if (modelId != null && modelId.isNotEmpty) {
      params.add('model_id=$modelId');
    }
    String url = '$baseUrl/demo/enrolled-students';
    if (params.isNotEmpty) {
      url += '?${params.join('&')}';
    }
    final res = await _client.get(
      Uri.parse(url),
      headers: _headers(),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is List) {
        return payload.cast<Map<String, dynamic>>();
      }
    }
    throw Exception('Failed to load demo enrolled students (HTTP ${res.statusCode}): ${res.body}');
  }

  /// GET /demo/models
  Future<Map<String, dynamic>> getDemoModels() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/demo/models'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Failed to load demo recognition models (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /demo/models/select
  Future<void> selectDemoModel(String modelId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/demo/models/select'),
      headers: _headers(),
      body: jsonEncode({'model_id': modelId}),
    ).timeout(const Duration(seconds: 6));
    _checkAuthError(res);

    if (res.statusCode != 200) {
      throw Exception('Failed to set active demo model (HTTP ${res.statusCode}): ${res.body}');
    }
  }

  /// POST /enrollment/mobile/direct-enroll
  /// Direct student enrollment from mobile device (RMX5003).
  /// Saves photo to Cloudinary and computes multi-model embeddings (Option 1, Option 3, Fine-Tuned).
  Future<Map<String, dynamic>> directEnrollStudent({
    required String rollNumber,
    required String fullName,
    required String department,
    String? academicYear,
    String? institutionalEmail,
    required List<int> photoBytes,
    required String filename,
  }) async {
    final uri = Uri.parse('$baseUrl/enrollment/mobile/direct-enroll');
    final request = http.MultipartRequest('POST', uri);
    request.headers['Accept'] = 'application/json';
    if (authToken != null && authToken!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $authToken';
    }
    request.fields['roll_number'] = rollNumber.trim().toUpperCase();
    request.fields['full_name'] = fullName.trim();
    request.fields['department'] = department.trim().toUpperCase();
    if (academicYear != null && academicYear.isNotEmpty) {
      request.fields['academic_year'] = academicYear.trim();
    }
    if (institutionalEmail != null && institutionalEmail.isNotEmpty) {
      request.fields['institutional_email'] = institutionalEmail.trim();
    }
    request.files.add(
      http.MultipartFile.fromBytes('photo', photoBytes, filename: filename),
    );

    final streamed = await _client.send(request).timeout(const Duration(seconds: 45));
    final res = await http.Response.fromStream(streamed);
    _checkAuthError(res);

    if (res.statusCode == 200 || res.statusCode == 201) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Student direct enrollment failed (HTTP ${res.statusCode}): ${res.body}');
  }

  /// GET /academic/students
  /// Retrieves enrolled students from the central database.
  Future<List<Map<String, dynamic>>> getAllStudents({int limit = 200}) async {
    final res = await _client.get(
      Uri.parse('$baseUrl/academic/students?limit=$limit'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 8));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is List) {
        return payload.cast<Map<String, dynamic>>();
      }
    }
    throw Exception('Failed to load students (HTTP ${res.statusCode}): ${res.body}');
  }

  /// PATCH /academic/students/{studentId}
  /// Developer rewrite of student details (name, roll, branch/department, year, email).
  Future<Map<String, dynamic>> updateStudentDetails({
    required String studentId,
    String? fullName,
    String? rollNumber,
    String? departmentCode,
    String? academicYear,
    String? institutionalEmail,
    String? status,
  }) async {
    final body = <String, dynamic>{};
    if (fullName != null) body['full_name'] = fullName.trim();
    if (rollNumber != null) body['roll_number'] = rollNumber.trim().toUpperCase();
    if (departmentCode != null) body['department_code'] = departmentCode.trim().toUpperCase();
    if (academicYear != null) body['academic_year'] = academicYear.trim();
    if (institutionalEmail != null) body['institutional_email'] = institutionalEmail.trim();
    if (status != null) body['lifecycle_status'] = status;

    final res = await _client.patch(
      Uri.parse('$baseUrl/academic/students/$studentId'),
      headers: _headers(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 10));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Failed to update student details (HTTP ${res.statusCode}): ${res.body}');
  }

  /// POST /academic/students/{studentId}/photo
  /// Developer replaces/changes student photo. Saves portrait & recalculates biometric feature embeddings.
  Future<Map<String, dynamic>> updateStudentPhoto({
    required String studentId,
    required List<int> photoBytes,
    required String filename,
  }) async {
    final uri = Uri.parse('$baseUrl/academic/students/$studentId/photo');
    final request = http.MultipartRequest('POST', uri);
    request.headers['Accept'] = 'application/json';
    if (authToken != null && authToken!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $authToken';
    }
    request.files.add(
      http.MultipartFile.fromBytes('photo', photoBytes, filename: filename),
    );

    final streamed = await _client.send(request).timeout(const Duration(seconds: 45));
    final res = await http.Response.fromStream(streamed);
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Failed to update student photo (HTTP ${res.statusCode}): ${res.body}');
  }

  /// DELETE /academic/students/{studentId}/photo
  /// Purges student face photo and all model embeddings from database.
  Future<Map<String, dynamic>> deleteStudentPhoto({required String studentId}) async {
    final res = await _client.delete(
      Uri.parse('$baseUrl/academic/students/$studentId/photo'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 10));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Failed to delete student photo (HTTP ${res.statusCode}): ${res.body}');
  }

  /// DELETE /academic/students/{studentId}
  /// Permanently deletes student record from database.
  Future<Map<String, dynamic>> deleteStudent({required String studentId}) async {
    final res = await _client.delete(
      Uri.parse('$baseUrl/academic/students/$studentId'),
      headers: _headers(),
    ).timeout(const Duration(seconds: 10));
    _checkAuthError(res);

    if (res.statusCode == 200) {
      final payload = _unwrap(res);
      if (payload is Map<String, dynamic>) {
        return payload;
      }
    }
    throw Exception('Failed to delete student (HTTP ${res.statusCode}): ${res.body}');
  }

  Future<dynamic> _requestJson(
    String method,
    String path, {
    Map<String, dynamic>? body,
    String errorPrefix = 'Request failed',
    Duration timeout = const Duration(seconds: 10),
  }) async {
    final uri = Uri.parse('$baseUrl$path');
    late http.Response res;
    switch (method) {
      case 'GET':
        res = await _client.get(uri, headers: _headers()).timeout(timeout);
        break;
      case 'POST':
        res = await _client.post(uri, headers: _headers(), body: jsonEncode(body ?? {})).timeout(timeout);
        break;
      case 'PATCH':
        res = await _client.patch(uri, headers: _headers(), body: jsonEncode(body ?? {})).timeout(timeout);
        break;
      case 'DELETE':
        res = await _client.delete(uri, headers: _headers()).timeout(timeout);
        break;
      default:
        throw UnsupportedError('Unsupported method $method');
    }
    _checkAuthError(res);
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return _unwrap(res);
    }
    throw ApiHttpException(res.statusCode, '$errorPrefix (HTTP ${res.statusCode}): ${res.body}');
  }

  // --- Clerk Staff Directory & Account Provisioning ---
  Future<Map<String, dynamic>> getClerkDirectory() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/auth/clerk/directory', errorPrefix: 'Failed to load Clerk directory'));

  Future<Map<String, dynamic>> provisionClerkAccount({
    required String email,
    required String role,
    String? departmentId,
    String? fullName,
    String? employeeId,
    bool sendClerkInvite = true,
  }) async =>
      Map<String, dynamic>.from(await _requestJson('POST', '/auth/clerk/provision', body: {
        'email': email.trim().toLowerCase(),
        'role': role,
        if (departmentId != null && departmentId.isNotEmpty) 'department_id': departmentId,
        if (fullName != null && fullName.trim().isNotEmpty) 'full_name': fullName.trim(),
        if (employeeId != null && employeeId.trim().isNotEmpty) 'employee_id': employeeId.trim(),
        'send_clerk_invite': sendClerkInvite,
      }, errorPrefix: 'Failed to provision Clerk user'));

  Future<void> revokeClerkInvitation(String invitationId) async =>
      await _requestJson('DELETE', '/auth/clerk/invitations/$invitationId', errorPrefix: 'Failed to revoke Clerk invitation');

  Future<void> updateUserActiveStatus({required String userId, required bool isActive, String? reason}) async =>
      await _requestJson('PATCH', '/auth/users/$userId/status', body: {
        'is_active': isActive,
        if (reason != null && reason.isNotEmpty) 'reason': reason,
      }, errorPrefix: 'Failed to update user status');

  // --- Institutional Admin & Super Admin Portal Endpoints ---
  Future<List<Map<String, dynamic>>> getDepartments() async =>
      List<Map<String, dynamic>>.from((await _requestJson('GET', '/academic/departments', errorPrefix: 'Failed to load departments')) as List);

  Future<Map<String, dynamic>> createDepartment({required String code, required String name}) async =>
      Map<String, dynamic>.from(await _requestJson('POST', '/academic/departments', body: {'code': code.trim().toUpperCase(), 'name': name.trim()}, errorPrefix: 'Failed to create department'));

  Future<List<Map<String, dynamic>>> getAcademicOfferings() async =>
      List<Map<String, dynamic>>.from((await _requestJson('GET', '/academic/offerings', errorPrefix: 'Failed to load offerings')) as List);

  Future<Map<String, dynamic>> getAdminDashboardStats() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/enrollment/dashboard/stats', errorPrefix: 'Failed to load admin stats'));

  Future<List<Map<String, dynamic>>> getEnrollmentSubmissions({String? statusFilter}) async {
    final qs = (statusFilter != null && statusFilter.isNotEmpty) ? '?status_filter=$statusFilter' : '';
    return List<Map<String, dynamic>>.from((await _requestJson('GET', '/enrollment/submissions$qs', errorPrefix: 'Failed to load biometric submissions')) as List);
  }

  Future<void> reviewEnrollmentSubmission({required String submissionId, required String decision, String? reason}) async {
    await _requestJson('POST', '/enrollment/submissions/$submissionId/$decision', body: {
      if (reason != null && reason.trim().isNotEmpty) 'reason': reason.trim(),
      if (reason != null && reason.trim().isNotEmpty) 'notes': reason.trim(),
    }, errorPrefix: 'Failed to $decision enrollment submission');
  }

  Future<List<Map<String, dynamic>>> getAllAppeals() async =>
      List<Map<String, dynamic>>.from((await _requestJson('GET', '/student/appeals/all', errorPrefix: 'Failed to load appeals')) as List);

  Future<void> reviewAppeal({required String appealId, required bool approved, required String reviewNotes}) async =>
      await _requestJson('POST', '/student/appeals/$appealId/review', body: {'approved': approved, 'review_notes': reviewNotes}, errorPrefix: 'Failed to review appeal');

  Future<Map<String, dynamic>> getGovernanceStatus() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/governance/status', errorPrefix: 'Failed to load governance status'));

  Future<List<Map<String, dynamic>>> getAuditEvents() async =>
      List<Map<String, dynamic>>.from((await _requestJson('GET', '/audit/events', errorPrefix: 'Failed to load audit events')) as List);

  // --- Developer Technical Console Endpoints ---
  Future<Map<String, dynamic>> getReadinessDetails() async {
    final res = await _client.get(Uri.parse('$baseUrl/health/readiness'), headers: _headers()).timeout(const Duration(seconds: 8));
    if (res.body.isNotEmpty) {
      final decoded = jsonDecode(res.body);
      if (decoded is Map<String, dynamic> && decoded['data'] is Map<String, dynamic>) {
        return decoded['data'] as Map<String, dynamic>;
      }
    }
    throw Exception('Readiness probe failed (HTTP ${res.statusCode})');
  }

  Future<Map<String, dynamic>> getSloMetrics() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/health/slos', errorPrefix: 'Failed to load SLO metrics'));

  Future<Map<String, dynamic>> getCircuitBreakers() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/health/circuit-breakers', errorPrefix: 'Failed to load circuit breakers'));

  // --- Student Self-Service Portal Endpoints ---
  Future<Map<String, dynamic>> getStudentMe() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/student/me', errorPrefix: 'Failed to load student profile'));

  Future<List<Map<String, dynamic>>> getStudentAttendance() async =>
      List<Map<String, dynamic>>.from((await _requestJson('GET', '/student/me/attendance', errorPrefix: 'Failed to load attendance summary')) as List);

  Future<Map<String, dynamic>> getStudentConsent() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/student/me/consent', errorPrefix: 'Failed to load consent status'));

  Future<List<Map<String, dynamic>>> getStudentAppeals() async =>
      List<Map<String, dynamic>>.from((await _requestJson('GET', '/student/me/appeals', errorPrefix: 'Failed to load student appeals')) as List);

  Future<void> submitStudentAppeal({required String sessionId, required String reason}) async =>
      await _requestJson('POST', '/student/me/appeals', body: {'session_id': sessionId, 'reason': reason}, errorPrefix: 'Failed to submit attendance appeal');

  // --- End-to-End Encrypted Bidirectional Sync Endpoints ---
  Future<Map<String, dynamic>> getSyncPublicKey() async =>
      Map<String, dynamic>.from(await _requestJson('GET', '/sync/key', errorPrefix: 'Failed to fetch sync encryption key'));

  Future<Map<String, dynamic>> getStudentSyncStatus({String? sinceCursor}) async {
    final qs = (sinceCursor != null && sinceCursor.isNotEmpty)
        ? '?since_cursor=${Uri.encodeQueryComponent(sinceCursor)}'
        : '';
    return Map<String, dynamic>.from(
      await _requestJson('GET', '/sync/students/status$qs', errorPrefix: 'Failed to check sync status'),
    );
  }

  Future<Map<String, dynamic>> pushEncryptedSyncEnvelope(Map<String, String> envelope) async =>
      Map<String, dynamic>.from(
        await _requestJson(
          'POST',
          '/sync/students/push',
          body: envelope,
          errorPrefix: 'Failed to push encrypted sync changes',
          timeout: const Duration(seconds: 30),
        ),
      );

  Future<Map<String, dynamic>> pullEncryptedSyncEnvelope({
    required String clientPointB64,
    String? sinceCursor,
    bool metadataOnly = false,
  }) async =>
      Map<String, dynamic>.from(
        await _requestJson(
          'POST',
          '/sync/students/pull',
          body: {
            'client_point_b64': clientPointB64,
            if (sinceCursor != null && sinceCursor.isNotEmpty) 'since_cursor': sinceCursor,
            if (metadataOnly) 'metadata_only': true,
          },
          errorPrefix: 'Failed to pull encrypted sync updates',
          timeout: const Duration(seconds: 60),
        ),
      );
}

