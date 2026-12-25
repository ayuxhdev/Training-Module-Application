import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/learning/domain/models/assignment_detail.dart';
import 'package:training_app/features/learning/data/repositories/learning_repository.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/learning/presentation/screens/lesson_list_screen.dart';
import 'package:training_app/features/learning/presentation/screens/module_list_screen.dart';
import 'package:training_app/features/learning/presentation/screens/text_lesson_screen.dart';
import 'package:training_app/features/learning/presentation/widgets/learner_navigation.dart';

class _TestAuthController extends AuthController {
  @override
  AuthState build() => AuthUnauthenticated();
}

Map<String, dynamic> _assessmentJson({
  required int id,
  required String kind,
  int? moduleId,
  required String title,
  bool isRequired = true,
  bool passed = false,
  bool completed = false,
  bool canStart = true,
  bool canResume = false,
  String? blockingReason,
  int attemptsRemaining = 3,
}) => {
  'id': id,
  'kind': kind,
  'module_id': moduleId,
  'title': title,
  'sequence': 1,
  'is_required': isRequired,
  'pass_percentage': '100.00',
  'time_limit_minutes': null,
  'max_attempts': 3,
  'attempts_used': passed || completed ? 1 : 0,
  'attempts_remaining': attemptsRemaining,
  'ongoing_attempt_id': null,
  'passed': passed,
  'completed': completed,
  'revised_exam': true,
  'can_start': canStart,
  'can_resume': canResume,
  'blocking_reason': blockingReason,
  'available_content_languages': ['en'],
  'instructions': '',
  'attempts': <Map<String, dynamic>>[],
};

AssignmentAssessments _overview(List<Map<String, dynamic>> items) =>
    AssignmentAssessments.fromJson({
      'assignment_id': 1,
      'training_version_id': 1,
      'assessments': items,
    });

AssignmentDetail _twoModuleDetail({bool module2Locked = false}) =>
    AssignmentDetail(
      id: 1,
      trainingId: 101,
      trainingTitle: 'Machine Safety',
      versionNumber: 2,
      status: 'IN_PROGRESS',
      isOverdue: false,
      modules: [
        ModuleLearning.fromJson({
          'id': 10,
          'title': 'Pre-start',
          'description': 'Inspect guards',
          'position': 1,
          'locked': false,
          'lessons': [
            {
              'id': 101,
              'title': 'Guard checks',
              'position': 1,
              'type': 'TEXT',
              'is_required': true,
              'body': 'Check every guard.',
              'locked': false,
              'progress': {'completed': true},
            },
            {
              'id': 102,
              'title': 'Optional tips',
              'position': 2,
              'type': 'TEXT',
              'is_required': false,
              'body': 'Useful notes.',
              'locked': false,
              'progress': {'completed': false},
            },
          ],
        }),
        ModuleLearning.fromJson({
          'id': 20,
          'title': 'Shutdown',
          'description': 'Safe stop',
          'position': 2,
          'locked': module2Locked,
          'blocking_reason': module2Locked
              ? 'Pass the required quizzes in earlier modules.'
              : null,
          'lessons': [
            {
              'id': 201,
              'title': 'Emergency stop',
              'position': 1,
              'type': 'VIDEO',
              'is_required': true,
              'locked': module2Locked,
              'blocking_reason': module2Locked
                  ? 'Pass the required quizzes in earlier modules.'
                  : null,
              'progress': {'completed': false},
            },
          ],
        }),
      ],
    );

void main() {
  group('buildLearnerStepContext', () {
    test('returns previous and next lessons inside the current module', () {
      final detail = _twoModuleDetail();
      final assessments = _overview([
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Pre-start quiz',
        ),
      ]);
      final step = buildLearnerStepContext(
        detail: detail,
        assessments: assessments,
        moduleId: 10,
        lessonId: 101,
      );
      expect(step.previousLesson, isNull);
      expect(step.nextLessonInModule?.lesson.id, 102);
      expect(step.moduleQuiz, isNull);
      expect(step.nextModuleLesson, isNull);
      expect(step.finalAssessment, isNull);
    });

    test('end of module returns quiz and next unlocked module lesson', () {
      final detail = _twoModuleDetail(module2Locked: false);
      final assessments = _overview([
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Pre-start quiz',
        ),
        _assessmentJson(
          id: 901,
          kind: 'FINAL',
          moduleId: null,
          title: 'Final exam',
        ),
      ]);
      final step = buildLearnerStepContext(
        detail: detail,
        assessments: assessments,
        moduleId: 10,
        lessonId: 102,
      );
      expect(step.previousLesson?.lesson.id, 101);
      expect(step.nextLessonInModule, isNull);
      expect(step.moduleQuiz?.id, 501);
      expect(step.nextModuleLesson?.lesson.id, 201);
      expect(step.finalAssessment, isNull);
    });

    test('end of module never links a locked next module', () {
      final detail = _twoModuleDetail(module2Locked: true);
      final assessments = _overview([
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Pre-start quiz',
        ),
      ]);
      final step = buildLearnerStepContext(
        detail: detail,
        assessments: assessments,
        moduleId: 10,
        lessonId: 102,
      );
      expect(step.moduleQuiz?.id, 501);
      expect(step.nextModuleLesson, isNull);
    });

    test('prefers unpassed required quiz over unpassed optional quiz', () {
      final detail = _twoModuleDetail(module2Locked: false);
      final assessments = _overview([
        _assessmentJson(
          id: 500,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Optional quiz',
          isRequired: false,
        ),
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Required quiz',
          isRequired: true,
        ),
      ]);
      final step = buildLearnerStepContext(
        detail: detail,
        assessments: assessments,
        moduleId: 10,
        lessonId: 102,
      );
      expect(step.moduleQuiz?.id, 501);
    });

    test('end of final module returns final assessment', () {
      final detail = _twoModuleDetail(module2Locked: false);
      final assessments = _overview([
        _assessmentJson(
          id: 901,
          kind: 'FINAL',
          moduleId: null,
          title: 'Final exam',
          canStart: false,
          blockingReason: 'Complete required lessons first.',
        ),
      ]);
      final step = buildLearnerStepContext(
        detail: detail,
        assessments: assessments,
        moduleId: 20,
        lessonId: 201,
      );
      expect(step.finalAssessment?.id, 901);
      expect(assessmentIsLocked(step.finalAssessment!), isTrue);
      expect(
        LearnerStepContext.assessmentRoute(1, step.finalAssessment!),
        '/learning/assignments/1/assessments',
      );
    });

    test('assessmentRoute uses real GoRouter overview routes', () {
      final quiz = AssessmentOverview.fromJson(
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Pre-start quiz',
        ),
      );
      final finalExam = AssessmentOverview.fromJson(
        _assessmentJson(
          id: 901,
          kind: 'FINAL',
          moduleId: null,
          title: 'Final exam',
        ),
      );
      expect(
        LearnerStepContext.assessmentRoute(1, quiz),
        '/learning/assignments/1/assessments?module=10',
      );
      expect(
        LearnerStepContext.assessmentRoute(1, finalExam),
        '/learning/assignments/1/assessments',
      );
    });
  });

  testWidgets('ModuleListScreen groups quizzes after unlocked module and keeps locked module disabled', (tester) async {
    final detail = _twoModuleDetail(module2Locked: true);
    final assessments = _overview([
      _assessmentJson(
        id: 501,
        kind: 'QUIZ',
        moduleId: 10,
        title: 'Pre-start quiz',
      ),
      _assessmentJson(
        id: 502,
        kind: 'QUIZ',
        moduleId: 20,
        title: 'Shutdown quiz',
        canStart: false,
        blockingReason: 'Pass the required quizzes in earlier modules.',
      ),
      _assessmentJson(
        id: 901,
        kind: 'FINAL',
        moduleId: null,
        title: 'Final exam',
        canStart: false,
        blockingReason: 'Pass the required quizzes in earlier modules.',
      ),
    ]);
    final container = ProviderContainer(overrides: [
      assignmentDetailProvider(1).overrideWith((_) async => detail),
      assessmentOverviewProvider(1).overrideWith(
        () => _FixedAssessmentOverviewController(assessments),
      ),
    ]);
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(home: ModuleListScreen(assignmentId: 1)),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('1. Pre-start'), findsOneWidget);
    expect(find.text('Pre-start quiz'), findsOneWidget);
    // Module 2 is locked, so its quiz card is not expanded under it.
    expect(find.text('Shutdown quiz'), findsNothing);
    // Final assessment renders at bottom.
    await tester.scrollUntilVisible(find.text('Final exam'), 200);
    expect(find.text('Final exam'), findsOneWidget);

    final cards = tester.widgetList<LearningCard>(find.byType(LearningCard)).toList();
    expect(cards.first.onTap, isNotNull);
    expect(cards.last.onTap, isNull);
  });

  testWidgets('LessonListScreen groups quizzes after lessons, labels optional/required, and omits locked continue', (tester) async {
    final detail = _twoModuleDetail(module2Locked: true);
    final assessments = _overview([
      _assessmentJson(
        id: 501,
        kind: 'QUIZ',
        moduleId: 10,
        title: 'Pre-start quiz',
        isRequired: false,
      ),
    ]);
    final container = ProviderContainer(overrides: [
      assignmentDetailProvider(1).overrideWith((_) async => detail),
      assessmentOverviewProvider(1).overrideWith(
        () => _FixedAssessmentOverviewController(assessments),
      ),
    ]);
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(
          home: LessonListScreen(assignmentId: 1, moduleId: 10),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('• REQUIRED'), findsOneWidget);
    expect(find.text('Optional'), findsNWidgets(2)); // lesson 2 + optional quiz
    expect(find.text('Pre-start quiz'), findsOneWidget);
    expect(find.text('Continue to next module'), findsNothing);
    // Redundant AppBar quiz icon button is removed.
    expect(find.descendant(of: find.byType(AppBar), matching: find.byType(IconButton)), findsNothing);
  });

  testWidgets('LessonListScreen shows Continue to next module when next module is unlocked', (tester) async {
    final detail = _twoModuleDetail(module2Locked: false);
    final container = ProviderContainer(overrides: [
      assignmentDetailProvider(1).overrideWith((_) async => detail),
      assessmentOverviewProvider(1).overrideWith(
        () => _FixedAssessmentOverviewController(null),
      ),
    ]);
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(
          home: LessonListScreen(assignmentId: 1, moduleId: 10),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Continue to next module'), findsOneWidget);
  });

  testWidgets('TextLessonScreen avoids duplicate Next alongside Continue to next module and prioritizes actions', (tester) async {
    final detail = _twoModuleDetail(module2Locked: false);
    final assessments = _overview([
      _assessmentJson(
        id: 501,
        kind: 'QUIZ',
        moduleId: 10,
        title: 'Pre-start quiz',
        isRequired: true,
      ),
    ]);
    final container = ProviderContainer(overrides: [
      assignmentDetailProvider(1).overrideWith((_) async => detail),
      assessmentOverviewProvider(1).overrideWith(
        () => _FixedAssessmentOverviewController(assessments),
      ),
      authControllerProvider.overrideWith(_TestAuthController.new),
    ]);
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(
          home: TextLessonScreen(assignmentId: 1, lessonId: 102),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Previous'), findsOneWidget);
    // Avoids duplicating the next-module destination as both "Next" and "Continue to next module".
    expect(find.text('Next'), findsNothing);
    expect(find.text('Take quiz'), findsOneWidget);
    expect(find.text('Continue to next module'), findsOneWidget);
    // Required unpassed quiz is the primary FilledButton; continue is OutlinedButton.
    expect(find.widgetWithText(FilledButton, 'Take quiz'), findsOneWidget);
    expect(find.widgetWithText(OutlinedButton, 'Continue to next module'), findsOneWidget);
  });

  testWidgets('TextLessonScreen deprioritizes passed or optional quiz behind Continue to next module', (tester) async {
    final detail = _twoModuleDetail(module2Locked: false);
    final assessments = _overview([
      _assessmentJson(
        id: 501,
        kind: 'QUIZ',
        moduleId: 10,
        title: 'Pre-start quiz',
        isRequired: false,
      ),
    ]);
    final container = ProviderContainer(overrides: [
      assignmentDetailProvider(1).overrideWith((_) async => detail),
      assessmentOverviewProvider(1).overrideWith(
        () => _FixedAssessmentOverviewController(assessments),
      ),
      authControllerProvider.overrideWith(_TestAuthController.new),
    ]);
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(
          home: TextLessonScreen(assignmentId: 1, lessonId: 102),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.widgetWithText(OutlinedButton, 'Take quiz'), findsOneWidget);
    expect(find.widgetWithText(FilledButton, 'Continue to next module'), findsOneWidget);
  });

  test('completing a text lesson invalidates assessmentOverviewProvider', () async {
    final repo = _FakeTextLearningRepository();
    var assessmentBuilds = 0;
    final container = ProviderContainer(overrides: [
      learningRepositoryProvider.overrideWithValue(repo),
      assessmentOverviewProvider(1).overrideWith(
        () => _CountingAssessmentOverviewController(() => assessmentBuilds++),
      ),
    ]);
    addTearDown(container.dispose);

    await container.read(assessmentOverviewProvider(1).future);
    expect(assessmentBuilds, 1);

    await container.read(
      textLessonCompletionProvider((
        account: null,
        assignmentId: 1,
        lessonId: 102,
      )).future,
    );
    await container.read(assessmentOverviewProvider(1).future);
    expect(assessmentBuilds, 2);
  });
}

class _FakeTextLearningRepository implements LearningRepository {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);

  @override
  Future<LessonProgress> completeTextLesson(int assignmentId, int lessonId) async =>
      LessonProgress(
        resumePosition: 0,
        watchedSeconds: 0,
        progressPercent: 100,
        completed: true,
        completedAt: DateTime.now(),
      );
}

class _CountingAssessmentOverviewController extends AssessmentOverviewController {
  final VoidCallback _onBuild;
  _CountingAssessmentOverviewController(this._onBuild) : super(1);

  @override
  Future<AssignmentAssessments?> build() async {
    _onBuild();
    return null;
  }
}

class _FixedAssessmentOverviewController extends AssessmentOverviewController {
  final AssignmentAssessments? _value;
  _FixedAssessmentOverviewController(this._value) : super(1);

  @override
  Future<AssignmentAssessments?> build() async => _value;
}
