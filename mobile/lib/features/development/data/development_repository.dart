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
});

DevelopmentQuery developmentQuery(
  String path, {
  int? page,
  String? search,
  String? start,
  String? end,
}) => (path: path, page: page, search: search, start: start, end: end);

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
              if (query.page case final page?) 'page': page,
              if (query.search case final search?) 'search': search,
              if (query.start case final start?) 'start': start,
              if (query.end case final end?) 'end': end,
            },
          );
    });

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
    final options = Options(
      headers: {if (language != null) 'Accept-Language': language},
    );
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
