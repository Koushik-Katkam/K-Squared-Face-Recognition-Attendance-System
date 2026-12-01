import 'dart:convert';
import 'dart:typed_data';
import 'local_database_service.dart';

/// One resumable session per signed-in account. Frame bytes and metadata share
/// the SQLCipher transaction. Journaled commits have their own retention policy.
class SessionDraftStore {
  final _local = LocalDatabaseService();

  Future<Map<String, dynamic>?> read(String owner) async {
    if (_local.activeAccountId != owner) throw StateError('Sign in to resume this draft.');
    final rows = await _local.db.query('capture_drafts', columns: ['document'],
        where: 'owner_id = ?', whereArgs: [owner]);
    return rows.isEmpty ? null : jsonDecode(rows.single['document'] as String) as Map<String, dynamic>;
  }

  Future<void> save(String owner, Map<String, dynamic> document, {List<int>? image, String? imageId}) async {
    if (_local.activeAccountId != owner) throw StateError('Account changed while saving draft.');
    final frames = (document['frames'] as List).cast<Map<String, dynamic>>();
    await _local.db.transaction((txn) async {
      if (_local.activeAccountId != owner) throw StateError('Account changed while saving draft.');
      await txn.rawInsert(
        'INSERT OR REPLACE INTO capture_drafts (owner_id, document) VALUES (?, ?)',
        [owner, jsonEncode(document)],
      );
      if (image != null && imageId != null) {
        await txn.insert('capture_draft_frames',
            {'owner_id': owner, 'frame_id': imageId, 'image': Uint8List.fromList(image)});
      }
      final ids = frames.where((f) => f['uploaded'] != true).map((f) => f['frameId']).toList();
      final filter = ids.isEmpty ? '' : ' AND frame_id NOT IN (${List.filled(ids.length, '?').join(',')})';
      await txn.delete('capture_draft_frames', where: 'owner_id = ?$filter', whereArgs: [owner, ...ids]);
    });
  }

  Future<List<int>> image(String owner, String frameId) async {
    if (_local.activeAccountId != owner) throw StateError('Sign in to access this capture.');
    final rows = await _local.db.query('capture_draft_frames', columns: ['image'],
        where: 'owner_id = ? AND frame_id = ?', whereArgs: [owner, frameId]);
    if (rows.isEmpty) throw StateError('Saved image unavailable. Remove and recapture this frame.');
    return rows.single['image'] as Uint8List;
  }

  Future<void> clear(String owner) async {
    if (_local.activeAccountId != owner) throw StateError('Sign in to discard this draft.');
    await _local.db.transaction((txn) async {
      await txn.delete('capture_draft_frames', where: 'owner_id = ?', whereArgs: [owner]);
      await txn.delete('capture_drafts', where: 'owner_id = ?', whereArgs: [owner]);
    });
  }
}
