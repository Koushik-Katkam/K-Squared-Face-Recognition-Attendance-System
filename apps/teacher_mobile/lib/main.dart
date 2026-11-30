import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'core/database/local_database_service.dart';
import 'core/network/offline_sync_journal.dart';
import 'core/theme/app_theme.dart';
import 'logic/auth_provider.dart';
import 'logic/session_provider.dart';
import 'presentation/screens/home_screen.dart';
import 'presentation/screens/login_screen.dart';
import 'presentation/screens/secure_storage_recovery_screen.dart';

void main() async {
  WidgetsFlutterBinding.ensureInitialized();

  String? startupRecoveryError;
  try {
    await LocalDatabaseService().init();
  } catch (e) {
    debugPrint('[Main] Local biometric database init failure: $e');
    startupRecoveryError = e.toString();
  }

  JournalKeyProvider? keyProviderInstance;
  try {
    keyProviderInstance = await SecureStorageJournalKeyProvider.create();
  } catch (e) {
    debugPrint('[Main] Hardware keystore initialization notice: $e');
    startupRecoveryError ??= e.toString();
  }

  runApp(
    ProviderScope(
      overrides: [
        if (keyProviderInstance != null)
          journalKeyProvider.overrideWithValue(keyProviderInstance),
      ],
      child: FrsTeacherApp(initialRecoveryError: startupRecoveryError),
    ),
  );
}

class FrsTeacherApp extends ConsumerStatefulWidget {
  final String? initialRecoveryError;
  const FrsTeacherApp({super.key, this.initialRecoveryError});

  @override
  ConsumerState<FrsTeacherApp> createState() => _FrsTeacherAppState();
}

class _FrsTeacherAppState extends ConsumerState<FrsTeacherApp> {
  late bool _requiresRecovery;

  @override
  void initState() {
    super.initState();
    _requiresRecovery = widget.initialRecoveryError != null;
  }

  @override
  Widget build(BuildContext context) {
    final authState = ref.watch(authProvider);

    Widget home;
    if (_requiresRecovery) {
      home = SecureStorageRecoveryScreen(
        initialReason: widget.initialRecoveryError,
        onRecovered: () {
          if (mounted) {
            setState(() => _requiresRecovery = false);
          }
        },
      );
    } else {
      home = authState.isAuthenticated ? const HomeScreen() : const LoginScreen();
    }

    return MaterialApp(
      title: 'FRS KUCET Faculty Attendance',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.lightTheme,
      home: home,
    );
  }
}
