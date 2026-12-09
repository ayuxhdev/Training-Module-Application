import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app_localizations.dart';
import 'language_controller.dart';

class LanguageSettings extends ConsumerWidget {
  const LanguageSettings({super.key, this.compact = false});

  final bool compact;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(languageControllerProvider);
    final controller = ref.read(languageControllerProvider.notifier);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DropdownButtonFormField<String>(
          key: ValueKey(state.language),
          initialValue: state.language,
          isExpanded: true,
          decoration: InputDecoration(
            labelText: context.tr('Language'),
            prefixIcon: const Icon(Icons.language),
            helperMaxLines: 4,
            helperText: compact
                ? null
                : context.tr(
                    'Changes the app language. Active exams keep their original language.',
                  ),
          ),
          items: const [
            DropdownMenuItem(value: 'en', child: Text('English')),
            DropdownMenuItem(value: 'hi', child: Text('हिन्दी')),
          ],
          onChanged: state.loading
              ? null
              : (choice) {
                  if (choice != null && choice != state.language) {
                    controller.select(choice);
                  }
                },
        ),
        if (state.loading)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: LinearProgressIndicator(
              semanticsLabel: context.tr('Saving preference'),
            ),
          ),
        if (!compact && state.failure != null) ...[
          const SizedBox(height: 8),
          Text(
            state.failure == LanguageFailure.load
                ? context.tr('Could not load your language preference.')
                : context.tr('Could not save your language preference.'),
          ),
          if (state.failure == LanguageFailure.load)
            Align(
              alignment: AlignmentDirectional.centerStart,
              child: TextButton(
                onPressed: controller.retry,
                child: Text(context.tr('Retry')),
              ),
            ),
        ],
      ],
    );
  }
}
