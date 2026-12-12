import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/exam_review_repository.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

String _reviewError(Object error) => switch (error is ApiError
    ? error.statusCode
    : null) {
  400 => 'The server rejected the grades. Check the marks and remarks, then try again.',
  403 => 'You no longer have permission to review this examination.',
  404 => 'This examination is no longer available to you.',
  409 =>
    'This examination changed. Reload the recorded result before continuing.',
  _ => 'Could not load or save the examination review. Try again.',
};

Widget _reviewErrorView(Object error, VoidCallback retry) => Center(
  child: Padding(
    padding: AppSpacing.pagePadding,
    child: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        LocalizedText(_reviewError(error)),
        TextButton(onPressed: retry, child: const LocalizedText('Retry')),
      ],
    ),
  ),
);

String _status(ExamReviewSummary summary) => switch (summary.status) {
  'PENDING_REVIEW' => 'Pending review',
  'EXPIRED' => 'Expired',
  'SUBMITTED' => 'Recorded',
  _ => 'Examination review',
};

String _outcome(ExamReviewSummary summary) => switch (summary.passed) {
  true => 'Passed',
  false => 'Failed',
  null => 'Outcome pending',
};

class ExamReviewQueueScreen extends ConsumerStatefulWidget {
  const ExamReviewQueueScreen({super.key});

  @override
  ConsumerState<ExamReviewQueueScreen> createState() =>
      _ExamReviewQueueScreenState();
}

class _ExamReviewQueueScreenState extends ConsumerState<ExamReviewQueueScreen> {
  bool _recorded = false;
  int _page = 1;

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated || !canReviewExaminations(auth.identity)) {
      return const SizedBox.shrink();
    }
    final provider = examReviewQueueProvider((
      recorded: _recorded,
      page: _page,
    ));
    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Examination reviews')),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(AppSpacing.sm),
            child: SegmentedButton<bool>(
              segments: const [
                ButtonSegment(
                  value: false,
                  label: LocalizedText('Pending review'),
                ),
                ButtonSegment(
                  value: true,
                  label: LocalizedText('Recorded reviews'),
                ),
              ],
              selected: {_recorded},
              onSelectionChanged: (selection) => setState(() {
                _recorded = selection.single;
                _page = 1;
              }),
            ),
          ),
          Expanded(
            child: ref
                .watch(provider)
                .when(
                  skipLoadingOnRefresh: false,
                  loading: () => const LoadingView(
                    message: 'Loading examination reviews…',
                  ),
                  error: (error, _) =>
                      _reviewErrorView(error, () => ref.invalidate(provider)),
                  data: (page) => RefreshIndicator(
                    onRefresh: () async {
                      await ref
                          .refresh(provider.future)
                          .then<void>(
                            (_) {},
                            onError: (Object _, StackTrace _) {},
                          );
                    },
                    child: ListView(
                      physics: const AlwaysScrollableScrollPhysics(),
                      padding: AppSpacing.pagePadding,
                      children: [
                        if (page.items.isEmpty)
                          LocalizedText(
                            _recorded
                                ? 'No recorded reviews.'
                                : 'No examinations are waiting for review.',
                          ),
                        for (final item in page.items)
                          Card(
                            child: ListTile(
                              title: Text(item.employee),
                              subtitle: Text(
                                [
                                  item.employeeCode,
                                  item.training,
                                  context.tr('Attempt {number}', {
                                    'number': context.number(
                                      item.attemptNumber,
                                    ),
                                  }),
                                  context.tr(_status(item)),
                                  if (_recorded) context.tr(_outcome(item)),
                                ].join(' · '),
                              ),
                              trailing: const Icon(Icons.chevron_right),
                              onTap: () async {
                                await context.push(
                                  '/workspace/exam-reviews/${item.id}',
                                );
                                if (mounted) {
                                  ref.invalidate(examReviewQueueProvider);
                                }
                              },
                            ),
                          ),
                        if (_page > 1 || page.hasNext)
                          Wrap(
                            spacing: AppSpacing.sm,
                            children: [
                              OutlinedButton(
                                onPressed: _page > 1
                                    ? () => setState(() => _page--)
                                    : null,
                                child: const LocalizedText('Previous'),
                              ),
                              OutlinedButton(
                                onPressed: page.hasNext
                                    ? () => setState(() => _page++)
                                    : null,
                                child: const LocalizedText('Next'),
                              ),
                            ],
                          ),
                      ],
                    ),
                  ),
                ),
          ),
        ],
      ),
    );
  }
}

class ExamReviewScreen extends ConsumerWidget {
  const ExamReviewScreen({required this.attemptId, super.key});
  final int attemptId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated || !canReviewExaminations(auth.identity)) {
      return const SizedBox.shrink();
    }
    final provider = examReviewDetailProvider(attemptId);
    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Examination review')),
      body: attemptId <= 0
          ? const Center(
              child: LocalizedText(
                'This examination is no longer available to you.',
              ),
            )
          : ref
                .watch(provider)
                .when(
                  skipLoadingOnRefresh: false,
                  loading: () => const LoadingView(
                    message: 'Loading examination reviews…',
                  ),
                  error: (error, _) =>
                      _reviewErrorView(error, () => ref.invalidate(provider)),
                  data: (detail) => _ReviewForm(
                    key: ValueKey((auth.identity, detail)),
                    detail: detail,
                    reload: () => ref.invalidate(provider),
                  ),
                ),
    );
  }
}

class _ReviewForm extends ConsumerStatefulWidget {
  const _ReviewForm({required this.detail, required this.reload, super.key});
  final ExamReviewDetail detail;
  final VoidCallback reload;

  @override
  ConsumerState<_ReviewForm> createState() => _ReviewFormState();
}

class _ReviewFormState extends ConsumerState<_ReviewForm> {
  final _form = GlobalKey<FormState>();
  final _marks = <int, TextEditingController>{};
  final _remarks = <int, TextEditingController>{};
  final _cancel = CancelToken();
  late ExamReviewDetail _detail = widget.detail;
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    if (_detail.summary.canFinalize) {
      for (final answer in _detail.answers.where((row) => row.isDescriptive)) {
        _marks[answer.id] = TextEditingController(
          text: answer.response.isEmpty ? '0' : '',
        );
        _remarks[answer.id] = TextEditingController();
      }
    }
  }

  @override
  void dispose() {
    _cancel.cancel();
    for (final controller in [..._marks.values, ..._remarks.values]) {
      controller.dispose();
    }
    super.dispose();
  }

  String _decimal(String value) => String.fromCharCodes(
    value.trim().runes.map(
      (code) => code >= 0x966 && code <= 0x96f ? code - 0x966 + 0x30 : code,
    ),
  );

  String? _validateMarks(String? input, ExamReviewAnswer answer) {
    final text = _decimal(input ?? '');
    final marks = num.tryParse(text);
    final maximum = num.tryParse(answer.maximum ?? '');
    if (!RegExp(r'^\d{1,6}(\.\d{1,2})?$').hasMatch(text) ||
        maximum == null ||
        marks == null ||
        marks > maximum) {
      return context.tr(
        'Enter marks from 0 to {maximum}, with up to two decimal places.',
        {'maximum': answer.maximum ?? ''},
      );
    }
    if (answer.response.isEmpty && marks != 0) {
      return context.tr('Use zero marks for an unanswered response.');
    }
    return null;
  }

  Future<void> _finalize() async {
    if (_busy ||
        !_detail.summary.canFinalize ||
        !_form.currentState!.validate()) {
      return;
    }
    final repository = ref.read(examReviewRepositoryProvider);
    final owner = ref.read(authControllerProvider);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const LocalizedText('Finalize examination review?'),
          content: const LocalizedText(
            'Finalized marks and remarks cannot be edited.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const LocalizedText('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const LocalizedText('Confirm finalization'),
            ),
          ],
        ),
      );
      if (!mounted ||
          confirmed != true ||
          !identical(ref.read(authControllerProvider), owner)) {
        return;
      }
      final updated = await repository.finalize(_detail.summary.id, [
        for (final answer in _detail.answers.where((row) => row.isDescriptive))
          ExamReviewGrade(
            answer.id,
            _decimal(_marks[answer.id]!.text),
            _remarks[answer.id]!.text,
          ),
      ], cancelToken: _cancel);
      if (!mounted || !identical(ref.read(authControllerProvider), owner)) {
        return;
      }
      setState(() => _detail = updated);
      ref.invalidate(examReviewQueueProvider);
    } catch (error) {
      if (mounted && identical(ref.read(authControllerProvider), owner)) {
        setState(() => _error = error);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final error = _error;
    final statusCode = error is ApiError ? error.statusCode : null;
    if (error != null &&
        (statusCode == 403 || statusCode == 404 || statusCode == 409)) {
      return _reviewErrorView(error, widget.reload);
    }
    final summary = _detail.summary;
    return Form(
      key: _form,
      child: ListView(
        padding: AppSpacing.pagePadding,
        children: [
          Text(
            summary.employee,
            style: Theme.of(context).textTheme.headlineSmall,
          ),
          Text(summary.employeeCode),
          Text(summary.training),
          Text(summary.assessment),
          Text(
            context.tr('Training version {number}', {
              'number': context.number(summary.version),
            }),
          ),
          Text(
            context.tr('Attempt {number}', {
              'number': context.number(summary.attemptNumber),
            }),
          ),
          Text(
            MaterialLocalizations.of(context)
                .formatMediumDate(summary.submittedAt.toLocal()),
          ),
          LocalizedText(_status(summary)),
          LocalizedText(_outcome(summary)),
          if (summary.score != null)
            Text(
              context.tr('Final score: {marks} / {maximum}', {
                'marks': summary.score!,
                'maximum': summary.maximum,
              }),
            ),
          for (final answer in _detail.answers)
            _answer(answer, summary.canFinalize),
          if (error != null)
            Semantics(
              liveRegion: true,
              child: LocalizedText(_reviewError(error)),
            ),
          if (summary.canFinalize)
            FilledButton(
              onPressed: _busy ? null : _finalize,
              child: LocalizedText(
                _busy ? 'Finalizing review…' : 'Finalize review',
              ),
            ),
        ],
      ),
    );
  }

  Widget _answer(ExamReviewAnswer answer, bool canFinalize) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            LocalizedText(
              answer.isDescriptive
                  ? 'Descriptive response'
                  : answer.isBehavioral
                  ? 'Behavioral response (not scored)'
                  : 'Objective result',
            ),
            Text('${context.number(answer.position)}. ${answer.prompt}'),
            if (answer.isDescriptive || answer.isBehavioral)
              if (answer.response.isEmpty)
                const LocalizedText('No response submitted.')
              else
                Text(answer.response),
            if (!answer.isDescriptive && !answer.isBehavioral) ...[
              if (answer.options.isEmpty)
                const LocalizedText('No response submitted.')
              else
                Text(answer.options.join(' · ')),
              LocalizedText(answer.correct == true ? 'Correct' : 'Incorrect'),
            ],
            if (answer.criteria case final criteria?) ...[
              const LocalizedText('Evaluation criteria'),
              Text(criteria),
            ],
            if (answer.maximum case final maximum?)
              Text(
                context.tr('Maximum points: {maximum}', {'maximum': maximum}),
              ),
            if (answer.minimum case final minimum?)
              Text(
                context.tr('Minimum passing points: {minimum}', {
                  'minimum': minimum,
                }),
              ),
            if (answer.marks case final marks?)
              Text(context.tr('Marks awarded: {marks}', {'marks': marks})),
            if (answer.isDescriptive && canFinalize) ...[
              TextFormField(
                key: ValueKey('review-marks-${answer.id}'),
                controller: _marks[answer.id],
                enabled: !_busy && answer.response.isNotEmpty,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                decoration: InputDecoration(
                  labelText: context.tr('Evaluator marks'),
                ),
                validator: (value) => _validateMarks(value, answer),
              ),
              TextFormField(
                controller: _remarks[answer.id],
                enabled: !_busy,
                maxLength: 4000,
                maxLines: 2,
                decoration: InputDecoration(
                  labelText: context.tr('Evaluator remarks (optional)'),
                ),
                validator: (value) => (value?.runes.length ?? 0) > 4000
                    ? context.tr('Remarks must be at most 4000 characters.')
                    : null,
              ),
            ] else if (answer.remarks case final remarks?
                when remarks.isNotEmpty) ...[
              const LocalizedText('Evaluator remarks'),
              Text(remarks),
            ],
          ],
        ),
      ),
    );
  }
}
