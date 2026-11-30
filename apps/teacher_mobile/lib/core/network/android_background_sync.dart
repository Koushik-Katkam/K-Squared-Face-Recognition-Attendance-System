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

  static Future<void> enable(FrsApiService api) async {
    if (!Platform.isAndroid) return;
    final account = api.currentUserId;
    final token = api.authToken;
    if (account == null || account.isEmpty || token == null || token.isEmpty) {
      throw StateError('An authenticated faculty session is required.');
    }
    await _storage.write(key: _grantKey, value: jsonEncode({
      'account': account,
      'token': token,
      'origin': api.baseUrl,
    }));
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

  static Future<FrsApiService?> readSession() async {
    final raw = await _storage.read(key: _grantKey);
    if (raw == null) return null;
    final data = jsonDecode(raw) as Map<String, dynamic>;
    return FrsApiService(baseUrl: data['origin'] as String,
        currentUserId: data['account'] as String, authToken: data['token'] as String);
  }
}
