import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/database/local_database_service.dart';
import '../../core/theme/app_theme.dart';
import '../../logic/auth_provider.dart';
import '../../logic/session_provider.dart';

/// Dedicated recovery workflow when hardware Android Keystore / iOS Keychain keys
/// protecting the local SQLCipher database or encrypted offline sync journal are invalidated.
class SecureStorageRecoveryScreen extends ConsumerStatefulWidget {
  final String? initialReason;
  final VoidCallback? onRecovered;

  const SecureStorageRecoveryScreen({
    super.key,
    this.initialReason,
    this.onRecovered,
  });

  @override
  ConsumerState<SecureStorageRecoveryScreen> createState() => _SecureStorageRecoveryScreenState();
}

class _SecureStorageRecoveryScreenState extends ConsumerState<SecureStorageRecoveryScreen> {
  bool _isResetting = false;
  String? _statusMessage;
  bool _isError = false;

  Future<void> _executeCleanWipeAndReinit() async {
    final journal = ref.read(offlineSyncJournalProvider);
    final pendingCount = journal.pendingCount;
    if (pendingCount > 0) {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Unsynced Attendance Warning'),
          content: Text(
            'There are $pendingCount pending offline mutation(s) queued on this device. '
            'Resetting secure storage will permanently clear unreadable local caches.',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            ElevatedButton(
              style: ElevatedButton.styleFrom(backgroundColor: AppTheme.errorRed, foregroundColor: Colors.white),
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Proceed With Reset'),
            ),
          ],
        ),
      );
      if (confirmed != true) return;
    }

    setState(() {
      _isResetting = true;
      _statusMessage = null;
      _isError = false;
    });

    try {
      await LocalDatabaseService().wipeUnrecoverableDatabase();
      journal.purgeOnLogout();
      await LocalDatabaseService().init();

      if (!mounted) return;
      setState(() {
        _isResetting = false;
        _statusMessage = 'Encrypted offline database & keystore key cleanly reset. Please re-authenticate and download authorized class packs.';
        _isError = false;
      });
      widget.onRecovered?.call();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _isResetting = false;
        _statusMessage = 'Keystore re-initialization failed: $e';
        _isError = true;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Secure Storage Recovery'),
      ),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: Colors.red.shade50,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: Colors.red.shade200),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Icon(Icons.lock_reset_rounded, color: Colors.red.shade800, size: 28),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Hardware Encryption Key Mismatch',
                            style: TextStyle(
                              fontWeight: FontWeight.bold,
                              color: Colors.red.shade900,
                              fontSize: 15,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            widget.initialReason != null && widget.initialReason!.trim().isNotEmpty
                                ? 'The Android Keystore key required to decrypt local caches or the offline sync journal is unavailable (${widget.initialReason}). Plaintext fallback is prohibited.'
                                : 'The Android Keystore key required to decrypt cached SQLCipher student embeddings or the offline sync journal is unavailable. Plaintext fallback is prohibited.',
                            style: TextStyle(color: Colors.red.shade800, fontSize: 12.5),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 20),
              const Text(
                'Recommended Institutional Recovery',
                style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: AppTheme.primaryNavy),
              ),
              const SizedBox(height: 8),
              const Text(
                '1. Wipe unreadable encrypted local cache files & stale keystore bindings.\n'
                '2. Re-authenticate with institutional credentials to provision a fresh Keystore key.\n'
                '3. Re-download authorized class packs before conducting offline sessions.',
                style: TextStyle(fontSize: 13, height: 1.5),
              ),
              const SizedBox(height: 20),
              if (_statusMessage != null)
                Container(
                  width: double.infinity,
                  margin: const EdgeInsets.only(bottom: 16),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: _isError ? Colors.red.shade50 : Colors.green.shade50,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: _isError ? Colors.red.shade300 : Colors.green.shade300),
                  ),
                  child: Text(
                    _statusMessage!,
                    style: TextStyle(
                      fontSize: 12.5,
                      color: _isError ? Colors.red.shade900 : Colors.green.shade900,
                    ),
                  ),
                ),
              const Spacer(),
              SizedBox(
                width: double.infinity,
                child: ElevatedButton.icon(
                  onPressed: _isResetting ? null : _executeCleanWipeAndReinit,
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppTheme.errorRed,
                    foregroundColor: Colors.white,
                    padding: const EdgeInsets.symmetric(vertical: 14),
                  ),
                  icon: _isResetting
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                        )
                      : const Icon(Icons.delete_forever_rounded),
                  label: Text(_isResetting ? 'Wiping & Re-initializing...' : 'Wipe Unrecoverable Cache & Reset Keystore'),
                ),
              ),
              const SizedBox(height: 10),
              SizedBox(
                width: double.infinity,
                child: OutlinedButton(
                  onPressed: () {
                    ref.read(authProvider.notifier).logout();
                    Navigator.of(context).popUntil((route) => route.isFirst);
                  },
                  child: const Text('Sign Out & Re-Authenticate'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
