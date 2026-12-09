import 'dart:async';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'core/network/android_background_sync.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'core/database/local_database_service.dart';
import 'core/network/bidirectional_sync_service.dart';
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
      if ((api.currentUserRole ?? '').toUpperCase() != 'STUDENT') {
        try {
          await BidirectionalSyncService(api: api, localDb: LocalDatabaseService()).checkAndAutoSync();
        } catch (_) {}
      }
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

class _FrsTeacherAppState extends ConsumerState<FrsTeacherApp> with WidgetsBindingObserver {
  late bool _requiresRecovery;
  final GlobalKey<NavigatorState> _navKey = GlobalKey<NavigatorState>();
  bool _isBigSyncDialogOpen = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _requiresRecovery = widget.initialRecoveryError != null;
    if (Platform.isAndroid) {
      AndroidBackgroundSync.channel.setMethodCallHandler((call) async {
        if (call.method == 'run' && !_requiresRecovery && ref.read(authProvider).isAuthenticated) {
          await ref.read(sessionProvider.notifier).syncOfflineJournal();
          await ref.read(bidirectionalSyncProvider).checkAndAutoSync();
        }
        return null;
      });
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final syncSvc = ref.read(bidirectionalSyncProvider);
      syncSvc.bigUpdatePrompt.addListener(_handleBigSyncPrompt);
      if (!_requiresRecovery) {
        unawaited(ref.read(authProvider.notifier).restoreSavedSession());
      }
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && !_requiresRecovery && ref.read(authProvider).isAuthenticated) {
      unawaited(ref.read(bidirectionalSyncProvider).checkAndAutoSync());
    }
  }

  Future<void> _handleBigSyncPrompt() async {
    final syncSvc = ref.read(bidirectionalSyncProvider);
    final prompt = syncSvc.bigUpdatePrompt.value;
    final ctx = _navKey.currentContext;
    if (prompt == null || ctx == null || _isBigSyncDialogOpen) return;
    _isBigSyncDialogOpen = true;
    try {
      final accept = await showDialog<bool>(
        context: ctx,
        barrierDismissible: true,
        builder: (dCtx) => AlertDialog(
          title: const Text('New Student Photos Available'),
          content: Text(
            '${prompt.summaryText} Updating downloads high-clarity portraits and may take a few seconds.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dCtx, false),
              child: const Text('Later'),
            ),
            ElevatedButton(
              onPressed: () => Navigator.pop(dCtx, true),
              child: const Text('Update Now'),
            ),
          ],
        ),
      );
      if (accept == true && ctx.mounted) {
        showDialog<void>(
          context: ctx,
          barrierDismissible: false,
          builder: (_) => const AlertDialog(
            content: Row(
              children: [
                CircularProgressIndicator(),
                SizedBox(width: 16),
                Expanded(child: Text('Updating student photos cleanly...')),
              ],
            ),
          ),
        );
        try {
          final result = await syncSvc.syncNow(allowFullReconcile: true).timeout(const Duration(seconds: 70));
          if (result.skipped) {
            syncSvc.dismissBigUpdatePrompt();
            if (ctx.mounted) {
              ScaffoldMessenger.maybeOf(ctx)?.showSnackBar(
                SnackBar(
                  content: Text(syncSvc.status.value.label),
                ),
              );
            }
          }
        } catch (_) {
          syncSvc.dismissBigUpdatePrompt();
          if (ctx.mounted) {
            ScaffoldMessenger.maybeOf(ctx)?.showSnackBar(
              const SnackBar(
                content: Text('Update could not finish right now and will retry in background.'),
              ),
            );
          }
        } finally {
          if (ctx.mounted && Navigator.of(ctx, rootNavigator: true).canPop()) {
            Navigator.of(ctx, rootNavigator: true).pop();
          }
        }
      } else {
        syncSvc.dismissBigUpdatePrompt();
      }
    } finally {
      _isBigSyncDialogOpen = false;
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    try {
      ref.read(bidirectionalSyncProvider).bigUpdatePrompt.removeListener(_handleBigSyncPrompt);
    } catch (_) {}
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
      navigatorKey: _navKey,
      title: 'K² FRS Institutional Mobile',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.lightTheme,
      home: home,
    );
  }
}
