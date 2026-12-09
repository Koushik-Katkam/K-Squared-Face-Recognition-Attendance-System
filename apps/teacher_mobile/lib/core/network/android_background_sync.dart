import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'api_service.dart';

/// JobScheduler stores only the job ID. The short-lived server session stays
/// in hardware-backed secure storage and never appears in Intent extras.
class AndroidBackgroundSync {
  static const channel = MethodChannel('com.kucet.frs/background_sync');
  static const _storage = FlutterSecureStorage();
  static const _grantKey = 'frs_background_sync_session_v1';

  static Future<void> enable(
    FrsApiService api, {
    String? email,
    String? departmentId,
  }) async {
    if (!Platform.isAndroid) return;
    final account = api.currentUserId;
    final token = api.authToken;
    if (account == null || account.isEmpty || token == null || token.isEmpty) {
      throw StateError('An authenticated faculty session is required.');
    }
    await _storage.write(
      key: _grantKey,
      value: jsonEncode({
        'account': account,
        'token': token,
        'origin': api.baseUrl,
        if (api.currentUserRole != null) 'role': api.currentUserRole,
        if (email != null) 'email': email,
        if (departmentId != null) 'department_id': departmentId,
      }),
    );
    try {
      await channel.invokeMethod<void>('schedule');
    } catch (_) {
      await _storage.delete(key: _grantKey);
      rethrow;
    }
  }

  static Future<void> disable() async {
    if (!Platform.isAndroid) return;
    try {
      await channel.invokeMethod<void>('cancel');
    } finally {
      await _storage.delete(key: _grantKey);
    }
  }

  static Future<Map<String, String?>?> readSavedSessionMetadata() async {
    final raw = await _storage.read(key: _grantKey);
    if (raw == null) return null;
    try {
      final data = jsonDecode(raw) as Map<String, dynamic>;
      return {
        'account': data['account']?.toString(),
        'token': data['token']?.toString(),
        'origin': data['origin']?.toString(),
        'role': data['role']?.toString(),
        'email': data['email']?.toString(),
        'department_id': data['department_id']?.toString(),
      };
    } catch (_) {
      return null;
    }
  }

  static Future<FrsApiService?> readSession() async {
    final meta = await readSavedSessionMetadata();
    if (meta == null) return null;
    final token = meta['token'];
    final account = meta['account'];
    final origin = meta['origin'];
    if (token == null || account == null || origin == null) return null;
    return FrsApiService(
      baseUrl: origin,
      currentUserId: account,
      currentUserRole: meta['role'],
      authToken: token,
    );
  }
}
