import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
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

enum _AuthSurfaceTab { staffClerk, studentFirebase }

enum _StaffAuthMethod { clerkOtp, clerkPassword, localPassword }

class _LoginScreenState extends ConsumerState<LoginScreen> {
  final _externalAuth = ExternalAuthService();
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  final _otpController = TextEditingController();
  final _rollNumberController = TextEditingController();
  final _oneTimeCodeController = TextEditingController();

  _AuthSurfaceTab _activeTab = _AuthSurfaceTab.staffClerk;
  _StaffAuthMethod _staffMethod = _StaffAuthMethod.clerkOtp;
  bool _studentSignUpMode = false;
  bool _obscurePassword = true;
  bool _providerBusy = false;
  String? _statusMessage;
  ClerkSignInChallenge? _clerkChallenge;
  String? _cachedClerkFrontendUrl;
  String? _cachedFirebaseApiKey;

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
              Text('Server Endpoint', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
            ],
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'Configure the FastAPI control plane endpoint URL (e.g. host machine LAN IP on Wi-Fi or public tunnel):',
                style: TextStyle(fontSize: 13, color: AppTheme.textMutedLight),
              ),
              const SizedBox(height: 14),
              TextField(
                controller: urlController,
                decoration: InputDecoration(
                  labelText: 'API Base URL',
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
                    label: const Text('ADB Reverse (Phone)', style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600)),
                    backgroundColor: AppTheme.statusMatched.withValues(alpha: 0.15),
                    onPressed: () {
                      setDialogState(() {
                        urlController.text = 'http://127.0.0.1:8000/api/v1';
                        testResult = null;
                      });
                    },
                  ),
                  ActionChip(
                    label: const Text('Local Host / Proxy', style: TextStyle(fontSize: 11)),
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
                  'Physical phone (RMX5003): use ADB Reverse, Local Proxy, or institution LAN/TLS URL. 10.0.2.2 is for PC emulator only.',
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
                            ? 'Connected successfully (HTTP 200)'
                            : (is10022
                                ? 'Unreachable: 10.0.2.2 is only for PC emulators. On physical phone (RMX5003), tap "ADB Reverse" or "Ngrok Tunnel".'
                                : (api.lastConnectionError != null
                                    ? 'Unreachable: ${api.lastConnectionError}'
                                    : 'Server unreachable. Verify host IP & port.'));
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
    if (_cachedClerkFrontendUrl != null && _cachedFirebaseApiKey != null) {
      return {
        'clerk_frontend_api_url': _cachedClerkFrontendUrl,
        'firebase_api_key': _cachedFirebaseApiKey,
      };
    }
    final cfg = await ref.read(apiProvider).getAuthProviders();
    _cachedClerkFrontendUrl = cfg['clerk_frontend_api_url']?.toString() ?? _cachedClerkFrontendUrl;
    _cachedFirebaseApiKey = cfg['firebase_api_key']?.toString() ?? _cachedFirebaseApiKey;
    return cfg;
  }

  Future<void> _handleStaffSubmit() async {
    final email = _emailController.text.trim();
    if (email.isEmpty) {
      _showSnack('Please enter your institutional email.', isError: true);
      return;
    }

    if (_staffMethod == _StaffAuthMethod.localPassword) {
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
        throw const ExternalAuthException('Clerk is not configured on the connected FastAPI server.');
      }

      String? sessionJwt;
      if (_staffMethod == _StaffAuthMethod.clerkOtp) {
        if (_clerkChallenge == null) {
          final ch = await _externalAuth.startClerkEmailCode(frontendApiUrl: clerkUrl, email: email);
          if (ch.instantSessionJwt != null) {
            sessionJwt = ch.instantSessionJwt;
          } else {
            if (mounted) {
              setState(() {
                _clerkChallenge = ch;
                _statusMessage = '6-digit Clerk verification code sent to $email.';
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
          throw const ExternalAuthException('Enter your Clerk password.');
        }
        sessionJwt = await _externalAuth.signInClerkWithPassword(
          frontendApiUrl: clerkUrl,
          email: email,
          password: pw,
        );
      }

      if (sessionJwt == null || sessionJwt.isEmpty) {
        throw const ExternalAuthException('Clerk session token missing.');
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
        _showSnack(ref.read(authProvider).errorMessage ?? 'Clerk login rejected.', isError: true);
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
      _showSnack('Enter your Firebase email and password.', isError: true);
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
        throw const ExternalAuthException('Firebase API key is not configured on the connected server.');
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
            _statusMessage = 'Firebase account created! Open the verification link in your email, then tap Sign In with Student Firebase.';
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
                      'K² FRS Mobile Portal',
                      style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                    ),
                  ),
                  const SizedBox(height: 6),
                  const Center(
                    child: Text(
                      'Unified Campus App • Clerk (Staff/Admins/Devs) & Firebase (Students)',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 12, color: AppTheme.textMutedLight),
                    ),
                  ),
                  const SizedBox(height: 22),

                  SegmentedButton<_AuthSurfaceTab>(
                    segments: const [
                      ButtonSegment(value: _AuthSurfaceTab.staffClerk, label: Text('Staff / Dev (Clerk)'), icon: Icon(Icons.badge_outlined, size: 16)),
                      ButtonSegment(value: _AuthSurfaceTab.studentFirebase, label: Text('Student (Firebase)'), icon: Icon(Icons.school_outlined, size: 16)),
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
                        if (_activeTab == _AuthSurfaceTab.staffClerk) ...[
                          const Text(
                            'Faculty, Admin & Developer Sign In',
                            style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                          ),
                          const SizedBox(height: 10),
                          Wrap(
                            spacing: 6,
                            children: [
                              ChoiceChip(
                                label: const Text('Clerk Email Code', style: TextStyle(fontSize: 11)),
                                selected: _staffMethod == _StaffAuthMethod.clerkOtp,
                                onSelected: (_) => setState(() {
                                  _staffMethod = _StaffAuthMethod.clerkOtp;
                                  _clerkChallenge = null;
                                  _statusMessage = null;
                                }),
                              ),
                              ChoiceChip(
                                label: const Text('Clerk Password', style: TextStyle(fontSize: 11)),
                                selected: _staffMethod == _StaffAuthMethod.clerkPassword,
                                onSelected: (_) => setState(() {
                                  _staffMethod = _StaffAuthMethod.clerkPassword;
                                  _clerkChallenge = null;
                                  _statusMessage = null;
                                }),
                              ),
                              ChoiceChip(
                                label: const Text('Local Password', style: TextStyle(fontSize: 11)),
                                selected: _staffMethod == _StaffAuthMethod.localPassword,
                                onSelected: (_) => setState(() {
                                  _staffMethod = _StaffAuthMethod.localPassword;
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
                                _studentSignUpMode ? 'Student Firebase Sign Up' : 'Student Firebase Sign In',
                                style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.primaryNavy),
                              ),
                              TextButton(
                                style: TextButton.styleFrom(padding: EdgeInsets.zero, minimumSize: const Size(0, 32)),
                                onPressed: () => setState(() {
                                  _studentSignUpMode = !_studentSignUpMode;
                                  _statusMessage = null;
                                }),
                                child: Text(_studentSignUpMode ? 'Have an account? Sign In' : 'First time? Sign Up'),
                              ),
                            ],
                          ),
                        ],
                        const SizedBox(height: 14),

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
                            labelText: _activeTab == _AuthSurfaceTab.staffClerk ? 'Authorized Clerk Email' : 'Student Email',
                            hintText: _activeTab == _AuthSurfaceTab.staffClerk ? 'faculty@kucet.ac.in' : 'student@kucet.ac.in',
                            prefixIcon: const Icon(Icons.email_outlined, size: 20),
                            border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                            contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                          ),
                        ),

                        if (_activeTab == _AuthSurfaceTab.staffClerk && _staffMethod == _StaffAuthMethod.clerkOtp && _clerkChallenge != null) ...[
                          const SizedBox(height: 14),
                          TextField(
                            controller: _otpController,
                            keyboardType: TextInputType.number,
                            maxLength: 8,
                            autofocus: true,
                            decoration: InputDecoration(
                              labelText: '6-Digit Clerk Verification Code',
                              prefixIcon: const Icon(Icons.mark_email_read_outlined, size: 20),
                              border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                            ),
                          ),
                        ],

                        if (_activeTab == _AuthSurfaceTab.studentFirebase ||
                            _staffMethod == _StaffAuthMethod.clerkPassword ||
                            _staffMethod == _StaffAuthMethod.localPassword) ...[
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

                        if (_activeTab == _AuthSurfaceTab.studentFirebase) ...[
                          const SizedBox(height: 14),
                          TextField(
                            controller: _rollNumberController,
                            textCapitalization: TextCapitalization.characters,
                            decoration: InputDecoration(
                              labelText: 'Roll Number (required for first-time link if email differs)',
                              hintText: 'e.g. 24567T0001',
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

                        const SizedBox(height: 20),
                        ElevatedButton(
                          onPressed: isBusy
                              ? null
                              : (_activeTab == _AuthSurfaceTab.staffClerk ? _handleStaffSubmit : _handleStudentFirebaseSubmit),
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
                                  _activeTab == _AuthSurfaceTab.staffClerk
                                      ? (_staffMethod == _StaffAuthMethod.clerkOtp
                                          ? (_clerkChallenge == null ? 'Continue with Clerk' : 'Verify Code & Sign In')
                                          : (_staffMethod == _StaffAuthMethod.clerkPassword ? 'Sign In with Clerk Password' : 'Sign In'))
                                      : (_studentSignUpMode ? 'Create Student Firebase Account' : 'Sign In with Firebase'),
                                  style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
                                ),
                        ),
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
                                  Text('Debug Face Visualizer', style: TextStyle(fontSize: 13, fontWeight: FontWeight.bold, color: Color(0xFF065F46))),
                                  SizedBox(height: 2),
                                  Text('Non-release diagnostic tool', style: TextStyle(fontSize: 11, color: Color(0xFF047857))),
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
