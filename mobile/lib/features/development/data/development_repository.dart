import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/network/auth_session.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';

typedef DevelopmentJson = Map<String, dynamic>;
typedef DevelopmentQuery = ({
  String path,
  int? page,
  String? search,
  String? start,
  String? end,
  String? kind,
  String? status,
  int? employeeId,
  int? departmentId,
  int? jobRoleId,
  int? competencyId,
  String? gapStatus,
});

DevelopmentQuery developmentQuery(
  String path, {
  int? page,
  String? search,
  String? start,
  String? end,
  String? kind,
  String? status,
  int? employeeId,
  int? departmentId,
  int? jobRoleId,
  int? competencyId,
  String? gapStatus,
}) => (
  path: path,
  page: page,
  search: search,
  start: start,
  end: end,
  kind: kind,
  status: status,
  employeeId: employeeId,
  departmentId: departmentId,
  jobRoleId: jobRoleId,
  competencyId: competencyId,
  gapStatus: gapStatus,
);

List<DevelopmentJson> developmentRows(DevelopmentJson json, String key) =>
    (json[key] as List<dynamic>? ?? const [])
        .map((row) => Map<String, dynamic>.from(row as Map))
        .toList(growable: false);

final developmentRepositoryProvider = Provider<DevelopmentRepository>(
  (ref) => DevelopmentRepository(ref.watch(apiClientProvider)),
);

final developmentDataProvider = FutureProvider.autoDispose
    .family<DevelopmentJson, DevelopmentQuery>((ref, query) async {
      final owner = ref.watch(authControllerProvider);
      if (owner is! AuthAuthenticated) throw AuthSession.signInRequired();
      final language = ref.watch(
        languageControllerProvider.select((state) => state.language),
      );
      final cancellation = CancelToken();
      ref.onDispose(cancellation.cancel);
      return ref
          .watch(developmentRepositoryProvider)
          .request(
            query.path,
            language: language,
            cancelToken: cancellation,
            query: {
              'page': ?query.page,
              'search': ?query.search,
              'start': ?query.start,
              'end': ?query.end,
              'kind': ?query.kind,
              'status': ?query.status,
              'employee_id': ?query.employeeId,
              'department_id': ?query.departmentId,
              'job_role_id': ?query.jobRoleId,
              'competency_id': ?query.competencyId,
              'gap_status': ?query.gapStatus,
            },
          );
    }, retry: (_, _) => null);

class DevelopmentRepository {
  DevelopmentRepository(this._api);

  final ApiClient _api;

  Future<DevelopmentJson> request(
    String path, {
    Map<String, Object?>? data,
    Map<String, Object>? query,
    String? language,
    CancelToken? cancelToken,
  }) async {
    final generation = _api.session.generation;
    final endpoint = '/development/$path/';
    final options = Options(headers: {'Accept-Language': ?language});
    try {
      final response = data == null
          ? await _api.dio.get(
              endpoint,
              queryParameters: query,
              options: options,
              cancelToken: cancelToken,
            )
          : await _api.dio.post(
              endpoint,
              data: data,
              options: options,
              cancelToken: cancelToken,
            );
      if (_api.session.generation != generation || !_api.session.canAuthorize) {
        throw AuthSession.signInRequired();
      }
      return Map<String, dynamic>.from(response.data as Map);
    } catch (error) {
      throw _api.mapExceptionToApiError(error);
    }
  }
}
