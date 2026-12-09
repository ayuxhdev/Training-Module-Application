import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/features/assessments/data/repositories/assessment_repository.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/certificates/presentation/controllers/certificate_controller.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/dashboard/presentation/controllers/dashboard_controller.dart';
import 'package:training_app/features/notifications/presentation/controllers/notification_controller.dart';

typedef AssessmentTarget = ({int assignmentId, int assessmentId});

String? _account(AuthState auth) =>
    auth is AuthAuthenticated ? auth.personalAccount : null;

final assessmentOverviewProvider = AsyncNotifierProvider.autoDispose
    .family<AssessmentOverviewController, AssignmentAssessments?, int>(
      AssessmentOverviewController.new,
      retry: (_, _) => null,
    );

class AssessmentOverviewController
    extends AsyncNotifier<AssignmentAssessments?> {
  final int assignmentId;
  AssessmentOverviewController(this.assignmentId);

  @override
  Future<AssignmentAssessments?> build() async {
    final requestRef = ref;
    final owner = _account(ref.read(authControllerProvider));
    ref.listen(authControllerProvider, (_, next) {
      if (_account(next) != owner) {
        // Loading/error transitions retain previous data. Replace it explicitly.
        state = const AsyncData(null);
        ref.invalidateSelf();
      }
    });
    if (owner == null) {
      throw ApiError(message: 'Sign in to view assessments.', statusCode: 401);
    }
    final requests = CancelToken();
    ref.onDispose(requests.cancel);
    try {
      return await ref
          .watch(assessmentRepositoryProvider)
          .getAssessments(assignmentId, cancelToken: requests);
    } catch (error) {
      if (requestRef.mounted &&
          error is ApiError &&
          (error.statusCode == 401 || error.statusCode == 403)) {
        state = const AsyncData(null);
      }
      rethrow;
    }
  }
}

enum AssessmentPhase {
  idle,
  loading,
  starting,
  ready,
  submitting,
  reconciling,
  uncertain,
  failed,
  unavailable,
}

enum ExamSaveStatus { saved, scheduled, saving, unsaved, conflict }

class AssessmentState {
  final AssessmentPhase phase;
  final AssessmentAttempt? attempt;
  final Map<int, int?> selectedAnswers;
  final Map<int, Object?> examAnswers;
  final ExamSaveStatus examSaveStatus;
  final ApiError? error;

  AssessmentState({
    this.phase = AssessmentPhase.idle,
    this.attempt,
    Map<int, int?> selectedAnswers = const {},
    Map<int, Object?> examAnswers = const {},
    this.examSaveStatus = ExamSaveStatus.saved,
    this.error,
  }) : selectedAnswers = Map.unmodifiable(selectedAnswers),
       examAnswers = Map.unmodifiable(examAnswers);

  AssessmentState withExamAnswers(
    Map<int, Object?> answers,
    ExamSaveStatus status, {
    ApiError? error,
  }) => AssessmentState(
    phase: phase,
    attempt: attempt,
    selectedAnswers: selectedAnswers,
    examAnswers: answers,
    examSaveStatus: status,
    error: error,
  );

  bool get canEditExam =>
      canSubmit && examSaveStatus != ExamSaveStatus.conflict;

  bool get canSubmitSavedExam =>
      canEditExam && examSaveStatus == ExamSaveStatus.saved;

  bool isAnswered(AssessmentQuestion question) => attempt!.summary.revisedExam
      ? hasExamAnswer(examAnswers[question.id])
      : selectedAnswers[question.id] != null;

  bool get canSubmit =>
      phase == AssessmentPhase.ready &&
      attempt != null &&
      !attempt!.summary.isClosed &&
      (!attempt!.summary.revisedExam ||
          attempt!.summary.remainingAt(attempt!.estimatedServerNow()) !=
              Duration.zero) &&
      const {'ASSIGNED', 'IN_PROGRESS'}.contains(attempt!.assignmentStatus);
}

final assessmentAttemptProvider = NotifierProvider.autoDispose
    .family<AssessmentController, AssessmentState, AssessmentTarget>(
      AssessmentController.new,
    );

class AssessmentController extends Notifier<AssessmentState> {
  final AssessmentTarget target;
  late AssessmentRepository _repository;
  String? _owner;
  int _generation = 0;
  CancelToken _requests = CancelToken();
  Future<void>? _mutation;
  int? _requestedAttemptId;
  Timer? _examAutosave;
  int _editRevision = 0;

  AssessmentController(this.target);

  @override
  AssessmentState build() {
    if (target.assignmentId <= 0 || target.assessmentId <= 0) {
      throw ArgumentError('Assessment identifiers must be positive.');
    }
    _repository = ref.read(assessmentRepositoryProvider);
    _owner = _account(ref.read(authControllerProvider));
    ref.listen(authControllerProvider, (_, next) {
      final owner = _account(next);
      if (owner == _owner) return;
      _cancel();
      _requestedAttemptId = null;
      _owner = owner;
      state = AssessmentState(
        phase: owner == null
            ? AssessmentPhase.unavailable
            : AssessmentPhase.idle,
      );
    });
    ref.onDispose(_cancel);
    return AssessmentState(
      phase: _owner == null
          ? AssessmentPhase.unavailable
          : AssessmentPhase.idle,
    );
  }

  void _cancel() {
    _examAutosave?.cancel();
    _generation++;
    _requests.cancel();
    _requests = CancelToken();
    _mutation = null;
  }

  bool _current(int generation) =>
      ref.mounted &&
      generation == _generation &&
      _owner != null &&
      _owner == _account(ref.read(authControllerProvider));

  ApiError _error(Object error) =>
      error is ApiError ? error : ApiError.unexpected();

  void _fail(ApiError error, int generation, {bool uncertain = false}) {
    if (!_current(generation)) return;
    final denied =
        error.statusCode == 401 ||
        error.statusCode == 403 ||
        (error.statusCode == 404 && state.attempt?.summary.revisedExam == true);
    state = AssessmentState(
      phase: denied
          ? AssessmentPhase.unavailable
          : uncertain
          ? AssessmentPhase.uncertain
          : AssessmentPhase.failed,
      attempt: denied ? null : state.attempt,
      selectedAnswers: denied ? const {} : state.selectedAnswers,
      examAnswers: denied ? const {} : state.examAnswers,
      examSaveStatus: denied ? ExamSaveStatus.saved : state.examSaveStatus,
      error: error,
    );
  }

  void _accept(
    AssessmentAttempt result,
    int generation, {
    int? attemptId,
    ApiError? error,
    Map<int, Object?>? examAnswers,
    ExamSaveStatus examSaveStatus = ExamSaveStatus.saved,
    bool invalidateOverview = true,
  }) {
    if (!_current(generation)) return;
    if (result.assignmentId != target.assignmentId ||
        result.assessmentId != target.assessmentId ||
        (attemptId != null && result.summary.id != attemptId)) {
      throw const FormatException('Mismatched assessment attempt response.');
    }
    final keepSelection =
        !result.summary.isClosed &&
        state.attempt?.summary.id == result.summary.id;
    _requestedAttemptId = result.summary.id;
    state = AssessmentState(
      phase: AssessmentPhase.ready,
      attempt: result,
      selectedAnswers: keepSelection ? state.selectedAnswers : const {},
      examAnswers: result.summary.isClosed
          ? const {}
          : examAnswers ?? result.savedAnswers,
      examSaveStatus: result.summary.isClosed
          ? ExamSaveStatus.saved
          : examSaveStatus,
      error: result.summary.isClosed ? null : error,
    );
    if (invalidateOverview || result.summary.isClosed) {
      ref.invalidate(assessmentOverviewProvider(target.assignmentId));
    }
    if (result.summary.isClosed) {
      ref.invalidate(assignmentDetailProvider(target.assignmentId));
      ref.invalidate(assignmentListProvider);
      ref.invalidate(certificateListProvider);
      if (result.certificateId != null) {
        ref.invalidate(certificateDetailProvider(result.certificateId!));
      }
      ref.invalidate(dashboardDataProvider);
      ref.invalidate(notificationUnreadCountProvider);
      ref.invalidate(notificationListProvider);
    }
  }

  Future<void> _run(
    AssessmentPhase phase,
    Future<void> Function(int, CancelToken) operation, {
    bool clearAttempt = false,
  }) async {
    if (!ref.mounted || _owner == null) return;
    _cancel();
    final generation = _generation;
    state = AssessmentState(
      phase: phase,
      attempt: clearAttempt ? null : state.attempt,
      selectedAnswers: clearAttempt ? const {} : state.selectedAnswers,
      examAnswers: clearAttempt ? const {} : state.examAnswers,
      examSaveStatus: clearAttempt
          ? ExamSaveStatus.saved
          : state.examSaveStatus,
    );
    try {
      await operation(generation, _requests);
    } catch (error) {
      _fail(_error(error), generation);
    }
  }

  Future<void> _mutate(
    AssessmentPhase phase,
    Future<void> Function(int, CancelToken) operation,
  ) {
    if (_mutation != null) return _mutation!;
    // Finish/reconcile a dispatched mutation even if its screen navigates away.
    final pending = ref.keepAlive();
    final work = _run(phase, operation);
    _mutation = work;
    return work.whenComplete(() {
      if (identical(_mutation, work)) _mutation = null;
      pending.close();
    });
  }

  Future<void> startOrResume() {
    if (_mutation != null) return _mutation!;
    if (state.attempt?.summary.isClosed == true) return Future.value();
    // Reopening a known attempt must read its outcome before another start POST:
    // a lost submission response may already have closed it on the server.
    if (_requestedAttemptId case final id?) return loadAttempt(id);
    return _mutate(AssessmentPhase.starting, (generation, requests) async {
      final attempt = await _repository.startOrResume(
        target.assignmentId,
        target.assessmentId,
        cancelToken: requests,
      );
      _accept(attempt, generation);
      if (_current(generation) && !attempt.summary.isClosed) {
        ref.invalidate(assignmentDetailProvider(target.assignmentId));
        ref.invalidate(assignmentListProvider);
        ref.invalidate(dashboardDataProvider);
      }
    });
  }

  Future<void> loadAttempt(int attemptId) {
    if (_mutation != null) return _mutation!;
    _requestedAttemptId = attemptId;
    return _run(AssessmentPhase.loading, (generation, requests) async {
      final attempt = await _repository.getAttempt(
        attemptId,
        cancelToken: requests,
      );
      _accept(attempt, generation, attemptId: attemptId);
    }, clearAttempt: state.attempt?.summary.id != attemptId);
  }

  void selectAnswer(int questionId, int? optionId) {
    if (!state.canSubmit || state.attempt!.summary.revisedExam) return;
    final questions = state.attempt!.questions.where(
      (item) => item.id == questionId,
    );
    if (questions.length != 1 ||
        (optionId != null &&
            !questions.single.options.any((option) => option.id == optionId))) {
      throw ArgumentError('The answer must belong to a presented question.');
    }
    state = AssessmentState(
      phase: AssessmentPhase.ready,
      attempt: state.attempt,
      selectedAnswers: {...state.selectedAnswers, questionId: optionId},
    );
  }

  void editExamAnswer(int questionId, Object? answer) {
    if (!state.canEditExam || !state.attempt!.summary.revisedExam) return;
    final draft = {...state.examAnswers};
    if (hasExamAnswer(answer)) {
      draft[questionId] = answer is List<int>
          ? List<int>.unmodifiable(answer)
          : answer;
    } else {
      draft.remove(questionId);
    }
    _editRevision++;
    state = state.withExamAnswers(
      draft,
      _mutation == null ? ExamSaveStatus.scheduled : ExamSaveStatus.saving,
    );
    _scheduleExamSave();
  }

  void _scheduleExamSave() {
    _examAutosave?.cancel();
    _examAutosave = Timer(const Duration(milliseconds: 450), () {
      unawaited(saveExamNow());
    });
  }

  bool _sameExamAnswers(Map<int, Object?> first, Map<int, Object?> second) {
    if (first.length != second.length) return false;
    return first.entries.every((entry) {
      final other = second[entry.key];
      final answer = entry.value;
      if (answer is List<int> && other is List<int>) {
        return answer.length == other.length &&
            answer.toSet().containsAll(other);
      }
      return answer == other;
    });
  }

  Future<void> saveExamNow() {
    final currentMutation = _mutation;
    if (currentMutation != null) return currentMutation;
    final snapshot = state;
    final attempt = snapshot.attempt;
    if (!snapshot.canEditExam ||
        attempt == null ||
        !attempt.summary.revisedExam ||
        snapshot.examSaveStatus == ExamSaveStatus.saved) {
      return Future.value();
    }
    _examAutosave?.cancel();
    final generation = _generation;
    final editRevision = _editRevision;
    final pending = ref.keepAlive();
    final requests = _requests;
    state = snapshot.withExamAnswers(
      snapshot.examAnswers,
      ExamSaveStatus.saving,
    );
    final work = _saveExamSnapshot(
      attempt,
      snapshot.examAnswers,
      editRevision,
      generation,
      requests,
    );
    _mutation = work;
    return work.whenComplete(() {
      if (identical(_mutation, work)) _mutation = null;
      if (_current(generation) &&
          state.examSaveStatus == ExamSaveStatus.scheduled) {
        _scheduleExamSave();
      }
      pending.close();
    });
  }

  void _acceptExamSave(
    AssessmentAttempt result,
    AssessmentAttempt original,
    int editRevision,
    int generation,
  ) {
    final hasNewEdits = editRevision != _editRevision;
    _accept(
      result,
      generation,
      attemptId: original.summary.id,
      examAnswers: hasNewEdits ? state.examAnswers : null,
      examSaveStatus: hasNewEdits
          ? ExamSaveStatus.scheduled
          : ExamSaveStatus.saved,
      invalidateOverview: false,
    );
  }

  ApiError _examSaveConflict() => ApiError(
    message: 'Newer answers were saved elsewhere. Reload the saved answers before continuing.',
    code: 'exam_answer_conflict',
    statusCode: 409,
  );

  Future<void> _saveExamSnapshot(
    AssessmentAttempt attempt,
    Map<int, Object?> snapshot,
    int editRevision,
    int generation,
    CancelToken requests,
  ) async {
    try {
      final result = await _repository.saveExamAnswers(
        attempt.summary.id,
        attempt.responseVersion!,
        snapshot,
        cancelToken: requests,
      );
      _acceptExamSave(result, attempt, editRevision, generation);
    } catch (error) {
      if (!_current(generation)) return;
      var failure = _error(error);
      if (failure.statusCode == 409 ||
          failure.statusCode == 408 ||
          const {
            'timeout',
            'network_failure',
            'unexpected',
          }.contains(failure.code) ||
          (failure.statusCode ?? 0) >= 500) {
        try {
          final current = await _repository.getAttempt(
            attempt.summary.id,
            cancelToken: requests,
          );
          if (!_current(generation)) return;
          if (current.summary.isClosed ||
              _sameExamAnswers(current.savedAnswers, snapshot)) {
            _acceptExamSave(current, attempt, editRevision, generation);
            return;
          }
          if (current.responseVersion != attempt.responseVersion) {
            state = state.withExamAnswers(
              state.examAnswers,
              ExamSaveStatus.conflict,
              error: _examSaveConflict(),
            );
            return;
          }
        } catch (readError) {
          if (!_current(generation)) return;
          final readFailure = _error(readError);
          if ([401, 403, 404].contains(readFailure.statusCode)) {
            failure = readFailure;
          }
        }
      }
      if ([401, 403, 404].contains(failure.statusCode)) {
        if (failure.statusCode == 404) {
          state = AssessmentState(
            phase: AssessmentPhase.unavailable,
            error: failure,
          );
        } else {
          _fail(failure, generation);
        }
        return;
      }
      state = state.withExamAnswers(
        state.examAnswers,
        ExamSaveStatus.unsaved,
        error: failure,
      );
    }
  }

  Future<void> synchronizeExam({bool atDeadline = false}) async {
    final attempt = state.attempt;
    if (attempt == null || !attempt.summary.revisedExam || !ref.mounted) return;
    final currentMutation = _mutation;
    if (currentMutation != null) await currentMutation;
    if (!ref.mounted || state.attempt?.summary.id != attempt.summary.id) return;
    if (!atDeadline &&
        const {
          ExamSaveStatus.scheduled,
          ExamSaveStatus.unsaved,
        }.contains(state.examSaveStatus)) {
      await saveExamNow();
      return;
    }
    if (state.examSaveStatus == ExamSaveStatus.conflict && !atDeadline) return;
    final source = state.attempt!;
    final id = source.summary.id;
    final local = state;
    await _run(AssessmentPhase.reconciling, (generation, requests) async {
      final result = await _repository.getAttempt(id, cancelToken: requests);
      if (!_current(generation)) return;
      final unsaved =
          local.examSaveStatus != ExamSaveStatus.saved &&
          !_sameExamAnswers(result.savedAnswers, local.examAnswers);
      final conflict =
          unsaved &&
          (local.examSaveStatus == ExamSaveStatus.conflict ||
              result.responseVersion != source.responseVersion);
      _accept(
        result,
        generation,
        attemptId: id,
        examAnswers: unsaved ? local.examAnswers : null,
        examSaveStatus: conflict
            ? ExamSaveStatus.conflict
            : unsaved
            ? local.examSaveStatus
            : ExamSaveStatus.saved,
        error: conflict
            ? _examSaveConflict()
            : unsaved
            ? local.error
            : null,
      );
      if (state.examSaveStatus == ExamSaveStatus.scheduled) _scheduleExamSave();
    });
  }

  Future<void> _reconcile(
    int attemptId,
    int generation,
    CancelToken requests, {
    ApiError? submissionError,
  }) async {
    if (!_current(generation)) return;
    state = AssessmentState(
      phase: AssessmentPhase.reconciling,
      attempt: state.attempt,
      selectedAnswers: state.selectedAnswers,
      examAnswers: state.examAnswers,
      examSaveStatus: state.examSaveStatus,
    );
    try {
      final result = await _repository.getAttempt(
        attemptId,
        cancelToken: requests,
      );
      _accept(result, generation, attemptId: attemptId, error: submissionError);
    } catch (error) {
      _fail(_error(error), generation, uncertain: true);
    }
  }

  Future<void> reconcile() {
    if (_mutation != null) return _mutation!;
    final id = state.attempt?.summary.id;
    if (id == null) return Future.value();
    return _run(
      AssessmentPhase.reconciling,
      (generation, requests) => _reconcile(id, generation, requests),
    );
  }

  Future<void> submit() {
    if (_mutation != null) return _mutation!;
    if (!state.canSubmit) return Future.value();
    final attempt = state.attempt!;
    if (attempt.summary.revisedExam && !state.canSubmitSavedExam) {
      return Future.value();
    }
    final attemptId = attempt.summary.id;
    final answers = Map<int, int?>.of(state.selectedAnswers);
    return _mutate(AssessmentPhase.submitting, (generation, requests) async {
      try {
        final result = attempt.summary.revisedExam
            ? await _repository.submitExam(
                attemptId,
                attempt.responseVersion!,
                cancelToken: requests,
              )
            : await _repository.submitAttempt(
                attemptId,
                answers,
                cancelToken: requests,
              );
        if (!_current(generation)) return;
        if (!result.summary.isClosed) {
          throw ApiError(
            message: 'Submission is not confirmed. Reload its result.',
            code: 'unexpected',
          );
        }
        _accept(result, generation, attemptId: attemptId);
      } catch (error) {
        if (!_current(generation)) return;
        final failure = _error(error);
        final uncertain =
            const {
              'timeout',
              'network_failure',
              'unexpected',
            }.contains(failure.code) ||
            failure.statusCode == 408 ||
            failure.statusCode == 409 ||
            (failure.statusCode ?? 0) >= 500;
        if (uncertain) {
          await _reconcile(
            attemptId,
            generation,
            requests,
            submissionError: failure,
          );
        } else {
          _fail(failure, generation);
        }
      }
    });
  }

  /// Retries reads after an uncertain submission, never silently reposts answers.
  Future<void> retry() {
    final attempt = state.attempt;
    if (attempt?.summary.revisedExam == true) {
      if (state.examSaveStatus == ExamSaveStatus.conflict) {
        return loadAttempt(attempt!.summary.id);
      }
      if (!attempt!.summary.isClosed &&
          attempt.summary.remainingAt(attempt.estimatedServerNow()) ==
              Duration.zero) {
        return synchronizeExam(atDeadline: true);
      }
      if (state.examSaveStatus == ExamSaveStatus.unsaved) return saveExamNow();
    }
    final requested = _requestedAttemptId;
    if (requested != null && state.attempt?.summary.id != requested) {
      return loadAttempt(requested);
    }
    return state.attempt == null ? startOrResume() : reconcile();
  }
}
