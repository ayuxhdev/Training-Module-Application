import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/features/learning/presentation/widgets/protected_video_surface.dart';
import 'package:go_router/go_router.dart';
import 'package:mocktail/mocktail.dart';
import 'package:video_player/video_player.dart';
// Exercise the locked plugin's real controller without a new app dependency.
// ignore: depend_on_referenced_packages
import 'package:video_player_platform_interface/video_player_platform_interface.dart'
    as platform;
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/theme/app_theme.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/employee.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/learning/data/repositories/learning_repository.dart';
import 'package:training_app/features/learning/domain/models/assignment_detail.dart';
import 'package:training_app/features/learning/domain/models/protected_media_request.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/learning/presentation/controllers/playback_session_controller.dart';
import 'package:training_app/features/learning/presentation/screens/video_lesson_screen.dart';

import '../video_player_preview.dart';

class Repository extends Mock implements LearningRepository {}

Employee employee(String name) => Employee(
  username: name,
  employeeCode: name,
  displayName: name,
  department: 'QA',
  jobRole: 'Learner',
  isActive: true,
);

class Auth extends AuthController {
  @override
  AuthState build() => AuthAuthenticated(employee('A'));
  void change(AuthState auth) => state = auth;
  @override
  Future<void> logout() async => state = AuthUnauthenticated();
}

/// Only the platform boundary is fake: video_player handles polling, seek,
/// completion events, and isCompleted updates itself in these regressions.
class PlaybackPlatform extends platform.VideoPlayerPlatform {
  final events = <int, StreamController<platform.VideoEvent>>{};
  final positions = <int, Duration>{};
  final nativeEvents = <platform.VideoEvent>[];
  final seeks = <Duration>[];
  Completer<Duration>? positionReply;
  Completer<void>? pauseReply;
  int positionRequests = 0;

  void emit(int id, platform.VideoEvent event) {
    nativeEvents.add(event);
    events[id]!.add(event);
  }

  @override
  Future<void> init() async {}
  @override
  Future<int> createWithOptions(platform.VideoCreationOptions options) async {
    final id = events.length + 1;
    positions[id] = Duration.zero;
    events[id] = StreamController<platform.VideoEvent>.broadcast(
      sync: true,
      onListen: () => scheduleMicrotask(
        () => emit(
          id,
          platform.VideoEvent(
            eventType: platform.VideoEventType.initialized,
            duration: const Duration(seconds: 100),
            size: const Size(1600, 900),
          ),
        ),
      ),
    );
    return id;
  }

  @override
  Stream<platform.VideoEvent> videoEventsFor(int playerId) =>
      events[playerId]!.stream;
  @override
  Future<void> dispose(int playerId) => events[playerId]!.close();
  @override
  Widget buildViewWithOptions(platform.VideoViewOptions options) =>
      const SizedBox();
  @override
  Future<void> play(int playerId) async {}
  @override
  Future<void> pause(int playerId) async => await pauseReply?.future;
  @override
  Future<void> setLooping(int playerId, bool looping) async {}
  @override
  Future<void> setVolume(int playerId, double volume) async {}
  @override
  Future<void> setPlaybackSpeed(int playerId, double speed) async {}
  @override
  Future<Duration> getPosition(int playerId) {
    positionRequests++;
    return positionReply?.future ?? Future.value(positions[playerId]);
  }

  @override
  Future<void> seekTo(int playerId, Duration position) async {
    seeks.add(position);
    positions[playerId] = position;
  }
}

class Player extends VideoPlayerController {
  final Completer<void>? initialization;
  final Duration mediaDuration;
  final bool platformBacked;
  bool disposed = false;
  bool rejectSeeks = false;
  int pauseRequests = 0;
  Completer<void>? pauseAcknowledgement;
  Completer<void>? seekAcknowledgement;
  final List<Duration> seekRequests = [];
  Player({
    this.platformBacked = false,
    this.initialization,
    this.mediaDuration = const Duration(seconds: 100),
  }) : super.networkUrl(Uri.parse('https://qa.invalid/protected'));
  @override
  Future<void> initialize() async {
    if (platformBacked) return super.initialize();
    await initialization?.future;
    if (disposed) return;
    value = VideoPlayerValue(
      duration: mediaDuration,
      isInitialized: true,
      size: Size(1600, 900),
    );
  }

  @override
  Future<void> play() async {
    if (platformBacked) return super.play();
    value = value.copyWith(isPlaying: true);
  }

  @override
  Future<void> pause() async {
    pauseRequests++;
    if (platformBacked) return super.pause();
    if (!disposed) value = value.copyWith(isPlaying: false);
    await pauseAcknowledgement?.future;
  }

  @override
  Future<void> seekTo(Duration position) async {
    seekRequests.add(position);
    if (platformBacked) return super.seekTo(position);
    if (rejectSeeks) throw StateError('Native seek failed');
    value = value.copyWith(position: position);
    await seekAcknowledgement?.future;
  }

  @override
  Future<void> dispose() async {
    disposed = true;
    await super.dispose();
  }
}

LessonProgress progress({
  double resume = 0,
  double watched = 0,
  bool completed = false,
  int session = 7,
  double? duration,
  double? recovery,
}) => LessonProgress(
  resumePosition: resume,
  watchedSeconds: watched,
  progressPercent: watched,
  completed: completed,
  sessionId: session,
  playbackDurationSeconds: duration,
  recoveryPosition: recovery,
  watchedRanges: watched > 0
      ? [
          [0, watched],
        ]
      : [],
);

class _NoAssessments extends AssessmentOverviewController {
  _NoAssessments(super.assignmentId);
  @override
  Future<AssignmentAssessments?> build() async => null;
}

void main() {
  late Repository repository;
  late Auth auth;
  late ProviderContainer container;
  late GoRouter router;
  late List<Player> players;
  late List<ProtectedMediaRequest> requests;
  Completer<void>? initialization;
  bool platformBacked = false;
  Duration mediaDuration = const Duration(seconds: 100);
  int declaredVideoDuration = 100;
  LessonProgress lessonProgress = progress();
  String lessonType = 'VIDEO';
  String playbackMode = 'tracked';
  String assignmentStatus = 'IN_PROGRESS';
  double minimumWatchPercent = 80;
  ApiError? detailError;
  int detailReads = 0;
  AssignmentDetail detail() => AssignmentDetail(
    id: 1,
    trainingId: 1,
    trainingTitle: 'QA',
    versionNumber: 1,
    status: assignmentStatus,
    isOverdue: false,
    modules: [
      ModuleLearning(
        id: 3,
        title: 'QA',
        description: '',
        position: 1,
        lessons: [
          LessonLearning(
            id: 2,
            title: 'Protected lesson',
            position: 1,
            type: lessonType,
            isRequired: true,
            minimumWatchPercent: minimumWatchPercent,
            videoDurationSeconds: declaredVideoDuration,
            body: '',
            progress: lessonProgress,
            playbackMode: playbackMode,
          ),
        ],
      ),
    ],
  );
  setUpAll(() => registerFallbackValue(CancelToken()));
  setUp(() {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    repository = Repository();
    auth = Auth();
    players = [];
    requests = [];
    initialization = null;
    platformBacked = false;
    mediaDuration = const Duration(seconds: 100);
    declaredVideoDuration = 100;
    lessonProgress = progress();
    lessonType = 'VIDEO';
    playbackMode = 'tracked';
    assignmentStatus = 'IN_PROGRESS';
    minimumWatchPercent = 80;
    detailError = null;
    detailReads = 0;
    when(
      () => repository.startPlaybackSession(
        1,
        2,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((_) async => progress());
    when(
      () => repository.submitPlaybackHeartbeat(
        1,
        2,
        7,
        any(),
        seek: any(named: 'seek'),
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((_) async => progress());
    when(
      () => repository.endPlaybackSession(
        1,
        2,
        7,
        any(),
        completedNormally: any(named: 'completedNormally'),
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((_) async => progress());
    when(() => repository.protectedMediaRequest(1, 2, 7)).thenAnswer(
      (_) async => ProtectedMediaRequest(
        uri: Uri.parse(
          'https://qa.invalid/api/v1/assignments/1/lessons/2/sessions/7/media/',
        ),
        headers: {'Authorization': 'Bearer qa-token'},
      ),
    );
    when(() => repository.protectedReplayMediaRequest(1, 2)).thenAnswer(
      (_) async => ProtectedMediaRequest(
        uri: Uri.parse(
          'https://qa.invalid/api/v1/assignments/1/lessons/2/replay/media/',
        ),
        headers: {'Authorization': 'Bearer qa-token'},
      ),
    );
    container = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(() => auth),
        learningRepositoryProvider.overrideWithValue(repository),
        assessmentOverviewProvider(1).overrideWith(() => _NoAssessments(1)),
        assessmentOverviewProvider(2).overrideWith(() => _NoAssessments(2)),
        assignmentDetailProvider(1).overrideWith((_) async {
          detailReads++;
          if (detailError case final error?) throw error;
          return detail();
        }),
        assignmentDetailProvider(2).overrideWith(
          (_) async => AssignmentDetail(
            id: 2,
            trainingId: 1,
            trainingTitle: 'Other QA',
            versionNumber: 1,
            status: 'IN_PROGRESS',
            isOverdue: false,
            modules: [
              ModuleLearning(
                id: 3,
                title: 'Module',
                description: '',
                position: 1,
                lessons: [
                  LessonLearning(
                    id: 4,
                    title: 'Other video',
                    position: 1,
                    type: 'VIDEO',
                    isRequired: true,
                    body: '',
                    progress: progress(),
                  ),
                ],
              ),
            ],
          ),
        ),
        protectedVideoControllerProvider.overrideWithValue((media) {
          requests.add(media);
          final player = Player(
            platformBacked: platformBacked,
            initialization: initialization,
            mediaDuration: mediaDuration,
          );
          players.add(player);
          return player;
        }),
      ],
    );
    router = GoRouter(
      initialLocation: '/video',
      routes: [
        GoRoute(
          path: '/video',
          builder: (_, state) => VideoLessonScreen(
            assignmentId: state.uri.queryParameters['assignment'] == '2'
                ? 2
                : 1,
            moduleId: 3,
            lessonId: state.uri.queryParameters['assignment'] == '2' ? 4 : 2,
          ),
        ),
        GoRoute(
          path: '/learning/assignments/1/modules/3/lessons',
          builder: (_, _) => const Scaffold(body: Text('Lessons')),
        ),
      ],
    );
  });
  tearDown(() {
    router.dispose();
    container.dispose();
    debugDefaultTargetPlatformOverride = null;
  });
  Future<void> show(
    WidgetTester tester, {
    ThemeMode mode = ThemeMode.light,
  }) async {
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: RepaintBoundary(
          key: const ValueKey('learner-page-preview'),
          child: MaterialApp.router(
            routerConfig: router,
            theme: AppTheme.lightTheme,
            darkTheme: AppTheme.darkTheme,
            themeMode: mode,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> play(WidgetTester tester) async {
    await tester.tap(find.byKey(const ValueKey('video-playback-action')));
    await tester.pump();
    await tester.pump();
  }

  Future<void> remove(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump();
    debugDefaultTargetPlatformOverride = null;
  }

  testWidgets(
    'expired playback offers explicit sign-in and no further playback action',
    (tester) async {
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(message: 'Your session has expired.', statusCode: 401),
      );
      await show(tester);
      await play(tester);
      expect(players, isEmpty);
      expect(find.byKey(const ValueKey('video-playback-action')), findsNothing);
      await tester.tap(find.text('Sign in again'));
      await tester.pumpAndSettle();
      expect(
        container.read(authControllerProvider),
        isA<AuthUnauthenticated>(),
      );
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await remove(tester);
    },
  );

  testWidgets(
    'authorization loss on a lesson refresh stops media and exposes sign-in recovery',
    (tester) async {
      await show(tester);
      await play(tester);
      detailError = ApiError(
        message: 'Your session has expired.',
        statusCode: 401,
      );
      container.invalidate(assignmentDetailProvider(1));
      await tester.pumpAndSettle();
      expect(players.single.value.isPlaying, isFalse);
      expect(find.byType(ProtectedVideoSurface), findsNothing);
      expect(find.text('Sign in again'), findsOneWidget);
      expect(detailReads, 2); // Cleanup does not retry the denied lesson read.
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          0,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await remove(tester);
    },
  );

  testWidgets(
    'replay media authorization failure offers sign-in without opening a watch session',
    (tester) async {
      assignmentStatus = 'COMPLETED';
      playbackMode = 'read_only_replay';
      lessonProgress = progress(watched: 80, completed: true);
      when(() => repository.protectedReplayMediaRequest(1, 2)).thenThrow(
        ApiError(message: 'Sign in to play this lesson.', statusCode: 401),
      );
      await show(tester);
      await play(tester);
      expect(find.text('Sign in again'), findsOneWidget);
      expect(players, isEmpty);
      verifyNever(
        () => repository.startPlaybackSession(
          any(),
          any(),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await remove(tester);
    },
  );

  for (final percent in [79.6, 79.99, 80.0]) {
    testWidgets(
      'confirmed $percent percent never rounds up or invents completion',
      (tester) async {
        lessonProgress = progress(watched: percent);
        await show(tester);
        expect(
          find.text('Watched coverage: ${percent.floor()}%'),
          findsOneWidget,
        );
        expect(find.text('${percent.floor()}% watched'), findsOneWidget);
        expect(find.text('Lesson completed'), findsNothing);
        final indicator = tester.widget<LinearProgressIndicator>(
          find.byType(LinearProgressIndicator),
        );
        expect(indicator.value, percent / 100);
        await remove(tester);
      },
    );
  }

  testWidgets(
    'fractional watch requirement is not rounded down to a met threshold',
    (tester) async {
      minimumWatchPercent = 80.5;
      lessonProgress = progress(watched: 80.49);
      await show(tester);
      expect(find.text('Watched coverage: 80%'), findsOneWidget);
      expect(find.text('Watch 80.5% to complete this lesson.'), findsOneWidget);
      expect(find.text('Lesson completed'), findsNothing);
      await remove(tester);
    },
  );

  for (final type in ['video', 'ViDeO']) {
    testWidgets('plays video lesson with $type type', (tester) async {
      lessonType = type;
      try {
        await show(tester);
        expect(find.text('Protected lesson'), findsOneWidget);
        await play(tester);
        expect(players.single.value.isPlaying, isTrue);
        verify(
          () => repository.startPlaybackSession(
            1,
            2,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
      } finally {
        await remove(tester);
      }
    });
  }

  testWidgets(
    'starts paused; session precedes authenticated media; heartbeats credit only server values',
    (tester) async {
      await show(tester);
      expect(players, isEmpty);
      verifyNever(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await play(tester);
      expect(players.single.value.isPlaying, isTrue);
      expect(requests.single.headers['Authorization'], 'Bearer qa-token');
      players.single.value = players.single.value.copyWith(
        position: const Duration(seconds: 10),
      );
      await tester.pump(const Duration(seconds: 10));
      await tester.pump();
      verify(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          10.0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      expect(find.text('Lesson completed'), findsNothing);
      await remove(tester);
    },
  );

  testWidgets(
    'a native stop before fractional end sends the final observed position once',
    (tester) async {
      declaredVideoDuration = 449;
      mediaDuration = const Duration(milliseconds: 448006);
      lessonProgress = progress(
        resume: 0.336,
        watched: 99.732,
        duration: 448.005,
        recovery: 446.797,
      );
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          position: 446.797,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => progress(
          resume: 446.797,
          watched: 99.732,
          duration: 448.005,
          recovery: 446.797,
        ),
      );
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          448.005,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => progress(
          resume: 448.005,
          watched: 100,
          duration: 448.005,
          completed: true,
        ),
      );
      await show(tester);
      await play(tester);
      final player = players.single;
      expect(player.value.position, const Duration(milliseconds: 446797));
      player.value = player.value.copyWith(
        position: const Duration(milliseconds: 447905),
        isPlaying: false,
      );
      await tester.pump(const Duration(milliseconds: 50));
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      player.value = player.value.copyWith(
        position: mediaDuration,
        isCompleted: true,
      );
      await tester.pumpAndSettle();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          448.005,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(
        tester
            .widget<ProtectedVideoSurface>(find.byType(ProtectedVideoSurface))
            .completed,
        isTrue,
      );
      await remove(tester);
    },
  );

  testWidgets(
    'pause cancels heartbeats and resume creates fresh media at server resume',
    (tester) async {
      await show(tester);
      await play(tester);
      players.first.value = players.first.value.copyWith(
        position: const Duration(seconds: 12),
      );
      await tester.tap(find.byKey(const ValueKey('video-playback-action')));
      await tester.pump();
      await tester.pump();
      await tester.pump(const Duration(seconds: 20));
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => progress(resume: 11, watched: 11));
      await play(tester);
      expect(players.first.disposed, isTrue);
      expect(players.last.value.position, const Duration(seconds: 11));
      await remove(tester);
    },
  );

  testWidgets(
    'completed endpoint replay starts at zero and keeps server credit',
    (tester) async {
      lessonProgress = progress(resume: 99.6, watched: 80, completed: true);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          position: 0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => progress(resume: 0, watched: 80, completed: true),
      );
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => progress(resume: 100, watched: 80, completed: true),
      );
      await show(tester);
      await play(tester);
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          position: 0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verifyNever(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      expect(players.single.value.position, Duration.zero);
      expect(players.single.value.isPlaying, isTrue);
      expect(find.text('Lesson completed'), findsOneWidget);
      players.single.value = players.single.value.copyWith(
        position: const Duration(seconds: 100),
        isPlaying: false,
        isCompleted: true,
      );
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Lesson completed'), findsOneWidget);
      await remove(tester);
    },
  );

  testWidgets(
    'native duration reveals endpoint and restarts only after close',
    (tester) async {
      lessonProgress = progress(resume: 68.624, watched: 55, completed: true);
      mediaDuration = const Duration(milliseconds: 68650);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => progress(resume: 68.624, watched: 55, completed: true),
      );
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => progress(resume: 68.624, watched: 55, completed: true),
      );
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          position: 0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async =>
            progress(session: 8, resume: 0, watched: 55, completed: true),
      );
      when(() => repository.protectedMediaRequest(1, 2, 8)).thenAnswer(
        (_) async => ProtectedMediaRequest(
          uri: Uri.parse('https://qa.invalid/sessions/8/media/'),
          headers: {'Authorization': 'Bearer qa-token'},
        ),
      );
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          8,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async =>
            progress(session: 8, resume: 0, watched: 55, completed: true),
      );
      await show(tester);
      await play(tester);
      expect(players.length, 2);
      expect(players.first.disposed, isTrue);
      expect(players.last.value.position, Duration.zero);
      expect(players.last.value.isPlaying, isTrue);
      verifyInOrder([
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
        () => repository.startPlaybackSession(
          1,
          2,
          position: 0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ]);
      expect(find.text('Lesson completed'), findsOneWidget);
      await remove(tester);
    },
  );

  testWidgets('failed metadata replay cleanup never opens another session', (
    tester,
  ) async {
    lessonProgress = progress(resume: 68.624, watched: 55, completed: true);
    mediaDuration = const Duration(milliseconds: 68650);
    when(
      () => repository.startPlaybackSession(
        1,
        2,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer(
      (_) async => progress(resume: 68.624, watched: 55, completed: true),
    );
    when(
      () => repository.endPlaybackSession(
        1,
        2,
        7,
        any(),
        completedNormally: false,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenThrow(ApiError.timeout());
    await show(tester);
    await play(tester);
    verifyNever(
      () => repository.startPlaybackSession(
        1,
        2,
        position: 0,
        cancelToken: any(named: 'cancelToken'),
      ),
    );
    expect(players.single.value.isPlaying, isFalse);
    expect(find.textContaining('connection timed out'), findsWidgets);
    await remove(tester);
  });

  testWidgets('backgrounding closes; foreground does not autoplay', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pump();
    await tester.pump();
    expect(players.single.value.isPlaying, isFalse);
    verify(
      () => repository.endPlaybackSession(
        1,
        2,
        7,
        any(),
        completedNormally: false,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).called(1);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    expect(players.single.value.isPlaying, isFalse);
    await remove(tester);
  });

  testWidgets(
    'rendered Pause still pauses replay when native playback starts buffering',
    (tester) async {
      assignmentStatus = 'COMPLETED';
      playbackMode = 'read_only_replay';
      lessonProgress = progress(watched: 80, completed: true);
      await show(tester);
      await play(tester);
      final player = players.single;
      final pause = tester.widget<IconButton>(
        find.byKey(const ValueKey('video-playback-action')),
      );
      expect(pause.tooltip, 'Pause');
      final pausesBefore = player.pauseRequests;

      // Native events can arrive before the next Flutter frame updates the button.
      player.value = player.value.copyWith(
        position: const Duration(seconds: 9),
        isPlaying: false,
        isBuffering: true,
      );
      pause.onPressed!();
      await tester.pump();
      await tester.pump();
      expect(player.pauseRequests, pausesBefore + 1);
      expect(players, hasLength(1));
      expect(player.disposed, isFalse);
      expect(player.value.isPlaying, isFalse);
      player.value = player.value.copyWith(isBuffering: false);
      await tester.pumpAndSettle();
      final resume = find.byKey(const ValueKey('video-playback-action'));
      expect(resume.hitTestable(), findsOneWidget);
      expect(tester.widget<IconButton>(resume).tooltip, 'Resume video');
      expect(tester.widget<IconButton>(resume).onPressed, isNotNull);
      await remove(tester);
      verify(() => repository.protectedReplayMediaRequest(1, 2)).called(1);
      verifyNoMoreInteractions(repository);
    },
  );

  testWidgets(
    'rendered Pause closes tracked playback once without restarting during buffering',
    (tester) async {
      await show(tester);
      await play(tester);
      final player = players.single;
      final pause = tester.widget<IconButton>(
        find.byKey(const ValueKey('video-playback-action')),
      );
      expect(pause.tooltip, 'Pause');
      final pausesBefore = player.pauseRequests;
      player.value = player.value.copyWith(isPlaying: false, isBuffering: true);
      pause.onPressed!();
      await tester.pump();
      await tester.pump();
      expect(player.pauseRequests, pausesBefore + 1);
      expect(players, hasLength(1));
      expect(player.disposed, isFalse);
      expect(player.value.isPlaying, isFalse);
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await remove(tester);
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
    },
  );

  testWidgets(
    'completed assignment replay has no sessions, heartbeat or credit writes',
    (tester) async {
      assignmentStatus = 'COMPLETED';
      playbackMode = 'read_only_replay';
      lessonProgress = progress(resume: 99.6, watched: 80, completed: true);
      await show(tester);
      expect(find.textContaining('Read-only replay.'), findsOneWidget);
      await play(tester);
      expect(players.single.value.position, Duration.zero);
      expect(players.single.value.isPlaying, isTrue);
      expect(requests.single.uri.path, endsWith('/replay/media/'));
      players.single.value = players.single.value.copyWith(
        position: const Duration(seconds: 9),
      );
      await tester.pump(const Duration(seconds: 11));
      await tester.tap(find.byKey(const ValueKey('cinematic-video-stage')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('video-playback-action')));
      await tester.pumpAndSettle();
      await play(tester);
      expect(players.last.value.position, const Duration(seconds: 9));
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(4);
      await tester.pump();
      await tester.pump();
      expect(players.last.value.position, const Duration(seconds: 4));
      expect(players.last.value.isPlaying, isTrue);
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(70);
      await tester.pump();
      await tester.pump();
      expect(players.last.value.position, const Duration(seconds: 70));
      expect(players.last.value.isPlaying, isTrue);
      final surface = tester.widget<ProtectedVideoSurface>(
        find.byType(ProtectedVideoSurface),
      );
      expect(surface.coveragePercent, 80);
      expect(surface.completed, isTrue);
      players.last.value = players.last.value.copyWith(
        position: const Duration(seconds: 100),
        isPlaying: false,
        isCompleted: true,
      );
      await tester.pumpAndSettle();
      await play(tester);
      expect(players.last.value.position, Duration.zero);
      expect(find.text('Lesson completed'), findsOneWidget);
      await remove(tester);
      verify(() => repository.protectedReplayMediaRequest(1, 2)).called(3);
      verifyNoMoreInteractions(repository);
    },
  );

  testWidgets(
    'replay errors and account changes stop media without progress writes',
    (tester) async {
      assignmentStatus = 'COMPLETED';
      playbackMode = 'read_only_replay';
      lessonProgress = progress(resume: 99.6, watched: 80, completed: true);
      await show(tester);
      await play(tester);
      players.single.value = players.single.value.copyWith(
        errorDescription: 'HTTP 403',
      );
      await tester.pumpAndSettle();
      expect(players.single.value.isPlaying, isFalse);
      expect(find.textContaining('Replay is unavailable'), findsWidgets);
      auth.change(AuthUnauthenticated());
      await tester.pumpAndSettle();
      expect(players.single.disposed, isTrue);
      expect(find.text('Protected lesson'), findsNothing);
      await remove(tester);
      verify(() => repository.protectedReplayMediaRequest(1, 2)).called(1);
      verifyNoMoreInteractions(repository);
    },
  );

  testWidgets('unavailable playback mode never loads media', (tester) async {
    assignmentStatus = 'COMPLETED';
    playbackMode = 'unavailable';
    await show(tester);
    final button = tester.widget<IconButton>(
      find.byKey(const ValueKey('video-playback-action')),
    );
    expect(button.onPressed, isNull);
    expect(players, isEmpty);
    await remove(tester);
    verifyNoMoreInteractions(repository);
  });

  testWidgets(
    'native replay seek failure is controlled and never writes progress',
    (tester) async {
      assignmentStatus = 'COMPLETED';
      playbackMode = 'read_only_replay';
      lessonProgress = progress(resume: 99.6, watched: 80, completed: true);
      await show(tester);
      await play(tester);
      players.single.rejectSeeks = true;
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(4);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(players.single.value.isPlaying, isFalse);
      expect(find.textContaining('Replay is unavailable'), findsWidgets);
      await remove(tester);
      verify(() => repository.protectedReplayMediaRequest(1, 2)).called(1);
      verifyNoMoreInteractions(repository);
    },
  );

  testWidgets('exit waits for session closure before navigation', (
    tester,
  ) async {
    final ended = Completer<LessonProgress>();
    when(
      () => repository.endPlaybackSession(
        1,
        2,
        7,
        any(),
        completedNormally: false,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((_) => ended.future);
    await show(tester);
    await play(tester);
    await tester.tap(find.byTooltip('Back to lessons'));
    await tester.pump();
    expect(find.text('Lessons'), findsNothing);
    ended.complete(progress());
    await tester.pumpAndSettle();
    expect(find.text('Lessons'), findsOneWidget);
    await remove(tester);
  });

  testWidgets(
    'rejects unwatched forward seek and allows confirmed watched backward seek',
    (tester) async {
      lessonProgress = progress(resume: 20, watched: 20);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      await show(tester);
      await play(tester);
      players.single.value = players.single.value.copyWith(
        position: const Duration(seconds: 20),
      );
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(80);
      await tester.pump();
      await tester.pump();
      expect(players.single.value.position, const Duration(seconds: 20));
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      expect(
        find.text('Move through unwatched video by playing it.'),
        findsOneWidget,
      );
      await tester.pump(const Duration(seconds: 4));
      await tester.pump(const Duration(milliseconds: 220));
      expect(
        tester
            .widget<ProtectedVideoSurface>(find.byType(ProtectedVideoSurface))
            .controlsVisible,
        isFalse,
      );
      expect(
        find.text('Move through unwatched video by playing it.'),
        findsOneWidget,
      );
      await tester.pump(const Duration(seconds: 1));
      expect(
        find.text('Move through unwatched video by playing it.'),
        findsNothing,
      );
      await tester.tap(find.byKey(const ValueKey('cinematic-video-stage')));
      await tester.pump();
      expect(
        find.text('Move through unwatched video by playing it.'),
        findsNothing,
      );
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(10);
      await tester.pump();
      await tester.pump();
      expect(players.single.value.position, const Duration(seconds: 10));
      verify(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          10,
          seek: true,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await remove(tester);
    },
  );

  testWidgets(
    'background during a pending native seek closes at the approved observation',
    (tester) async {
      lessonProgress = progress(resume: 20, watched: 50);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          20,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      await show(tester);
      await play(tester);
      final player = players.single;
      final pendingSeek = Completer<void>();
      player.seekAcknowledgement = pendingSeek;
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(40);
      await tester.pump();
      await tester.pump();
      expect(player.value.position, const Duration(seconds: 40));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          20,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      pendingSeek.complete();
      await tester.pump();
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          40,
          seek: true,
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(player.value.isPlaying, isFalse);
      await remove(tester);
    },
  );

  // These exercise client rejection with server-confirmed fixture coverage.
  // Backend coverage validation remains authoritative and is not tested here.
  testWidgets(
    'rapid chained unwatched seeks never reach the player or credit coverage',
    (tester) async {
      lessonProgress = progress(resume: 20, watched: 20);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      await show(tester);
      await play(tester);
      final player = players.single;
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verify(() => repository.protectedMediaRequest(1, 2, 7)).called(1);

      for (final targets in [
        [40.0, 70.0, 95.0],
        [25.0, 60.0, 99.0],
      ]) {
        final slider = tester.widget<Slider>(find.byType(Slider));
        for (final target in targets) {
          slider.onChanged!(target);
        }
        verifyNever(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: any(named: 'seek'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        // No fake-time delay between release callbacks: the first seek holds
        // the observation boundary while later requests arrive.
        for (final target in targets) {
          slider.onChangeEnd!(target);
        }
        await tester.pump();
        await tester.pump();
        verifyNever(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: any(named: 'seek'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        expect(player.value.position, const Duration(seconds: 20));

        expect(player.seekRequests, [const Duration(seconds: 20)]);
        expect(player.value.isPlaying, isTrue);
        expect(player.disposed, isFalse);
        expect(
          find.text('Move through unwatched video by playing it.'),
          findsOneWidget,
        );
        expect(find.text('Watched coverage: 20%'), findsOneWidget);
        expect(find.text('Lesson completed'), findsNothing);
        expect(
          tester
              .widget<LinearProgressIndicator>(
                find.byType(LinearProgressIndicator),
              )
              .value,
          .2,
        );
        final surface = tester.widget<ProtectedVideoSurface>(
          find.byType(ProtectedVideoSurface),
        );
        expect(surface.busy, isFalse);
        expect(surface.canPlay, isTrue);
        expect(tester.widget<Slider>(find.byType(Slider)).value, 20);
        expect(tester.widget<Slider>(find.byType(Slider)).onChanged, isNotNull);
        verifyNoMoreInteractions(repository);
      }
      expect(tester.takeException(), isNull);
      await remove(tester);
    },
  );

  testWidgets(
    'watched backward seek followed by unwatched forward seeks keeps valid baseline',
    (tester) async {
      lessonProgress = progress(resume: 20, watched: 20);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      await show(tester);
      await play(tester);
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verify(() => repository.protectedMediaRequest(1, 2, 7)).called(1);
      tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(10);
      await tester.pump();
      await tester.pump();
      expect(players.single.value.position, const Duration(seconds: 10));
      verifyInOrder([
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          20,
          cancelToken: any(named: 'cancelToken'),
        ),
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          10,
          seek: true,
          cancelToken: any(named: 'cancelToken'),
        ),
      ]);

      // Try again as soon as the valid seek finishes, without advancing time.
      for (final target in [80.0, 95.0]) {
        tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(target);
        await tester.pump();
        await tester.pump();
        expect(players.single.value.position, const Duration(seconds: 10));
        expect(players.single.value.isPlaying, isTrue);
        expect(
          find.text('Move through unwatched video by playing it.'),
          findsOneWidget,
        );
      }
      expect(players.single.seekRequests, [
        const Duration(seconds: 20),
        const Duration(seconds: 10),
      ]);
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(that: greaterThan(20)),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      verifyNoMoreInteractions(repository);
      expect(find.text('Watched coverage: 20%'), findsOneWidget);
      expect(find.text('Lesson completed'), findsNothing);
      final surface = tester.widget<ProtectedVideoSurface>(
        find.byType(ProtectedVideoSurface),
      );
      expect(surface.busy, isFalse);
      expect(surface.canPlay, isTrue);
      expect(tester.widget<Slider>(find.byType(Slider)).value, 10);
      expect(tester.takeException(), isNull);
      await remove(tester);
    },
  );

  Future<void> rejectSeek(WidgetTester tester) async {
    tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(80);
    await tester.pump();
    await tester.pump();
    expect(
      find.text('Move through unwatched video by playing it.'),
      findsOneWidget,
    );
  }

  testWidgets('seek warning expires after pause changes playback generation', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    await rejectSeek(tester);
    await tester.pump(const Duration(seconds: 2));
    await tester.tap(find.byKey(const ValueKey('video-playback-action')));
    await tester.pumpAndSettle();
    expect(players.single.value.isPlaying, isFalse);
    await tester.pump(const Duration(seconds: 3));
    expect(
      find.text('Move through unwatched video by playing it.'),
      findsNothing,
    );
    await remove(tester);
  });

  testWidgets('new seek warning receives its own full expiry interval', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    await rejectSeek(tester);
    await tester.pump(const Duration(seconds: 3));
    await rejectSeek(tester);
    await tester.pump(const Duration(seconds: 2));
    expect(
      find.text('Move through unwatched video by playing it.'),
      findsOneWidget,
    );
    await tester.pump(const Duration(seconds: 3));
    expect(
      find.text('Move through unwatched video by playing it.'),
      findsNothing,
    );
    await remove(tester);
  });

  testWidgets('seek warning expiry cannot clear a replacement blocking error', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    await rejectSeek(tester);
    players.single.value = players.single.value.copyWith(
      errorDescription: 'Decoder failed',
    );
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 6));
    expect(
      find.text(
        'Video is unavailable. Try again or contact your training coordinator.',
      ),
      findsOneWidget,
    );
    await remove(tester);
  });

  for (final navigate in [false, true]) {
    testWidgets(
      'pending seek warning is safe on ${navigate ? 'navigation' : 'disposal'}',
      (tester) async {
        await show(tester);
        await play(tester);
        await rejectSeek(tester);
        if (navigate) {
          await tester.tap(find.byTooltip('Back to lessons'));
          await tester.pumpAndSettle();
          expect(find.text('Lessons'), findsOneWidget);
        } else {
          await remove(tester);
        }
        await tester.pump(const Duration(seconds: 6));
        expect(tester.takeException(), isNull);
        if (navigate) await remove(tester);
      },
    );
  }

  for (final status in [401, 403, 404, 409]) {
    testWidgets('denied session $status never initializes media', (
      tester,
    ) async {
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(message: 'Playback access denied', statusCode: status),
      );
      await show(tester);
      await play(tester);
      expect(players, isEmpty);
      expect(find.text('Playback access denied'), findsOneWidget);
      await remove(tester);
    });
  }

  testWidgets(
    'network failure stops player and uses approved cleanup, not unsaved position',
    (tester) async {
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(ApiError(message: 'Network unavailable'));
      await show(tester);
      await play(tester);
      players.single.value = players.single.value.copyWith(
        position: const Duration(seconds: 10),
      );
      await tester.pump(const Duration(seconds: 10));
      await tester.pump();
      expect(players.single.value.isPlaying, isFalse);
      expect(find.text('Network unavailable'), findsOneWidget);
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          0,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await remove(tester);
    },
  );

  testWidgets(
    'slow initialization leaves observations due when playback advances',
    (tester) async {
      initialization = Completer<void>();
      await show(tester);
      await play(tester);
      await tester.pump(const Duration(seconds: 27));
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      initialization!.complete();
      await tester.pump();
      await tester.pump();
      final player = players.single;
      expect(player.value.isPlaying, isTrue);
      player.value = player.value.copyWith(
        position: const Duration(seconds: 1),
      );
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          1,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await tester.pump(const Duration(seconds: 4));
      expect(player.value.isPlaying, isTrue);
      expect(
        find.text('Playback session expired. Start again to resume.'),
        findsNothing,
      );
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      await remove(tester);
    },
  );

  testWidgets(
    'short playback intervals do not postpone observations after buffering',
    (tester) async {
      final observations = <double>[];
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((call) async {
        observations.add(call.positionalArguments[3] as double);
        return progress();
      });
      await show(tester);
      await play(tester);
      final player = players.single;
      for (var cycle = 1; cycle <= 4; cycle++) {
        player.value = player.value.copyWith(
          position: Duration(seconds: cycle * 3),
        );
        await tester.pump(const Duration(seconds: 3));
        player.value = player.value.copyWith(isBuffering: true);
        player.value = player.value.copyWith(isPlaying: false);
        final count = observations.length;
        await tester.pump(const Duration(seconds: 5));
        expect(observations, hasLength(count));
        player.value = player.value.copyWith(isBuffering: false);
        player.value = player.value.copyWith(isPlaying: true);
        await tester.pump();
        await tester.pump();
      }
      expect(player.value.isPlaying, isTrue);
      expect(observations, isNotEmpty);
      expect(observations.every((position) => position > 0), isTrue);
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await remove(tester);
    },
  );

  for (final retryWhileInitializing in [false, true]) {
    testWidgets(
      'initialization expiry and fresh retry (old initialization pending: $retryWhileInitializing)',
      (tester) async {
        final oldInitialization = Completer<void>();
        initialization = oldInitialization;
        await show(tester);
        await play(tester);
        await tester.pump(const Duration(seconds: 31));
        await tester.pump();
        expect(
          find.text('Playback session expired. Start again to resume.'),
          findsOneWidget,
        );
        verify(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            0,
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        if (!retryWhileInitializing) {
          oldInitialization.complete();
          await tester.pump();
          await tester.pump();
        }
        expect(players.single.value.isPlaying, isFalse);
        verifyNever(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: any(named: 'seek'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        verifyNever(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: any(named: 'completedNormally'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        verify(
          () => repository.startPlaybackSession(
            1,
            2,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        initialization = null;
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => progress(session: 8));
        when(() => repository.protectedMediaRequest(1, 2, 8)).thenAnswer(
          (_) async => ProtectedMediaRequest(
            uri: Uri.parse(
              'https://qa.invalid/api/v1/assignments/1/lessons/2/sessions/8/media/',
            ),
            headers: {'Authorization': 'Bearer qa-token'},
          ),
        );
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            8,
            any(),
            completedNormally: any(named: 'completedNormally'),
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => progress(session: 8));
        await play(tester);
        if (retryWhileInitializing) {
          oldInitialization.complete();
          await tester.pump();
          await tester.pump();
        }
        expect(players, hasLength(2));
        expect(players.first.disposed, isTrue);
        expect(players.last.value.isPlaying, isTrue);
        expect(requests.last.uri.path, endsWith('/sessions/8/media/'));
        verifyNever(
          () => repository.endPlaybackSession(
            1,
            2,
            8,
            any(),
            completedNormally: any(named: 'completedNormally'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        verify(
          () => repository.startPlaybackSession(
            1,
            2,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        await remove(tester);
      },
    );
  }

  testWidgets('a stalled native playing state cannot keep a session alive', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    await tester.pump(const Duration(seconds: 10));
    await tester.pump();
    await tester.pump(const Duration(seconds: 10));
    await tester.pump();
    await tester.pump(const Duration(seconds: 11));
    await tester.pump();
    verifyNever(
      () => repository.submitPlaybackHeartbeat(
        1,
        2,
        7,
        any(),
        seek: any(named: 'seek'),
        cancelToken: any(named: 'cancelToken'),
      ),
    );
    expect(
      find.text('Playback session expired. Start again to resume.'),
      findsOneWidget,
    );
    expect(find.text('Watched coverage: 0%'), findsOneWidget);
    await remove(tester);
  });

  testWidgets('buffering recovery keeps the session until playback resumes', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    final player = players.single;
    player.value = player.value.copyWith(isBuffering: true);
    player.value = player.value.copyWith(isPlaying: false);
    await tester.pump(const Duration(seconds: 12));
    verifyNever(
      () => repository.submitPlaybackHeartbeat(
        1,
        2,
        7,
        any(),
        seek: any(named: 'seek'),
        cancelToken: any(named: 'cancelToken'),
      ),
    );

    // Native buffering-end and playing events arrive separately.
    player.value = player.value.copyWith(isBuffering: false);
    await tester.pump(const Duration(seconds: 1));
    verifyNever(
      () => repository.endPlaybackSession(
        1,
        2,
        7,
        any(),
        completedNormally: any(named: 'completedNormally'),
        cancelToken: any(named: 'cancelToken'),
      ),
    );
    player.value = player.value.copyWith(isPlaying: true);
    await tester.pump();
    expect(player.value.isPlaying, isTrue);
    expect(find.text('Watched coverage: 0%'), findsOneWidget);
    player.value = player.value.copyWith(position: const Duration(seconds: 9));
    await tester.pump(const Duration(seconds: 10));
    await tester.pump();
    verify(
      () => repository.submitPlaybackHeartbeat(
        1,
        2,
        7,
        9,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).called(1);
    verify(
      () => repository.startPlaybackSession(
        1,
        2,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).called(1);
    expect(players, hasLength(1));
    expect(find.text('Watched coverage: 0%'), findsOneWidget);
    // Once recovery finishes, a genuine native pause must still close normally.
    player.value = player.value.copyWith(isPlaying: false);
    await tester.pump(const Duration(milliseconds: 250));
    await tester.pump();
    verify(
      () => repository.endPlaybackSession(
        1,
        2,
        7,
        any(),
        completedNormally: false,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).called(1);
    await remove(tester);
  });

  for (final interruption in ['explicit pause', 'background', 'error']) {
    testWidgets('$interruption still closes during buffering recovery', (
      tester,
    ) async {
      await show(tester);
      await play(tester);
      final player = players.single;
      player.value = player.value.copyWith(isBuffering: true);
      if (interruption != 'explicit pause') {
        player.value = player.value.copyWith(isPlaying: false);
        player.value = player.value.copyWith(isBuffering: false);
      }
      await tester.pump();
      switch (interruption) {
        case 'explicit pause':
          await tester.tap(find.byKey(const ValueKey('video-playback-action')));
        case 'background':
          tester.binding.handleAppLifecycleStateChanged(
            AppLifecycleState.paused,
          );
        case 'error':
          player.value = player.value.copyWith(
            errorDescription: 'Decoder failed',
          );
      }
      await tester.pump();
      await tester.pump();
      expect(player.value.isPlaying, isFalse);
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      if (interruption == 'background') {
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pump();
        expect(player.value.isPlaying, isFalse);
      }
      await remove(tester);
    });
  }

  testWidgets('buffering cancels heartbeat; expired session stops playback', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    players.single.value = players.single.value.copyWith(isBuffering: true);
    await tester.pump(const Duration(seconds: 31));
    await tester.pump();
    verifyNever(
      () => repository.submitPlaybackHeartbeat(
        1,
        2,
        7,
        any(),
        seek: any(named: 'seek'),
        cancelToken: any(named: 'cancelToken'),
      ),
    );
    expect(players.single.value.isPlaying, isFalse);
    expect(
      find.text('Playback session expired. Start again to resume.'),
      findsOneWidget,
    );
    await remove(tester);
  });

  testWidgets(
    'account switch discards delayed media initialization and hides previous lesson',
    (tester) async {
      initialization = Completer<void>();
      await show(tester);
      await play(tester);
      auth.change(AuthAuthenticated(employee('B')));
      await tester.pump();
      initialization!.complete();
      await tester.pump();
      await tester.pump();
      expect(find.text('Protected lesson'), findsNothing);
      expect(players.single.disposed, isTrue);
      expect(find.byType(VideoPlayer), findsNothing);
      await remove(tester);
    },
  );

  testWidgets('logout stops active video and removes protected content', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    auth.change(AuthUnauthenticated());
    await tester.pump();
    await tester.pump();
    expect(players.single.disposed, isTrue);
    expect(find.byType(VideoPlayer), findsNothing);
    expect(find.text('Protected lesson'), findsNothing);
    await remove(tester);
  });

  testWidgets(
    'route identity change closes old session and never reuses its media or credit',
    (tester) async {
      final ended = Completer<LessonProgress>();
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) => ended.future);
      await show(tester);
      await play(tester);
      router.go('/video?assignment=2');
      await tester.pump();
      await tester.pump();
      expect(players.single.disposed, isTrue);
      expect(find.byType(VideoPlayer), findsNothing);
      expect(find.text('Other video'), findsOneWidget);
      ended.complete(progress());
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          0,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      await remove(tester);
    },
  );

  for (final mode in [ThemeMode.light, ThemeMode.dark]) {
    testWidgets(
      'player stays dark with ${mode.name} surroundings across viewport sizes',
      (tester) async {
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        tester.platformDispatcher.textScaleFactorTestValue = 1.6;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        await show(tester, mode: mode);
        for (final size in [
          const Size(320, 568),
          const Size(390, 844),
          const Size(844, 390),
          const Size(768, 1024),
          const Size(1440, 900),
        ]) {
          tester.view.physicalSize = size;
          await tester.pumpAndSettle();
          expect(tester.takeException(), isNull);
          final surroundings = Theme.of(
            tester.element(find.text('Protected lesson')),
          );
          expect(
            surroundings.brightness,
            mode == ThemeMode.light ? Brightness.light : Brightness.dark,
          );
          final panel = tester.widget<Container>(
            find.byKey(const ValueKey('video-coverage-panel')),
          );
          expect(
            (panel.decoration! as BoxDecoration).color,
            surroundings.colorScheme.surfaceContainerLow,
          );
          expect(
            tester.widget<Scaffold>(find.byType(Scaffold)).backgroundColor,
            surroundings.scaffoldBackgroundColor,
          );
          expect(
            Theme.of(tester.element(find.byTooltip('Back to lessons')))
                .brightness,
            surroundings.brightness,
          );
          expect(
            Theme.of(
              tester.element(
                find.byKey(const ValueKey('video-playback-action')),
              ),
            ).brightness,
            Brightness.dark,
          );
          expect(
            tester.getSize(find.byType(Slider)).width,
            lessThan(size.width),
          );
          expect(
            find.text('Watch 80% to complete this lesson.'),
            findsOneWidget,
          );
          final colors = Theme.of(
            tester.element(find.byKey(const ValueKey('video-playback-action'))),
          ).colorScheme;
          double contrast(Color a, Color b) {
            final light = a.computeLuminance();
            final dark = b.computeLuminance();
            return (light + .05) / (dark + .05);
          }

          expect(
            contrast(colors.onSurface, colors.surface),
            greaterThanOrEqualTo(4.5),
          );
          expect(
            contrast(colors.primary, colors.onPrimary),
            greaterThanOrEqualTo(4.5),
          );
        }
        await remove(tester);
      },
    );
  }

  testWidgets(
    'changing app appearance preserves the active dark player and session',
    (tester) async {
      await show(tester);
      await play(tester);
      final player = players.single;
      await show(tester, mode: ThemeMode.dark);
      await show(tester, mode: ThemeMode.light);
      expect(players.single, same(player));
      expect(player.value.isPlaying, isTrue);
      expect(
        Theme.of(tester.element(find.text('Protected lesson'))).brightness,
        Brightness.light,
      );
      expect(
        Theme.of(tester.element(find.byType(ProtectedVideoSurface))).brightness,
        Brightness.dark,
      );
      verify(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await remove(tester);
    },
  );

  testWidgets(
    'background during delayed start closes the returned session without loading media',
    (tester) async {
      final started = Completer<LessonProgress>();
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) => started.future);
      await show(tester);
      await play(tester);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await tester.pump();
      started.complete(progress(resume: 15, watched: 15));
      await tester.pump();
      await tester.pump();
      expect(players, isEmpty);
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          15,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      verifyNever(() => repository.protectedMediaRequest(1, 2, 7));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await remove(tester);
    },
  );

  testWidgets(
    'native end reports closure but never awards completion locally',
    (tester) async {
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => progress(watched: 50));
      await show(tester);
      await play(tester);
      players.single.value = players.single.value.copyWith(
        position: const Duration(seconds: 100),
        isPlaying: false,
        isCompleted: true,
      );
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          100,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Watched coverage: 50%'), findsOneWidget);
      expect(find.text('Lesson completed'), findsNothing);
      await remove(tester);
    },
  );

  PlaybackPlatform useRealController() {
    final original = platform.VideoPlayerPlatform.instance;
    final playback = PlaybackPlatform();
    platform.VideoPlayerPlatform.instance = playback;
    platformBacked = true;
    addTearDown(() => platform.VideoPlayerPlatform.instance = original);
    return playback;
  }

  for (final stop in ['manual pause', 'background', 'buffering background']) {
    for (final returnedPosition in [98, 100]) {
      testWidgets(
        'real controller $stop pending position $returnedPosition cannot claim natural completion',
        (tester) async {
          final playback = useRealController();
          await show(tester);
          await play(tester);
          final player = players.single;
          playback.positions[player.playerId] = const Duration(seconds: 98);
          await tester.pump(const Duration(milliseconds: 100));
          expect(player.value.position, const Duration(seconds: 98));
          expect(player.value.isCompleted, isFalse);
          final position = Completer<Duration>();
          final paused = Completer<void>();
          playback.positionReply = position;
          playback.pauseReply = paused;
          final observations = playback.positionRequests;
          await tester.pump(const Duration(milliseconds: 100));
          expect(playback.positionRequests, observations + 1);
          if (stop == 'manual pause') {
            await tester.tap(
              find.byKey(const ValueKey('video-playback-action')),
            );
          } else {
            if (stop == 'buffering background') {
              playback.emit(
                player.playerId,
                platform.VideoEvent(
                  eventType: platform.VideoEventType.bufferingStart,
                ),
              );
            }
            tester.binding.handleAppLifecycleStateChanged(
              AppLifecycleState.paused,
            );
          }
          await tester.pump();
          expect(player.value.isPlaying, isFalse);
          expect(player.value.isCompleted, isFalse);
          verifyNever(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(),
              completedNormally: any(named: 'completedNormally'),
              cancelToken: any(named: 'cancelToken'),
            ),
          );
          position.complete(Duration(seconds: returnedPosition));
          await tester.pump();
          // The real controller's _updatePosition sets this flag without
          // a native completed event. Polling before end leaves it false.
          expect(player.value.isCompleted, returnedPosition == 100);
          expect(
            playback.nativeEvents.where(
              (event) => event.eventType == platform.VideoEventType.completed,
            ),
            isEmpty,
          );
          paused.complete();
          await tester.pump();
          await tester.pump();
          verify(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(that: closeTo(98, .00001)),
              completedNormally: false,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(1);
          expect(find.text('Watched coverage: 0%'), findsOneWidget);
          expect(find.text('Lesson completed'), findsNothing);
          if (stop != 'manual pause') {
            tester.binding.handleAppLifecycleStateChanged(
              AppLifecycleState.resumed,
            );
            await tester.pump();
            expect(player.value.isPlaying, isFalse);
          }
          await remove(tester);
          verifyNever(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(),
              completedNormally: any(named: 'completedNormally'),
              cancelToken: any(named: 'cancelToken'),
            ),
          );
          expect(tester.takeException(), isNull);
        },
      );
    }
  }

  for (final replay in [false, true]) {
    testWidgets(
      'real controller native completion preserves server completion (replay=$replay)',
      (tester) async {
        final playback = useRealController();
        final closed = Completer<LessonProgress>();
        if (replay) {
          assignmentStatus = 'COMPLETED';
          playbackMode = 'read_only_replay';
          lessonProgress = progress(resume: 100, watched: 80, completed: true);
        } else {
          when(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(),
              completedNormally: false,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) => closed.future);
        }
        await show(tester);
        await play(tester);
        final player = players.single;
        playback.positions[player.playerId] = const Duration(seconds: 98);
        await tester.pump(const Duration(milliseconds: 100));
        expect(player.value.isCompleted, isFalse);
        playback.emit(
          player.playerId,
          platform.VideoEvent(eventType: platform.VideoEventType.completed),
        );
        await tester.pump();
        await tester.pump();
        expect(player.value.isCompleted, isTrue);
        expect(player.value.isPlaying, isFalse);
        expect(
          playback.nativeEvents.where(
            (event) => event.eventType == platform.VideoEventType.completed,
          ),
          hasLength(1),
        );
        if (!replay) {
          expect(find.text('Watched coverage: 0%'), findsOneWidget);
          expect(find.text('Lesson completed'), findsNothing);
          verify(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              100,
              completedNormally: false,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(1);
          closed.complete(progress(resume: 99, watched: 80, completed: true));
          await tester.pump();
          await tester.pump();
        }
        final surface = tester.widget<ProtectedVideoSurface>(
          find.byType(ProtectedVideoSurface),
        );
        expect(surface.completed, isTrue);
        expect(surface.coveragePercent, 80);
        expect(find.text('Lesson completed'), findsOneWidget);
        // Duplicate native events after closure cannot create another write.
        playback.emit(
          player.playerId,
          platform.VideoEvent(eventType: platform.VideoEventType.completed),
        );
        await tester.pump();
        await remove(tester);
        if (replay) {
          verify(() => repository.protectedReplayMediaRequest(1, 2)).called(1);
        } else {
          verify(
            () => repository.startPlaybackSession(
              1,
              2,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(1);
          verify(() => repository.protectedMediaRequest(1, 2, 7)).called(1);
        }
        verifyNoMoreInteractions(repository);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets(
    'real controller position-only seek to last frame cannot claim natural completion',
    (tester) async {
      final playback = useRealController();
      await show(tester);
      await play(tester);
      // Exercise the plugin primitive, not the UI's seek authorization rules.
      // A position-derived flag is never evidence of watched coverage.
      await players.single.seekTo(const Duration(seconds: 100));
      await tester.pump();
      await tester.pump();
      expect(players.single.value.isCompleted, isTrue);
      expect(playback.seeks, contains(const Duration(seconds: 100)));
      expect(
        playback.nativeEvents.where(
          (event) => event.eventType == platform.VideoEventType.completed,
        ),
        isEmpty,
      );
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          100,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Lesson completed'), findsNothing);
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      await remove(tester);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'plugin pause-before-completed event closes once with unverified metadata before exit',
    (tester) async {
      await show(tester);
      await play(tester);
      final player = players.single;
      player.value = player.value.copyWith(
        position: const Duration(seconds: 100),
      );
      // video_player's completed handler calls pause() before setting
      // isCompleted. These are separate synchronous listener notifications.
      unawaited(player.pause());
      player.value = player.value.copyWith(isCompleted: true);
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          100,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Watched coverage: 0%'), findsOneWidget);
      expect(find.text('Lesson completed'), findsNothing);
      // A late position notification with a duplicate completion flag must
      // not close it again (a changed value actually notifies listeners).
      player.value = player.value.copyWith(
        position: const Duration(milliseconds: 99999),
        isCompleted: true,
      );
      await tester.tap(find.byTooltip('Back to lessons'));
      await tester.pumpAndSettle();
      expect(find.text('Lessons'), findsOneWidget);
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      expect(player.disposed, isTrue);
      expect(tester.takeException(), isNull);
      await remove(tester);
    },
  );

  testWidgets(
    'completion while native pause is pending keeps unverified metadata',
    (tester) async {
      await show(tester);
      await play(tester);
      final player = players.single;
      final paused = Completer<void>();
      player.pauseAcknowledgement = paused;
      player.value = player.value.copyWith(
        position: const Duration(seconds: 100),
        isPlaying: false,
      );
      await tester.pump();
      player.value = player.value.copyWith(isCompleted: true);
      await tester.pump();
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      paused.complete();
      await tester.pump();
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          100,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      expect(find.text('Lesson completed'), findsNothing);
      await remove(tester);
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'native stop without completion closes conservatively and ignores late completion',
    (tester) async {
      await show(tester);
      await play(tester);
      final player = players.single;
      player.value = player.value.copyWith(
        position: const Duration(seconds: 100),
        isPlaying: false,
      );
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pump();
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          100,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      // An end position alone is not a native completion event. Once the
      // server closure has happened, a late event cannot rewrite history.
      player.value = player.value.copyWith(isCompleted: true);
      await tester.pump();
      expect(find.text('Lesson completed'), findsNothing);
      await remove(tester);
      verifyNever(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: any(named: 'completedNormally'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
    },
  );

  for (final naturalEnd in [true, false]) {
    testWidgets(
      '${naturalEnd ? 'completion' : 'pause and background'} during pending heartbeat serializes one closure',
      (tester) async {
        final observation = Completer<LessonProgress>();
        when(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: any(named: 'seek'),
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) => observation.future);
        await show(tester);
        await play(tester);
        final player = players.single;
        player.value = player.value.copyWith(
          position: const Duration(seconds: 12),
        );
        await tester.pump(const Duration(seconds: 11));
        verify(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            12,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        if (naturalEnd) {
          player.value = player.value.copyWith(
            position: const Duration(seconds: 100),
            isPlaying: false,
            isCompleted: true,
          );
        } else {
          // Reveal controls without advancing the pending observation.
          await tester.tap(find.byKey(const ValueKey('cinematic-video-stage')));
          await tester.pump();
          await tester.tap(find.byKey(const ValueKey('video-playback-action')));
          tester.binding.handleAppLifecycleStateChanged(
            AppLifecycleState.paused,
          );
        }
        await tester.pump();
        verifyNever(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: any(named: 'completedNormally'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        expect(player.value.isPlaying, isFalse);
        observation.complete(progress(resume: 11, watched: 11));
        await tester.pump();
        await tester.pump();
        verify(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            naturalEnd ? 100 : 12,
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        // Only the server response counts, not the native end or heartbeat.
        expect(find.text('Watched coverage: 0%'), findsOneWidget);
        expect(find.text('Lesson completed'), findsNothing);
        await tester.pump(const Duration(seconds: 31));
        verifyNever(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: any(named: 'seek'),
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        if (!naturalEnd) {
          tester.binding.handleAppLifecycleStateChanged(
            AppLifecycleState.resumed,
          );
          await tester.pump();
          expect(player.value.isPlaying, isFalse);
          await play(tester);
          expect(player.disposed, isTrue);
          expect(players.last.value.isPlaying, isTrue);
          verify(
            () => repository.startPlaybackSession(
              1,
              2,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(2);
        }
        expect(tester.takeException(), isNull);
        await remove(tester);
      },
    );
  }

  for (final mode in ['tracked', 'read_only_replay']) {
    testWidgets(
      '$mode reopens exact saved end at zero without changing earned credit',
      (tester) async {
        lessonProgress = progress(resume: 100, watched: 80, completed: true);
        playbackMode = mode;
        assignmentStatus = mode == 'tracked' ? 'IN_PROGRESS' : 'COMPLETED';
        if (mode == 'tracked') {
          when(
            () => repository.startPlaybackSession(
              1,
              2,
              position: 0,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) async => progress(watched: 80, completed: true));
        }
        await show(tester);
        await play(tester);
        expect(players.single.value.position, Duration.zero);
        expect(players.single.value.isPlaying, isTrue);
        final surface = tester.widget<ProtectedVideoSurface>(
          find.byType(ProtectedVideoSurface),
        );
        expect(surface.coveragePercent, 80);
        expect(surface.completed, isTrue);
        expect(find.text('Lesson completed'), findsOneWidget);
        if (mode == 'tracked') {
          verify(
            () => repository.startPlaybackSession(
              1,
              2,
              position: 0,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(1);
          verify(() => repository.protectedMediaRequest(1, 2, 7)).called(1);
        } else {
          verify(() => repository.protectedReplayMediaRequest(1, 2)).called(1);
        }
        verifyNoMoreInteractions(repository);
        await remove(tester);
        if (mode == 'read_only_replay') verifyNoMoreInteractions(repository);
      },
    );
  }

  testWidgets('timeline drag suspends fade until interaction ends', (
    tester,
  ) async {
    await show(tester);
    await play(tester);
    final slider = find.byType(Slider);
    final opacity = find.ancestor(
      of: slider,
      matching: find.byType(AnimatedOpacity),
    );
    final drag = await tester.startGesture(tester.getCenter(slider));
    await tester.pump(const Duration(seconds: 5));
    expect(tester.widget<AnimatedOpacity>(opacity).opacity, 1);
    await drag.up();
    await tester.pumpAndSettle();
    expect(tester.widget<AnimatedOpacity>(opacity).opacity, 1);
    await tester.pump(const Duration(seconds: 4));
    expect(tester.widget<AnimatedOpacity>(opacity).opacity, 0);
    await remove(tester);
  });

  testWidgets('preparation and paused status reflect the actual player state', (
    tester,
  ) async {
    initialization = Completer<void>();
    await show(tester);
    expect(find.text('Ready to play'), findsOneWidget);
    await play(tester);
    expect(find.text('Preparing video'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    initialization!.complete();
    await tester.pump();
    await tester.pump();
    expect(find.text('Playing'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('video-playback-action')));
    await tester.pump();
    await tester.pump();
    expect(find.text('Playing'), findsNothing);
    expect(find.text('Paused'), findsOneWidget);
    expect(find.text('Watched coverage: 0%'), findsOneWidget);
    await remove(tester);
  });

  testWidgets(
    'keyboard focus keeps controls visible and shows a focus outline',
    (tester) async {
      final previous = FocusManager.instance.highlightStrategy;
      FocusManager.instance.highlightStrategy =
          FocusHighlightStrategy.alwaysTraditional;
      addTearDown(() => FocusManager.instance.highlightStrategy = previous);
      await show(tester);
      await play(tester);
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pump();
      final button = tester.widget<IconButton>(
        find.byKey(const ValueKey('video-playback-action')),
      );
      expect(button.style!.side!.resolve({WidgetState.focused})!.width, 2);
      await tester.pump(const Duration(seconds: 5));
      expect(
        tester.widget<AnimatedOpacity>(find.byType(AnimatedOpacity)).opacity,
        1,
      );
      await remove(tester);
    },
  );

  testWidgets('accessibility navigation keeps playback controls visible', (
    tester,
  ) async {
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        FakeAccessibilityFeatures(accessibleNavigation: true);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await show(tester);
    await play(tester);
    await tester.pump(const Duration(seconds: 5));
    expect(
      tester.widget<AnimatedOpacity>(find.byType(AnimatedOpacity)).opacity,
      1,
    );
    await remove(tester);
  });

  for (final leaveGroup in [false, true]) {
    testWidgets(
      leaveGroup
          ? 'slider and button traversal retains focus then restores auto-hide outside'
          : 'focused pause button remains visible beyond the auto-hide timeout',
      (tester) async {
        final previous = FocusManager.instance.highlightStrategy;
        FocusManager.instance.highlightStrategy =
            FocusHighlightStrategy.alwaysTraditional;
        addTearDown(() => FocusManager.instance.highlightStrategy = previous);
        await show(tester);
        await play(tester);
        final playerFocus = find
            .ancestor(
              of: find.byType(VideoPlayer),
              matching: find.byType(FocusableActionDetector),
            )
            .first;
        final group = tester
            .element(playerFocus)
            .findAncestorWidgetOfExactType<Focus>()!;
        expect(group.canRequestFocus, isFalse);
        expect(group.skipTraversal, isTrue);
        final frame = find
            .descendant(of: playerFocus, matching: find.byType(Container))
            .first;
        Focus.of(tester.element(frame)).requestFocus();
        await tester.pump();

        bool focusedWithin(Finder control) => find
            .descendant(
              of: control,
              matching: find.byElementPredicate(
                (element) =>
                    element == FocusManager.instance.primaryFocus?.context,
              ),
              matchRoot: true,
            )
            .evaluate()
            .isNotEmpty;

        Future<void> tab({bool backwards = false}) async {
          if (backwards) {
            await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
          }
          await tester.sendKeyEvent(LogicalKeyboardKey.tab);
          if (backwards) {
            await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
          }
          await tester.pump();
        }

        final slider = find.byType(Slider);
        final button = find.byKey(const ValueKey('video-playback-action'));
        await tab();
        expect(focusedWithin(slider), isTrue);
        await tab();
        expect(focusedWithin(button), isTrue);
        await tester.pump(const Duration(seconds: 5));
        expect(
          tester.widget<AnimatedOpacity>(find.byType(AnimatedOpacity)).opacity,
          1,
        );
        expect(focusedWithin(button), isTrue);

        if (leaveGroup) {
          await tab(backwards: true);
          expect(focusedWithin(slider), isTrue);
          await tester.pump(const Duration(seconds: 5));
          expect(
            tester
                .widget<AnimatedOpacity>(find.byType(AnimatedOpacity))
                .opacity,
            1,
          );
          expect(focusedWithin(slider), isTrue);
          await tab();
          expect(focusedWithin(button), isTrue);
          await tab();
          expect(focusedWithin(find.byTooltip('Back to lessons')), isTrue);
          await tester.pump(const Duration(seconds: 5));
          expect(
            tester
                .widget<AnimatedOpacity>(find.byType(AnimatedOpacity))
                .opacity,
            0,
          );
          expect(focusedWithin(find.byTooltip('Back to lessons')), isTrue);
        }
        await remove(tester);
      },
    );
  }

  for (final playing in [false, true]) {
    testWidgets(
      'central touch shortcut has one stable accessible playback action (playing=$playing)',
      (tester) async {
        final semantics = tester.ensureSemantics();
        final player = Player();
        addTearDown(player.dispose);
        try {
          await player.initialize();
          player.value = player.value.copyWith(isPlaying: playing);
          final requests = <bool>[];
          await tester.pumpWidget(
            MaterialApp(
              home: Scaffold(
                body: ProtectedVideoSurface(
                  controller: player,
                  busy: false,
                  controlsVisible: true,
                  canPlay: true,
                  canSeek: true,
                  fullscreen: false,
                  onToggleControls: () {},
                  onPlaybackRequested: requests.add,
                  onSeek: (_) {},
                  onScrubbingChanged: (_) {},
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
          final bottom = find.byKey(const ValueKey('video-playback-action'));
          final central = find.byKey(
            const ValueKey('video-central-playback-action'),
          );
          expect(bottom, findsOneWidget);
          expect(central, findsOneWidget);
          final label = tester.widget<IconButton>(bottom).tooltip!;
          // The stationary button owns keyboard and assistive-technology actions.
          final actions = tester.semantics
              .simulatedAccessibilityTraversal()
              .where((node) => node.getSemanticsData().tooltip == label);
          expect(actions, hasLength(1));
          expect(actions.single.id, tester.getSemantics(bottom).id);
          expect(
            tester
                .getSemantics(bottom)
                .getSemanticsData()
                .flagsCollection
                .isButton,
            isTrue,
          );
          expect(
            tester
                .widget<ExcludeFocus>(
                  find
                      .ancestor(
                        of: central,
                        matching: find.byType(ExcludeFocus),
                      )
                      .first,
                )
                .excluding,
            isTrue,
          );
          final focus = tester.widget<IconButton>(bottom).focusNode!;
          focus.requestFocus();
          await tester.pump();
          await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
          await tester.sendKeyEvent(LogicalKeyboardKey.tab);
          await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
          await tester.pump();
          expect(
            find.descendant(
              of: find.byType(Slider),
              matching: find.byElementPredicate(
                (element) =>
                    element == FocusManager.instance.primaryFocus?.context,
              ),
              matchRoot: true,
            ),
            findsOneWidget,
          );
          await tester.sendKeyEvent(LogicalKeyboardKey.tab);
          await tester.pump();
          expect(focus.hasFocus, isTrue);
          for (final control in [bottom, central]) {
            expect(tester.getSize(control).width, greaterThanOrEqualTo(48));
            expect(tester.getSize(control).height, greaterThanOrEqualTo(48));
            await tester.tap(control);
            await tester.pump();
            expect(requests, [!playing]);
            requests.clear();
            expect(focus.hasFocus, isTrue);
          }
          for (final key in [
            LogicalKeyboardKey.enter,
            LogicalKeyboardKey.space,
          ]) {
            await tester.sendKeyEvent(key);
            await tester.pump();
            expect(requests, [!playing]);
            requests.clear();
          }
          expect(tester.takeException(), isNull);
        } finally {
          semantics.dispose();
          await remove(tester);
        }
      },
    );
  }

  testWidgets(
    'hidden and fading player actions cannot receive focus, semantics or playback taps',
    (tester) async {
      final semantics = tester.ensureSemantics();
      final player = Player();
      addTearDown(player.dispose);
      try {
        await player.initialize();
        player.value = player.value.copyWith(isPlaying: true);
        final requests = <bool>[];
        var toggles = 0;
        Future<void> surface(bool visible) async {
          await tester.pumpWidget(
            MaterialApp(
              home: Scaffold(
                body: ProtectedVideoSurface(
                  controller: player,
                  busy: false,
                  controlsVisible: visible,
                  canPlay: true,
                  canSeek: true,
                  fullscreen: false,
                  onToggleControls: () => toggles++,
                  onPlaybackRequested: requests.add,
                  onSeek: (_) {},
                  onScrubbingChanged: (_) {},
                ),
              ),
            ),
          );
          await tester.pump();
        }

        await surface(true);
        final bottom = find.byKey(const ValueKey('video-playback-action'));
        final central = find.byKey(
          const ValueKey('video-central-playback-action'),
        );
        final focus = tester.widget<IconButton>(bottom).focusNode!;
        await surface(false);
        // Assert during the fade, before the controls become transparent.
        final opacity = tester.widget<AnimatedOpacity>(
          find.byType(AnimatedOpacity),
        );
        expect(opacity.opacity, 0);
        expect(
          tester.semantics.simulatedAccessibilityTraversal().where(
            (node) => node.getSemanticsData().tooltip == 'Pause',
          ),
          isEmpty,
        );
        expect(
          tester.semantics.simulatedAccessibilityTraversal().where(
            (node) =>
                node.getSemanticsData().label.contains('Playback position'),
          ),
          isEmpty,
        );
        for (final control in [bottom, central]) {
          expect(control.hitTestable(), findsNothing);
        }
        focus.requestFocus();
        await tester.pump();
        expect(focus.hasFocus, isFalse);
        await tester.tapAt(tester.getCenter(central));
        await tester.pump();
        expect(requests, isEmpty);
        expect(toggles, 1);
        await tester.pumpAndSettle();
        expect(
          tester.semantics.simulatedAccessibilityTraversal().where(
            (node) => node.getSemanticsData().tooltip == 'Pause',
          ),
          isEmpty,
        );
        expect(tester.takeException(), isNull);
      } finally {
        semantics.dispose();
        await remove(tester);
      }
    },
  );

  testWidgets(
    'completed presentation comes only from confirmed server progress',
    (tester) async {
      when(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          any(),
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => progress(watched: 80, completed: true));
      await show(tester);
      await play(tester);
      expect(find.text('Lesson completed'), findsNothing);
      await tester.tap(find.byKey(const ValueKey('video-playback-action')));
      await tester.pump();
      await tester.pump();
      expect(find.text('Lesson completed'), findsOneWidget);
      expect(
        tester
            .widget<LinearProgressIndicator>(
              find.byType(LinearProgressIndicator),
            )
            .value,
        .8,
      );
      await remove(tester);
    },
  );

  for (final playing in [false, true]) {
    testWidgets(
      'cinematic learner page ${playing ? 'playing' : 'paused'} preview',
      (tester) async {
        await loadPlayerPreviewFonts(tester);
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(412, 915);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => progress(resume: 55, watched: 74));
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => progress(resume: 55, watched: 74));
        await show(tester);
        await play(tester);
        if (!playing) {
          await tester.tap(find.byKey(const ValueKey('video-playback-action')));
        }
        await tester.pumpAndSettle();
        expect(find.text('Watched coverage: 74%'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('video-playback-action')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
        await capturePlayerPreview(
          tester,
          const ValueKey('learner-page-preview'),
          'screen_portrait_${playing ? 'playing' : 'paused'}',
        );
        await remove(tester);
      },
    );
  }

  testWidgets('Android fullscreen and secure lease are restored on exit', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    const channel = MethodChannel('gardensneed/protected_video');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
      call,
    ) async {
      calls.add(call);
      return call.method == 'acquire' ? 9 : null;
    });
    addTearDown(
      () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        channel,
        null,
      ),
    );
    await show(tester);
    await play(tester);
    expect(find.text('Watched coverage: 0%'), findsOneWidget);
    await tester.tap(find.byTooltip('Fullscreen'));
    await tester.pump();
    expect(calls.last.arguments, {'lease': 9, 'enabled': true});
    expect(find.text('Watched coverage: 0%'), findsNothing);
    expect(find.byType(LinearProgressIndicator), findsNothing);
    await tester.binding.handlePopRoute();
    await tester.pump();
    expect(calls.last.arguments, {'lease': 9, 'enabled': false});
    expect(find.text('Watched coverage: 0%'), findsOneWidget);
    await tester.tap(find.byTooltip('Back to lessons'));
    await tester.pumpAndSettle();
    expect(calls.where((c) => c.method == 'release').single.arguments, 9);
    await remove(tester);
  });

  group('M16 integration readiness', () {
    // These are client regressions with mocked authoritative responses, not
    // evidence of decoded video, earned backend coverage, or native protection.
    for (final mode in ['tracked', 'read_only_replay']) {
      testWidgets(
        'server completion then leaving and reopening supports $mode',
        (tester) async {
          when(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(),
              completedNormally: false,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) async {
            // Simulate the subsequent server read, never derive credit from the
            // player's endpoint. Existing tests cover a non-completing response.
            lessonProgress = progress(
              resume: 100,
              watched: 80,
              completed: true,
            );
            return lessonProgress;
          });
          when(
            () => repository.startPlaybackSession(
              1,
              2,
              position: 0,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) async => progress(watched: 80, completed: true));

          await show(tester);
          await play(tester);
          expect(find.text('Lesson completed'), findsNothing);
          players.single.value = players.single.value.copyWith(
            position: const Duration(seconds: 100),
            isPlaying: false,
            isCompleted: true,
          );
          await tester.pump();
          await tester.pump();
          expect(find.text('Lesson completed'), findsOneWidget);
          expect(lessonProgress.resumePosition, 100);
          verify(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(),
              completedNormally: false,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(1);

          await tester.tap(find.byTooltip('Back to lessons'));
          await tester.pumpAndSettle();
          expect(find.text('Lessons'), findsOneWidget);
          expect(players.single.disposed, isTrue);
          playbackMode = mode;
          assignmentStatus = mode == 'tracked' ? 'IN_PROGRESS' : 'COMPLETED';
          container.invalidate(assignmentDetailProvider(1));
          clearInteractions(repository);
          router.go('/video');
          await tester.pumpAndSettle();
          await play(tester);

          final surface = tester.widget<ProtectedVideoSurface>(
            find.byType(ProtectedVideoSurface),
          );
          expect(players, hasLength(2));
          expect(players.last.value.position, Duration.zero);
          expect(players.last.value.isPlaying, isTrue);
          expect(surface.busy, isFalse);
          expect(surface.canPlay, isTrue);
          expect(surface.completed, isTrue);
          expect(surface.coveragePercent, 80);
          expect(surface.watchedRanges, [
            [0.0, 80.0],
          ]);
          expect(lessonProgress.resumePosition, 100);
          expect(find.textContaining('unavailable'), findsNothing);
          if (mode == 'tracked') {
            verify(
              () => repository.startPlaybackSession(
                1,
                2,
                position: 0,
                cancelToken: any(named: 'cancelToken'),
              ),
            ).called(1);
            verify(() => repository.protectedMediaRequest(1, 2, 7)).called(1);
          } else {
            verify(() => repository.protectedReplayMediaRequest(1, 2))
                .called(1);
          }
          verifyNoMoreInteractions(repository);
          expect(tester.takeException(), isNull);
          await remove(tester);
          if (mode == 'read_only_replay') verifyNoMoreInteractions(repository);
        },
      );
    }

    testWidgets(
      'stale seek gestures after Pause do not restart or credit playback',
      (tester) async {
        lessonProgress = progress(resume: 20, watched: 20);
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => lessonProgress);
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => lessonProgress);
        await show(tester);
        await play(tester);
        final seek = tester.widget<Slider>(find.byType(Slider)).onChangeEnd!;
        final player = players.single;
        await play(tester); // First Pause tap must stop and close the session.
        expect(player.value.isPlaying, isFalse);
        expect(player.value.position, const Duration(seconds: 20));
        expect(tester.widget<Slider>(find.byType(Slider)).onChanged, isNull);
        clearInteractions(repository);

        for (final target in [85.0, 10.0]) {
          seek(target); // A gesture captured before Pause may arrive late.
          await tester.pump();
          await tester.pump();
          expect(player.value.isPlaying, isFalse);
          expect(player.seekRequests, [const Duration(seconds: 20)]);
          final surface = tester.widget<ProtectedVideoSurface>(
            find.byType(ProtectedVideoSurface),
          );
          expect(surface.busy, isFalse);
          expect(surface.canSeek, isFalse);
          expect(surface.coveragePercent, 20);
          expect(surface.completed, isFalse);
        }
        verifyNoMoreInteractions(repository);
        await play(tester);
        expect(players.last.value.isPlaying, isTrue);
        expect(players.last.value.position, const Duration(seconds: 20));
        expect(find.text('Lesson completed'), findsNothing);
        expect(tester.takeException(), isNull);
        await remove(tester);
      },
    );

    for (final failure in [
      ApiError.networkFailure(),
      ApiError(message: 'Playback session expired.', statusCode: 409),
    ]) {
      testWidgets(
        'backward seek ${failure.statusCode ?? failure.code} clears loading and permits explicit recovery',
        (tester) async {
          lessonProgress = progress(resume: 20, watched: 20);
          when(
            () => repository.startPlaybackSession(
              1,
              2,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) async => lessonProgress);
          when(
            () => repository.endPlaybackSession(
              1,
              2,
              7,
              any(),
              completedNormally: false,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) async => lessonProgress);
          var rejectBackward = true;
          final observations = <double>[];
          when(
            () => repository.submitPlaybackHeartbeat(
              1,
              2,
              7,
              any(),
              seek: any(named: 'seek'),
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((call) async {
            final position = call.positionalArguments[3] as double;
            observations.add(position);
            if (position == 10 && rejectBackward) throw failure;
            return progress(resume: position, watched: 20);
          });
          await show(tester);
          await play(tester);
          tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(10);
          await tester.pumpAndSettle();
          expect(observations, [20.0, 10.0]);
          expect(players.single.value.isPlaying, isFalse);
          final surface = tester.widget<ProtectedVideoSurface>(
            find.byType(ProtectedVideoSurface),
          );
          expect(surface.busy, isFalse);
          expect(surface.canPlay, isTrue);
          expect(surface.canSeek, isFalse);
          expect(surface.coveragePercent, 20);
          expect(surface.watchedRanges, [
            [0.0, 20.0],
          ]);
          expect(surface.completed, isFalse);
          expect(find.text(failure.message), findsOneWidget);
          verify(
            () => repository.startPlaybackSession(
              1,
              2,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(1);

          rejectBackward = false;
          await play(tester);
          expect(players.last.value.isPlaying, isTrue);
          expect(players.last.value.position, const Duration(seconds: 20));
          tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(10);
          await tester.pump();
          await tester.pump();
          expect(observations, [20.0, 10.0, 20.0, 10.0]);
          expect(players.last.value.position, const Duration(seconds: 10));
          expect(players.last.value.isPlaying, isTrue);
          expect(find.text(failure.message), findsNothing);
          expect(find.text('Lesson completed'), findsNothing);
          expect(tester.takeException(), isNull);
          await remove(tester);
        },
      );
    }
  });

  group('Video Playback Hardening and Replay Recovery', () {
    void inconsistentSavedEnd() {
      lessonProgress = progress(resume: 100, watched: 80, completed: true);
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          position: 0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
    }

    void expectEarnedCoverage(WidgetTester tester, double percent) {
      final surface = tester.widget<ProtectedVideoSurface>(
        find.byType(ProtectedVideoSurface),
      );
      expect(surface.coveragePercent, percent);
      expect(surface.watchedRanges, [
        [0.0, percent],
      ]);
      expect(surface.completed, isTrue);
      expect(find.text('Lesson completed'), findsOneWidget);
    }

    testWidgets(
      'timed-out zero repair never closes at an unplayed saved endpoint',
      (tester) async {
        mediaDuration = const Duration(seconds: 12);
        declaredVideoDuration = 12;
        lessonProgress = progress(resume: 12);
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            position: 0,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => lessonProgress);
        final repair = Completer<LessonProgress>();
        when(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            0,
            seek: true,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) => repair.future);
        final closedPositions = <double>[];
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((call) async {
          closedPositions.add(call.positionalArguments[3] as double);
          return progress();
        });
        await show(tester);
        await play(tester);
        expect(players.single.value.isPlaying, isFalse);
        expect(players.single.seekRequests, isEmpty);
        // The server may already have committed the zero observation while
        // its response is lost. No media clock has advanced during this wait.
        await tester.pump(const Duration(seconds: 12));
        repair.completeError(
          ApiError(message: 'Response timed out.', code: 'timeout'),
        );
        await tester.pump();
        await tester.pump();
        expect(closedPositions, [0.0]);
        expect(players.single.value.isPlaying, isFalse);
        expect(
          tester
              .widget<ProtectedVideoSurface>(find.byType(ProtectedVideoSurface))
              .coveragePercent,
          0,
        );
        await remove(tester);
      },
    );

    testWidgets(
      'background during zero restart does not report the previous media clock',
      (tester) async {
        mediaDuration = const Duration(seconds: 12);
        declaredVideoDuration = 12;
        final closedPositions = <double>[];
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((call) async {
          closedPositions.add(call.positionalArguments[3] as double);
          return progress(resume: 12, watched: 80, completed: true);
        });
        await show(tester);
        await play(tester);
        players.single.value = players.single.value.copyWith(
          position: const Duration(seconds: 12),
        );
        await play(tester); // Pause the preceding, legitimately played session.
        expect(closedPositions, hasLength(1));
        final started = Completer<LessonProgress>();
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            position: 0,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) => started.future);
        await play(tester);
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        await tester.pump();
        started.complete(progress(watched: 80, completed: true));
        await tester.pump();
        await tester.pump();
        expect(closedPositions, hasLength(2));
        expect(closedPositions.last, 0);
        expect(players.every((player) => !player.value.isPlaying), isTrue);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await remove(tester);
      },
    );

    testWidgets('consistent zero-start response needs no baseline repair', (
      tester,
    ) async {
      inconsistentSavedEnd();
      when(
        () => repository.startPlaybackSession(
          1,
          2,
          position: 0,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => progress(watched: 80, completed: true));
      await show(tester);
      await play(tester);
      expect(players.single.value.isPlaying, isTrue);
      expect(players.single.seekRequests, [Duration.zero]);
      expectEarnedCoverage(tester, 80);
      verifyNever(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          any(),
          seek: any(named: 'seek'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await remove(tester);
    });

    testWidgets('saved-end repair waits for server zero acknowledgement', (
      tester,
    ) async {
      inconsistentSavedEnd();
      final acknowledgement = Completer<LessonProgress>();
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          0,
          seek: true,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) => acknowledgement.future);
      await show(tester);
      await play(tester);
      expect(players.single.value.isPlaying, isFalse);
      expect(players.single.seekRequests, isEmpty);
      expectEarnedCoverage(tester, 80);
      acknowledgement.complete(progress(watched: 80, completed: true));
      await tester.pump();
      await tester.pump();
      expect(players.single.value.isPlaying, isTrue);
      expect(players.single.seekRequests, [Duration.zero]);
      expectEarnedCoverage(tester, 80);
      await remove(tester);
    });

    testWidgets('saved-end repair rejects a nonzero server acknowledgement', (
      tester,
    ) async {
      inconsistentSavedEnd();
      when(
        () => repository.submitPlaybackHeartbeat(
          1,
          2,
          7,
          0,
          seek: true,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => lessonProgress);
      await show(tester);
      await play(tester);
      expect(players.single.value.isPlaying, isFalse);
      expect(players.single.seekRequests, isEmpty);
      expect(find.textContaining('Video is unavailable.'), findsOneWidget);
      verify(
        () => repository.endPlaybackSession(
          1,
          2,
          7,
          0,
          completedNormally: false,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await remove(tester);
    });

    testWidgets(
      'failed saved-end repair requires explicit retry and can recover',
      (tester) async {
        inconsistentSavedEnd();
        when(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            0,
            seek: true,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenThrow(
          ApiError(message: 'Connection unavailable.', code: 'network_error'),
        );
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            any(),
            completedNormally: any(named: 'completedNormally'),
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => lessonProgress);
        await show(tester);
        await play(tester);
        expect(players.single.value.isPlaying, isFalse);
        expectEarnedCoverage(tester, 80);
        verify(
          () => repository.startPlaybackSession(
            1,
            2,
            position: 0,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        when(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            0,
            seek: true,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => progress(watched: 80, completed: true));
        await play(tester);
        expect(players.last.value.isPlaying, isTrue);
        expect(players.first.disposed, isTrue);
        expectEarnedCoverage(tester, 80);
        verify(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            0,
            seek: true,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(2);
        await remove(tester);
      },
    );

    for (final interruption in [
      'background',
      'account change',
      'session expiry',
    ]) {
      testWidgets(
        'pending saved-end repair cannot restart after $interruption',
        (tester) async {
          inconsistentSavedEnd();
          final acknowledgement = Completer<LessonProgress>();
          when(
            () => repository.submitPlaybackHeartbeat(
              1,
              2,
              7,
              0,
              seek: true,
              cancelToken: any(named: 'cancelToken'),
            ),
          ).thenAnswer((_) => acknowledgement.future);
          await show(tester);
          await play(tester);
          final player = players.single;
          if (interruption == 'background') {
            tester.binding.handleAppLifecycleStateChanged(
              AppLifecycleState.paused,
            );
          } else if (interruption == 'account change') {
            auth.change(AuthAuthenticated(employee('B')));
          } else {
            await tester.pump(const Duration(seconds: 31));
          }
          await tester.pump();
          acknowledgement.complete(progress(watched: 80, completed: true));
          await tester.pump();
          await tester.pump();
          expect(player.value.isPlaying, isFalse);
          expect(player.seekRequests, isEmpty);
          if (interruption == 'background') {
            tester.binding.handleAppLifecycleStateChanged(
              AppLifecycleState.resumed,
            );
            await tester.pump();
            expect(player.value.isPlaying, isFalse);
          } else if (interruption == 'account change') {
            expect(find.text('Lesson completed'), findsNothing);
            expect(player.disposed, isTrue);
          } else {
            expect(
              find.text('Playback session expired. Start again to resume.'),
              findsOneWidget,
            );
            expect(
              tester
                  .widget<ProtectedVideoSurface>(
                    find.byType(ProtectedVideoSurface),
                  )
                  .busy,
              isFalse,
            );
          }
          expect(tester.takeException(), isNull);
          await remove(tester);
        },
      );
    }

    testWidgets(
      'reopening completed video at saved end starts at zero and avoids endpoint trap error',
      (tester) async {
        lessonProgress = progress(resume: 100, watched: 100, completed: true);
        playbackMode = 'tracked';
        assignmentStatus = 'IN_PROGRESS';
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            position: 0,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer(
          (_) async => progress(resume: 100, watched: 100, completed: true),
        );
        final observations = <double>[];
        when(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: any(named: 'seek'),
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((call) async {
          final position = call.positionalArguments[3] as double;
          observations.add(position);
          return progress(resume: position, watched: 100, completed: true);
        });
        await show(tester);
        final surface = tester.widget<ProtectedVideoSurface>(
          find.byType(ProtectedVideoSurface),
        );
        expect(surface.resumePosition, 0);
        expect(find.byTooltip('Play'), findsWidgets);
        await play(tester);
        expect(tester.takeException(), isNull);
        expect(players.single.value.position, Duration.zero);
        expect(players.single.value.isPlaying, isTrue);
        var previous = 0;
        for (final seconds in [10, 20, 31]) {
          players.single.value = players.single.value.copyWith(
            position: Duration(seconds: seconds),
          );
          await tester.pump(Duration(seconds: seconds - previous));
          await tester.pump();
          await tester.pump();
          previous = seconds;
        }
        expect(players.single.value.isPlaying, isTrue);
        expect(
          find.text('Playback session expired. Start again to resume.'),
          findsNothing,
        );
        expect(observations, hasLength(4));
        for (final (index, expected) in [0.0, 10.0, 20.0, 31.0].indexed) {
          expect(observations[index], closeTo(expected, .001));
        }
        expect(find.text('Lesson completed'), findsOneWidget);
        expectEarnedCoverage(tester, 100);
        await remove(tester);
      },
    );

    testWidgets(
      'partially watched video preserves resume position and displays resume action',
      (tester) async {
        lessonProgress = progress(resume: 45, watched: 45, completed: false);
        playbackMode = 'tracked';
        assignmentStatus = 'IN_PROGRESS';
        await show(tester);
        final surface = tester.widget<ProtectedVideoSurface>(
          find.byType(ProtectedVideoSurface),
        );
        expect(surface.resumePosition, 45);
        expect(find.byTooltip('Resume video'), findsWidgets);
        await remove(tester);
      },
    );

    testWidgets(
      'denied forward seek beyond watched range does not dispatch network heartbeat and prevents media unavailable state',
      (tester) async {
        lessonProgress = progress(resume: 20, watched: 20, completed: false);
        await show(tester);
        await play(tester);
        tester.widget<Slider>(find.byType(Slider)).onChangeEnd!(85);
        await tester.pump();
        await tester.pump();
        expect(
          find.text('Move through unwatched video by playing it.'),
          findsOneWidget,
        );
        verifyNever(
          () => repository.submitPlaybackHeartbeat(
            any(),
            any(),
            any(),
            85,
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        expect(find.textContaining('unavailable'), findsNothing);
        expect(players.single.value.isPlaying, isTrue);
        await remove(tester);
      },
    );

    testWidgets(
      'temporary controller error allows user retry upon pressing play',
      (tester) async {
        await show(tester);
        await play(tester);
        players.single.value = players.single.value.copyWith(
          errorDescription: 'Transient network failure',
        );
        await tester.pumpAndSettle();
        expect(
          find.text(
            'Video is unavailable. Try again or contact your training coordinator.',
          ),
          findsOneWidget,
        );
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            position: any(named: 'position'),
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => progress(resume: 0, watched: 0));
        await tester.tap(find.byKey(const ValueKey('video-playback-action')));
        await tester.pumpAndSettle();
        expect(
          find.text(
            'Video is unavailable. Try again or contact your training coordinator.',
          ),
          findsNothing,
        );
        await remove(tester);
      },
    );

    testWidgets(
      'incomplete 100 percent coverage never displays 100 percent on Android',
      (tester) async {
        declaredVideoDuration = 449;
        mediaDuration = const Duration(milliseconds: 448005);
        lessonProgress = progress(
          resume: 448.005,
          watched: 100,
          completed: false,
          duration: 448.005,
          recovery: 447.005,
        );
        await show(tester);
        expect(find.text('Watched coverage: 99%'), findsOneWidget);
        expect(find.text('99% watched'), findsOneWidget);
        expect(find.text('Watched coverage: 100%'), findsNothing);
        expect(find.text('100% watched'), findsNothing);
        expect(find.text('Lesson completed'), findsNothing);
        await remove(tester);
      },
    );

    testWidgets(
      'backfilled full-prefix recovery skips redundant seek heartbeat when server honors recovery',
      (tester) async {
        declaredVideoDuration = 449;
        mediaDuration = const Duration(milliseconds: 448005);
        lessonProgress = progress(
          resume: 448.005,
          watched: 100,
          completed: false,
          duration: 448.005,
          recovery: 447.005,
        );
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            position: 447.005,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer(
          (_) async => progress(
            resume: 447.005,
            watched: 100,
            completed: false,
            duration: 448.005,
            recovery: 447.005,
          ),
        );
        await show(tester);
        await play(tester);
        verifyNever(
          () => repository.submitPlaybackHeartbeat(
            1,
            2,
            7,
            any(),
            seek: true,
            cancelToken: any(named: 'cancelToken'),
          ),
        );
        expect(
          players.single.value.position,
          const Duration(milliseconds: 447005),
        );
        await remove(tester);
      },
    );

    test(
      'final close paces short transport jitter without shrinking final position',
      () async {
        final localContainer = ProviderContainer(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            learningRepositoryProvider.overrideWithValue(repository),
          ],
        );
        addTearDown(localContainer.dispose);
        when(
          () => repository.startPlaybackSession(
            1,
            2,
            position: 447.9,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer(
          (_) async => progress(
            resume: 447.9,
            watched: 99.9,
            completed: false,
            duration: 448.1,
            recovery: 447.9,
          ),
        );
        final closeTimer = Stopwatch();
        Duration? elapsedAtClose;
        when(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            448.1,
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async {
          elapsedAtClose = closeTimer.elapsed;
          return progress(
            resume: 448.1,
            watched: 100,
            completed: true,
            duration: 448.1,
          );
        });
        final sub = localContainer.listen(
          playbackSessionProvider((assignmentId: 1, lessonId: 2)),
          (_, _) {},
        );
        addTearDown(sub.close);
        final session = localContainer.read(
          playbackSessionProvider((assignmentId: 1, lessonId: 2)).notifier,
        );
        await session.start(position: 447.9);
        closeTimer.start();
        await session.close(position: 448.1, completedNormally: false);
        verify(
          () => repository.endPlaybackSession(
            1,
            2,
            7,
            448.1,
            completedNormally: false,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).called(1);
        expect(elapsedAtClose, isNotNull);
        expect(elapsedAtClose!.inMilliseconds, greaterThanOrEqualTo(150));
      },
    );
  });
}
