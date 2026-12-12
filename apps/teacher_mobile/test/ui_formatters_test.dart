import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frs_teacher_app/presentation/widgets/ui_formatters.dart';

void main() {
  test('UpperCaseTextInputFormatter enforces uppercase on t/l roll characters', () {
    final formatter = UpperCaseTextInputFormatter();
    const oldVal = TextEditingValue(text: '24567');
    final res = formatter.formatEditUpdate(
      oldVal,
      const TextEditingValue(
        text: '24567t0906l',
        selection: TextSelection.collapsed(offset: 11),
      ),
    );
    expect(res.text, '24567T0906L');
    expect(res.selection.baseOffset, 11);
  });

  test('UpperCaseTextInputFormatter defers active IME composing and preserves non-ASCII caret offsets', () {
    final formatter = UpperCaseTextInputFormatter();
    const composingInput = TextEditingValue(
      text: 'cs',
      selection: TextSelection.collapsed(offset: 2),
      composing: TextRange(start: 0, end: 2),
    );
    expect(formatter.formatEditUpdate(TextEditingValue.empty, composingInput), composingInput);

    const germanCommitted = TextEditingValue(
      text: 'aßb',
      selection: TextSelection.collapsed(offset: 2),
    );
    final res = formatter.formatEditUpdate(TextEditingValue.empty, germanCommitted);
    expect(res.text, 'AßB');
    expect(res.selection.baseOffset, 2);
  });
}
