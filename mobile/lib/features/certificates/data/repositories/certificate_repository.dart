import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/features/certificates/domain/models/certificate_document.dart';
import 'package:dio/dio.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/features/certificates/domain/models/certificate.dart';
import 'package:training_app/features/certificates/domain/models/certificate_detail.dart';

final certificateRepositoryProvider = Provider<CertificateRepository>((ref) {
  return CertificateRepository(apiClient: ref.watch(apiClientProvider));
});

class CertificateRepository {
  final ApiClient apiClient;

  CertificateRepository({required this.apiClient});

  static const documentHeaders = {'X-GN-Certificate-Version': '1'};

  /// Returns all certificates for the authenticated employee, consuming every
  /// page of the paginated response. The list is server-ordered (newest first).
  Future<List<Certificate>> getCertificates({CancelToken? cancelToken}) async {
    try {
      final certificates = <Certificate>[];
      var page = 1;
      while (true) {
        final response = page == 1
            ? await apiClient.dio.get(
                '/certificates/',
                cancelToken: cancelToken,
              )
            : await apiClient.dio.get(
                '/certificates/',
                queryParameters: {'page': page},
                cancelToken: cancelToken,
              );
        final data = response.data as Map<String, dynamic>;
        final results = data['results'] as List<dynamic>;
        certificates.addAll(
          results.map(
            (item) => Certificate.fromJson(item as Map<String, dynamic>),
          ),
        );
        if (data['next'] == null) return certificates;
        if (results.isEmpty || data['next'] is! String) {
          throw const FormatException(
            'Invalid certificate pagination response.',
          );
        }
        page++;
      }
    } catch (e) {
      throw apiClient.mapExceptionToApiError(e);
    }
  }

  Future<AssignmentCertificateStatus> assignmentCertificate(
    int assignmentId, {
    bool claim = false,
    CancelToken? cancelToken,
  }) async {
    if (assignmentId <= 0) throw ArgumentError.value(assignmentId);
    final path = '/assignments/$assignmentId/certificate/';
    final options = Options(headers: documentHeaders);
    try {
      final response = claim
          ? await apiClient.dio.post(
              path,
              options: options,
              cancelToken: cancelToken,
            )
          : await apiClient.dio.get(
              path,
              options: options,
              cancelToken: cancelToken,
            );
      return AssignmentCertificateStatus.fromJson(
        response.data as Map<String, dynamic>,
      );
    } catch (error) {
      if (error is DioException && CancelToken.isCancel(error)) rethrow;
      throw apiClient.mapExceptionToApiError(error);
    }
  }

  Future<Uint8List> getOfficialPdf(
    int id,
    String language, {
    CancelToken? cancelToken,
  }) async {
    if (id <= 0 || (language != 'en' && language != 'hi')) {
      throw ArgumentError('Invalid PDF request.');
    }
    try {
      final response = await apiClient.dio.get<List<int>>(
        '/certificates/$id/pdf/',
        queryParameters: {'language': language},
        options: Options(
          responseType: ResponseType.bytes,
          headers: documentHeaders,
        ),
        cancelToken: cancelToken,
      );
      final type = response.headers
          .value('content-type')
          ?.split(';')
          .first
          .trim();
      final bytes = response.data;
      if (type != 'application/pdf' ||
          bytes == null ||
          bytes.length < 5 ||
          bytes.length > 20 * 1024 * 1024 ||
          String.fromCharCodes(bytes.take(5)) != '%PDF-') {
        throw const FormatException('Invalid official certificate document.');
      }
      return Uint8List.fromList(bytes);
    } catch (error) {
      if (error is DioException && CancelToken.isCancel(error)) rethrow;
      throw apiClient.mapExceptionToApiError(error);
    }
  }

  /// Returns the full detail for a single certificate owned by the authenticated
  /// employee. Throws [ApiError] with status 404 if not found or not owned.
  Future<CertificateDetail> getCertificateDetail(
    int certificateId, {
    CancelToken? cancelToken,
  }) async {
    if (certificateId <= 0) {
      throw ArgumentError('certificateId must be a positive integer.');
    }
    try {
      final response = await apiClient.dio.get(
        '/certificates/$certificateId/',
        options: Options(headers: documentHeaders),
        cancelToken: cancelToken,
      );
      final certificate = CertificateDetail.fromJson(
        response.data as Map<String, dynamic>,
      );
      if (certificate.id != certificateId) {
        throw const FormatException(
          'Certificate response does not match the requested certificate.',
        );
      }
      return certificate;
    } catch (e) {
      throw apiClient.mapExceptionToApiError(e);
    }
  }
}
