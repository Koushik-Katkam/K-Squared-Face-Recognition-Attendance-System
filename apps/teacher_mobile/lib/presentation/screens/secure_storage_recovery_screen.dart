import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/database/local_database_service.dart';
import '../../core/theme/app_theme.dart';
import '../../core/network/offline_sync_journal.dart';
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
    setState(() {
      _isResetting = true;
      _statusMessage = null;
      _isError = false;
    });

    try {
      final provider = ref.read(journalKeyProvider);
      final journalFile = OfflineSyncJournal.defaultJournalFile();
      // A temporary platform/storage error must not be interpreted as a lost key.
      // If hardware access fails, keep all local work and allow a later retry.
      if (provider is! SecureStorageJournalKeyProvider) {
        throw StateError('Hardware journal key provider unavailable.');
      }
      bool journalNeedsReset = false;
      try {
        await provider.initialize();
      } on SecureStorageUnavailableException {
        if (!await journalFile.exists()) rethrow;
        // Re-read the hardware entry directly. Only a confirmed missing key
        // permits a destructive journal reset. All platform errors propagate.
        if (!await provider.isKeyMissing()) rethrow;
        journalNeedsReset = true;
      }
      if (!mounted) return;
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Reset encrypted storage?'),
          content: Text(journalNeedsReset
              ? 'The offline journal key is missing. Resetting will permanently delete queued attendance on this device and its cached class packs.'
              : 'Resetting will remove downloaded class packs. Queued attendance will be preserved.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            ElevatedButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Reset storage')),
          ],
        ),
      );
      if (confirmed != true) return;
      if (journalNeedsReset) {
        await journalFile.delete();
        await provider.deleteKey();
        await provider.initialize();
      }
      await LocalDatabaseService().wipeUnrecoverableDatabase();
      await LocalDatabaseService().init();
      ref.invalidate(offlineSyncJournalProvider);
      final reopened = ref.read(offlineSyncJournalProvider);
      if (!reopened.isStorageAvailable) throw StateError('Offline journal requires recovery.');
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
    } finally {
      if (mounted) setState(() => _isResetting = false);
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
