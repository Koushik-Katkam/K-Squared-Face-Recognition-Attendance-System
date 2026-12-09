import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/core/database/local_database_service.dart';
import 'package:frs_teacher_app/presentation/screens/login_screen.dart';
import 'package:frs_teacher_app/presentation/widgets/full_screen_image_viewer.dart';

void main() {
  testWidgets('LoginScreen leads with 1-tap Google Sign-In and hides manual email under secondary toggle', (tester) async {
    await tester.pumpWidget(
      const ProviderScope(
        child: MaterialApp(home: LoginScreen()),
      ),
    );

    expect(find.text('Continue with Google'), findsOneWidget);
    expect(find.text('Use email instead'), findsOneWidget);
    expect(find.text('Institutional Email'), findsNothing);

    await tester.tap(find.byKey(const ValueKey('toggle_manual_login')));
    await tester.pumpAndSettle();
    expect(find.text('Institutional Email'), findsOneWidget);
    expect(find.text('Hide email sign-in'), findsOneWidget);
  });

  testWidgets('FullScreenImageViewer renders dynamic photo bytes and optional action controls', (tester) async {
    bool replaced = false;
    bool deleted = false;
    final tinyPng = Uint8List.fromList([
      137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 1, 0, 0, 0, 1, 8, 6, 0, 0, 0, 31, 21,
      196, 137, 0, 0, 0, 10, 73, 68, 65, 84, 120, 156, 99, 0, 1, 0, 0, 5, 0, 1, 13, 10, 45, 180, 0, 0, 0, 0, 73, 69,
      78, 68, 174, 66, 96, 130,
    ]);

    await tester.pumpWidget(
      MaterialApp(
        home: FullScreenImageViewer(
          title: 'Koushik Katkam',
          subtitle: '24567T3019 · Saved on Phone',
          imageBytes: tinyPng,
          onReplace: () => replaced = true,
          onDelete: () => deleted = true,
        ),
      ),
    );

    expect(find.text('Koushik Katkam'), findsOneWidget);
    expect(find.text('24567T3019 · Saved on Phone'), findsOneWidget);
    expect(find.byType(InteractiveViewer), findsOneWidget);
    expect(find.text('Replace Photo'), findsOneWidget);
    expect(find.text('Remove Photo'), findsOneWidget);

    await tester.tap(find.text('Replace Photo'));
    expect(replaced, isTrue);
    expect(deleted, isFalse);
  });

  test('LocalDatabaseService deduplication planner detects duplicate roll numbers and near-duplicate poses', () {
    final plan = LocalDatabaseService.planLocalDatabaseDeduplication(
      standaloneRows: [
        {
          'student_id': 'pg_24567T3019',
          'roll_number': '24567T3019',
          'portrait_base64': 'abc123',
          'created_at': '2026-12-01T10:00:00Z',
        },
        {
          'student_id': 'local_dup_1',
          'roll_number': ' 24567t3019 ',
          'portrait_base64': null,
          'created_at': '2026-12-02T10:00:00Z',
        },
      ],
      templateRows: [
        {
          'template_id': 't1',
          'student_id': 'pg_24567T3019',
          'namespace': 'arcface_512d_v1',
          'vector_json': '[1.0, 0.0, 0.0]',
        },
        {
          'template_id': 't2',
          'student_id': 'pg_24567T3019',
          'namespace': 'arcface_512d_v1',
          'vector_json': '[0.9999, 0.01, 0.0]',
        },
        {
          'template_id': 't3',
          'student_id': 'pg_24567T3019',
          'namespace': 'arcface_512d_v1',
          'vector_json': '[0.0, 1.0, 0.0]',
        },
      ],
      packRows: [
        {'pack_id': 'p1', 'student_id': 's1', 'roll_number': '24567T0001'},
        {'pack_id': 'p1', 'student_id': 's2', 'roll_number': ' 24567t0001 '},
      ],
    );

    expect(plan.duplicatePairs.length, equals(1));
    expect(plan.duplicatePairs.first.keepId, equals('pg_24567T3019'));
    expect(plan.duplicatePairs.first.dropId, equals('local_dup_1'));
    expect(plan.duplicateTemplateIds, equals(['t2']));
    expect(plan.duplicatePackRows.length, equals(1));
  });
}
