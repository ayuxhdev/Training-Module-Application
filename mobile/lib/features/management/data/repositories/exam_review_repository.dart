import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/network/auth_session.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class ExamReviewSummary {
  ExamReviewSummary.fromJson(Map<String, dynamic> json)
    : id = json['id'] as int,
      employee = json['employee']['display_name'] as String,
      employeeCode = json['employee']['employee_code'] as String,
      training = json['training']['catalog_title'] as String,
      version = json['training_version']['version_number'] as int,
      assessment = json['assessment']['title'] as String,
      attemptNumber = json['attempt_number'] as int,
      status = json['status'] as String,
      submittedAt = DateTime.parse(json['submitted_at'] as String),
      score = json['score_points'] as String?,
      maximum = json['maximum_points'] as String,
      passed = json['passed'] as bool?,
      canFinalize =
          json['can_finalize'] == true && json['status'] == 'PENDING_REVIEW';

  final int id, version, attemptNumber;
  final String employee, employeeCode, training, assessment, status, maximum;
  final DateTime submittedAt;
  final String? score;
  final bool? passed;
  final bool canFinalize;
}

class ExamReviewAnswer {
  ExamReviewAnswer.fromJson(Map<String, dynamic> json)
    : id = json['id'] as int,
      position = json['position'] as int,
      type = json['type'] as String,
      prompt = json['prompt'] as String,
      response = json['response_text'] as String,
      options = (json['selected_options'] as List)
          .map((row) => row['text'] as String)
          .toList(growable: false),
      criteria = json['evaluation_criteria'] as String?,
      maximum = json['maximum_points'] as String?,
      minimum = json['minimum_passing_points'] as String?,
      marks = json['points_awarded'] as String?,
      correct = json['is_correct'] as bool?,
      remarks = json['review_remarks'] as String?;

  final int id, position;
  final String type, prompt, response;
  final List<String> options;
  final String? criteria, maximum, minimum, marks, remarks;
  final bool? correct;
  bool get isDescriptive => type == 'DESCRIPTIVE';
  bool get isBehavioral => type == 'BEHAVIORAL';
}

class ExamReviewDetail {
  ExamReviewDetail.fromJson(Map<String, dynamic> json)
    : summary = ExamReviewSummary.fromJson(json),
      answers = (json['answers'] as List)
          .map((row) => ExamReviewAnswer.fromJson(row as Map<String, dynamic>))
          .toList(growable: false);

  final ExamReviewSummary summary;
  final List<ExamReviewAnswer> answers;
}

class ExamReviewGrade {
  const ExamReviewGrade(this.answerId, this.marks, this.remarks);
  final int answerId;
  final String marks, remarks;

  Map<String, Object> toJson() => {
    'answer_id': answerId,
    'marks': marks,
    'remarks': remarks,
  };
}

class ExamReviewPage {
  ExamReviewPage.fromJson(Map<String, dynamic> json)
    : items = (json['results'] as List)
          .map((row) => ExamReviewSummary.fromJson(row as Map<String, dynamic>))
          .toList(growable: false),
      hasNext = json['next'] != null;

  final List<ExamReviewSummary> items;
  final bool hasNext;
}

final examReviewRepositoryProvider = Provider<ExamReviewRepository>(
  (ref) => ExamReviewRepository(ref.watch(apiClientProvider)),
);

final examReviewQueueProvider = FutureProvider.autoDispose
    .family<ExamReviewPage, ({bool recorded, int page})>((ref, query) {
      final auth = ref.watch(authControllerProvider);
      if (auth is! AuthAuthenticated || !canReviewExaminations(auth.identity)) {
        throw AuthSession.signInRequired();
      }
      final cancel = CancelToken();
      ref.onDispose(cancel.cancel);
      return ref
          .watch(examReviewRepositoryProvider)
          .queue(
            recorded: query.recorded,
            page: query.page,
            cancelToken: cancel,
          );
    }, retry: (_, _) => null);

final examReviewDetailProvider = FutureProvider.autoDispose
    .family<ExamReviewDetail, int>((ref, id) {
      final auth = ref.watch(authControllerProvider);
      if (auth is! AuthAuthenticated || !canReviewExaminations(auth.identity)) {
        throw AuthSession.signInRequired();
      }
      final cancel = CancelToken();
      ref.onDispose(cancel.cancel);
      return ref
          .watch(examReviewRepositoryProvider)
          .detail(id, cancelToken: cancel);
    }, retry: (_, _) => null);

class ExamReviewRepository {
  ExamReviewRepository(this._api);

  final ApiClient _api;
  static const _base = '/management/exam-reviews/';

  Future<ExamReviewPage> queue({
    required bool recorded,
    required int page,
    CancelToken? cancelToken,
  }) async => ExamReviewPage.fromJson(
    await _request(
      _base,
      query: {'status': recorded ? 'recorded' : 'pending', 'page': page},
      cancelToken: cancelToken,
    ),
  );

  Future<ExamReviewDetail> detail(int id, {CancelToken? cancelToken}) async =>
      ExamReviewDetail.fromJson(
        await _request('$_base$id/', cancelToken: cancelToken),
      );

  Future<ExamReviewDetail> finalize(
    int id,
    List<ExamReviewGrade> grades, {
    CancelToken? cancelToken,
  }) async => ExamReviewDetail.fromJson(
    await _request(
      '$_base$id/finalize/',
      data: {'grades': grades.map((grade) => grade.toJson()).toList()},
      cancelToken: cancelToken,
    ),
  );

  Future<Map<String, dynamic>> _request(
    String path, {
    Map<String, Object>? query,
    Map<String, Object>? data,
    CancelToken? cancelToken,
  }) async {
    final generation = _api.session.generation;
    try {
      final response = data == null
          ? await _api.dio.get(
              path,
              queryParameters: query,
              cancelToken: cancelToken,
            )
          : await _api.dio.post(path, data: data, cancelToken: cancelToken);
      if (_api.session.generation != generation || !_api.session.canAuthorize) {
        throw AuthSession.signInRequired();
      }
      return Map<String, dynamic>.from(response.data as Map);
    } catch (error) {
      throw _api.mapExceptionToApiError(error);
    }
  }
}
