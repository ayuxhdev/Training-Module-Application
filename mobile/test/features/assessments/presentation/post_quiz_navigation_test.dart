import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/assessments/presentation/screens/assessment_attempt_screen.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/employee.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/learning/domain/models/assignment_detail.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/learning/presentation/widgets/learner_navigation.dart';

class _SignedInAuth extends AuthController {
  @override
  AuthState build() => AuthAuthenticated(
    Employee(
      username: 'asha',
      employeeCode: 'E01',
      displayName: 'Asha',
      department: 'Prod',
      jobRole: 'Op',
      isActive: true,
    ),
  );
}

Map<String, dynamic> _attemptJson({
  required int id,
  required String status,
  required bool? passed,
  bool revisedExam = false,
  String? score = '10.00',
}) => {
  'id': id,
  'attempt_number': 1,
  'status': status,
  'started_at': '2026-12-01T10:00:00Z',
  'deadline_at': null,
  'submitted_at': '2026-12-01T10:05:00Z',
  'score_points': status == 'PENDING_REVIEW' ? null : score,
  'maximum_points': '10.00',
  'pass_percentage_snapshot': '100.00',
  'passed': passed,
  'revised_exam': revisedExam,
};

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
  int? ongoingAttemptId,
  String? blockingReason,
  int attemptsRemaining = 2,
  List<Map<String, dynamic>> attempts = const [],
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
  'attempts_used': 3 - attemptsRemaining,
  'attempts_remaining': attemptsRemaining,
  'ongoing_attempt_id': ongoingAttemptId,
  'passed': passed,
  'completed': completed,
  'revised_exam': false,
  'can_start': canStart,
  'can_resume': canResume,
  'blocking_reason': blockingReason,
  'available_content_languages': ['en'],
  'instructions': '',
  'attempts': attempts,
};

AssignmentDetail _detail({bool module2Locked = false, bool singleModule = false}) =>
    AssignmentDetail(
      id: 1,
      trainingId: 10,
      trainingTitle: 'Machine Safety',
      versionNumber: 2,
      status: 'IN_PROGRESS',
      isOverdue: false,
      modules: [
        ModuleLearning.fromJson({
          'id': 10,
          'title': 'Module 1',
          'position': 1,
          'locked': false,
          'lessons': [
            {
              'id': 101,
              'title': 'Lesson 1',
              'position': 1,
              'type': 'VIDEO',
              'is_required': true,
              'locked': false,
              'progress': {'completed': true},
            },
          ],
        }),
        if (!singleModule)
          ModuleLearning.fromJson({
            'id': 20,
            'title': 'Module 2',
            'position': 2,
            'locked': module2Locked,
            'blocking_reason': module2Locked
                ? 'Pass the required quizzes in earlier modules.'
                : null,
            'lessons': [
              {
                'id': 201,
                'title': 'Lesson 2',
                'position': 1,
                'type': 'TEXT',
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

AssessmentAttempt _closedAttempt({
  required String status,
  required bool? passed,
  bool revisedExam = false,
  String? score = '10.00',
}) => AssessmentAttempt.fromJson({
  ..._attemptJson(
    id: 77,
    status: status,
    passed: passed,
    revisedExam: revisedExam,
    score: score,
  ),
  'assignment_id': 1,
  'assessment_id': 501,
  'training_version_id': 2,
  'assignment_status': 'IN_PROGRESS',
  'certificate_id': null,
  'assessment_title': 'Setup Quiz',
  'questions': <Map<String, dynamic>>[],
  'answers': <Map<String, dynamic>>[],
  if (revisedExam) ...{
    'deadline_at': '2026-12-01T10:30:00Z',
    'response_version': 1,
    'content_language': 'en',
    'server_now': '2026-12-01T10:05:00Z',
    'saved_answers': <String, dynamic>{},
  },
});

class _FixedOverview extends AssessmentOverviewController {
  final AssignmentAssessments? _value;
  _FixedOverview(this._value) : super(1);
  @override
  Future<AssignmentAssessments?> build() async => _value;
}

class _FixedAttempt extends AssessmentController {
  final AssessmentAttempt _attempt;
  _FixedAttempt(this._attempt, AssessmentTarget target) : super(target);
  @override
  AssessmentState build() => AssessmentState(
    phase: AssessmentPhase.ready,
    attempt: _attempt,
  );
  @override
  Future<void> loadAttempt(int attemptId) async {}
  @override
  Future<void> startOrResume() async {}
}

void main() {
  const target = (assignmentId: 1, assessmentId: 501);

  group('buildPostQuizNavigation', () {
    test('passed quiz unlocks next module lesson', () {
      final summary = AssessmentAttemptSummary.fromJson(
        _attemptJson(id: 77, status: 'SUBMITTED', passed: true),
      );
      final assessments = AssignmentAssessments.fromJson({
        'assignment_id': 1,
        'training_version_id': 2,
        'assessments': [
          _assessmentJson(
            id: 501,
            kind: 'QUIZ',
            moduleId: 10,
            title: 'Setup Quiz',
            passed: true,
            completed: true,
            canStart: false,
          ),
        ],
      });
      final nav = buildPostQuizNavigation(
        detail: _detail(module2Locked: false),
        assessments: assessments,
        assessmentId: 501,
        summary: summary,
      )!;
      expect(nav.nextModuleLesson?.lesson.id, 201);
      expect(nav.nextModuleLockedReason, isNull);
      expect(nav.attemptsExhausted, isFalse);
    });

    test('passed last-module quiz unlocks final assessment', () {
      final summary = AssessmentAttemptSummary.fromJson(
        _attemptJson(id: 77, status: 'SUBMITTED', passed: true),
      );
      final assessments = AssignmentAssessments.fromJson({
        'assignment_id': 1,
        'training_version_id': 2,
        'assessments': [
          _assessmentJson(
            id: 501,
            kind: 'QUIZ',
            moduleId: 10,
            title: 'Setup Quiz',
            passed: true,
            completed: true,
            canStart: false,
          ),
          _assessmentJson(
            id: 901,
            kind: 'FINAL',
            moduleId: null,
            title: 'Final Exam',
            canStart: true,
          ),
        ],
      });
      final nav = buildPostQuizNavigation(
        detail: _detail(singleModule: true),
        assessments: assessments,
        assessmentId: 501,
        summary: summary,
      )!;
      expect(nav.finalAssessment?.id, 901);
      expect(nav.finalLockedReason, isNull);
    });

    test('failed required exhausted quiz blocks progression and marks exhausted', () {
      final summary = AssessmentAttemptSummary.fromJson(
        _attemptJson(id: 77, status: 'SUBMITTED', passed: false, score: '2.00'),
      );
      final assessments = AssignmentAssessments.fromJson({
        'assignment_id': 1,
        'training_version_id': 2,
        'assessments': [
          _assessmentJson(
            id: 501,
            kind: 'QUIZ',
            moduleId: 10,
            title: 'Setup Quiz',
            isRequired: true,
            passed: false,
            canStart: false,
            attemptsRemaining: 0,
            blockingReason: 'The attempt limit has been reached.',
          ),
        ],
      });
      final nav = buildPostQuizNavigation(
        detail: _detail(module2Locked: true),
        assessments: assessments,
        assessmentId: 501,
        summary: summary,
      )!;
      expect(nav.attemptsExhausted, isTrue);
      expect(nav.nextModuleLesson, isNull);
      expect(
        nav.nextModuleLockedReason,
        'Pass the required quizzes in earlier modules.',
      );
    });

    test('prefers unlocked required sibling quiz over optional sibling', () {
      final summary = AssessmentAttemptSummary.fromJson(
        _attemptJson(id: 77, status: 'SUBMITTED', passed: true),
      );
      final assessments = AssignmentAssessments.fromJson({
        'assignment_id': 1,
        'training_version_id': 2,
        'assessments': [
          _assessmentJson(
            id: 501,
            kind: 'QUIZ',
            moduleId: 10,
            title: 'Setup Quiz',
            passed: true,
            completed: true,
            canStart: false,
          ),
          _assessmentJson(
            id: 502,
            kind: 'QUIZ',
            moduleId: 10,
            title: 'Optional Quiz',
            isRequired: false,
            canStart: true,
          ),
          _assessmentJson(
            id: 503,
            kind: 'QUIZ',
            moduleId: 10,
            title: 'Required Quiz',
            isRequired: true,
            canStart: true,
          ),
        ],
      });
      final nav = buildPostQuizNavigation(
        detail: _detail(module2Locked: true),
        assessments: assessments,
        assessmentId: 501,
        summary: summary,
      )!;
      expect(nav.nextQuiz?.id, 503);
    });
  });

  Widget mountResult({
    required AssessmentAttempt attempt,
    required AssignmentDetail detail,
    required AssignmentAssessments overview,
  }) {
    final container = ProviderContainer(overrides: [
      authControllerProvider.overrideWith(_SignedInAuth.new),
      assignmentDetailProvider(1).overrideWith((_) async => detail),
      assessmentOverviewProvider(1).overrideWith(() => _FixedOverview(overview)),
      assessmentAttemptProvider(target).overrideWith(
        () => _FixedAttempt(attempt, target),
      ),
    ]);
    addTearDown(container.dispose);
    return UncontrolledProviderScope(
      container: container,
      child: const MaterialApp(
        home: AssessmentAttemptScreen(target: target, attemptId: 77),
      ),
    );
  }

  testWidgets('passed quiz result renders Continue to next module as primary without Try again', (tester) async {
    final overview = AssignmentAssessments.fromJson({
      'assignment_id': 1,
      'training_version_id': 2,
      'assessments': [
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Setup Quiz',
          passed: true,
          completed: true,
          canStart: false,
        ),
      ],
    });
    await tester.pumpWidget(
      mountResult(
        attempt: _closedAttempt(status: 'SUBMITTED', passed: true),
        detail: _detail(module2Locked: false),
        overview: overview,
      ),
    );
    await tester.pumpAndSettle();

    expect(find.widgetWithText(FilledButton, 'Continue to next module'), findsOneWidget);
    expect(find.text('Try again'), findsNothing);
    expect(find.text('Review eligibility and attempts'), findsOneWidget);
  });

  testWidgets('failed optional quiz renders Continue primary and Try again secondary', (tester) async {
    final overview = AssignmentAssessments.fromJson({
      'assignment_id': 1,
      'training_version_id': 2,
      'assessments': [
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Setup Quiz',
          isRequired: false,
          passed: false,
          canStart: true,
          attemptsRemaining: 2,
        ),
      ],
    });
    await tester.pumpWidget(
      mountResult(
        attempt: _closedAttempt(status: 'SUBMITTED', passed: false, score: '3.00'),
        detail: _detail(module2Locked: false),
        overview: overview,
      ),
    );
    await tester.pumpAndSettle();

    expect(find.widgetWithText(FilledButton, 'Continue to next module'), findsOneWidget);
    expect(find.widgetWithText(OutlinedButton, 'Try again'), findsOneWidget);
  });

  testWidgets('failed required quiz with retries renders Try again primary and locks next module', (tester) async {
    final overview = AssignmentAssessments.fromJson({
      'assignment_id': 1,
      'training_version_id': 2,
      'assessments': [
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Setup Quiz',
          isRequired: true,
          passed: false,
          canStart: true,
          attemptsRemaining: 2,
        ),
      ],
    });
    await tester.pumpWidget(
      mountResult(
        attempt: _closedAttempt(status: 'SUBMITTED', passed: false, score: '3.00'),
        detail: _detail(module2Locked: true),
        overview: overview,
      ),
    );
    await tester.pumpAndSettle();

    expect(find.widgetWithText(FilledButton, 'Try again'), findsOneWidget);
    expect(find.text('Continue to next module'), findsNothing);
    expect(find.textContaining('Pass the required quizzes in earlier modules.'), findsOneWidget);
  });

  testWidgets('pending-review required quiz blocks next module and preserves Check evaluation status', (tester) async {
    final overview = AssignmentAssessments.fromJson({
      'assignment_id': 1,
      'training_version_id': 2,
      'assessments': [
        _assessmentJson(
          id: 501,
          kind: 'QUIZ',
          moduleId: 10,
          title: 'Setup Quiz',
          isRequired: true,
          passed: false,
          canStart: false,
          attemptsRemaining: 2,
          attempts: [
            _attemptJson(
              id: 77,
              status: 'PENDING_REVIEW',
              passed: null,
              revisedExam: true,
            ),
          ],
        ),
      ],
    });
    await tester.pumpWidget(
      mountResult(
        attempt: _closedAttempt(
          status: 'PENDING_REVIEW',
          passed: null,
          revisedExam: true,
        ),
        detail: _detail(module2Locked: true),
        overview: overview,
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Check evaluation status'), findsOneWidget);
    expect(find.text('Try again'), findsNothing);
    expect(find.text('Continue to next module'), findsNothing);
    expect(find.textContaining('Pass the required quizzes in earlier modules.'), findsOneWidget);
  });
}
