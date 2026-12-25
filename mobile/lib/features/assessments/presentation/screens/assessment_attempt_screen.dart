import 'dart:async';

import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/cinematic_notice.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/features/assessments/presentation/widgets/assessment_choice.dart';
import 'package:training_app/features/assessments/presentation/widgets/assessment_deadline.dart';
import 'package:training_app/core/presentation/components/error_view.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/core/presentation/formatters/date_labels.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/learning/presentation/widgets/learner_navigation.dart';

import 'assessment_overview_screen.dart';

class AssessmentAttemptScreen extends ConsumerStatefulWidget {
  final AssessmentTarget target;
  final int? attemptId;
  const AssessmentAttemptScreen({
    super.key,
    required this.target,
    this.attemptId,
  });

  @override
  ConsumerState<AssessmentAttemptScreen> createState() =>
      _AssessmentAttemptScreenState();
}

class _AssessmentAttemptScreenState
    extends ConsumerState<AssessmentAttemptScreen>
    with WidgetsBindingObserver {
  int _questionIndex = 0;
  bool _confirming = false;
  AssessmentAttempt? _checkedDeadlineFor;
  final _scroll = ScrollController(keepScrollOffset: false);

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _scroll.dispose();
    super.dispose();
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    Future.microtask(() {
      if (!mounted) return;
      final controller = ref.read(
        assessmentAttemptProvider(widget.target).notifier,
      );
      if (widget.attemptId case final id?) {
        controller.loadAttempt(id);
      } else {
        controller.startOrResume();
      }
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed || !mounted) return;
    unawaited(
      ref
          .read(assessmentAttemptProvider(widget.target).notifier)
          .synchronizeExam(),
    );
  }

  Future<void> _submit(AssessmentState snapshot) async {
    final revised = snapshot.attempt?.summary.revisedExam == true;
    if (_confirming ||
        (revised ? !snapshot.canSubmitSavedExam : !snapshot.canSubmit)) {
      return;
    }
    setState(() => _confirming = true);
    final provider = assessmentAttemptProvider(widget.target);
    final unanswered = snapshot.attempt!.questions
        .where((q) => !snapshot.isAnswered(q))
        .length;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        scrollable: true,
        icon: Icon(
          Icons.fact_check_outlined,
          color: Theme.of(context).colorScheme.primary,
        ),
        backgroundColor: Theme.of(context).colorScheme.surfaceContainerLow,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
        title: const LocalizedText('Submit assessment?'),
        content: Text(
          unanswered == 0
              ? context.tr(
                  'Your answers will be scored by the server. Submitted answers cannot be changed.',
                )
              : context.tr(
                  '{count} unanswered questions. Unanswered questions receive no credit. Submit anyway?',
                  {'count': context.number(unanswered)},
                ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const LocalizedText('Keep working'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const LocalizedText('Confirm submission'),
          ),
        ],
      ),
    );
    if (!mounted) return;
    setState(() => _confirming = false);
    // A dialog must not submit a different account's or refreshed attempt.
    if (confirmed == true && identical(ref.read(provider), snapshot)) {
      await ref.read(provider.notifier).submit();
    }
  }

  @override
  Widget build(BuildContext context) {
    final provider = assessmentAttemptProvider(widget.target);
    final state = ref.watch(provider);
    ref.listen(provider, (previous, next) {
      if (previous?.attempt?.summary.id != next.attempt?.summary.id) {
        _questionIndex = 0;
      }
      if ((next.error != null && !identical(previous?.error, next.error)) ||
          (next.attempt?.summary.isClosed == true &&
              previous?.attempt?.summary.isClosed != true)) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted &&
              _scroll.hasClients &&
              identical(ref.read(provider), next)) {
            _scroll.jumpTo(0);
          }
        });
      }
    });
    final controller = ref.read(provider.notifier);
    final attempt = state.attempt;
    final busy = const {
      AssessmentPhase.loading,
      AssessmentPhase.starting,
      AssessmentPhase.submitting,
      AssessmentPhase.reconciling,
    }.contains(state.phase);
    return PopScope(
      canPop: !busy && !_confirming,
      child: Scaffold(
        appBar: AppBar(
          title: LocalizedText(
            attempt?.summary.isClosed == true
                ? 'Assessment result'
                : 'Assessment',
          ),
        ),
        body: busy
            ? LoadingView(
                message: state.phase == AssessmentPhase.submitting
                    ? context.tr('Submitting your assessment…')
                    : state.phase == AssessmentPhase.reconciling
                    ? context.tr('Checking submission with the server…')
                    : context.tr('Loading assessment…'),
              )
            : state.error != null &&
                  [401, 403].contains(state.error!.statusCode)
            ? ApiErrorView(error: state.error!)
            : attempt == null
            ? SingleChildScrollView(
                child: ErrorView(
                  title: context.tr('Assessment unavailable'),
                  message: context.tr(
                    state.error?.message ?? 'Assessment unavailable. Return to training to check eligibility.',
                  ),
                  onRetry: state.phase == AssessmentPhase.unavailable
                      ? null
                      : controller.retry,
                ),
              )
            : ListView(
                controller: _scroll,
                padding: const EdgeInsets.all(16),
                children: [
                  if (state.error != null) ...[
                    Semantics(
                      liveRegion: true,
                      child: CinematicNotice(
                        message: context.tr(state.error!.message),
                        isError: true,
                        icon: Icons.error_outline_rounded,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            if (state.phase == AssessmentPhase.uncertain)
                              const LocalizedText(
                                'Submission is not confirmed. Check its status before trying again.',
                              ),
                            OutlinedButton(
                              onPressed: controller.retry,
                              child: LocalizedText(
                                switch (state.examSaveStatus) {
                                  ExamSaveStatus.unsaved =>
                                    'Retry saving answers',
                                  ExamSaveStatus.conflict =>
                                    'Reload saved answers',
                                  _ => 'Check attempt status',
                                },
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 16),
                  ],
                  if (attempt.summary.isClosed)
                    _result(context, attempt)
                  else if (attempt.questions.isEmpty)
                    CinematicNotice(
                      message: context.tr(
                        'No questions are available. Return to training and reload the assessment.',
                      ),
                    )
                  else
                    _questions(context, state),
                  const SizedBox(height: 16),
                  OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size.fromHeight(48),
                    ),
                    onPressed: () => context.go(
                      '/learning/assignments/${widget.target.assignmentId}',
                    ),
                    icon: const Icon(Icons.arrow_back),
                    label: const LocalizedText('Back to training'),
                  ),
                ],
              ),
      ),
    );
  }

  Widget _questions(BuildContext context, AssessmentState state) {
    final attempt = state.attempt!;
    final questions = [...attempt.questions]
      ..sort((a, b) => a.position.compareTo(b.position));
    final index = _questionIndex.clamp(0, questions.length - 1);
    final question = questions[index];
    final options = [...question.options]
      ..sort((a, b) => a.position.compareTo(b.position));
    final answered = questions.where(state.isAnswered).length;
    final revised = attempt.summary.revisedExam;
    final canEdit =
        (revised ? state.canEditExam : state.canSubmit) && !_confirming;
    final canSubmit =
        (revised ? state.canSubmitSavedExam : state.canSubmit) && !_confirming;
    final written =
        question.type == AssessmentQuestionType.behavioral ||
        question.type == AssessmentQuestionType.descriptive;
    final controller = ref.read(
      assessmentAttemptProvider(widget.target).notifier,
    );
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          context.tr('Attempt {number}', {
            'number': context.number(attempt.summary.attemptNumber),
          }),
          style: theme.textTheme.titleLarge?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        if (attempt.summary.revisedExam) ...[
          Text(
            context.tr('Exam language: {language}', {
              'language': context.tr(
                attempt.contentLanguage == 'hi' ? 'Hindi' : 'English',
              ),
            }),
          ),
          if (attempt.contentLanguage !=
              AppLocalizations.of(context).locale.languageCode)
            const LocalizedText(
              'The language was fixed when this exam started.',
            ),
          if (attempt.instructions.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(attempt.instructions),
          ],
        ],
        if (attempt.summary.deadlineAt != null)
          AssessmentDeadline(
            key: ValueKey(attempt.summary.id),
            summary: attempt.summary,
            now: revised ? attempt.estimatedServerNow : null,
            onDeadline: revised
                ? () {
                    // A failed lookup leaves the same time sample in state.
                    // Retry is explicit in that case so a reconnect cannot loop.
                    if (identical(_checkedDeadlineFor, attempt)) return;
                    _checkedDeadlineFor = attempt;
                    unawaited(controller.synchronizeExam(atDeadline: true));
                  }
                : null,
          ),
        const SizedBox(height: 16),
        Text(
          context.tr('{answered} of {total} answered', {
            'answered': context.number(answered),
            'total': context.number(questions.length),
          }),
          style: theme.textTheme.labelLarge?.copyWith(
            color: colors.primary,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 8),
        LinearProgressIndicator(
          value: answered / questions.length,
          semanticsLabel: context.tr('Questions answered'),
        ),
        const SizedBox(height: 16),
        CustomCard(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Wrap(
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 8,
                runSpacing: 4,
                children: [
                  Text(
                    context.tr('Question {number} of {total}', {
                      'number': context.number(index + 1),
                      'total': context.number(questions.length),
                    }),
                    style: theme.textTheme.labelLarge?.copyWith(
                      color: colors.primary,
                      letterSpacing: .5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  if (question.points.isNotEmpty)
                    Text(
                      context.tr('Points: {points}', {
                        'points': question.points,
                      }),
                      style: theme.textTheme.labelMedium?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 12),
              Semantics(
                header: true,
                child: Text(
                  question.prompt,
                  style: theme.textTheme.titleLarge?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(height: 16),
              if (written)
                _WrittenExamAnswer(
                  key: ValueKey((attempt.summary.id, question.id)),
                  value: state.examAnswers[question.id] as String? ?? '',
                  enabled: canEdit,
                  onChanged: (value) =>
                      controller.editExamAnswer(question.id, value),
                )
              else
                for (final option in options)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child:
                        question.type == AssessmentQuestionType.multipleChoice
                        ? CheckboxListTile(
                            title: Text(option.text),
                            value:
                                (state.examAnswers[question.id] as List<int>? ??
                                        const [])
                                    .contains(option.id),
                            controlAffinity: ListTileControlAffinity.leading,
                            contentPadding: EdgeInsets.zero,
                            onChanged: canEdit
                                ? (selected) {
                                    final picked = {
                                      ...state.examAnswers[question.id]
                                              as List<int>? ??
                                          <int>[],
                                    };
                                    if (selected == true) {
                                      picked.add(option.id);
                                    } else {
                                      picked.remove(option.id);
                                    }
                                    controller.editExamAnswer(
                                      question.id,
                                      picked.toList(),
                                    );
                                  }
                                : null,
                          )
                        : AssessmentChoice(
                            text: option.text,
                            selected:
                                (revised
                                    ? state.examAnswers
                                    : state.selectedAnswers)[question.id] ==
                                option.id,
                            onPressed: canEdit
                                ? () => revised
                                      ? controller.editExamAnswer(
                                          question.id,
                                          option.id,
                                        )
                                      : controller.selectAnswer(
                                          question.id,
                                          option.id,
                                        )
                                : null,
                          ),
                  ),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: canEdit && state.isAnswered(question)
                      ? () => revised
                            ? controller.editExamAnswer(question.id, null)
                            : controller.selectAnswer(question.id, null)
                      : null,
                  icon: const Icon(Icons.clear, size: 16),
                  label: const LocalizedText('Clear answer'),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          spacing: 12,
          runSpacing: 8,
          children: [
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(120, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: index > 0
                  ? () => setState(() => _questionIndex = index - 1)
                  : null,
              icon: const Icon(Icons.chevron_left),
              label: const LocalizedText('Previous'),
            ),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(120, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: index < questions.length - 1
                  ? () => setState(() => _questionIndex = index + 1)
                  : null,
              icon: const Icon(Icons.chevron_right),
              label: const LocalizedText('Next'),
            ),
          ],
        ),
        const SizedBox(height: 16),
        if (revised)
          Semantics(
            liveRegion: true,
            child: CinematicNotice(
              message: switch (state.examSaveStatus) {
                ExamSaveStatus.saved => context.tr('Answers saved.'),
                ExamSaveStatus.scheduled ||
                ExamSaveStatus.saving => context.tr('Saving answers…'),
                ExamSaveStatus.unsaved => context.tr(
                  'Some changes are unsaved. Retry before leaving or submitting.',
                ),
                ExamSaveStatus.conflict => context.tr(
                  'Your unsaved edits cannot replace newer saved answers.',
                ),
              },
              icon: Icons.cloud_outlined,
            ),
          )
        else
          CinematicNotice(
            message: context.tr(
              'Answers are held on this screen only until submitted. Leaving may discard unsubmitted choices.',
            ),
            icon: Icons.edit_note_rounded,
          ),
        const SizedBox(height: 12),
        FilledButton.icon(
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
          onPressed: canSubmit ? () => _submit(state) : null,
          icon: const Icon(Icons.check),
          label: const LocalizedText('Submit assessment'),
        ),
      ],
    );
  }

  Widget _result(BuildContext context, AssessmentAttempt attempt) {
    final summary = attempt.summary;
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final overviewAsync = ref.watch(
      assessmentOverviewProvider(widget.target.assignmentId),
    );
    final detailAsync = ref.watch(
      assignmentDetailProvider(widget.target.assignmentId),
    );
    // Avoid showing stale pre-submission eligibility while fresh data reloads.
    final postQuizNav = buildPostQuizNavigation(
      detail: detailAsync.isLoading ? null : detailAsync.asData?.value,
      assessments: overviewAsync.isLoading ? null : overviewAsync.asData?.value,
      assessmentId: widget.target.assessmentId,
      summary: summary,
    );
    final selectedLanguage = AppLocalizations.of(context).locale.languageCode;
    final currentAssessment = postQuizNav?.currentAssessment;
    final missingHindiTranslation =
        currentAssessment != null &&
        currentAssessment.revisedExam &&
        !currentAssessment.availableContentLanguages.contains(selectedLanguage);
    final canResumeCurrent =
        currentAssessment != null &&
        currentAssessment.eligibility.canResume &&
        currentAssessment.ongoingAttemptId != null;
    final canRetryCurrent =
        currentAssessment != null &&
        !currentAssessment.passed &&
        currentAssessment.eligibility.canStart &&
        !missingHindiTranslation &&
        !canResumeCurrent;
    final assessmentBase =
        '/learning/assignments/${widget.target.assignmentId}/assessments/${widget.target.assessmentId}';
    final hasNextAction =
        postQuizNav?.nextQuiz != null ||
        postQuizNav?.nextModuleLesson != null ||
        postQuizNav?.finalAssessment != null;
    final retryIsPrimary =
        canRetryCurrent &&
        (currentAssessment.isRequired || !hasNextAction);
    final nextIsPrimary =
        hasNextAction &&
        !canResumeCurrent &&
        !retryIsPrimary &&
        (currentAssessment?.passed == true ||
            currentAssessment?.isRequired != true ||
            postQuizNav?.nextQuiz != null);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        CinematicHero(
          eyebrow: 'Assessment result',
          title: context.tr(attemptLabel(summary)),
          subtitle: context.tr(
            summary.status == AttemptStatus.pendingReview
                ? 'Your responses were recorded. The result will appear after manual evaluation.'
                : summary.finalizationReason == 'DEADLINE'
                ? 'The server graded the answers saved before the deadline.'
                : summary.passed == true
                ? 'Your result is confirmed. Take a moment to celebrate your progress.'
                : 'Check eligibility and attempt history before continuing.',
          ),
          icon: summary.passed == true
              ? Icons.verified_outlined
              : Icons.assignment_outlined,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Semantics(
                liveRegion: true,
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: colors.surfaceContainerLow,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: StatusBadge(
                      text: attemptLabel(summary),
                      status: summary.passed == true
                          ? BadgeStatus.success
                          : summary.status == AttemptStatus.submitted
                          ? BadgeStatus.error
                          : BadgeStatus.warning,
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 20),
              Text(
                context.tr('Attempt {number}', {
                  'number': context.number(summary.attemptNumber),
                }),
                style: theme.textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w600,
                ),
              ),
              if (summary.scorePoints != null)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  child: Text(
                    context.tr('Score: {score} / {maximum}', {
                      'score': summary.scorePoints!,
                      'maximum': summary.maximumPoints,
                    }),
                    style: theme.textTheme.titleLarge?.copyWith(
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                ),
              Text(
                summary.revisedExam
                    ? context.tr(
                        'Passing requires every objective answer to be correct and any required manual evaluation to pass.',
                      )
                    : context.tr('Passing score: {score}%', {
                        'score': summary.passPercentageSnapshot,
                      }),
              ),
              if (summary.submittedAt != null)
                Text(
                  context.tr('Submitted: {date}', {
                    'date': localDateLabel(
                      summary.submittedAt!,
                      context: context,
                    ),
                  }),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: colors.onSurfaceVariant,
                  ),
                ),
              if (postQuizNav?.attemptsExhausted == true) ...[
                const SizedBox(height: 12),
                CinematicNotice(
                  message: context.tr(
                    postQuizNav!.currentAssessment.isRequired &&
                            (postQuizNav.nextModuleLockedReason != null ||
                                postQuizNav.finalLockedReason != null)
                        ? 'The attempt limit has been reached. Contact your training coordinator.'
                        : 'The attempt limit has been reached.',
                  ),
                  icon: Icons.block_outlined,
                ),
              ],
              if (postQuizNav?.nextModuleLockedReason != null) ...[
                const SizedBox(height: 12),
                CinematicNotice(
                  message:
                      '${context.tr('Next step locked')}: ${context.tr(postQuizNav!.nextModuleLockedReason!)}',
                  icon: Icons.lock_outline,
                ),
              ] else if (postQuizNav?.finalLockedReason != null) ...[
                const SizedBox(height: 12),
                CinematicNotice(
                  message:
                      '${context.tr('Final assessment locked')}: ${context.tr(postQuizNav!.finalLockedReason!)}',
                  icon: Icons.lock_outline,
                ),
              ],
              const SizedBox(height: 16),
              Wrap(
                spacing: 12,
                runSpacing: 10,
                children: [
                  if (canResumeCurrent)
                    FilledButton.icon(
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: () => context.pushReplacement(
                        '$assessmentBase/attempts/${currentAssessment.ongoingAttemptId}',
                      ),
                      icon: const Icon(Icons.play_arrow),
                      label: const LocalizedText('Resume assessment'),
                    )
                  else if (canRetryCurrent && retryIsPrimary)
                    FilledButton.icon(
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: () =>
                          context.pushReplacement('$assessmentBase/attempt'),
                      icon: const Icon(Icons.replay),
                      label: const LocalizedText('Try again'),
                    ),
                  if (postQuizNav?.nextQuiz != null)
                    nextIsPrimary
                        ? FilledButton.icon(
                            style: FilledButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            onPressed: () => context.pushReplacement(
                              LearnerStepContext.assessmentRoute(
                                widget.target.assignmentId,
                                postQuizNav!.nextQuiz!,
                              ),
                            ),
                            icon: const Icon(Icons.quiz_outlined),
                            label: const LocalizedText('Take next quiz'),
                          )
                        : OutlinedButton.icon(
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            onPressed: () => context.pushReplacement(
                              LearnerStepContext.assessmentRoute(
                                widget.target.assignmentId,
                                postQuizNav!.nextQuiz!,
                              ),
                            ),
                            icon: const Icon(Icons.quiz_outlined),
                            label: const LocalizedText('Take next quiz'),
                          )
                  else if (postQuizNav?.nextModuleLesson != null)
                    nextIsPrimary
                        ? FilledButton.icon(
                            style: FilledButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            onPressed: () => context.go(
                              LearnerStepContext.lessonRoute(
                                widget.target.assignmentId,
                                postQuizNav!.nextModuleLesson!,
                              ),
                            ),
                            icon: const Icon(Icons.arrow_forward),
                            label: const LocalizedText(
                              'Continue to next module',
                            ),
                          )
                        : OutlinedButton.icon(
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            onPressed: () => context.go(
                              LearnerStepContext.lessonRoute(
                                widget.target.assignmentId,
                                postQuizNav!.nextModuleLesson!,
                              ),
                            ),
                            icon: const Icon(Icons.arrow_forward),
                            label: const LocalizedText(
                              'Continue to next module',
                            ),
                          )
                  else if (postQuizNav?.finalAssessment != null)
                    nextIsPrimary
                        ? FilledButton.icon(
                            style: FilledButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            onPressed: () => context.pushReplacement(
                              LearnerStepContext.assessmentRoute(
                                widget.target.assignmentId,
                                postQuizNav!.finalAssessment!,
                              ),
                            ),
                            icon: const Icon(Icons.assignment_outlined),
                            label: const LocalizedText('Take final assessment'),
                          )
                        : OutlinedButton.icon(
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            onPressed: () => context.pushReplacement(
                              LearnerStepContext.assessmentRoute(
                                widget.target.assignmentId,
                                postQuizNav!.finalAssessment!,
                              ),
                            ),
                            icon: const Icon(Icons.assignment_outlined),
                            label: const LocalizedText('Take final assessment'),
                          ),
                  if (canRetryCurrent && !retryIsPrimary)
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: () =>
                          context.pushReplacement('$assessmentBase/attempt'),
                      icon: const Icon(Icons.replay),
                      label: const LocalizedText('Try again'),
                    ),
                  OutlinedButton(
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: () => context.go(
                      '/learning/assignments/${widget.target.assignmentId}/assessments',
                    ),
                    child: const LocalizedText(
                      'Review eligibility and attempts',
                    ),
                  ),
                  if (summary.status == AttemptStatus.pendingReview)
                    OutlinedButton(
                      onPressed: () => ref
                          .read(
                            assessmentAttemptProvider(widget.target).notifier,
                          )
                          .synchronizeExam(),
                      child: const LocalizedText('Check evaluation status'),
                    ),
                  if (attempt.certificateId != null)
                    FilledButton.icon(
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: () => context.push(
                        '/profile/certificates/${attempt.certificateId}',
                      ),
                      icon: const Icon(Icons.workspace_premium_outlined),
                      label: const LocalizedText('View certificate'),
                    ),
                ],
              ),
            ],
          ),
        ),
        if (attempt.answers.isNotEmpty) ...[
          const SizedBox(height: 24),
          const SectionHeading(
            'Submitted answers',
            subtitle: 'The responses recorded with this attempt.',
          ),
          for (final answer in [
            ...attempt.answers,
          ]..sort((a, b) => a.presentedPosition.compareTo(b.presentedPosition)))
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: CustomCard(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      answer.prompt,
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 10),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        ExcludeSemantics(
                          child: Icon(
                            answer.pointsAwarded != null &&
                                    double.tryParse(answer.pointsAwarded!) !=
                                        null &&
                                    double.parse(answer.pointsAwarded!) > 0
                                ? Icons.check_circle_outline
                                : Icons.radio_button_checked,
                            size: 18,
                            color:
                                answer.pointsAwarded != null &&
                                    double.tryParse(answer.pointsAwarded!) !=
                                        null &&
                                    double.parse(answer.pointsAwarded!) > 0
                                ? colors.primary
                                : colors.onSurfaceVariant,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            context.tr('Your answer: {answer}', {
                              'answer':
                                  answer.selectedOptionText ??
                                  context.tr('Unanswered'),
                            }),
                            style: theme.textTheme.bodyMedium,
                          ),
                        ),
                      ],
                    ),
                    if (answer.pointsAwarded != null) ...[
                      const SizedBox(height: 6),
                      Text(
                        context.tr('Points: {score} / {maximum}', {
                          'score': answer.pointsAwarded!,
                          'maximum': answer.pointsPossible,
                        }),
                        style: theme.textTheme.labelMedium?.copyWith(
                          color: colors.onSurfaceVariant,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ),
        ],
      ],
    );
  }
}

class _WrittenExamAnswer extends StatefulWidget {
  const _WrittenExamAnswer({
    super.key,
    required this.value,
    required this.enabled,
    required this.onChanged,
  });
  final String value;
  final bool enabled;
  final ValueChanged<String> onChanged;

  @override
  State<_WrittenExamAnswer> createState() => _WrittenExamAnswerState();
}

class _WrittenExamAnswerState extends State<_WrittenExamAnswer> {
  late final _controller = TextEditingController(text: widget.value);

  @override
  void didUpdateWidget(_WrittenExamAnswer oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.value != widget.value && _controller.text != widget.value) {
      _controller.text = widget.value;
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => TextField(
    controller: _controller,
    enabled: widget.enabled,
    minLines: 4,
    maxLines: 8,
    maxLength: 4000,
    decoration: InputDecoration(
      labelText: context.tr('Your response'),
      alignLabelWithHint: true,
    ),
    onChanged: widget.onChanged,
  );
}
