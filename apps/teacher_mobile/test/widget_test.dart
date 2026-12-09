import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:frs_teacher_app/main.dart';
import 'package:frs_teacher_app/core/network/offline_sync_journal.dart';
import 'package:frs_teacher_app/logic/auth_provider.dart';
import 'package:frs_teacher_app/logic/session_provider.dart';

class _RoleMockAuthNotifier extends AuthNotifier {
  final String roleName;
  final String mail;
  _RoleMockAuthNotifier(this.roleName, this.mail);

  @override
  AuthState build() {
    return AuthState(
      isAuthenticated: true,
      email: mail,
      role: roleName,
      userId: 'U-$roleName-001',
    );
  }
}

void main() {
  testWidgets('App launches to Clerk & Firebase Student unified mobile login screen', (WidgetTester tester) async {
    await tester.pumpWidget(const ProviderScope(child: FrsTeacherApp()));

    expect(find.text('K² FRS Mobile Portal'), findsOneWidget);
    expect(find.text('Staff / Dev (Clerk)'), findsOneWidget);
    expect(find.text('Student (Firebase)'), findsOneWidget);
    expect(find.text('Continue with Clerk'), findsOneWidget);
  });

  testWidgets('Student Firebase login tab toggles Student Sign Up with roll number', (WidgetTester tester) async {
    await tester.pumpWidget(const ProviderScope(child: FrsTeacherApp()));

    await tester.tap(find.text('Student (Firebase)'));
    await tester.pump();
    expect(find.text('Student Firebase Sign In'), findsOneWidget);

    await tester.tap(find.text('First time? Sign Up'));
    await tester.pump();
    expect(find.text('Student Firebase Sign Up'), findsOneWidget);
    expect(find.text('Create Student Firebase Account'), findsOneWidget);
  });

  testWidgets('FACULTY routes to KUCET Faculty Portal', (WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authProvider.overrideWith(() => _RoleMockAuthNotifier('FACULTY', 'faculty.cse@kucet.ac.in')),
          offlineSyncJournalProvider.overrideWith((ref) => OfflineSyncJournal()),
          assignedOfferingsProvider.overrideWith((ref) async => [
            {
              'offeringId': 'OFF-001',
              'subjectCode': 'CS401',
              'subjectName': 'Cloud Computing',
              'cohort': 'IV/IV CSE Sec A',
              'term': 'VII Sem',
              'enrolledCount': 66,
            }
          ]),
        ],
        child: const FrsTeacherApp(),
      ),
    );

    expect(find.text('KUCET Faculty Portal'), findsOneWidget);
  });

  testWidgets('STUDENT, ADMIN, SUPER_ADMIN, DEVELOPER route to distinct mobile portals', (WidgetTester tester) async {
    for (final spec in [
      ('STUDENT', 'stu@kucet.ac.in', 'KUCET Student Portal'),
      ('ADMIN', 'hod@kucet.ac.in', 'KUCET Dept Admin Portal'),
      ('SUPER_ADMIN', 'principal@kucet.ac.in', 'K² Super Admin Console'),
      ('DEVELOPER', 'dev@kucet.ac.in', 'K² Developer Console'),
    ]) {
      await tester.pumpWidget(
        ProviderScope(
          key: ValueKey(spec.$1),
          overrides: [
            authProvider.overrideWith(() => _RoleMockAuthNotifier(spec.$1, spec.$2)),
          ],
          child: const FrsTeacherApp(),
        ),
      );
      expect(find.text(spec.$3), findsOneWidget);
    }
  });
}
