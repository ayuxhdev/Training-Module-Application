import 'assignment.dart';

class LessonProgress {
  final double resumePosition;
  final double watchedSeconds;
  final double progressPercent;
  final bool completed;
  final DateTime? completedAt;
  final List<List<double>> watchedRanges;
  final int? sessionId;
  final double? playbackDurationSeconds;
  final double? recoveryPosition;

  LessonProgress({
    required this.resumePosition,
    required this.watchedSeconds,
    required this.progressPercent,
    required this.completed,
    this.completedAt,
    List<List<double>> watchedRanges = const [],
    this.sessionId,
    this.playbackDurationSeconds,
    this.recoveryPosition,
  }) : watchedRanges = List.unmodifiable(
         watchedRanges.map((range) => List<double>.unmodifiable(range)),
       );

  factory LessonProgress.fromJson(Map<String, dynamic> json) {
    double number(dynamic value) {
      final result = double.tryParse(value?.toString() ?? '0');
      if (result == null || !result.isFinite || result < 0) {
        throw const FormatException('Invalid lesson progress number.');
      }
      return result;
    }

    final ranges = <List<double>>[];
    for (final range in json['watched_ranges'] as List? ?? const []) {
      if (range is! List || range.length != 2) {
        throw const FormatException('Invalid watched range.');
      }
      final start = number(range[0]);
      final end = number(range[1]);
      if (end <= start || (ranges.isNotEmpty && start <= ranges.last[1])) {
        throw const FormatException(
          'Watched ranges must be ordered and merged.',
        );
      }
      ranges.add([start, end]);
    }
    final sessionId = json['session_id'];
    if (sessionId != null && (sessionId is! int || sessionId <= 0)) {
      throw const FormatException('Invalid playback session ID.');
    }
    final percent = number(json['progress_percent']);
    if (percent > 100) {
      throw const FormatException('Invalid progress percentage.');
    }
    return LessonProgress(
      resumePosition: number(json['resume_position']),
      watchedSeconds: number(json['watched_seconds']),
      progressPercent: percent,
      completed: json['completed'] as bool? ?? false,
      completedAt: json['completed_at'] != null
          ? DateTime.tryParse(json['completed_at'])
          : null,
      watchedRanges: ranges,
      sessionId: sessionId,
      playbackDurationSeconds: json['playback_duration_seconds'] == null
          ? null
          : number(json['playback_duration_seconds']),
      recoveryPosition: json['recovery_position'] == null
          ? null
          : number(json['recovery_position']),
    );
  }
}

class LessonLearning {
  final int id;
  final String title;
  final int position;
  final String type;
  final bool isRequired;
  final String body;
  final int? videoDurationSeconds;
  final double? minimumWatchPercent;
  final LessonProgress progress;
  final String playbackMode;
  final bool locked;
  final String? blockingReason;

  LessonLearning({
    required this.id,
    required this.title,
    required this.position,
    required this.type,
    required this.isRequired,
    required this.body,
    this.videoDurationSeconds,
    this.minimumWatchPercent,
    required this.progress,
    this.playbackMode = 'tracked',
    this.locked = false,
    this.blockingReason,
  });

  factory LessonLearning.fromJson(Map<String, dynamic> json) {
    return LessonLearning(
      id: json['id'] as int? ?? 0,
      title: json['title'] as String? ?? '',
      position: json['position'] as int? ?? 0,
      type: json['type'] as String? ?? '',
      isRequired: json['is_required'] as bool? ?? false,
      body: json['body'] as String? ?? '',
      videoDurationSeconds: json['video_duration_seconds'] as int?,
      minimumWatchPercent: json['minimum_watch_percent'] != null
          ? double.tryParse(json['minimum_watch_percent'].toString())
          : null,
      progress: LessonProgress.fromJson(json['progress'] ?? {}),
      locked: json['locked'] == true,
      blockingReason: json['blocking_reason'] as String?,
      playbackMode: json['locked'] == true
          ? 'unavailable'
          : !json.containsKey('playback_mode')
          ? 'tracked'
          : ['tracked', 'read_only_replay'].contains(json['playback_mode'])
          ? json['playback_mode'] as String
          : 'unavailable',
    );
  }
}

class ModuleLearning {
  final int id;
  final String title;
  final String description;
  final int position;
  final List<LessonLearning> lessons;
  final bool locked;
  final String? blockingReason;

  ModuleLearning({
    required this.id,
    required this.title,
    required this.description,
    required this.position,
    required this.lessons,
    this.locked = false,
    this.blockingReason,
  });

  factory ModuleLearning.fromJson(Map<String, dynamic> json) {
    return ModuleLearning(
      id: json['id'] as int? ?? 0,
      title: json['title'] as String? ?? '',
      description: json['description'] as String? ?? '',
      position: json['position'] as int? ?? 0,
      locked: json['locked'] == true,
      blockingReason: json['blocking_reason'] as String?,
      lessons:
          (json['lessons'] as List<dynamic>?)
              ?.map((e) => LessonLearning.fromJson(e as Map<String, dynamic>))
              .toList() ??
          [],
    );
  }
}

class PhysicalSession {
  final DateTime scheduledAt;
  final String location;
  final String instructions;
  final String status;
  final String attendance;
  final String? practicalStatus;
  final bool? practicalPassed;

  PhysicalSession.fromJson(Map<String, dynamic> json)
    : scheduledAt = DateTime.parse(json['scheduled_at'] as String),
      location = json['location'] as String,
      instructions = json['instructions'] as String? ?? '',
      status = json['status'] as String,
      attendance = json['attendance'] as String,
      practicalStatus = json['practical_status'] as String?,
      practicalPassed = json['practical_passed'] as bool?;
}

class PhysicalProgress {
  final String instructions;
  final bool attendanceRequired;
  final bool practicalRequired;
  final bool complete;
  final List<PhysicalSession> sessions;

  PhysicalProgress.fromJson(Map<String, dynamic> json)
    : instructions = json['instructions'] as String? ?? '',
      attendanceRequired = json['attendance_required'] as bool,
      practicalRequired = json['practical_required'] as bool,
      complete = json['physical_complete'] as bool,
      sessions = List.unmodifiable(
        (json['sessions'] as List).map(
          (item) => PhysicalSession.fromJson(item as Map<String, dynamic>),
        ),
      );
}

class AssignmentDetail {
  final int id;
  final int trainingId;
  final String trainingTitle;
  final int versionNumber;
  final String status;
  final int? certificateId;
  final DateTime? assignedAt;
  final DateTime? dueAt;
  final DateTime? startedAt;
  final DateTime? completedAt;
  final bool isOverdue;
  final List<ModuleLearning> modules;
  final TrainingDelivery deliveryType;
  final PhysicalProgress? physical;
  final String contentLanguage;
  final bool usesPremiumCertificate;
  final bool feedbackAvailable;

  AssignmentDetail({
    required this.id,
    required this.trainingId,
    required this.trainingTitle,
    required this.versionNumber,
    required this.status,
    this.certificateId,
    this.assignedAt,
    this.dueAt,
    this.startedAt,
    this.completedAt,
    required this.isOverdue,
    required this.modules,
    this.deliveryType = TrainingDelivery.digital,
    this.physical,
    this.contentLanguage = 'en',
    this.usesPremiumCertificate = false,
    this.feedbackAvailable = false,
  });

  factory AssignmentDetail.fromJson(Map<String, dynamic> json) {
    return AssignmentDetail(
      id: json['id'] as int? ?? 0,
      trainingId: json['training_id'] as int? ?? 0,
      trainingTitle: json['training_title'] as String? ?? '',
      versionNumber: json['version_number'] as int? ?? 1,
      status: json['status'] as String? ?? '',
      certificateId: json['certificate_id'] as int?,
      assignedAt: json['assigned_at'] != null
          ? DateTime.tryParse(json['assigned_at'])
          : null,
      dueAt: json['due_at'] != null ? DateTime.tryParse(json['due_at']) : null,
      startedAt: json['started_at'] != null
          ? DateTime.tryParse(json['started_at'])
          : null,
      completedAt: json['completed_at'] != null
          ? DateTime.tryParse(json['completed_at'])
          : null,
      isOverdue: json['is_overdue'] as bool? ?? false,
      deliveryType: TrainingDelivery.fromJson(json['delivery_type']),
      contentLanguage: json['content_language'] == 'hi' ? 'hi' : 'en',
      usesPremiumCertificate: json['uses_premium_certificate'] == true,
      feedbackAvailable: json['feedback_available'] == true,
      physical: json['physical'] == null
          ? null
          : PhysicalProgress.fromJson(json['physical'] as Map<String, dynamic>),
      modules:
          (json['modules'] as List<dynamic>?)
              ?.map((e) => ModuleLearning.fromJson(e as Map<String, dynamic>))
              .toList() ??
          [],
    );
  }

  int get requiredLessonsCompleted {
    return modules
        .expand((m) => m.lessons)
        .where((l) => l.isRequired && l.progress.completed)
        .length;
  }

  int get requiredLessonsTotal {
    return modules.expand((m) => m.lessons).where((l) => l.isRequired).length;
  }
}
