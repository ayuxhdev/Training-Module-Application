import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/features/certificates/domain/models/certificate_detail.dart';
import 'package:training_app/features/certificates/domain/models/certificate_document.dart';
import 'package:training_app/features/certificates/domain/models/certificate_print_data.dart';

Map<String, dynamic> certificate() => {
  'id': 4,
  'certificate_number': 'SYNTHETIC',
  'training_title': 'Training',
  'version_number': 1,
  'employee_name': 'Employee',
  'employee_code': 'TEST',
  'issued_at': '2026-01-01T00:00:00Z',
  'is_revoked': false,
  'revoked_at': null,
  'assignment_id': 5,
  'has_document': false,
};

void main() {
  test('legacy response still supports the existing local PDF', () {
    final detail = CertificateDetail.fromJson(certificate());
    expect(detail.design, CertificateDesign.legacy);
    expect(CertificatePrintData.fromCertificateDetail(detail).certificateId, 4);
  });

  test('premium response cannot reach local PDF generation', () {
    final detail = CertificateDetail.fromJson({
      ...certificate(),
      'design': 'premium',
      'available_languages': ['en', 'hi'],
      'pdf_available': false,
    });
    expect(detail.availableLanguages, ['en', 'hi']);
    expect(detail.pdfAvailable, isFalse);
    expect(detail.pdfAvailableLanguages, isEmpty);
    expect(
      () => CertificatePrintData.fromCertificateDetail(detail),
      throwsFormatException,
    );
  });

  test(
    'explicit English PDF availability is independent of printable Hindi',
    () {
      final detail = CertificateDetail.fromJson({
        ...certificate(),
        'design': 'premium',
        'available_languages': ['en', 'hi'],
        'pdf_available': false,
        'pdf_available_languages': ['en'],
      });
      expect(detail.availableLanguages, ['en', 'hi']);
      expect(detail.pdfAvailableLanguages, ['en']);
      expect(detail.pdfAvailable, isTrue);
    },
  );

  test('old boolean alone cannot approve a language for server PDF export', () {
    final detail = CertificateDetail.fromJson({
      ...certificate(),
      'design': 'premium',
      'available_languages': ['en', 'hi'],
      'pdf_available': true,
    });
    expect(detail.pdfAvailableLanguages, isEmpty);
    expect(detail.pdfAvailable, isFalse);
  });

  test('PDF languages must be a distinct subset of printable languages', () {
    for (final invalid in [
      ['hi'],
      ['en', 'en'],
      ['es'],
      'en',
    ]) {
      expect(
        () => CertificateDetail.fromJson({
          ...certificate(),
          'design': 'premium',
          'available_languages': ['en'],
          'pdf_available_languages': invalid,
        }),
        throwsFormatException,
      );
    }
  });

  test('revoked premium remains visible and has no available PDF', () {
    final detail = CertificateDetail.fromJson({
      ...certificate(),
      'design': 'premium',
      'available_languages': [],
      'pdf_available': false,
      'pdf_available_languages': [],
      'is_revoked': true,
      'revoked_at': '2026-02-01T00:00:00Z',
    });
    expect(detail.design, CertificateDesign.premium);
    expect(detail.isRevoked, isTrue);
    expect(detail.availableLanguages, isEmpty);
    expect(detail.pdfAvailable, isFalse);
    expect(detail.pdfAvailableLanguages, isEmpty);
    expect(
      () => CertificatePrintData.fromCertificateDetail(detail),
      throwsFormatException,
    );
  });

  test('certificate readiness cannot imply issuance or invent an ID', () {
    final ready = AssignmentCertificateStatus.fromJson({
      'status': 'ready',
      'certificate_id': null,
    });
    expect(ready.availability, CertificateAvailability.ready);
    expect(ready.certificateId, isNull);
    expect(
      () => AssignmentCertificateStatus.fromJson({
        'status': 'issued',
        'certificate_id': null,
      }),
      throwsFormatException,
    );
  });
}
