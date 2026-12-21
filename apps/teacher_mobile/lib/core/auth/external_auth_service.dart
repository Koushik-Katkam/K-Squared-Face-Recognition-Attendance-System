import 'dart:convert';
import 'package:google_sign_in/google_sign_in.dart';
import 'package:http/http.dart' as http;

class ClerkSignInChallenge {
  final String signInId;
  final String clientToken;
  final String email;
  final String? emailAddressId;
  final bool supportsPassword;
  final String? instantSessionJwt;

  const ClerkSignInChallenge({
    required this.signInId,
    required this.clientToken,
    required this.email,
    this.emailAddressId,
    this.supportsPassword = true,
    this.instantSessionJwt,
  });
}

class ExternalAuthException implements Exception {
  final String message;
  final bool needsEmailVerification;
  const ExternalAuthException(this.message, {this.needsEmailVerification = false});

  @override
  String toString() => message;
}

/// Native mobile REST + Google Sign-In client for staff and student authentication.
class ExternalAuthService {
  final http.Client _client;
  final GoogleSignIn Function(String? serverClientId)? _googleSignInFactory;
  String? _initializedGoogleClientId;
  bool _googleInitialized = false;

  ExternalAuthService({
    http.Client? client,
    GoogleSignIn Function(String? serverClientId)? googleSignInFactory,
  })  : _client = client ?? http.Client(),
        _googleSignInFactory = googleSignInFactory;

  String _extractClerkError(http.Response res, String fallback) {
    try {
      final body = jsonDecode(res.body);
      if (body is Map && body['errors'] is List && (body['errors'] as List).isNotEmpty) {
        final first = (body['errors'] as List).first;
        if (first is Map) {
          return (first['long_message'] ?? first['message'] ?? fallback).toString();
        }
      }
    } catch (_) {}
    return '$fallback (HTTP ${res.statusCode})';
  }

  String _extractFirebaseError(http.Response res, String fallback) {
    try {
      final body = jsonDecode(res.body);
      final errObj = body is Map ? body['error'] : null;
      final msg = errObj is Map ? errObj['message']?.toString() : null;
      if (msg != null && msg.isNotEmpty) {
        switch (msg) {
          case 'EMAIL_EXISTS':
            return 'This email is already registered. Try signing in instead.';
          case 'EMAIL_NOT_FOUND':
          case 'INVALID_LOGIN_CREDENTIALS':
          case 'INVALID_PASSWORD':
            return 'Invalid email or password.';
          case 'USER_DISABLED':
            return 'This account has been disabled.';
          case 'WEAK_PASSWORD : Password should be at least 6 characters':
            return 'Password must be at least 6 characters.';
          default:
            return msg.replaceAll('_', ' ');
        }
      }
    } catch (_) {}
    return fallback;
  }

  /// Starts a Clerk native sign-in attempt and dispatches an email verification code.
  Future<ClerkSignInChallenge> startClerkEmailCode({
    required String frontendApiUrl,
    required String email,
  }) async {
    final base = frontendApiUrl.replaceAll(RegExp(r'/$'), '');
    final createRes = await _client.post(
      Uri.parse('$base/v1/client/sign_ins?_is_native=true'),
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json',
      },
      body: {'identifier': email.trim()},
    ).timeout(const Duration(seconds: 12));

    if (createRes.statusCode >= 400) {
      throw ExternalAuthException(_extractClerkError(createRes, 'Could not find an invited staff account for this email.'));
    }

    final clientToken = createRes.headers['authorization'] ?? '';
    final decoded = jsonDecode(createRes.body) as Map<String, dynamic>;
    final response = (decoded['response'] ?? {}) as Map<String, dynamic>;
    final signInId = response['id']?.toString() ?? '';

    final existingJwt = _extractJwtFromClerkEnvelope(decoded);
    if (response['status'] == 'complete' && existingJwt != null) {
      return ClerkSignInChallenge(
        signInId: signInId,
        clientToken: clientToken,
        email: email.trim(),
        instantSessionJwt: existingJwt,
      );
    }

    String? emailAddrId;
    bool supportsPassword = false;
    final factors = (response['supported_first_factors'] as List?) ?? const [];
    for (final factor in factors) {
      if (factor is Map) {
        if (factor['strategy'] == 'email_code' && factor['email_address_id'] != null) {
          emailAddrId = factor['email_address_id'].toString();
        }
        if (factor['strategy'] == 'password') {
          supportsPassword = true;
        }
      }
    }

    if (emailAddrId == null) {
      throw const ExternalAuthException(
        'Email verification code sign-in is not available for this Clerk user. Use Clerk Password or contact an admin.',
      );
    }

    final prepRes = await _client.post(
      Uri.parse('$base/v1/client/sign_ins/$signInId/prepare_first_factor?_is_native=true'),
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json',
        if (clientToken.isNotEmpty) 'Authorization': clientToken,
      },
      body: {
        'strategy': 'email_code',
        'email_address_id': emailAddrId,
      },
    ).timeout(const Duration(seconds: 12));

    if (prepRes.statusCode >= 400) {
      throw ExternalAuthException(_extractClerkError(prepRes, 'Unable to send Clerk OTP verification code.'));
    }

    final updatedToken = prepRes.headers['authorization'] ?? clientToken;
    return ClerkSignInChallenge(
      signInId: signInId,
      clientToken: updatedToken,
      email: email.trim(),
      emailAddressId: emailAddrId,
      supportsPassword: supportsPassword,
    );
  }

  /// Submits the 6-digit Clerk OTP code and returns the signed Clerk Session JWT.
  Future<String> verifyClerkEmailCode({
    required String frontendApiUrl,
    required ClerkSignInChallenge challenge,
    required String code,
  }) async {
    if (challenge.instantSessionJwt != null) {
      return challenge.instantSessionJwt!;
    }
    final base = frontendApiUrl.replaceAll(RegExp(r'/$'), '');
    final res = await _client.post(
      Uri.parse('$base/v1/client/sign_ins/${challenge.signInId}/attempt_first_factor?_is_native=true'),
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json',
        if (challenge.clientToken.isNotEmpty) 'Authorization': challenge.clientToken,
      },
      body: {
        'strategy': 'email_code',
        'code': code.trim(),
      },
    ).timeout(const Duration(seconds: 12));

    if (res.statusCode >= 400) {
      throw ExternalAuthException(_extractClerkError(res, 'Invalid or expired Clerk verification code.'));
    }

    final decoded = jsonDecode(res.body) as Map<String, dynamic>;
    final authHdr = res.headers['authorization'] ?? challenge.clientToken;
    return _resolveSessionJwt(base, decoded, authHdr);
  }

  /// Signs in directly against Clerk using Email + Clerk Password and returns the Clerk Session JWT.
  Future<String> signInClerkWithPassword({
    required String frontendApiUrl,
    required String email,
    required String password,
  }) async {
    final base = frontendApiUrl.replaceAll(RegExp(r'/$'), '');
    final res = await _client.post(
      Uri.parse('$base/v1/client/sign_ins?_is_native=true'),
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json',
      },
      body: {
        'identifier': email.trim(),
        'strategy': 'password',
        'password': password,
      },
    ).timeout(const Duration(seconds: 12));

    if (res.statusCode >= 400) {
      throw ExternalAuthException(_extractClerkError(res, 'Clerk password sign-in failed.'));
    }

    final decoded = jsonDecode(res.body) as Map<String, dynamic>;
    final authHdr = res.headers['authorization'] ?? '';
    return _resolveSessionJwt(base, decoded, authHdr);
  }

  Future<String> _resolveSessionJwt(String base, Map<String, dynamic> envelope, String clientToken) async {
    final direct = _extractJwtFromClerkEnvelope(envelope);
    if (direct != null) return direct;

    final response = envelope['response'] as Map<String, dynamic>?;
    final sessionId = response?['created_session_id']?.toString() ??
        envelope['client']?['last_active_session_id']?.toString();
    if (sessionId != null && sessionId.isNotEmpty && clientToken.isNotEmpty) {
      final tokRes = await _client.post(
        Uri.parse('$base/v1/client/sessions/$sessionId/tokens?_is_native=true'),
        headers: {'Authorization': clientToken, 'Accept': 'application/json'},
      ).timeout(const Duration(seconds: 10));
      if (tokRes.statusCode == 200) {
        final tokBody = jsonDecode(tokRes.body) as Map<String, dynamic>;
        final jwt = tokBody['jwt']?.toString();
        if (jwt != null && jwt.isNotEmpty) return jwt;
      }
    }
    throw const ExternalAuthException(
      'Clerk sign-in succeeded but requires an additional factor or did not return a session JWT.',
    );
  }

  String? _extractJwtFromClerkEnvelope(Map<String, dynamic> envelope) {
    final client = envelope['client'];
    if (client is! Map) return null;
    final lastSid = client['last_active_session_id']?.toString();
    final sessions = client['sessions'];
    if (sessions is List) {
      for (final s in sessions) {
        if (s is Map && (lastSid == null || s['id']?.toString() == lastSid)) {
          final jwt = s['last_active_token']?['jwt']?.toString();
          if (jwt != null && jwt.isNotEmpty) return jwt;
        }
      }
    }
    return null;
  }

  /// Signs in an existing student via Firebase Identity Toolkit and returns their verified Firebase ID Token.
  Future<String> signInStudentFirebase({
    required String firebaseApiKey,
    required String email,
    required String password,
  }) async {
    final res = await _client.post(
      Uri.parse('https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=$firebaseApiKey'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'email': email.trim(),
        'password': password,
        'returnSecureToken': true,
      }),
    ).timeout(const Duration(seconds: 12));

    if (res.statusCode >= 400) {
      throw ExternalAuthException(_extractFirebaseError(res, 'Student sign-in failed.'));
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    final idToken = data['idToken']?.toString() ?? '';
    if (idToken.isEmpty) {
      throw const ExternalAuthException('Could not verify your account. Please try again.');
    }

    // Confirm email verification status
    final lookup = await _client.post(
      Uri.parse('https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=$firebaseApiKey'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'idToken': idToken}),
    ).timeout(const Duration(seconds: 10));

    if (lookup.statusCode == 200) {
      final ldata = jsonDecode(lookup.body) as Map<String, dynamic>;
      final users = ldata['users'] as List?;
      final emailVerified = users != null && users.isNotEmpty && (users.first['emailVerified'] == true);
      if (!emailVerified) {
        await sendFirebaseVerificationEmail(firebaseApiKey: firebaseApiKey, idToken: idToken);
        throw const ExternalAuthException(
          'Your email is not verified yet. A fresh verification link has been sent to your inbox — verify it and tap Sign In again.',
          needsEmailVerification: true,
        );
      }
    }
    return idToken;
  }

  /// Registers a student account in Firebase Identity Toolkit and dispatches email verification.
  Future<void> signUpStudentFirebase({
    required String firebaseApiKey,
    required String email,
    required String password,
  }) async {
    final res = await _client.post(
      Uri.parse('https://identitytoolkit.googleapis.com/v1/accounts:signUp?key=$firebaseApiKey'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'email': email.trim(),
        'password': password,
        'returnSecureToken': true,
      }),
    ).timeout(const Duration(seconds: 12));

    if (res.statusCode >= 400) {
      throw ExternalAuthException(_extractFirebaseError(res, 'Student registration failed.'));
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    final idToken = data['idToken']?.toString() ?? '';
    if (idToken.isNotEmpty) {
      await sendFirebaseVerificationEmail(firebaseApiKey: firebaseApiKey, idToken: idToken);
    }
  }

  Future<GoogleSignIn> _getInitializedGoogleSignIn(String? normalizedClientId) async {
    final signIn = _googleSignInFactory != null
        ? _googleSignInFactory(normalizedClientId)
        : GoogleSignIn.instance;
    if (!_googleInitialized || _initializedGoogleClientId != normalizedClientId) {
      await signIn.initialize(serverClientId: normalizedClientId);
      _googleInitialized = true;
      _initializedGoogleClientId = normalizedClientId;
    }
    return signIn;
  }

  /// Launches the native Google account chooser and returns a verified Google ID token.
  Future<String> signInWithGoogle({String? serverClientId}) async {
    final normalizedClientId =
        (serverClientId != null && serverClientId.trim().isNotEmpty) ? serverClientId.trim() : null;
    final signIn = await _getInitializedGoogleSignIn(normalizedClientId);
    try {
      await signIn.signOut();
    } catch (_) {
      // Safe when no prior Google session is cached.
    }
    final GoogleSignInAccount account;
    try {
      account = await signIn.authenticate(scopeHint: const ['email', 'profile']);
    } on GoogleSignInException catch (exc) {
      if (exc.code == GoogleSignInExceptionCode.canceled) {
        throw const ExternalAuthException('Google sign-in was cancelled.');
      }
      throw ExternalAuthException(exc.description ?? 'Google sign-in failed. Please try again.');
    }
    final auth = account.authentication;
    final idToken = auth.idToken;
    if (idToken == null || idToken.isEmpty) {
      throw const ExternalAuthException(
        'Google could not confirm your identity on this device. Please try again or sign in with email.',
      );
    }
    return idToken;
  }

  /// Signs out any cached Google session so switching accounts works cleanly.
  Future<void> signOutGoogle({String? serverClientId}) async {
    try {
      final normalizedClientId =
          (serverClientId != null && serverClientId.trim().isNotEmpty) ? serverClientId.trim() : null;
      final signIn = await _getInitializedGoogleSignIn(normalizedClientId);
      await signIn.signOut();
    } catch (_) {}
  }

  /// Links/exchanges a Google ID token into an authenticated student token when student accounts use email identity linking.
  Future<String> exchangeGoogleForStudentToken({
    required String firebaseApiKey,
    required String googleIdToken,
  }) async {
    final res = await _client.post(
      Uri.parse('https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp?key=$firebaseApiKey'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'postBody': 'id_token=$googleIdToken&providerId=google.com',
        'requestUri': 'http://localhost',
        'returnIdpCredential': true,
        'returnSecureToken': true,
      }),
    ).timeout(const Duration(seconds: 12));

    if (res.statusCode >= 400) {
      throw ExternalAuthException(_extractFirebaseError(res, 'Google sign-in failed.'));
    }
    final data = jsonDecode(res.body) as Map<String, dynamic>;
    final idToken = data['idToken']?.toString() ?? '';
    if (idToken.isEmpty) {
      throw const ExternalAuthException('Could not finish Google sign-in. Please try again.');
    }
    return idToken;
  }

  Future<void> sendFirebaseVerificationEmail({
    required String firebaseApiKey,
    required String idToken,
  }) async {
    await _client.post(
      Uri.parse('https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode?key=$firebaseApiKey'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'requestType': 'VERIFY_EMAIL',
        'idToken': idToken,
      }),
    ).timeout(const Duration(seconds: 10));
  }
}
