import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';

typedef PerformanceJson = Map<String, dynamic>;
typedef PerformanceQuery = ({
  String path,
  int? page,
  String? search,
  String? status,
  int? evaluationId,
});

PerformanceQuery performanceQuery(
  String path, {
  int? page,
  String? search,
  String? status,
  int? evaluationId,
}) => (
  path: path,
  page: page,
  search: search,
  status: status,
  evaluationId: evaluationId,
);

final performanceRepositoryProvider = Provider<PerformanceRepository>(
  (ref) => PerformanceRepository(ref.watch(apiClientProvider)),
);

final performanceProvider = FutureProvider.autoDispose
    .family<PerformanceJson, PerformanceQuery>((ref, query) {
      final auth = ref.watch(authControllerProvider);
      if (auth is! AuthAuthenticated ||
          !auth.identity.capabilities.contains('performance_reviews')) {
        throw ApiError(
          statusCode: 403,
          message: 'Performance access is unavailable.',
        );
      }
      final token = CancelToken();
      ref.onDispose(token.cancel);
      final language = ref.watch(
        languageControllerProvider.select((state) => state.language),
      );
      return ref
          .watch(performanceRepositoryProvider)
          .request(
            query.path,
            query: {
              'page': ?query.page,
              'search': ?query.search,
              'status': ?query.status,
              'evaluation_id': ?query.evaluationId,
            },
            language: language,
            cancelToken: token,
          );
    }, retry: (_, _) => null);

class PerformanceRepository {
  PerformanceRepository(this._api);
  final ApiClient _api;

  Future<PerformanceJson> request(
    String path, {
    Map<String, Object?>? query,
    Map<String, Object?>? data,
    String? language,
    CancelToken? cancelToken,
  }) async {
    final generation = _api.session.generation;
    try {
      final response = await _api.dio.request<PerformanceJson>(
        '/management/performance/$path',
        queryParameters: query,
        data: data,
        cancelToken: cancelToken,
        options: Options(
          method: data == null ? 'GET' : 'POST',
          headers: {'Accept-Language': ?language},
        ),
      );
      if (cancelToken?.cancelError case final error?) throw error;
      if (_api.session.generation != generation || !_api.session.canAuthorize) {
        throw ApiError(
          statusCode: 401,
          message: 'Your session has ended. Sign in again to continue.',
        );
      }
      return response.data ??
          (throw const FormatException('Missing performance response.'));
    } catch (error) {
      throw _api.mapExceptionToApiError(error);
    }
  }
}
