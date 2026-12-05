enum CertificateDesign {
  legacy,
  premium;

  static CertificateDesign fromJson(Map<String, dynamic> json) =>
      switch (json['design']) {
        'legacy' => legacy,
        'premium' => premium,
        null when !json.containsKey('design') => legacy,
        _ => throw const FormatException('Unknown certificate design.'),
      };
}

enum CertificateAvailability {
  notEligible,
  pendingConfiguration,
  ready,
  issued,
  revoked,
}

class AssignmentCertificateStatus {
  const AssignmentCertificateStatus(this.availability, this.certificateId);

  final CertificateAvailability availability;
  final int? certificateId;

  factory AssignmentCertificateStatus.fromJson(Map<String, dynamic> json) {
    final availability = switch (json['status']) {
      'not_eligible' => CertificateAvailability.notEligible,
      'pending_configuration' => CertificateAvailability.pendingConfiguration,
      'ready' => CertificateAvailability.ready,
      'issued' => CertificateAvailability.issued,
      'revoked' => CertificateAvailability.revoked,
      _ => throw const FormatException('Unknown certificate status.'),
    };
    final id = json['certificate_id'];
    final isRecord =
        availability == CertificateAvailability.issued ||
        availability == CertificateAvailability.revoked;
    if (isRecord ? id is! int || id <= 0 : id != null) {
      throw const FormatException('Inconsistent certificate status.');
    }
    return AssignmentCertificateStatus(availability, id as int?);
  }
}
