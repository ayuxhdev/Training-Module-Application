enum AssessmentKind { quiz, finalAssessment }

enum AttemptStatus { inProgress, pendingReview, submitted, expired, abandoned }

enum AssessmentQuestionType {
  singleChoice,
  multipleChoice,
  trueFalse,
  behavioral,
  descriptive,
}

int _integer(Map<String, dynamic> json, String key, {int minimum = 1}) {
  final value = json[key];
  if (value is! int || value < minimum) {
    throw FormatException('Invalid $key.');
  }
  return value;
}

int? _optionalId(Map<String, dynamic> json, String key) =>
    json[key] == null ? null : _integer(json, key);

String _text(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value is! String) throw FormatException('Invalid $key.');
  return value;
}

bool _flag(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value is! bool) throw FormatException('Invalid $key.');
  return value;
}

String _decimal(Map<String, dynamic> json, String key) {
  final value = _text(json, key);
  if (!RegExp(r'^\d+(?:\.\d+)?$').hasMatch(value) ||
      double.tryParse(value)?.isFinite != true) {
    throw FormatException('Invalid $key.');
  }
  return value; // Preserve the exact server Decimal; never calculate a grade.
}

DateTime _date(Map<String, dynamic> json, String key) {
  final value = DateTime.tryParse(_text(json, key));
  if (value == null) throw FormatException('Invalid $key.');
  return value;
}

DateTime? _optionalDate(Map<String, dynamic> json, String key) =>
    json[key] == null ? null : _date(json, key);

List<T> _list<T>(
  Map<String, dynamic> json,
  String key,
  T Function(Map<String, dynamic>) parse,
) {
  final value = json[key];
  if (value is! List || value.any((item) => item is! Map<String, dynamic>)) {
    throw FormatException('Invalid $key.');
  }
  return List.unmodifiable(
    value.map((item) => parse(item as Map<String, dynamic>)),
  );
}

class AssessmentEligibility {
  final bool canStart;
  final bool canResume;
  final String? blockingReason;

  const AssessmentEligibility({
    required this.canStart,
    required this.canResume,
    required this.blockingReason,
  });

  factory AssessmentEligibility.fromJson(Map<String, dynamic> json) =>
      AssessmentEligibility(
        canStart: _flag(json, 'can_start'),
        canResume: _flag(json, 'can_resume'),
        blockingReason: json['blocking_reason'] == null
            ? null
            : _text(json, 'blocking_reason'),
      );
}

class AssessmentAttemptSummary {
  final int id;
  final int attemptNumber;
  final AttemptStatus status;
  final DateTime startedAt;
  final DateTime? deadlineAt;
  final DateTime? submittedAt;
  final String? scorePoints;
  final String maximumPoints;
  final String passPercentageSnapshot;
  final bool? passed;
  final bool revisedExam;
  final String? finalizationReason;

  const AssessmentAttemptSummary({
    required this.id,
    required this.attemptNumber,
    required this.status,
    required this.startedAt,
    required this.deadlineAt,
    required this.submittedAt,
    required this.scorePoints,
    required this.maximumPoints,
    required this.passPercentageSnapshot,
    required this.passed,
    this.revisedExam = false,
    this.finalizationReason,
  });

  bool get isClosed => status != AttemptStatus.inProgress;

  /// Display-only countdown. Reaching zero never closes or grades an attempt.
  Duration? remainingAt(DateTime now) {
    if (deadlineAt == null || isClosed) return null;
    final remaining = deadlineAt!.difference(now);
    return remaining.isNegative ? Duration.zero : remaining;
  }

  factory AssessmentAttemptSummary.fromJson(Map<String, dynamic> json) {
    final passed = json['passed'];
    if (passed != null && passed is! bool) {
      throw const FormatException('Invalid passed.');
    }
    final revisedExam = json['revised_exam'] == true;
    final status = switch (json['status']) {
      'IN_PROGRESS' => AttemptStatus.inProgress,
      'PENDING_REVIEW' => AttemptStatus.pendingReview,
      'SUBMITTED' => AttemptStatus.submitted,
      'EXPIRED' => AttemptStatus.expired,
      'ABANDONED' => AttemptStatus.abandoned,
      _ => throw const FormatException('Invalid attempt status.'),
    };
    final submittedAt = _optionalDate(json, 'submitted_at');
    final scorePoints = json['score_points'] == null
        ? null
        : _decimal(json, 'score_points');
    // Validate the API's result shape; only the server determines the grade.
    final validResult = switch (status) {
      AttemptStatus.inProgress =>
        submittedAt == null && scorePoints == null && passed == null,
      AttemptStatus.pendingReview =>
        revisedExam &&
            submittedAt != null &&
            scorePoints == null &&
            passed == null,
      AttemptStatus.submitted =>
        submittedAt != null && scorePoints != null && passed != null,
      AttemptStatus.expired =>
        submittedAt != null &&
            scorePoints != null &&
            (revisedExam ? passed != null : passed == false),
      AttemptStatus.abandoned =>
        submittedAt != null && scorePoints == null && passed == null,
    };
    if (!validResult) {
      throw const FormatException('Inconsistent assessment result fields.');
    }
    return AssessmentAttemptSummary(
      id: _integer(json, 'id'),
      attemptNumber: _integer(json, 'attempt_number'),
      status: status,
      startedAt: _date(json, 'started_at'),
      deadlineAt: _optionalDate(json, 'deadline_at'),
      submittedAt: submittedAt,
      scorePoints: scorePoints,
      maximumPoints: _decimal(json, 'maximum_points'),
      passPercentageSnapshot: _decimal(json, 'pass_percentage_snapshot'),
      passed: passed as bool?,
      revisedExam: revisedExam,
      finalizationReason: json['finalization_reason'] as String?,
    );
  }
}

class AssessmentOverview {
  final int id;
  final AssessmentKind kind;
  final int? moduleId;
  final String title;
  final int sequence;
  final bool isRequired;
  final String passPercentage;
  final int? timeLimitMinutes;
  final int maxAttempts;
  final int attemptsUsed;
  final int attemptsRemaining;
  final int? ongoingAttemptId;
  final bool passed;
  final bool completed;
  final bool revisedExam;
  final AssessmentEligibility eligibility;
  final List<String> availableContentLanguages;
  final String instructions;
  final List<AssessmentAttemptSummary> attempts;

  AssessmentOverview.fromJson(Map<String, dynamic> json)
    : id = _integer(json, 'id'),
      kind = switch (json['kind']) {
        'QUIZ' => AssessmentKind.quiz,
        'FINAL' => AssessmentKind.finalAssessment,
        _ => throw const FormatException('Invalid assessment kind.'),
      },
      moduleId = _optionalId(json, 'module_id'),
      title = _text(json, 'title'),
      sequence = _integer(json, 'sequence'),
      isRequired = _flag(json, 'is_required'),
      passPercentage = _decimal(json, 'pass_percentage'),
      timeLimitMinutes = _optionalId(json, 'time_limit_minutes'),
      maxAttempts = _integer(json, 'max_attempts'),
      attemptsUsed = _integer(json, 'attempts_used', minimum: 0),
      attemptsRemaining = _integer(json, 'attempts_remaining', minimum: 0),
      ongoingAttemptId = _optionalId(json, 'ongoing_attempt_id'),
      passed = _flag(json, 'passed'),
      completed = _flag(json, 'completed'),
      revisedExam = json['revised_exam'] == true,
      eligibility = AssessmentEligibility.fromJson(json),
      availableContentLanguages = _contentLanguages(
        json['available_content_languages'],
      ),
      instructions = json['instructions'] as String? ?? '',
      attempts = _list(json, 'attempts', AssessmentAttemptSummary.fromJson);
}

class AssignmentAssessments {
  final int assignmentId;
  final int trainingVersionId;
  final List<AssessmentOverview> assessments;

  AssignmentAssessments.fromJson(Map<String, dynamic> json)
    : assignmentId = _integer(json, 'assignment_id'),
      trainingVersionId = _integer(json, 'training_version_id'),
      assessments = _list(json, 'assessments', AssessmentOverview.fromJson);
}

class AssessmentOption {
  final int id;
  final String text;
  final int position;

  AssessmentOption.fromJson(Map<String, dynamic> json)
    : id = _integer(json, 'id'),
      text = _text(json, 'text'),
      position = _integer(json, 'position');
}

class AssessmentQuestion {
  final int id;
  final int position;
  final String points;
  final String prompt;
  final AssessmentQuestionType type;
  final List<AssessmentOption> options;

  AssessmentQuestion.fromJson(
    Map<String, dynamic> json, {
    bool revisedExam = false,
  }) : id = _integer(json, 'id'),
       position = _integer(json, 'position'),
       points = revisedExam ? '' : _decimal(json, 'points'),
       prompt = _text(json, 'prompt'),
       type = switch (json['type']) {
         'SINGLE_CHOICE' => AssessmentQuestionType.singleChoice,
         'TRUE_FALSE' => AssessmentQuestionType.trueFalse,
         'MULTIPLE_CHOICE' when revisedExam =>
           AssessmentQuestionType.multipleChoice,
         'BEHAVIORAL' when revisedExam => AssessmentQuestionType.behavioral,
         'DESCRIPTIVE' when revisedExam => AssessmentQuestionType.descriptive,
         _ => throw const FormatException('Unsupported question type.'),
       },
       options = _list(json, 'options', AssessmentOption.fromJson);
}

bool hasExamAnswer(Object? value) => switch (value) {
  int _ => true,
  String text => text.trim().isNotEmpty,
  List<int> choices => choices.isNotEmpty,
  _ => false,
};

Map<int, Object?> _savedExamAnswers(
  Object? data,
  List<AssessmentQuestion> questions,
) {
  if (data is! Map<String, dynamic>) {
    throw const FormatException('Invalid saved exam answers.');
  }
  final byId = {for (final question in questions) question.id: question};
  final parsed = <int, Object?>{};
  for (final entry in data.entries) {
    final id = int.tryParse(entry.key);
    final question = byId[id];
    if (id == null || question == null || id.toString() != entry.key) {
      throw const FormatException('Invalid saved exam question.');
    }
    final value = entry.value;
    bool knownOption(Object? option) =>
        option is int && question.options.any((item) => item.id == option);
    final valid =
        value == null ||
        switch (question.type) {
          AssessmentQuestionType.singleChoice ||
          AssessmentQuestionType.trueFalse => knownOption(value),
          AssessmentQuestionType.multipleChoice =>
            value is List &&
                value.every(knownOption) &&
                value.toSet().length == value.length,
          AssessmentQuestionType.behavioral ||
          AssessmentQuestionType.descriptive => value is String,
        };
    if (!valid) throw const FormatException('Invalid saved exam answer.');
    parsed[id] = value is List
        ? List<int>.unmodifiable(value.cast<int>())
        : value;
  }
  return Map.unmodifiable(parsed);
}

class AssessmentRecordedAnswer {
  final int assessmentQuestionId;
  final int presentedPosition;
  final String prompt;
  final int? selectedOptionId;
  final String? selectedOptionText;
  final String pointsPossible;
  final String? pointsAwarded;

  AssessmentRecordedAnswer.fromJson(Map<String, dynamic> json)
    : assessmentQuestionId = _integer(json, 'assessment_question_id'),
      presentedPosition = _integer(json, 'presented_position'),
      prompt = _text(json, 'prompt'),
      selectedOptionId = _optionalId(json, 'selected_option_id'),
      selectedOptionText = json['selected_option_text'] == null
          ? null
          : _text(json, 'selected_option_text'),
      pointsPossible = _decimal(json, 'points_possible'),
      pointsAwarded = json['points_awarded'] == null
          ? null
          : _decimal(json, 'points_awarded');
}

class AssessmentAttempt {
  final AssessmentAttemptSummary summary;
  final int assignmentId;
  final int assessmentId;
  final int trainingVersionId;
  final String assignmentStatus;
  final int? certificateId;
  final List<AssessmentQuestion> questions;
  final List<AssessmentRecordedAnswer> answers;
  final int? responseVersion;
  final DateTime? serverNow;
  final String contentLanguage;
  final String instructions;
  final Stopwatch _elapsedSinceReceipt = Stopwatch()..start();
  late final Map<int, Object?> savedAnswers;

  DateTime estimatedServerNow() =>
      serverNow?.add(_elapsedSinceReceipt.elapsed) ?? DateTime.now();

  AssessmentAttempt.fromJson(Map<String, dynamic> json)
    : summary = AssessmentAttemptSummary.fromJson(json),
      assignmentId = _integer(json, 'assignment_id'),
      assessmentId = _integer(json, 'assessment_id'),
      trainingVersionId = _integer(json, 'training_version_id'),
      assignmentStatus = _text(json, 'assignment_status'),
      certificateId = _optionalId(json, 'certificate_id'),
      questions = _list(
        json,
        'questions',
        (question) => AssessmentQuestion.fromJson(
          question,
          revisedExam: json['revised_exam'] == true,
        ),
      ),
      answers = _list(json, 'answers', AssessmentRecordedAnswer.fromJson),
      responseVersion = json['revised_exam'] == true
          ? _integer(json, 'response_version', minimum: 0)
          : null,
      contentLanguage = _contentLanguage(json['content_language']),
      instructions = json['instructions'] as String? ?? '',
      serverNow = json['revised_exam'] == true
          ? _date(json, 'server_now')
          : null {
    savedAnswers = summary.revisedExam
        ? _savedExamAnswers(json['saved_answers'], questions)
        : const {};
    if (summary.revisedExam && summary.deadlineAt == null) {
      throw const FormatException('A revised exam requires a server deadline.');
    }
  }
}

String _contentLanguage(Object? value) => switch (value) {
  'hi' => 'hi',
  'en' || null => 'en',
  _ => throw const FormatException('Invalid exam content language.'),
};

List<String> _contentLanguages(Object? value) {
  if (value == null) return const ['en'];
  if (value is! List ||
      !value.contains('en') ||
      value.any((language) => language != 'en' && language != 'hi')) {
    throw const FormatException('Invalid available exam languages.');
  }
  return List<String>.unmodifiable(value.cast<String>());
}
