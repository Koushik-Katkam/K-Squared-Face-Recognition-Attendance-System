import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import '../widgets/ui_formatters.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/auth/external_auth_service.dart';
import '../../core/theme/app_theme.dart';
import '../../logic/auth_provider.dart';
import '../../logic/session_provider.dart';
import 'demo_visualizer_screen.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

enum _AuthSurfaceTab { staff, student }

enum _StaffAuthMethod { emailOtp, emailPassword, campusPassword }

class _LoginScreenState extends ConsumerState<LoginScreen> {
  static const String _googleServerClientIdOverride =
      String.fromEnvironment('GOOGLE_SERVER_CLIENT_ID', defaultValue: '');

  final _externalAuth = ExternalAuthService();
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  final _otpController = TextEditingController();
  final _rollNumberController = TextEditingController();
  final _oneTimeCodeController = TextEditingController();

  _AuthSurfaceTab _activeTab = _AuthSurfaceTab.staff;
  _StaffAuthMethod _staffMethod = _StaffAuthMethod.emailOtp;
  bool _showManualLogin = false;
  bool _studentSignUpMode = false;
  bool _obscurePassword = true;
  bool _providerBusy = false;
  String? _statusMessage;
  ClerkSignInChallenge? _clerkChallenge;
  String? _cachedClerkFrontendUrl;
  String? _cachedFirebaseApiKey;
  String? _cachedGoogleClientId;

  @override
  void dispose() {
    _emailController.dispose();
    _passwordController.dispose();
    _otpController.dispose();
    _rollNumberController.dispose();
    _oneTimeCodeController.dispose();
    super.dispose();
  }

  void _showServerConfigDialog() {
    final api = ref.read(apiProvider);
    final urlController = TextEditingController(text: api.baseUrl);
    String? testResult;
    bool isTesting = false;

    showDialog(
      context: context,
      builder: (dialogCtx) => StatefulBuilder(
        builder: (context, setDialogState) => AlertDialog(
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
          title: const Row(
            children: [
              Icon(Icons.dns_outlined, color: AppTheme.primaryNavy),
              SizedBox(width: 10),
              Text('Server Connection', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
            ],
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'Enter your college server address or local network URL:',
                style: TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
              ),
              const SizedBox(height: 14),
              TextField(
                controller: urlController,
                decoration: InputDecoration(
                  labelText: 'Server Address',
                  hintText: 'https://api.frs.kucet.ac.in/api/v1',
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                  contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 4,
                children: [
                  ActionChip(
                    label: const Text('Phone USB Cable', style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600)),
                    backgroundColor: AppTheme.statusMatched.withValues(alpha: 0.15),
                    onPressed: () {
                      setDialogState(() {
                        urlController.text = 'http://127.0.0.1:8000/api/v1';
                        testResult = null;
                      });
                    },
                  ),
                  ActionChip(
                    label: const Text('Local Network', style: TextStyle(fontSize: 11)),
                    onPressed: () {
                      setDialogState(() {
                        urlController.text = 'http://127.0.0.1:8080/api/v1';
                        testResult = null;
                      });
                    },
                  ),
                  ActionChip(
                    label: const Text('Wi-Fi LAN', style: TextStyle(fontSize: 11)),
                    onPressed: () {
                      setDialogState(() {
                        urlController.text = 'http://192.168.0.9:8000/api/v1';
                        testResult = null;
                      });
                    },
                  ),
                  ActionChip(
                    label: const Text('PC Emulator Only', style: TextStyle(fontSize: 11)),
                    onPressed: () {
                      setDialogState(() {
                        urlController.text = 'http://10.0.2.2:8000/api/v1';
                        testResult = null;
                      });
                    },
                  ),
                ],
              ),
              const Padding(
                padding: EdgeInsets.only(top: 4),
                child: Text(
                  'On a phone: use Phone USB Cable, Wi-Fi LAN, or your college web address.',
                  style: TextStyle(fontSize: 10, color: AppTheme.textMutedLight),
                ),
              ),
              const SizedBox(height: 12),
              if (isTesting) ...[
                const Row(
                  children: [
                    SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
                    SizedBox(width: 10),
                    Text('Pinging server...', style: TextStyle(fontSize: 12)),
                  ],
                ),
              ] else if (testResult != null) ...[
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  decoration: BoxDecoration(
                    color: testResult!.startsWith('Connected')
                        ? AppTheme.statusMatched.withValues(alpha: 0.1)
                        : AppTheme.errorRed.withValues(alpha: 0.1),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        testResult!.startsWith('Connected') ? Icons.check_circle : Icons.error_outline,
                        size: 16,
                        color: testResult!.startsWith('Connected') ? AppTheme.statusMatched : AppTheme.errorRed,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          testResult!,
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: testResult!.startsWith('Connected') ? AppTheme.statusMatched : AppTheme.errorRed,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ],
          ),
          actions: [
            TextButton(
              onPressed: isTesting
                  ? null
                  : () async {
                      setDialogState(() {
                        isTesting = true;
                        testResult = null;
                      });
                      final prev = api.baseUrl;
                      api.baseUrl = urlController.text.trim();
                      final ok = await api.checkConnection();
                      setDialogState(() {
                        isTesting = false;
                        final currentUrl = urlController.text.trim();
                        final is10022 = currentUrl.contains('10.0.2.2');
                        testResult = ok
                            ? 'Connected successfully'
                            : (is10022
                                ? 'Could not reach server. On a phone, tap "Phone USB Cable" or "Wi-Fi LAN".'
                                : (api.lastConnectionError != null
                                    ? 'Could not reach server: ${api.lastConnectionError}'
                                    : 'Server unreachable. Check the address and Wi-Fi connection.'));
                        if (!ok) api.baseUrl = prev;
                      });
                    },
              child: const Text('Test Connection'),
            ),
            ElevatedButton(
              onPressed: () {
                setState(() {
                  api.baseUrl = urlController.text.trim();
                });
                Navigator.pop(dialogCtx);
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(
                    content: Text('Endpoint updated: ${api.baseUrl}'),
                    backgroundColor: AppTheme.primaryNavy,
                  ),
                );
              },
              child: const Text('Apply'),
            ),
          ],
        ),
      ),
    );
  }

  void _showSnack(String message, {bool isError = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(message),
        backgroundColor: isError ? AppTheme.errorRed : AppTheme.primaryNavy,
        duration: const Duration(seconds: 4),
      ),
    );
  }

  Future<Map<String, dynamic>> _ensureProviderConfig() async {
    if (_cachedClerkFrontendUrl != null && _cachedFirebaseApiKey != null && _cachedGoogleClientId != null) {
      return {
        'clerk_frontend_api_url': _cachedClerkFrontendUrl,
        'firebase_api_key': _cachedFirebaseApiKey,
        'google_client_id': _cachedGoogleClientId,
      };
    }
    try {
      final cfg = await ref.read(apiProvider).getAuthProviders();
      _cachedClerkFrontendUrl = cfg['clerk_frontend_api_url']?.toString() ?? _cachedClerkFrontendUrl;
      _cachedFirebaseApiKey = cfg['firebase_api_key']?.toString() ?? _cachedFirebaseApiKey;
      _cachedGoogleClientId = cfg['google_client_id']?.toString() ?? _cachedGoogleClientId;
      return cfg;
    } catch (_) {
      return {};
    }
  }

  Future<String?> _promptRollNumberDialog() async {
    final controller = TextEditingController(text: _rollNumberController.text.trim());
    final res = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        title: const Text('Link Your Roll Number', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'First time signing in with this Google account? Enter your college roll number once to link your profile.',
              style: TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: controller,
              textCapitalization: TextCapitalization.characters,
              inputFormatters: [UpperCaseTextInputFormatter()],
              autocorrect: false,
              enableSuggestions: false,
              autofocus: true,
              decoration: InputDecoration(
                labelText: 'Roll Number',
                hintText: 'e.g. ROLL0001',
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx, controller.text.trim()),
            child: const Text('Continue'),
          ),
        ],
      ),
    );
    controller.dispose();
    return (res != null && res.isNotEmpty) ? res : null;
  }

  Future<void> _handleGoogleSignIn() async {
    setState(() {
      _providerBusy = true;
      _statusMessage = null;
    });
    try {
      final cfg = await _ensureProviderConfig();
      final clientId = (cfg['google_client_id']?.toString() ?? _cachedGoogleClientId ?? _googleServerClientIdOverride).trim();
      final googleIdToken = await _externalAuth.signInWithGoogle(
        serverClientId: clientId.isEmpty ? null : clientId,
      );

      ref.read(apiProvider).liveDemoMode = true;
      final existingRoll = _rollNumberController.text.trim();
      bool ok = await ref.read(authProvider.notifier).loginWithGoogle(
        googleIdToken: googleIdToken,
        rollNumber: existingRoll.isEmpty ? null : existingRoll,
        oneTimeCode: _oneTimeCodeController.text,
      );

      if (!ok && _activeTab == _AuthSurfaceTab.student && mounted) {
        final err = (ref.read(authProvider).errorMessage ?? '').toLowerCase();
        if (err.contains('not registered') || err.contains('roll number') || err.contains('not matched')) {
          final enteredRoll = await _promptRollNumberDialog();
          if (enteredRoll != null && mounted) {
            _rollNumberController.text = enteredRoll;
            ok = await ref.read(authProvider.notifier).loginWithGoogle(
              googleIdToken: googleIdToken,
              rollNumber: enteredRoll,
              oneTimeCode: _oneTimeCodeController.text,
            );
          }
        }
      }

      if (!mounted) return;
      _oneTimeCodeController.clear();
      if (!ok) {
        final msg = ref.read(authProvider).errorMessage;
        if (msg != null && msg.isNotEmpty) {
          _showSnack(msg, isError: true);
        }
      }
    } catch (e) {
      final msg = e.toString().replaceFirst('Exception: ', '');
      _showSnack(msg, isError: true);
    } finally {
      if (mounted) setState(() => _providerBusy = false);
    }
  }

  Future<void> _handleStaffSubmit() async {
    final email = _emailController.text.trim();
    if (email.isEmpty) {
      _showSnack('Please enter your institutional email.', isError: true);
      return;
    }

    if (_staffMethod == _StaffAuthMethod.campusPassword) {
      final password = _passwordController.text;
      if (password.isEmpty) {
        _showSnack('Please enter your password.', isError: true);
        return;
      }
      ref.read(apiProvider).liveDemoMode = true;
      final success = await ref.read(authProvider.notifier).login(
        email,
        password,
        oneTimeCode: _oneTimeCodeController.text,
      );
      if (!mounted) return;
      _oneTimeCodeController.clear();
      if (success) {
        _passwordController.clear();
      } else {
        _showSnack(ref.read(authProvider).errorMessage ?? 'Login failed.', isError: true);
      }
      return;
    }

    setState(() {
      _providerBusy = true;
      _statusMessage = null;
    });
    try {
      final cfg = await _ensureProviderConfig();
      final clerkUrl = cfg['clerk_frontend_api_url']?.toString();
      if (clerkUrl == null || clerkUrl.isEmpty) {
        throw const ExternalAuthException('Email verification sign-in is not enabled on this server.');
      }

      String? sessionJwt;
      if (_staffMethod == _StaffAuthMethod.emailOtp) {
        if (_clerkChallenge == null) {
          final ch = await _externalAuth.startClerkEmailCode(frontendApiUrl: clerkUrl, email: email);
          if (ch.instantSessionJwt != null) {
            sessionJwt = ch.instantSessionJwt;
          } else {
            if (mounted) {
              setState(() {
                _clerkChallenge = ch;
                _statusMessage = 'Verification code sent to $email.';
                _providerBusy = false;
              });
            }
            return;
          }
        } else {
          final otp = _otpController.text.trim();
          if (otp.isEmpty) {
            throw const ExternalAuthException('Enter the 6-digit verification code from your email.');
          }
          sessionJwt = await _externalAuth.verifyClerkEmailCode(
            frontendApiUrl: clerkUrl,
            challenge: _clerkChallenge!,
            code: otp,
          );
        }
      } else {
        final pw = _passwordController.text;
        if (pw.isEmpty) {
          throw const ExternalAuthException('Enter your password.');
        }
        sessionJwt = await _externalAuth.signInClerkWithPassword(
          frontendApiUrl: clerkUrl,
          email: email,
          password: pw,
        );
      }

      if (sessionJwt == null || sessionJwt.isEmpty) {
        throw const ExternalAuthException('Unable to complete sign-in. Please try again.');
      }

      ref.read(apiProvider).liveDemoMode = true;
      final ok = await ref.read(authProvider.notifier).loginWithClerk(
        sessionToken: sessionJwt,
        oneTimeCode: _oneTimeCodeController.text,
      );
      if (!mounted) return;
      _otpController.clear();
      _passwordController.clear();
      _oneTimeCodeController.clear();
      if (!ok) {
        _showSnack(ref.read(authProvider).errorMessage ?? 'Access denied. Contact your administrator.', isError: true);
      }
    } catch (e) {
      _showSnack(e.toString().replaceFirst('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _providerBusy = false);
    }
  }

  Future<void> _handleStudentFirebaseSubmit() async {
    final email = _emailController.text.trim();
    final password = _passwordController.text;
    final roll = _rollNumberController.text.trim();

    if (email.isEmpty || password.isEmpty) {
      _showSnack('Enter your email and password.', isError: true);
      return;
    }

    setState(() {
      _providerBusy = true;
      _statusMessage = null;
    });
    try {
      final cfg = await _ensureProviderConfig();
      final fbKey = cfg['firebase_api_key']?.toString();
      if (fbKey == null || fbKey.isEmpty) {
        throw const ExternalAuthException('Student registration is not configured on this server.');
      }

      if (_studentSignUpMode) {
        await _externalAuth.signUpStudentFirebase(
          firebaseApiKey: fbKey,
          email: email,
          password: password,
        );
        if (mounted) {
          setState(() {
            _studentSignUpMode = false;
            _statusMessage = 'Account created. Verify your email from the link sent to $email, then sign in.';
          });
        }
        return;
      }

      final idToken = await _externalAuth.signInStudentFirebase(
        firebaseApiKey: fbKey,
        email: email,
        password: password,
      );

      ref.read(apiProvider).liveDemoMode = true;
      final ok = await ref.read(authProvider.notifier).loginWithFirebase(
        firebaseIdToken: idToken,
        rollNumber: roll.isEmpty ? null : roll,
        oneTimeCode: _oneTimeCodeController.text,
      );
      if (!mounted) return;
      if (ok) {
        _passwordController.clear();
      } else {
        _showSnack(ref.read(authProvider).errorMessage ?? 'Student login failed.', isError: true);
      }
    } catch (e) {
      final msg = e.toString().replaceFirst('Exception: ', '');
      if (e is ExternalAuthException && e.needsEmailVerification && mounted) {
        setState(() => _statusMessage = msg);
      }
      _showSnack(msg, isError: true);
    } finally {
      if (mounted) setState(() => _providerBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final authState = ref.watch(authProvider);
    final api = ref.watch(apiProvider);
    final isBusy = authState.isLoading || _providerBusy;

    return Scaffold(
      backgroundColor: AppTheme.backgroundLight,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        elevation: 0,
        actions: [
          IconButton(
            icon: const Icon(Icons.settings_outlined, color: AppTheme.primaryNavy),
            tooltip: 'Server Connection Settings',
            onPressed: _showServerConfigDialog,
          ),
        ],
      ),
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 440),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Center(
                    child: Container(
                      width: 72,
                      height: 72,
                      decoration: BoxDecoration(
                        color: AppTheme.primaryNavy,
                        borderRadius: BorderRadius.circular(16),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(alpha: 0.08),
                            blurRadius: 12,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      alignment: Alignment.center,
                      child: const Text(
                        'K²',
                        style: TextStyle(color: Colors.white, fontSize: 32, fontWeight: FontWeight.bold, letterSpacing: 1.5),
                      ),
                    ),
                  ),
                  const SizedBox(height: 18),
                  const Center(
                    child: Text(
                      'K² Attendance',
                      style: TextStyle(fontSize: 23, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy, letterSpacing: -0.3),
                    ),
                  ),
                  const SizedBox(height: 4),
                  const Center(
                    child: Text(
                      'Kakatiya University · KUCET',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
                    ),
                  ),
                  const SizedBox(height: 22),

                  SegmentedButton<_AuthSurfaceTab>(
                    segments: const [
                      ButtonSegment(value: _AuthSurfaceTab.staff, label: Text('Faculty & Staff'), icon: Icon(Icons.badge_outlined, size: 16)),
                      ButtonSegment(value: _AuthSurfaceTab.student, label: Text('Student'), icon: Icon(Icons.school_outlined, size: 16)),
                    ],
                    selected: {_activeTab},
                    onSelectionChanged: (sel) {
                      setState(() {
                        _activeTab = sel.first;
                        _clerkChallenge = null;
                        _statusMessage = null;
                      });
                    },
                  ),
                  const SizedBox(height: 16),

                  Container(
                    padding: const EdgeInsets.all(22),
                    decoration: BoxDecoration(
                      color: AppTheme.surfaceLight,
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(color: AppTheme.borderLight),
                      boxShadow: [
                        BoxShadow(color: Colors.black.withValues(alpha: 0.04), blurRadius: 16, offset: const Offset(0, 4)),
                      ],
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Text(
                          _activeTab == _AuthSurfaceTab.staff ? 'Faculty & Staff Sign In' : 'Student Sign In',
                          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: AppTheme.primaryNavy),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          _activeTab == _AuthSurfaceTab.staff
                              ? 'One-tap sign in with your invited Google account.'
                              : 'Sign in or register in one tap with Google.',
                          style: const TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
                        ),
                        const SizedBox(height: 16),

                        ElevatedButton.icon(
                          key: const ValueKey('google_sign_in_button'),
                          onPressed: isBusy ? null : _handleGoogleSignIn,
                          icon: isBusy
                              ? const SizedBox(
                                  width: 18,
                                  height: 18,
                                  child: CircularProgressIndicator(strokeWidth: 2, valueColor: AlwaysStoppedAnimation<Color>(AppTheme.primaryNavy)),
                                )
                              : Container(
                                  width: 22,
                                  height: 22,
                                  alignment: Alignment.center,
                                  decoration: BoxDecoration(
                                    color: Colors.white,
                                    borderRadius: BorderRadius.circular(11),
                                    border: Border.all(color: AppTheme.borderLight),
                                  ),
                                  child: const Text(
                                    'G',
                                    style: TextStyle(fontSize: 14, fontWeight: FontWeight.w800, color: Color(0xFF4285F4)),
                                  ),
                                ),
                          label: const Text(
                            'Continue with Google',
                            style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                          ),
                          style: ElevatedButton.styleFrom(
                            backgroundColor: Colors.white,
                            foregroundColor: AppTheme.primaryNavy,
                            padding: const EdgeInsets.symmetric(vertical: 14),
                            elevation: 0,
                            side: const BorderSide(color: AppTheme.borderLight, width: 1.4),
                            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                          ),
                        ),

                        if (authState.requestAuthenticatorCode && !_showManualLogin) ...[
                          const SizedBox(height: 14),
                          TextField(
                            controller: _oneTimeCodeController,
                            autofocus: true,
                            obscureText: true,
                            maxLength: 32,
                            decoration: InputDecoration(
                              labelText: '2-Step Authenticator Code',
                              helperText: 'Enter code, then tap Continue with Google again',
                              border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                            ),
                          ),
                        ],

                        if (_statusMessage != null && !_showManualLogin) ...[
                          const SizedBox(height: 12),
                          Container(
                            padding: const EdgeInsets.all(10),
                            decoration: BoxDecoration(
                              color: Colors.blue.shade50,
                              borderRadius: BorderRadius.circular(8),
                              border: Border.all(color: Colors.blue.shade200),
                            ),
                            child: Text(_statusMessage!, style: const TextStyle(fontSize: 12, color: AppTheme.primaryNavy)),
                          ),
                        ],

                        const SizedBox(height: 14),
                        Row(
                          children: [
                            const Expanded(child: Divider()),
                            Padding(
                              padding: const EdgeInsets.symmetric(horizontal: 10),
                              child: TextButton(
                                key: const ValueKey('toggle_manual_login'),
                                onPressed: () => setState(() => _showManualLogin = !_showManualLogin),
                                child: Text(
                                  _showManualLogin ? 'Hide email sign-in' : 'Use email instead',
                                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                                ),
                              ),
                            ),
                            const Expanded(child: Divider()),
                          ],
                        ),

                        if (_showManualLogin) ...[
                          const SizedBox(height: 8),
                          if (_activeTab == _AuthSurfaceTab.staff) ...[
                            Wrap(
                              spacing: 6,
                              children: [
                                ChoiceChip(
                                  label: const Text('Email Code', style: TextStyle(fontSize: 12)),
                                  selected: _staffMethod == _StaffAuthMethod.emailOtp,
                                  onSelected: (_) => setState(() {
                                    _staffMethod = _StaffAuthMethod.emailOtp;
                                    _clerkChallenge = null;
                                    _statusMessage = null;
                                  }),
                                ),
                                ChoiceChip(
                                  label: const Text('Password', style: TextStyle(fontSize: 12)),
                                  selected: _staffMethod == _StaffAuthMethod.emailPassword,
                                  onSelected: (_) => setState(() {
                                    _staffMethod = _StaffAuthMethod.emailPassword;
                                    _clerkChallenge = null;
                                    _statusMessage = null;
                                  }),
                                ),
                                ChoiceChip(
                                  label: const Text('Campus Login', style: TextStyle(fontSize: 12)),
                                  selected: _staffMethod == _StaffAuthMethod.campusPassword,
                                  onSelected: (_) => setState(() {
                                    _staffMethod = _StaffAuthMethod.campusPassword;
                                    _clerkChallenge = null;
                                    _statusMessage = null;
                                  }),
                                ),
                              ],
                            ),
                          ] else ...[
                            Wrap(
                              alignment: WrapAlignment.spaceBetween,
                              crossAxisAlignment: WrapCrossAlignment.center,
                              spacing: 8,
                              runSpacing: 4,
                              children: [
                                Text(
                                  _studentSignUpMode ? 'Email Registration' : 'Email Sign In',
                                  style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AppTheme.primaryNavy),
                                ),
                                TextButton(
                                  style: TextButton.styleFrom(padding: EdgeInsets.zero, minimumSize: const Size(0, 32)),
                                  onPressed: () => setState(() {
                                    _studentSignUpMode = !_studentSignUpMode;
                                    _statusMessage = null;
                                  }),
                                  child: Text(_studentSignUpMode ? 'Already registered? Sign In' : 'New student? Register'),
                                ),
                              ],
                            ),
                          ],
                          const SizedBox(height: 12),

                          TextField(
                            controller: _emailController,
                            onChanged: (_) {
                              _oneTimeCodeController.clear();
                              if (_clerkChallenge != null) {
                                setState(() => _clerkChallenge = null);
                              }
                            },
                            keyboardType: TextInputType.emailAddress,
                            autocorrect: false,
                            decoration: InputDecoration(
                              labelText: _activeTab == _AuthSurfaceTab.staff ? 'Institutional Email' : 'Email Address',
                              hintText: _activeTab == _AuthSurfaceTab.staff ? 'faculty@college.edu' : 'student@college.edu',
                              prefixIcon: const Icon(Icons.email_outlined, size: 20),
                              border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                              contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                            ),
                          ),

                          if (_activeTab == _AuthSurfaceTab.staff && _staffMethod == _StaffAuthMethod.emailOtp && _clerkChallenge != null) ...[
                            const SizedBox(height: 14),
                            TextField(
                              controller: _otpController,
                              keyboardType: TextInputType.number,
                              maxLength: 8,
                              autofocus: true,
                              decoration: InputDecoration(
                                labelText: 'Verification Code',
                                hintText: '6-digit code from email',
                                prefixIcon: const Icon(Icons.mark_email_read_outlined, size: 20),
                                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                              ),
                            ),
                          ],

                          if (_activeTab == _AuthSurfaceTab.student ||
                              _staffMethod == _StaffAuthMethod.emailPassword ||
                              _staffMethod == _StaffAuthMethod.campusPassword) ...[
                            const SizedBox(height: 14),
                            TextField(
                              controller: _passwordController,
                              obscureText: _obscurePassword,
                              decoration: InputDecoration(
                                labelText: 'Password',
                                prefixIcon: const Icon(Icons.lock_outline, size: 20),
                                suffixIcon: IconButton(
                                  icon: Icon(_obscurePassword ? Icons.visibility_off : Icons.visibility, size: 20),
                                  onPressed: () => setState(() => _obscurePassword = !_obscurePassword),
                                ),
                                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                                contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                              ),
                            ),
                          ],

                          if (_activeTab == _AuthSurfaceTab.student) ...[
                            const SizedBox(height: 14),
                            TextField(
                              controller: _rollNumberController,
                              textCapitalization: TextCapitalization.characters,
                              inputFormatters: [UpperCaseTextInputFormatter()],
                              autocorrect: false,
                              enableSuggestions: false,
                              decoration: InputDecoration(
                                labelText: 'Roll Number (Optional)',
                                helperText: 'Needed on first sign-in if email differs from college records',
                                hintText: 'e.g. ROLL0001',
                                prefixIcon: const Icon(Icons.badge_outlined, size: 20),
                                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                                contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                              ),
                            ),
                          ],

                          if (authState.requestAuthenticatorCode) ...[
                            const SizedBox(height: 14),
                            TextField(
                              controller: _oneTimeCodeController,
                              autofocus: true,
                              obscureText: true,
                              maxLength: 32,
                              decoration: InputDecoration(
                                labelText: 'Authenticator or recovery code',
                                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                              ),
                            ),
                          ],

                          if (_statusMessage != null) ...[
                            const SizedBox(height: 12),
                            Container(
                              padding: const EdgeInsets.all(10),
                              decoration: BoxDecoration(
                                color: Colors.blue.shade50,
                                borderRadius: BorderRadius.circular(8),
                                border: Border.all(color: Colors.blue.shade200),
                              ),
                              child: Text(_statusMessage!, style: const TextStyle(fontSize: 12, color: AppTheme.primaryNavy)),
                            ),
                          ],

                          const SizedBox(height: 16),
                          ElevatedButton(
                            onPressed: isBusy
                                ? null
                                : (_activeTab == _AuthSurfaceTab.staff ? _handleStaffSubmit : _handleStudentFirebaseSubmit),
                            style: ElevatedButton.styleFrom(
                              backgroundColor: AppTheme.primaryNavy,
                              foregroundColor: Colors.white,
                              padding: const EdgeInsets.symmetric(vertical: 14),
                              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                              elevation: 0,
                            ),
                            child: isBusy
                                ? const SizedBox(
                                    height: 20,
                                    width: 20,
                                    child: CircularProgressIndicator(strokeWidth: 2, valueColor: AlwaysStoppedAnimation<Color>(Colors.white)),
                                  )
                                : Text(
                                    _activeTab == _AuthSurfaceTab.staff
                                        ? (_staffMethod == _StaffAuthMethod.emailOtp
                                            ? (_clerkChallenge == null ? 'Send Verification Code' : 'Verify & Sign In')
                                            : 'Sign In')
                                        : (_studentSignUpMode ? 'Create Account' : 'Sign In'),
                                    style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
                                  ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  const SizedBox(height: 16),

                  if (!kReleaseMode) ...[
                    InkWell(
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const DemoVisualizerScreen())),
                      borderRadius: BorderRadius.circular(12),
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                        decoration: BoxDecoration(
                          color: const Color(0xFFF0FDF4),
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: const Color(0xFF10B981).withValues(alpha: 0.5)),
                        ),
                        child: Row(
                          children: [
                            Container(
                              padding: const EdgeInsets.all(8),
                              decoration: BoxDecoration(color: const Color(0xFF10B981).withValues(alpha: 0.15), shape: BoxShape.circle),
                              child: const Icon(Icons.camera_enhance_rounded, size: 20, color: Color(0xFF059669)),
                            ),
                            const SizedBox(width: 12),
                            const Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text('Face Recognition Preview', style: TextStyle(fontSize: 13, fontWeight: FontWeight.bold, color: Color(0xFF065F46))),
                                  SizedBox(height: 2),
                                  Text('Test class photo recognition & matching', style: TextStyle(fontSize: 11, color: Color(0xFF047857))),
                                ],
                              ),
                            ),
                            const Icon(Icons.arrow_forward_ios, size: 14, color: Color(0xFF059669)),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    InkWell(
                      onTap: _showServerConfigDialog,
                      borderRadius: BorderRadius.circular(8),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                        child: Row(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            const Icon(Icons.wifi_tethering, size: 14, color: AppTheme.textMutedLight),
                            const SizedBox(width: 6),
                            Flexible(
                              child: Text('Server: ${api.baseUrl}', overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12, color: AppTheme.textMutedLight)),
                            ),
                            const SizedBox(width: 6),
                            const Text('[Change]', style: TextStyle(fontSize: 12, color: AppTheme.secondaryBlue, fontWeight: FontWeight.bold)),
                          ],
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
