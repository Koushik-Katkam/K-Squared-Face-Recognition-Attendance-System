import 'dart:convert';
import 'package:frs_teacher_app/core/database/session_draft_store.dart';

class MemorySessionDrafts implements SessionDraftStore {
  final documents = <String, String>{};
  final images = <(String, String), List<int>>{};
  @override
  Future<Map<String, dynamic>?> read(String owner) async =>
      documents[owner] == null ? null : jsonDecode(documents[owner]!) as Map<String, dynamic>;

  @override
  Future<void> save(String owner, Map<String, dynamic> document, {List<int>? image, String? imageId}) async {
    documents[owner] = jsonEncode(document);
    if (image != null) images[(owner, imageId!)] = [...image];
    final remaining = (document['frames'] as List).where((f) => f['uploaded'] != true).map((f) => f['frameId']).toSet();
    images.removeWhere((key, value) => key.$1 == owner && !remaining.contains(key.$2));
  }

  @override
  Future<List<int>> image(String owner, String frameId) async => images[(owner, frameId)]!;
  @override
  Future<void> clear(String owner) async {
    documents.remove(owner);
    images.removeWhere((key, value) => key.$1 == owner);
  }
}
