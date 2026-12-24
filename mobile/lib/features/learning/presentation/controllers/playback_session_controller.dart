import 'dart:async';
import 'dart:math' as math;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/certificates/presentation/controllers/certificate_controller.dart';
import 'package:training_app/features/dashboard/presentation/controllers/dashboard_controller.dart';
import 'package:training_app/features/learning/data/repositories/learning_repository.dart';
import 'package:training_app/features/learning/domain/models/assignment_detail.dart';
import 'package:training_app/features/learning/domain/models/protected_media_request.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/notifications/presentation/controllers/notification_controller.dart';

typedef PlaybackLesson = ({int assignmentId, int lessonId});

enum PlaybackPhase {
  idle,
  starting,
  active,
  closing,
  ended,
  failed,
  unavailable,
}

class PlaybackSessionState {
  final PlaybackPhase phase;
  final LessonProgress? progress;
  final int? sessionId;
  final ApiError? error;
  final bool observationDue;
  // Last accepted request position, not credited coverage or a seek allowance.
  final double? lastObservationPosition;

  const PlaybackSessionState({
    this.phase = PlaybackPhase.idle,
    this.progress,
    this.sessionId,
    this.error,
    this.observationDue = false,
    this.lastObservationPosition,
  });
}

final playbackSessionProvider = NotifierProvider.autoDispose
    .family<PlaybackSessionController, PlaybackSessionState, PlaybackLesson>(
      PlaybackSessionController.new,
    );

class PlaybackSessionController extends Notifier<PlaybackSessionState> {
  final PlaybackLesson lesson;
  late LearningRepository _repository;
  String? _owner;
  int _generation = 0;
  int? _sessionId;
  // A backward request may commit before its response is lost. This ceiling
  // only limits cleanup; it never changes server-confirmed progress or credit.
  double? _cleanupCeiling;
  CancelToken _requests = CancelToken();
  Future<void> _queue = Future.value();
  Future<void>? _starting;
  Future<void>? _closing;
  Timer? _expiry;
  Timer? _observationTimer;
  Stopwatch? _observationAck;

  PlaybackSessionController(this.lesson);

  String? _account(AuthState auth) =>
      auth is AuthAuthenticated ? auth.personalAccount : null;

  @override
  PlaybackSessionState build() {
    if (lesson.assignmentId <= 0 || lesson.lessonId <= 0) {
      throw ArgumentError(
        'Playback requires positive assignment and lesson IDs.',
      );
    }
    _repository = ref.read(learningRepositoryProvider);
    _owner = _account(ref.read(authControllerProvider));
    ref.listen(authControllerProvider, (_, auth) {
      final account = _account(auth);
      if (account == _owner) return;
      _cancelRequests();
      _owner = account;
      _retireSession();
      state = PlaybackSessionState(
        phase: account == null ? PlaybackPhase.unavailable : PlaybackPhase.idle,
      );
    });
    ref.onDispose(_cancelRequests);
    return PlaybackSessionState(
      phase: _owner == null ? PlaybackPhase.unavailable : PlaybackPhase.idle,
    );
  }

  void _cancelRequests() {
    _generation++;
    _expiry?.cancel();
    _observationTimer?.cancel();
    _requests.cancel();
    _requests = CancelToken();
    _queue = Future.value();
    _starting = null;
    _closing = null;
  }

  void _retireSession() {
    _sessionId = null;
    _cleanupCeiling = null;
    _observationAck = null;
  }

  bool _current(int generation) =>
      ref.mounted && generation == _generation && _owner != null;

  Future<void> _enqueue(Future<void> Function(int, CancelToken) operation) {
    final generation = _generation;
    final requests = _requests;
    final work = _queue.then((_) async {
      if (_current(generation)) await operation(generation, requests);
    });
    _queue = work.catchError((Object _) {});
    return work;
  }

  ApiError _error(Object error) =>
      error is ApiError ? error : ApiError.unexpected();

  void _accept(
    LessonProgress progress,
    int sessionId,
    Stopwatch observed, {
    double? position,
    double? startingPosition,
  }) {
    if (progress.sessionId != sessionId) {
      throw const FormatException(
        'Playback response has a mismatched session.',
      );
    }
    final requested = position ?? startingPosition;
    if (_closing != null && _cleanupCeiling != null) {
      // Keep a queued close conservative, but let newer acknowledgements
      // supersede an earlier backward bound. Neither value grants watch credit.
      _cleanupCeiling = math.min(
        requested ?? progress.resumePosition,
        progress.resumePosition,
      );
    } else {
      _cleanupCeiling = requested != null && progress.resumePosition > requested
          ? requested
          : null;
    }
    state = PlaybackSessionState(
      phase: _closing == null ? PlaybackPhase.active : PlaybackPhase.closing,
      progress: progress,
      sessionId: sessionId,
      lastObservationPosition: position ?? progress.resumePosition,
    );
    _observationAck = Stopwatch()..start();
    _expiry?.cancel();
    _observationTimer?.cancel();
    if (_closing != null) return;
    final generation = _generation;
    // No server observation timestamp is returned. Use dispatch time for both
    // deadlines, conservatively including request/response latency.
    final observationDelay = const Duration(seconds: 10) - observed.elapsed;
    _observationTimer = Timer(
      observationDelay.isNegative ? Duration.zero : observationDelay,
      () {
        if (!_current(generation) ||
            _sessionId != sessionId ||
            state.phase != PlaybackPhase.active) {
          return;
        }
        state = PlaybackSessionState(
          phase: state.phase,
          progress: state.progress,
          sessionId: sessionId,
          observationDue: true,
          lastObservationPosition: state.lastObservationPosition,
        );
      },
    );
    final remaining = const Duration(seconds: 30) - observed.elapsed;
    _expiry = Timer(remaining.isNegative ? Duration.zero : remaining, () {
      _cancelRequests();
      unawaited(
        _enqueue(
          (generation, requests) => _fail(
            ApiError(
              message: 'Playback session expired. Start again to resume.',
              code: 'session_expired',
            ),
            generation,
            requests,
          ),
        ),
      );
    });
  }

  Future<void> loadProgress() => _enqueue((generation, requests) async {
    if (_sessionId != null) return;
    try {
      final progress = await _repository.getLessonProgress(
        lesson.assignmentId,
        lesson.lessonId,
        cancelToken: requests,
      );
      if (_current(generation)) {
        state = PlaybackSessionState(progress: progress);
      }
    } catch (error) {
      if (_current(generation)) {
        await _fail(_error(error), generation, requests);
      }
    }
  });

  Future<void> start({double? position}) {
    if (position != null) _validatePosition(position);
    if (_starting != null) return _starting!;
    if (_sessionId != null || _closing != null) return Future.value();
    final work = _enqueue((generation, requests) async {
      state = PlaybackSessionState(
        phase: PlaybackPhase.starting,
        progress: state.progress,
      );
      try {
        final observed = Stopwatch()..start();
        final progress = position == null
            ? await _repository.startPlaybackSession(
                lesson.assignmentId,
                lesson.lessonId,
                cancelToken: requests,
              )
            : await _repository.startPlaybackSession(
                lesson.assignmentId,
                lesson.lessonId,
                position: position,
                cancelToken: requests,
              );
        if (!_current(generation)) return;
        final sessionId = progress.sessionId;
        if (sessionId == null) {
          throw const FormatException('Missing playback session.');
        }
        _sessionId = sessionId;
        _accept(progress, sessionId, observed, startingPosition: position);
      } catch (error) {
        if (_current(generation)) {
          await _fail(_error(error), generation, requests);
        }
      }
    });
    _starting = work;
    return work.whenComplete(() {
      if (identical(_starting, work)) _starting = null;
    });
  }

  Future<ProtectedMediaRequest?> mediaRequest() async {
    final generation = _generation;
    final sessionId = _sessionId;
    if (sessionId == null || state.phase != PlaybackPhase.active) return null;
    try {
      final request = await _repository.protectedMediaRequest(
        lesson.assignmentId,
        lesson.lessonId,
        sessionId,
      );
      return _current(generation) &&
              _sessionId == sessionId &&
              state.phase == PlaybackPhase.active
          ? request
          : null;
    } catch (error) {
      if (_current(generation) && _sessionId == sessionId) {
        await _enqueue((generation, requests) async {
          if (_sessionId == sessionId) {
            await _fail(_error(error), generation, requests);
          }
        });
      }
      return null;
    }
  }

  void _validatePosition(double position) {
    if (!position.isFinite || position < 0) {
      throw ArgumentError('Invalid playback position.');
    }
  }

  void _limitCleanup(double position) {
    final confirmed = state.progress?.resumePosition ?? 0;
    // Verified resume can trail the accepted observation when coverage has gaps.
    if (position < (state.lastObservationPosition ?? confirmed)) {
      _cleanupCeiling = math.min(_cleanupCeiling ?? confirmed, position);
    }
  }

  double _cleanupPosition(double position) =>
      _cleanupCeiling == null ? position : math.min(position, _cleanupCeiling!);

  Future<bool> _paceObservation(
    double position,
    int sessionId,
    int generation, {
    double? baseline,
  }) async {
    final observationBaseline = baseline ?? state.lastObservationPosition;
    final acknowledged = _observationAck;
    if (observationBaseline != null && acknowledged != null) {
      // Pace exact captured observations through bounded transport jitter.
      // The server still rejects unearned or stale advances.
      final wait =
          (position - observationBaseline) * 1000 -
          acknowledged.elapsedMilliseconds;
      if (wait > 0 && wait <= 250) {
        await Future<void>.delayed(Duration(milliseconds: wait.ceil()));
        if (!_current(generation) || _sessionId != sessionId) return false;
      }
    }
    return true;
  }

  Future<void> heartbeat(double position, {bool seek = false}) {
    _validatePosition(position);
    final sessionId = _sessionId;
    if (sessionId == null ||
        state.phase != PlaybackPhase.active ||
        _closing != null) {
      return Future.value();
    }
    _limitCleanup(position);
    return _enqueue((generation, requests) async {
      if (_sessionId != sessionId) return;
      _limitCleanup(position);
      try {
        if (!seek && !await _paceObservation(position, sessionId, generation)) {
          return;
        }
        final observed = Stopwatch()..start();
        final progress = await _repository.submitPlaybackHeartbeat(
          lesson.assignmentId,
          lesson.lessonId,
          sessionId,
          position,
          seek: seek,
          cancelToken: requests,
        );
        if (_current(generation)) {
          _accept(progress, sessionId, observed, position: position);
        }
      } catch (error) {
        if (_current(generation)) {
          await _fail(_error(error), generation, requests);
        }
      }
    });
  }

  Future<void> close({double? position, bool completedNormally = false}) {
    if (position != null) _validatePosition(position);
    if (_closing != null) return _closing!;
    _expiry?.cancel();
    _observationTimer?.cancel();
    final work = _enqueue((generation, requests) async {
      await _closeSession(
        position ?? state.progress?.resumePosition ?? 0,
        completedNormally,
        generation,
        requests,
      );
    });
    _closing = work;
    return work.whenComplete(() {
      if (identical(_closing, work)) _closing = null;
    });
  }

  Future<void> _closeSession(
    double position,
    bool normal,
    int generation,
    CancelToken requests,
  ) async {
    final sessionId = _sessionId;
    if (sessionId == null) return;
    _expiry?.cancel();
    _observationTimer?.cancel();
    final lastObservationPosition = state.lastObservationPosition;
    state = PlaybackSessionState(
      phase: PlaybackPhase.closing,
      progress: state.progress,
      sessionId: sessionId,
    );
    try {
      final effectivePosition = _cleanupPosition(position);
      if (!await _paceObservation(
        effectivePosition,
        sessionId,
        generation,
        baseline: lastObservationPosition,
      )) {
        return;
      }
      final progress = await _repository.endPlaybackSession(
        lesson.assignmentId,
        lesson.lessonId,
        sessionId,
        effectivePosition,
        completedNormally: normal,
        cancelToken: requests,
      );
      if (!_current(generation)) return;
      if (progress.sessionId != sessionId) {
        throw const FormatException('Mismatched closed session.');
      }
      _retireSession();
      state = PlaybackSessionState(
        phase: PlaybackPhase.ended,
        progress: progress,
      );
      // A retained Learning page must reload the server-confirmed summary on return.
      ref.invalidate(assignmentListProvider);
      if (progress.completed) {
        ref.invalidate(assessmentOverviewProvider(lesson.assignmentId));
        ref.invalidate(dashboardDataProvider);
        ref.invalidate(certificateListProvider);
        ref.invalidate(notificationUnreadCountProvider);
        ref.invalidate(notificationListProvider);
      }
    } catch (error) {
      if (!_current(generation)) return;
      final failure = _error(error);
      // A lost close response may be followed by 404 because the session is
      // already closed. Never restore it or automatically retry mutations.
      if ((failure.statusCode != null &&
              failure.statusCode! >= 400 &&
              failure.statusCode! < 500) ||
          [401, 403, 404, 409].contains(failure.statusCode)) {
        _retireSession();
      }
      state = PlaybackSessionState(
        phase: PlaybackPhase.failed,
        progress: [401, 403].contains(failure.statusCode)
            ? null
            : state.progress,
        sessionId: _sessionId,
        error: failure,
      );
    }
  }

  Future<void> _fail(
    ApiError error,
    int generation,
    CancelToken requests,
  ) async {
    _expiry?.cancel();
    _observationTimer?.cancel();
    if ((error.statusCode != null &&
            error.statusCode! >= 400 &&
            error.statusCode! < 500) ||
        [401, 403, 404, 409].contains(error.statusCode)) {
      _retireSession();
    } else if (_sessionId != null) {
      // A failed heartbeat is not evidence that its reported position was watched.
      await _closeSession(
        state.progress?.resumePosition ?? 0,
        false,
        generation,
        requests,
      );
    }
    if (!_current(generation)) return;
    state = PlaybackSessionState(
      phase: PlaybackPhase.failed,
      progress: [401, 403].contains(error.statusCode) ? null : state.progress,
      sessionId: _sessionId,
      error: error,
    );
    // Queued observations belong to the failed session and cannot recover it.
    _cancelRequests();
  }
}
