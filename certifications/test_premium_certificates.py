"""Focused regression cases for premium issuance and protected documents."""

from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from rest_framework.test import APIClient

from api.v1.certificate_serializers import CertificateDetailSerializer
from audit.models import AuditLog
from certifications.certificate_layout_fixture import synthetic_certificate
from certifications.design_services import activate_certificate_design, stage_certificate_design
from certifications.models import Certificate, CertificateConfiguration, CertificateDesign
from certifications.presentation import (
    RendererUnavailable, certificate_html, certificate_pdf, certificate_pdf_languages,
)
from certifications.services import assignment_certificate_status, issue_completed_assignment_certificate
from certifications.signature_assets import validate_signature_png
from organization.models import Department, Employee, JobRole
from training.models import Training, TrainingAssignment, TrainingVersion
from training.physical_services import add_physical_participant, create_physical_session, record_physical_attendance


class SignatureInputTests(SimpleTestCase):
    def test_valid_png_is_decoded_and_stored_without_metadata(self):
        contents = BytesIO()
        metadata = PngInfo()
        metadata.add_text("Comment", "Synthetic test metadata")
        Image.new("RGB", (64, 32), "#103f30").save(contents, format="PNG", pnginfo=metadata)

        normalized = validate_signature_png(contents.getvalue())

        with Image.open(BytesIO(normalized), formats=("PNG",)) as image:
            self.assertEqual(image.size, (64, 32))
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.getpixel((0, 0)), (16, 63, 48, 255))
            self.assertNotIn("Comment", image.info)

    def test_non_png_and_oversized_assets_are_rejected(self):
        for payload in (b"<svg></svg>", b"\x89PNG\r\n\x1a\n" + b"0" * (512 * 1024)):
            with self.subTest(payload_length=len(payload)):
                with self.assertRaises(ValidationError):
                    validate_signature_png(payload)


class CertificatePresentationTests(SimpleTestCase):
    def setUp(self):
        self.certificate = synthetic_certificate()

    def test_english_html_uses_pinned_assets_and_escaped_snapshots(self):
        assets = {}
        html = certificate_html(self.certificate, "en", fetchable_assets=assets)
        for value in ('<html lang="en">', "Certificate of Training Completion", "प्रशिक्षण पूर्णता प्रमाणपत्र",
                      "Arjun शर्मा &amp; Singh", "Machine Safety", "मशीन Safety सुरक्षा", "GN-SAMPLE-001",
                      'alt="Garden\'s Need"', "A4 landscape", "@media print", "Managing Director",
                      "Sample signatory", 'src="gn-cert://asset/signature"', "2 January 2026",
                      "Independent machine operation requires separate practical authorization."):
            self.assertIn(value, html)
        self.assertEqual(assets, {
            "gn-cert://asset/company_logo": (bytes(self.certificate.design.company_logo_png), "image/png"),
            "gn-cert://asset/signature": (bytes(self.certificate.design.signature_png), "image/png"),
            "gn-cert://asset/font_regular": (bytes(self.certificate.design.regular_font), "font/ttf"),
            "gn-cert://asset/font_bold": (bytes(self.certificate.design.bold_font), "font/ttf"),
        })

    @override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=False, CERTIFICATE_SHAPED_PDF_VERIFIED=True)
    def test_unverified_pdf_is_disabled_and_hindi_browser_print_remains_available(self):
        html = certificate_html(self.certificate, "hi")
        for value in ('<html lang="hi">', "प्रशिक्षण पूर्णता प्रमाणपत्र", "Arjun शर्मा &amp; Singh",
                      "Certificate of Training Completion", "Machine Safety", "मशीन Safety सुरक्षा", "प्रबंध निदेशक",
                      "मशीन का स्वतंत्र संचालन करने के लिए अलग से व्यावहारिक अनुमति आवश्यक है।"):
            self.assertIn(value, html)
        self.assertEqual(certificate_pdf_languages(self.certificate), [])
        with self.assertRaises(RendererUnavailable):
            certificate_pdf(self.certificate, "en")
        with self.assertRaises(RendererUnavailable):
            certificate_pdf(self.certificate, "hi")

    def test_missing_hindi_snapshot_preserves_bilingual_heading_without_inventing_title(self):
        self.certificate.training_title_hi_snapshot = ""
        html = certificate_html(self.certificate, "en")
        self.assertIn("प्रशिक्षण पूर्णता प्रमाणपत्र", html)
        self.assertNotIn('class="training-title training-title-hindi"', html)
        with self.assertRaises(Http404):
            certificate_html(self.certificate, "hi")

    @override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True)
    def test_missing_renderer_or_invalid_pinned_signature_fails_closed(self):
        with patch.dict("sys.modules", {"weasyprint": None}):
            self.assertEqual(certificate_pdf_languages(self.certificate), [])
            with self.assertRaises(RendererUnavailable):
                certificate_pdf(self.certificate, "en")
        self.certificate.design.signature_sha256 = "0" * 64
        with self.assertRaises(RendererUnavailable):
            certificate_pdf(self.certificate, "en")

    @override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True)
    def test_english_pdf_embeds_fonts_and_both_images_and_hindi_is_disabled(self):
        from weasyprint import HTML

        self.assertEqual(certificate_pdf_languages(self.certificate), ["en"])
        self.assertTrue(certificate_pdf(self.certificate, "en").startswith(b"%PDF-"))
        # Inspect the actual renderer output with PDF object compression disabled.
        original_write_pdf = HTML.write_pdf

        def write_inspectable_pdf(document, *args, **kwargs):
            return original_write_pdf(document, *args, **kwargs, uncompressed_pdf=True)

        with patch.object(HTML, "write_pdf", write_inspectable_pdf):
            pdf = certificate_pdf(self.certificate, "en")
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(b"/FontFile2", pdf)
        self.assertIn(b"Garden-Noto", pdf)
        self.assertIn(b"/ToUnicode", pdf)
        self.assertRegex(pdf, rb"/Subtype /Image\s*/Width 2084\s*/Height 945\s*/ColorSpace /DeviceRGB")
        self.assertRegex(pdf, rb"/Subtype /Image\s*/Width 64\s*/Height 32\s*/ColorSpace /DeviceRGB")
        with self.assertRaises(RendererUnavailable):
            certificate_pdf(self.certificate, "hi")
        with self.assertRaises(Http404):
            certificate_pdf(self.certificate, "es")

    @override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True)
    def test_maximum_snapshot_lengths_render_on_one_a4_landscape_page(self):
        from weasyprint import HTML

        certificate = synthetic_certificate(maximum=True)
        self.assertIn('class="credential credential--compact credential--dense"', certificate_html(certificate, "en"))
        original_render = HTML.render

        def verify_page_count(html, *args, **kwargs):
            document = original_render(html, *args, **kwargs)
            self.assertEqual(len(document.pages), 1)
            self.assertAlmostEqual(document.pages[0].width, 297 * 96 / 25.4, places=2)
            self.assertAlmostEqual(document.pages[0].height, 210 * 96 / 25.4, places=2)
            return document

        with patch.object(HTML, "render", verify_page_count):
            self.assertTrue(certificate_pdf(certificate, "en").startswith(b"%PDF-"))

    @override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True)
    def test_renderer_rejects_unpinned_external_and_local_assets(self):
        for url in ("https://example.invalid/private.png", "file:///private.png",
                    "data:image/png;base64,AA==", "gn-cert://asset/unknown"):
            with self.subTest(url=url), patch(
                "certifications.presentation.certificate_html", return_value=f'<img src="{url}">',
            ), patch("urllib.request.OpenerDirector.open") as external_open, self.assertLogs(
                "certifications.presentation", level="ERROR",
            ) as logs:
                with self.assertRaises(RendererUnavailable):
                    certificate_pdf(self.certificate, "en")
                self.assertIn("FatalURLFetchingError", logs.output[0])
                external_open.assert_not_called()

    @override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True)
    def test_availability_is_language_specific_in_website_and_api(self):
        pdf_url = reverse("certifications:certificate-pdf", args=[self.certificate.pk])
        print_url = reverse("certifications:certificate-print", args=[self.certificate.pk])
        data = CertificateDetailSerializer(self.certificate).data
        self.assertEqual(data["available_languages"], ["en", "hi"])
        self.assertEqual(data["pdf_available_languages"], ["en"])
        self.assertFalse(data["pdf_available"])
        html = render_to_string("certifications/certificate_detail.html", {
            "certificate": self.certificate, "pdf_available_languages": data["pdf_available_languages"],
        })
        self.assertIn(f'{pdf_url}?language=en', html)
        self.assertNotIn(f'{pdf_url}?language=hi', html)
        self.assertIn(f'{print_url}?language=hi', html)
        self.certificate.training_title_hi_snapshot = ""
        self.assertTrue(CertificateDetailSerializer(self.certificate).data["pdf_available"])
        self.certificate.revoked_at = timezone.now()
        data = CertificateDetailSerializer(self.certificate).data
        self.assertEqual(data["pdf_available_languages"], [])
        self.assertFalse(data["pdf_available"])
        with self.assertRaises(Http404):
            certificate_pdf(self.certificate, "en")
        self.certificate.design = None
        data = CertificateDetailSerializer(self.certificate).data
        self.assertNotIn("pdf_available_languages", data)
        self.assertNotIn("pdf_available", data)


@override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=False)
class PremiumCertificateTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.staff = users.create_user(username="fixture-signatory-admin", is_superuser=True)
        self.learner = users.create_user(username="fixture-certificate-learner")
        self.other = users.create_user(username="fixture-other-learner")
        role = JobRole.objects.create(code="CERTIFICATION", name="Certificate role")
        department = Department.objects.create(name="Certificate testing", code="CERTIFICATION")
        self.employee = Employee.objects.create(
            user=self.learner, employee_code="CERT-LEARNER", display_name="Learner Fixture",
            job_role=role, department=department, date_joined=timezone.localdate(),
        )
        Employee.objects.create(
            user=self.other, employee_code="CERT-OTHER", display_name="Other Fixture",
            job_role=role, department=department, date_joined=timezone.localdate(),
        )
        training = Training.objects.create(
            code="A8-CERT-FIXTURE", catalog_title="Certificate fixture", created_by=self.staff,
        )
        version = TrainingVersion.objects.create(
            training=training, title="Safe isolation", created_by=self.staff, version_number=1,
            delivery_type=TrainingVersion.DeliveryType.PHYSICAL, attendance_required=True,
            physical_delivery_notes="Observe the isolation procedure.",
        )
        now = timezone.now()
        version.status = TrainingVersion.Status.PUBLISHED
        version.published_at = now
        version.published_by = self.staff
        version.save()
        self.assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=version, department_at_assignment=department,
            job_role_at_assignment=role, assigned_by=self.staff, assigned_at=now,
        )
        session = create_physical_session(
            self.staff, version.pk, trainer_id=self.staff.pk,
            scheduled_at=now - timedelta(minutes=10), location="Test space",
        )
        self.participant = add_physical_participant(self.staff, session.pk, assignment_id=self.assignment.pk)

    def _image_upload(self):
        # A feature-neutral color swatch exercises decoding; it depicts no real signature.
        contents = BytesIO()
        Image.new("RGB", (64, 32), "#103f30").save(contents, format="PNG")
        return SimpleUploadedFile("fixture-swatch.png", contents.getvalue(), content_type="image/png")

    def _complete(self):
        record_physical_attendance(self.staff, self.participant.pk, attendance="PRESENT")
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, TrainingAssignment.Status.COMPLETED)

    def _design(self, name="Fixture signatory"):
        design = stage_certificate_design(self.staff, name, self._image_upload())
        activate_certificate_design(self.staff, design.pk)
        return design

    def test_pending_configuration_preserves_completion_and_claim_pins_the_active_design(self):
        self._complete()
        self.assertEqual(assignment_certificate_status(self.assignment), {
            "status": "pending_configuration", "certificate_id": None,
        })
        self.assertFalse(Certificate.objects.filter(assignment=self.assignment).exists())
        original = self._design()
        self.assertEqual(assignment_certificate_status(self.assignment)["status"], "ready")

        certificate = issue_completed_assignment_certificate(self.assignment.pk, self.learner, learner_claim=True)
        self.assertEqual(certificate.qualifying_physical_participation_id, self.participant.pk)
        self.assertEqual(certificate.design_id, original.pk)
        self.assertEqual(certificate.completed_on_snapshot, timezone.localdate(self.assignment.completed_at))
        newer = self._design("Replacement fixture signatory")
        self.assertNotEqual(newer.pk, original.pk)
        self.assertEqual(issue_completed_assignment_certificate(
            self.assignment.pk, self.learner, learner_claim=True,
        ).pk, certificate.pk)
        certificate.refresh_from_db()
        self.assertEqual(certificate.design_id, original.pk)
        self.assertEqual(Certificate.objects.filter(assignment=self.assignment).count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            action="certifications.certificate.issued", entity_id=str(certificate.pk),
        ).count(), 1)
        original.signatory_name = "Unauthorized rewrite"
        with self.assertRaises(ValidationError):
            original.save()

    def test_signature_management_requires_explicit_permissions_and_csrf(self):
        web = Client(enforce_csrf_checks=True)
        signatories = reverse("certifications:certificate-signatories")
        upload = reverse("certifications:certificate-signature-upload")
        web.force_login(self.learner)
        self.assertEqual(web.get(signatories).status_code, 403)
        self.learner.user_permissions.add(Permission.objects.get(
            content_type__app_label="certifications", codename="manage_certificate_signatories",
        ))
        learner = get_user_model().objects.get(pk=self.learner.pk)
        web.force_login(learner)
        self.assertEqual(web.get(signatories).status_code, 200)
        token = web.cookies[settings.CSRF_COOKIE_NAME].value
        data = {"signatory_name": "Fixture signatory", "signature": self._image_upload()}
        self.assertEqual(web.post(upload, data).status_code, 403)
        self.assertFalse(CertificateDesign.objects.filter(signatory_name="Fixture signatory").exists())
        data["signature"] = self._image_upload()
        self.assertEqual(web.post(upload, data, HTTP_X_CSRFTOKEN=token).status_code, 302)
        design = CertificateDesign.objects.get(signatory_name="Fixture signatory")
        self.assertEqual(design.created_by_id, learner.pk)
        with self.assertRaises(PermissionDenied):
            activate_certificate_design(learner, design.pk)
        activate = reverse("certifications:certificate-design-activate", args=[design.pk])
        self.assertEqual(web.post(activate, HTTP_X_CSRFTOKEN=token).status_code, 403)
        self.assertFalse(CertificateConfiguration.objects.filter(active_design__isnull=False).exists())
        web.force_login(self.staff)
        self.assertEqual(web.get(signatories).status_code, 200)
        token = web.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertEqual(web.post(activate).status_code, 403)
        self.assertFalse(CertificateConfiguration.objects.filter(active_design__isnull=False).exists())
        self.assertEqual(web.post(activate, HTTP_X_CSRFTOKEN=token).status_code, 302)
        self.assertEqual(CertificateConfiguration.objects.get(pk=1).active_design_id, design.pk)

    def test_documents_deny_other_employees_revocation_and_unsupported_rendering(self):
        self._design()
        with patch("training.localization.approved_hindi_content", return_value={"version.title": "सुरक्षित पृथक्करण"}):
            self._complete()
        certificate = Certificate.objects.get(assignment=self.assignment)
        self.assertEqual(certificate.available_languages, ["en", "hi"])
        print_url = reverse("certifications:certificate-print", args=[certificate.pk])
        pdf_url = reverse("certifications:certificate-pdf", args=[certificate.pk])
        revoke_url = reverse("certifications:certificate-revoke", args=[certificate.pk])
        api_pdf_url = reverse("api:v1:certificate-pdf", args=[certificate.pk])
        api_detail_url = reverse("api:v1:certificate-detail", args=[certificate.pk])
        client = Client()
        api = APIClient()
        client.force_login(self.other)
        api.force_authenticate(self.other)
        self.assertEqual(client.get(print_url).status_code, 404)
        self.assertEqual(client.get(pdf_url).status_code, 404)
        self.assertEqual(api.get(api_pdf_url).status_code, 404)
        client.force_login(self.learner)
        api.force_authenticate(self.learner)
        output = client.get(print_url, {"language": "hi"})
        self.assertContains(output, certificate.training_title_hi_snapshot)
        self.assertIn("no-store", output["Cache-Control"])
        self.assertEqual(api.get(api_detail_url).status_code, 426)
        self.assertTrue(api.get(api_detail_url, HTTP_X_GN_CERTIFICATE_VERSION="1").data["design"] == "premium")
        self.assertEqual(api.get(api_pdf_url).status_code, 503)
        self.assertEqual(client.get(pdf_url).status_code, 503)
        self.assertEqual(client.get(print_url, {"language": "es"}).status_code, 404)

        with override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True):
            self.assertEqual(Client().get(pdf_url).status_code, 302)
            self.assertEqual(APIClient().get(api_pdf_url).status_code, 401)
            detail = api.get(api_detail_url, HTTP_X_GN_CERTIFICATE_VERSION="1").data
            self.assertEqual(detail["available_languages"], ["en", "hi"])
            self.assertEqual(detail["pdf_available_languages"], ["en"])
            self.assertFalse(detail["pdf_available"])
            website_detail = client.get(reverse("certifications:certificate-detail", args=[certificate.pk]))
            self.assertContains(website_detail, f"{pdf_url}?language=en")
            self.assertNotContains(website_detail, f"{pdf_url}?language=hi")
            for reader, url in ((client, pdf_url), (api, api_pdf_url)):
                response = reader.get(url, {"language": "en"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertTrue(response.content.startswith(b"%PDF-"))
                self.assertIn("no-store", response["Cache-Control"])
                self.assertEqual(reader.get(url, {"language": "hi"}).status_code, 503)
                self.assertEqual(reader.get(url, {"language": "es"}).status_code, 404)
            client.force_login(self.other)
            api.force_authenticate(self.other)
            self.assertEqual(client.get(pdf_url).status_code, 404)
            self.assertEqual(api.get(api_pdf_url).status_code, 404)
            client.force_login(self.learner)
            api.force_authenticate(self.learner)

        self.assertEqual(client.post(revoke_url, {"reason": "Unauthorized"}).status_code, 403)
        certificate.refresh_from_db()
        self.assertIsNone(certificate.revoked_at)
        staff_client = Client(enforce_csrf_checks=True)
        staff_client.force_login(self.staff)
        self.assertEqual(staff_client.get(revoke_url).status_code, 405)
        certificate_detail_url = reverse("certifications:certificate-detail", args=[certificate.pk])
        self.assertEqual(staff_client.get(certificate_detail_url).status_code, 200)
        token = staff_client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertEqual(staff_client.post(revoke_url, {"reason": "Missing CSRF"}).status_code, 403)
        certificate.refresh_from_db()
        self.assertIsNone(certificate.revoked_at)
        self.assertFalse(AuditLog.objects.filter(
            action="certifications.certificate.revoked", entity_id=str(certificate.pk),
        ).exists())
        self.assertEqual(staff_client.post(
            revoke_url, {"reason": ""}, HTTP_X_CSRFTOKEN=token,
        ).status_code, 400)
        self.assertEqual(staff_client.post(
            revoke_url, {"reason": "Test revocation"}, HTTP_X_CSRFTOKEN=token,
        ).status_code, 302)
        self.assertEqual(staff_client.post(
            revoke_url, {"reason": "Retry"}, HTTP_X_CSRFTOKEN=token,
        ).status_code, 409)
        certificate.refresh_from_db()
        self.assertIsNotNone(certificate.revoked_at)
        self.assertEqual(certificate.revoked_by_id, self.staff.pk)
        self.assertEqual(certificate.revocation_reason, "Test revocation")
        self.assertEqual(AuditLog.objects.filter(
            action="certifications.certificate.revoked", entity_id=str(certificate.pk),
            actor=self.staff, reason="Test revocation",
        ).count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            action="certifications.certificate.revoked", entity_id=str(certificate.pk),
        ).count(), 1)
        with override_settings(CERTIFICATE_ENGLISH_PDF_VERIFIED=True):
            self.assertEqual(client.get(print_url).status_code, 404)
            self.assertEqual(client.get(pdf_url).status_code, 404)
            self.assertEqual(api.get(api_pdf_url).status_code, 404)
            detail = api.get(api_detail_url, HTTP_X_GN_CERTIFICATE_VERSION="1").data
            self.assertEqual(detail["pdf_available_languages"], [])
