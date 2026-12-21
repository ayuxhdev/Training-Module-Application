"""Focused regression cases for premium issuance and protected documents."""

from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from rest_framework.test import APIClient

from audit.models import AuditLog
from certifications.design_services import activate_certificate_design, stage_certificate_design
from certifications.models import Certificate, CertificateConfiguration, CertificateDesign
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


@override_settings(CERTIFICATE_SHAPED_PDF_VERIFIED=False)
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

        self.assertEqual(client.post(revoke_url, {"reason": "Unauthorized"}).status_code, 403)
        certificate.refresh_from_db()
        self.assertIsNone(certificate.revoked_at)
        client.force_login(self.staff)
        self.assertEqual(client.get(revoke_url).status_code, 405)
        self.assertEqual(client.post(revoke_url, {"reason": ""}).status_code, 400)
        self.assertEqual(client.post(revoke_url, {"reason": "Test revocation"}).status_code, 302)
        self.assertEqual(client.post(revoke_url, {"reason": "Retry"}).status_code, 409)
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
        client.force_login(self.learner)
        self.assertEqual(client.get(print_url).status_code, 404)
        self.assertEqual(client.get(pdf_url).status_code, 404)
        self.assertEqual(api.get(api_pdf_url).status_code, 404)
