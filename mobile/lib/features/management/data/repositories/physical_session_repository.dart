import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/network/auth_session.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

typedef PhysicalJson = Map<String, dynamic>;
typedef PhysicalQuery = ({
  String path,
  int page,
  String? period,
  int? version,
  String? search,
});

PhysicalQuery physicalQuery(
  String path, {
  int page = 1,
  String? period,
  int? version,
  String? search,
}) =>
    (path: path, page: page, period: period, version: version, search: search);

class PhysicalSession {
  PhysicalSession.fromJson(this.data)
    : id = data['id'] as int,
      version = data['version'] as PhysicalJson,
      trainer = data['trainer'] as PhysicalJson,
      starts = DateTime.parse(data['scheduled_at'] as String).toLocal(),
      ends = data['ends_at'] == null
          ? null
          : DateTime.parse(data['ends_at'] as String).toLocal(),
      location = data['location'] as String,
      status = data['status'] as String;

  final PhysicalJson data, version, trainer;
  final int id;
  final DateTime starts;
  final DateTime? ends;
  final String location, status;
  bool allows(String action) => data['can_$action'] == true;
}

class PhysicalPage {
  PhysicalPage.fromJson(PhysicalJson data)
    : items = (data['results'] as List).cast<PhysicalJson>(),
      hasNext = data['next'] != null;

  final List<PhysicalJson> items;
  final bool hasNext;
}

final physicalSessionRepositoryProvider = Provider<PhysicalSessionRepository>(
  (ref) => PhysicalSessionRepository(ref.watch(apiClientProvider)),
);

final physicalDataProvider = FutureProvider.autoDispose
    .family<PhysicalJson, PhysicalQuery>((ref, query) {
      final auth = ref.watch(authControllerProvider);
      if (auth is! AuthAuthenticated ||
          !canViewPhysicalSessions(auth.identity)) {
        throw AuthSession.signInRequired();
      }
      final cancel = CancelToken();
      ref.onDispose(cancel.cancel);
      final language = ref.watch(
        languageControllerProvider.select((state) => state.language),
      );
      return ref
          .watch(physicalSessionRepositoryProvider)
          .request(
            query.path,
            language: language,
            cancelToken: cancel,
            query: {
              'page': query.page,
              'period': ?query.period,
              'training_version_id': ?query.version,
              'search': ?query.search,
            },
          );
    }, retry: (_, _) => null);

class PhysicalSessionRepository {
  PhysicalSessionRepository(this._api);
  final ApiClient _api;

  Future<PhysicalJson> request(
    String path, {
    String method = 'GET',
    Map<String, Object>? query,
    Map<String, Object?>? data,
    String? language,
    CancelToken? cancelToken,
  }) async {
    final generation = _api.session.generation;
    final endpoint = '/management/physical-sessions/$path';
    try {
      final response = await _api.dio.request(
        endpoint,
        data: data,
        queryParameters: query,
        cancelToken: cancelToken,
        options: Options(
          method: method,
          headers: {'Accept-Language': ?language},
        ),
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

Map<String, Object?> physicalScheduleFields({
  required int trainerId,
  required DateTime starts,
  DateTime? ends,
  required String location,
  String instructions = '',
  String remarks = '',
}) => {
  'trainer_id': trainerId,
  'scheduled_at': starts.toUtc().toIso8601String(),
  'ends_at': ends?.toUtc().toIso8601String(),
  'location': location.trim(),
  'instructions': instructions.trim(),
  'remarks': remarks.trim(),
};
