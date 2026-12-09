import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:frs_teacher_app/presentation/screens/demo_visualizer_screen.dart';

void main() {
  testWidgets('DemoVisualizerScreen renders empty state and action buttons', (tester) async {
    await tester.pumpWidget(
      const ProviderScope(
        child: MaterialApp(
          home: DemoVisualizerScreen(),
        ),
      ),
    );

    // Initial render
    expect(find.text('Face Visualizer'), findsOneWidget);
    expect(find.text('Ground-Truth Face Visualizer'), findsOneWidget);
    expect(find.text('Take Photo'), findsOneWidget);
    expect(find.text('Pick Gallery'), findsOneWidget);
    expect(find.byIcon(Icons.tune), findsOneWidget);
  });

  testWidgets('Model picker and calibration bottom sheets fit compact screens without overflow', (tester) async {
    tester.view.physicalSize = const Size(360, 720);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      const ProviderScope(
        child: MaterialApp(
          home: DemoVisualizerScreen(),
        ),
      ),
    );

    await tester.tap(find.text('Face Visualizer'));
    await tester.pumpAndSettle();
    expect(find.text('Select Recognition Model'), findsOneWidget);
    expect(tester.takeException(), isNull);

    await tester.tap(find.byIcon(Icons.close));
    await tester.pumpAndSettle();

    await tester.tap(find.byIcon(Icons.tune));
    await tester.pumpAndSettle();
    expect(find.text('Calibration & Inference Parameters'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
