import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/database/local_database_service.dart';
import '../core/network/api_service.dart';
import '../core/network/android_background_sync.dart';
import 'session_provider.dart';

class AuthState {
  final bool isAuthenticated;
  final bool isLoading;
  final String? email;
  final String? userId;
  final String? role;
  final String? departmentId;
  final String? token;
  final String? errorMessage;
  final bool requestAuthenticatorCode;
  final bool isOfflineDemo;

  const AuthState({
    this.isAuthenticated = false,
    this.isLoading = false,
    this.email,
    this.userId,
    this.role,
    this.departmentId,
    this.token,
    this.errorMessage,
    this.requestAuthenticatorCode = false,
    this.isOfflineDemo = false,
  });

  AuthState copyWith({
    bool? isAuthenticated,
    bool? isLoading,
    String? email,
    String? userId,
    String? role,
    String? departmentId,
    String? token,
    String? errorMessage,
    bool? requestAuthenticatorCode,
    bool? isOfflineDemo,
  }) {
    return AuthState(
      isAuthenticated: isAuthenticated ?? this.isAuthenticated,
      isLoading: isLoading ?? this.isLoading,
      email: email ?? this.email,
      userId: userId ?? this.userId,
      role: role ?? this.role,
      departmentId: departmentId ?? this.departmentId,
      token: token ?? this.token,
      errorMessage: errorMessage,
      requestAuthenticatorCode: requestAuthenticatorCode ?? this.requestAuthenticatorCode,
      isOfflineDemo: isOfflineDemo ?? this.isOfflineDemo,
    );
  }
}

class AuthNotifier extends Notifier<AuthState> {
  FrsApiService get _api => ref.read(apiProvider);

  @override
  AuthState build() {
    _api.onSessionExpired = () {
      logout();
    };
    return const AuthState();
  }

  Future<bool> _completeExchange(
    Future<Map<String, dynamic>?> Function() exchange, {
    String fallbackEmail = '',
  }) async {
    state = state.copyWith(isLoading: true, errorMessage: null);
    try {
      final res = await exchange();
      if (res != null && res['access_token'] != null) {
        final token = res['access_token'] as String;
        final userId = res['user_id'] as String?;
        final role = res['role'] as String?;
        final deptId = res['department_id'] as String?;
        if (userId == null || userId.trim().isEmpty) {
          throw StateError('The server did not identify the authenticated account.');
        }
        _api.authToken = token;
        await LocalDatabaseService().bindAccount(userId);
        await AndroidBackgroundSync.enable(_api);

        state = state.copyWith(
          isAuthenticated: true,
          isLoading: false,
          email: (res['email'] as String?) ?? fallbackEmail,
          userId: userId,
          role: role,
          departmentId: deptId,
          token: token,
          isOfflineDemo: false,
          requestAuthenticatorCode: false,
        );
        return true;
      }
      state = state.copyWith(
        isLoading: false,
        errorMessage: 'Invalid credentials or malformed server response from ${_api.baseUrl}',
      );
      return false;
    } on SignInRejectedException catch (failure) {
      state = state.copyWith(
        isLoading: false,
        requestAuthenticatorCode: failure.requestAuthenticatorCode,
        errorMessage: failure.message,
      );
      return false;
    } catch (e) {
      await _api.logout();
      final err = e.toString().replaceFirst('Exception: ', '');
      state = state.copyWith(
        isLoading: false,
        errorMessage: 'Connection to ${_api.baseUrl} failed: $err',
      );
      return false;
    }
  }

  Future<bool> login(String email, String password, {String? oneTimeCode}) {
    final trimmed = email.trim();
    return _completeExchange(
      () => _api.login(email: trimmed, password: password, oneTimeCode: oneTimeCode),
      fallbackEmail: trimmed,
    );
  }

  Future<bool> loginWithClerk({required String sessionToken, String? oneTimeCode}) {
    return _completeExchange(
      () => _api.loginWithClerk(clerkSessionToken: sessionToken, oneTimeCode: oneTimeCode),
    );
  }

  Future<bool> loginWithFirebase({
    required String firebaseIdToken,
    String? rollNumber,
    String? oneTimeCode,
  }) {
    return _completeExchange(
      () => _api.loginWithFirebase(
        firebaseIdToken: firebaseIdToken,
        rollNumber: rollNumber,
        oneTimeCode: oneTimeCode,
      ),
    );
  }

  void setError(String? message) {
    state = state.copyWith(isLoading: false, errorMessage: message);
  }

  Future<void> logout() async {
    String? cleanupError;
    try {
      await AndroidBackgroundSync.disable();
    } catch (e) {
      cleanupError = 'Background authorization cleanup failed: $e';
    }
    try {
      await _api.logout();
    } finally {
      try {
        await LocalDatabaseService().clearAllBiometricCache();
      } catch (e) {
        cleanupError = 'Local biometric cleanup requires recovery: $e';
      }
      // Pending attendance remains encrypted and can be replayed only by its owner.
      ref.invalidate(sessionProvider);
      state = AuthState(errorMessage: cleanupError);
    }
  }
}

final authProvider = NotifierProvider<AuthNotifier, AuthState>(() {
  return AuthNotifier();
});
