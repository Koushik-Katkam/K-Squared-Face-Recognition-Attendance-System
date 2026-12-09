import 'dart:io';
import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'core/network/android_background_sync.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'core/database/local_database_service.dart';
import 'core/network/offline_sync_journal.dart';
import 'core/theme/app_theme.dart';
import 'logic/auth_provider.dart';
import 'logic/session_provider.dart';
import 'presentation/screens/home_screen.dart';
import 'presentation/screens/login_screen.dart';
import 'presentation/screens/portals/admin_portal_screen.dart';
import 'presentation/screens/portals/developer_portal_screen.dart';
import 'presentation/screens/portals/student_portal_screen.dart';
import 'presentation/screens/portals/super_admin_portal_screen.dart';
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
    OfflineSyncJournal.useApplicationDirectory(await getApplicationSupportDirectory());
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

/// Android starts this entrypoint in a headless engine only while the UI
/// engine is absent. Server-side authorization is repeated for every replay.
@pragma('vm:entry-point')
Future<void> syncAttendanceInBackground() async {
  WidgetsFlutterBinding.ensureInitialized();
  ProviderContainer? container;
  var retry = false;
  try {
    final api = await AndroidBackgroundSync.readSession();
    if (api != null) {
      OfflineSyncJournal.useApplicationDirectory(await getApplicationSupportDirectory());
      final key = await SecureStorageJournalKeyProvider.create();
      container = ProviderContainer(overrides: [
        apiProvider.overrideWithValue(api),
        journalKeyProvider.overrideWithValue(key),
      ]);
      final journal = container.read(offlineSyncJournalProvider);
      if (!journal.isStorageAvailable) throw StateError('Offline journal requires recovery');
      await container.read(sessionProvider.notifier).syncOfflineJournal();
      retry = api.authToken != null && journal.getPendingMutationsForAccount(api.currentUserId!).isNotEmpty;
    }
  } catch (e) {
    retry = true;
    debugPrint('[BackgroundSync] Journal replay deferred (${e.runtimeType}).');
  } finally {
    container?.dispose();
    await AndroidBackgroundSync.channel.invokeMethod<void>('finished', retry);
  }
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
    if (Platform.isAndroid) {
      AndroidBackgroundSync.channel.setMethodCallHandler((call) async {
        if (call.method == 'run' && !_requiresRecovery && ref.read(authProvider).isAuthenticated) {
          await ref.read(sessionProvider.notifier).syncOfflineJournal();
        }
        return null;
      });
    }
  }

  @override
  void dispose() {
    if (Platform.isAndroid) AndroidBackgroundSync.channel.setMethodCallHandler(null);
    super.dispose();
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
      if (!authState.isAuthenticated) {
        home = const LoginScreen();
      } else {
        switch (authState.role?.toUpperCase()) {
          case 'STUDENT':
            home = const StudentPortalScreen();
            break;
          case 'SUPER_ADMIN':
            home = const SuperAdminPortalScreen();
            break;
          case 'ADMIN':
            home = const AdminPortalScreen();
            break;
          case 'DEVELOPER':
            home = const DeveloperPortalScreen();
            break;
          default:
            home = const HomeScreen();
        }
      }
    }

    return MaterialApp(
      title: 'K² FRS Institutional Mobile',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.lightTheme,
      home: home,
    );
  }
}
