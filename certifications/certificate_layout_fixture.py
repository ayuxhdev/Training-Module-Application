"""Synthetic certificates for database-free PDF and browser layout regressions."""

import json
import sys
from datetime import date
from io import BytesIO

import django
from django.conf import settings
from PIL import Image

from config import isolated_test_defaults


def synthetic_certificate(*, maximum=False):
    from certifications.models import Certificate, CertificateDesign
    from certifications.signature_assets import read_design_assets, signature_fingerprint, validate_signature_png

    contents = BytesIO()
    Image.new("RGB", (64, 32), "#103f30").save(contents, format="PNG")
    signature = validate_signature_png(contents.getvalue())
    logo, regular_font, bold_font = read_design_assets()
    design = CertificateDesign(
        pk=1, signature_png=signature, signature_sha256=signature_fingerprint(signature),
        company_logo_png=logo, regular_font=regular_font, bold_font=bold_font,
        signatory_name="Sample signatory",
    )
    certificate = Certificate(
        pk=1, assignment_id=1, design=design, employee_name_snapshot="Arjun शर्मा & Singh",
        employee_code_snapshot="TEST-1", training_title_snapshot="Machine Safety",
        training_title_hi_snapshot="मशीन Safety सुरक्षा", version_number_snapshot=1,
        certificate_number="GN-SAMPLE-001", completed_on_snapshot=date(2026, 1, 2),
    )
    if maximum:
        for field in ("employee_name_snapshot", "training_title_snapshot", "training_title_hi_snapshot", "certificate_number"):
            setattr(certificate, field, "W" * Certificate._meta.get_field(field).max_length)
        design.signatory_name = "W" * CertificateDesign._meta.get_field("signatory_name").max_length
    return certificate


if __name__ == "__main__":
    # Standalone settings exclude all application credentials and database access.
    settings.configure(
        **{name: value for name, value in vars(isolated_test_defaults).items() if name.isupper()},
        SECRET_KEY="certificate-layout-fixture",
        DATABASES={"default": {"ENGINE": "django.db.backends.dummy"}},
    )
    django.setup()
    from certifications.presentation import certificate_html

    fixtures = {
        variant: {language: certificate_html(synthetic_certificate(maximum=maximum), language)
                  for language in ("en", "hi")}
        for variant, maximum in (("standard", False), ("maximum", True))
    }
    sys.stdout.buffer.write(json.dumps(fixtures, ensure_ascii=False).encode("utf-8"))
