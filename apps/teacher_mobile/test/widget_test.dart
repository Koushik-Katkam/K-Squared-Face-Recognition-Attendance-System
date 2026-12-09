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
  testWidgets('App launches to unified Faculty & Student login screen', (WidgetTester tester) async {
    await tester.pumpWidget(const ProviderScope(child: FrsTeacherApp()));

    expect(find.text('K² Attendance'), findsOneWidget);
    expect(find.text('Faculty & Staff'), findsOneWidget);
    expect(find.text('Student'), findsOneWidget);
    expect(find.text('Continue with Google'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('toggle_manual_login')));
    await tester.pump();
    expect(find.text('Send Verification Code'), findsOneWidget);
  });

  testWidgets('Student login tab toggles Student Registration with roll number', (WidgetTester tester) async {
    await tester.pumpWidget(const ProviderScope(child: FrsTeacherApp()));

    await tester.tap(find.text('Student'));
    await tester.pump();
    expect(find.text('Student Sign In'), findsOneWidget);
    expect(find.text('Continue with Google'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('toggle_manual_login')));
    await tester.pump();
    await tester.tap(find.text('New student? Register'));
    await tester.pump();
    expect(find.text('Email Registration'), findsOneWidget);
    expect(find.text('Create Account'), findsOneWidget);
  });

  testWidgets('FACULTY routes to Faculty Workspace', (WidgetTester tester) async {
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

    expect(find.text('Faculty Workspace'), findsOneWidget);
  });

  testWidgets('STUDENT, ADMIN, SUPER_ADMIN, DEVELOPER route to distinct mobile portals', (WidgetTester tester) async {
    for (final spec in [
      ('STUDENT', 'stu@kucet.ac.in', 'Student Portal'),
      ('ADMIN', 'hod@kucet.ac.in', 'Department Admin'),
      ('SUPER_ADMIN', 'principal@kucet.ac.in', 'Campus Administration'),
      ('DEVELOPER', 'dev@kucet.ac.in', 'System Diagnostics'),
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
