from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from config.model_utils import TimestampedModel, protect_delete, require

from .signature_assets import MAX_SIGNATURE_BYTES, PNG_MAGIC, signature_fingerprint


class CertificateDesign(TimestampedModel):
    """One immutable template and MD signature revision."""

    MD_COMPLETION_V1 = "md-completion-v1"

    layout_key = models.CharField(max_length=24, default=MD_COMPLETION_V1, editable=False)
    signatory_name = models.CharField(max_length=150)
    signature_png = models.BinaryField(max_length=MAX_SIGNATURE_BYTES)
    signature_sha256 = models.CharField(max_length=64, editable=False)
    company_logo_png = models.BinaryField(max_length=512 * 1024)
    regular_font = models.BinaryField(max_length=512 * 1024)
    bold_font = models.BinaryField(max_length=512 * 1024)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="certificate_designs")

    class Meta:
        permissions = [
            ("manage_certificate_signatories", "Can upload and manage certificate signature revisions"),
            ("activate_certificate_design", "Can activate a certificate design"),
        ]

    def clean(self):
        super().clean()
        self.require_frozen(self.original())
        require(bool(self.signatory_name.strip()), "Enter the authorized signatory name.")
        require(self.layout_key == self.MD_COMPLETION_V1, "Select a supported certificate template.")
        require(bytes(self.signature_png or b"").startswith(PNG_MAGIC)
                and self.signature_sha256 == signature_fingerprint(self.signature_png),
                "The signature does not pass integrity checks.")
        require(bytes(self.company_logo_png or b"").startswith(PNG_MAGIC)
                and all(bytes(asset or b"").startswith(b"\x00\x01\x00\x00")
                        for asset in (self.regular_font, self.bold_font)),
                "Certificate artwork and fonts are required.")

    def delete(self, *args, **kwargs):
        protect_delete("Certificate design revisions are retained as issuance history.")


class CertificateConfiguration(TimestampedModel):
    """A single locked record determines the design used for future issuance."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    active_design = models.ForeignKey(CertificateDesign, on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="active_configurations")

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="certificate_configuration_singleton")]

    def delete(self, *args, **kwargs):
        protect_delete("Retain certificate configuration history.")


class Certificate(TimestampedModel):
    certificate_number = models.CharField(max_length=64, unique=True)
    assignment = models.OneToOneField("training.TrainingAssignment", on_delete=models.PROTECT, related_name="certificate")
    training_version = models.ForeignKey("training.TrainingVersion", on_delete=models.PROTECT, related_name="certificates")
    qualifying_final_attempt = models.OneToOneField(
        "assessments.AssessmentAttempt", on_delete=models.PROTECT, null=True, blank=True,
        related_name="certificate",
    )
    qualifying_physical_participation = models.OneToOneField(
        "training.PhysicalTrainingParticipant", on_delete=models.PROTECT, null=True, blank=True,
        related_name="certificate",
    )
    issued_at = models.DateTimeField(default=timezone.now)
    employee_code_snapshot = models.CharField(max_length=30)
    employee_name_snapshot = models.CharField(max_length=150)
    training_title_snapshot = models.CharField(max_length=200)
    version_number_snapshot = models.PositiveIntegerField()
    document_file = models.FileField(upload_to="certificates/%Y/%m/", max_length=255, blank=True)
    design = models.ForeignKey(CertificateDesign, on_delete=models.PROTECT, null=True, blank=True,
                               related_name="certificates")
    completed_on_snapshot = models.DateField(null=True, blank=True)
    training_title_hi_snapshot = models.CharField(max_length=200, blank=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="issued_certificates")
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.TextField(blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="revoked_certificates")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(qualifying_final_attempt__isnull=False) | Q(qualifying_physical_participation__isnull=False),
                name="certificate_has_qualification",
            ),
            models.CheckConstraint(condition=Q(version_number_snapshot__gte=1), name="certificate_version_positive"),
            models.CheckConstraint(
                condition=Q(design__isnull=True, completed_on_snapshot__isnull=True, training_title_hi_snapshot="")
                | Q(design__isnull=False, completed_on_snapshot__isnull=False, document_file=""),
                name="certificate_design_snapshot_fields",
            ),
            models.CheckConstraint(condition=Q(revoked_at__isnull=True) | Q(revoked_at__gte=F("issued_at")), name="certificate_revocation_order"),
            models.CheckConstraint(condition=(Q(revoked_at__isnull=True, revoked_by__isnull=True, revocation_reason="") |
                                              (Q(revoked_at__isnull=False) & ~Q(revocation_reason=""))), name="certificate_revocation_fields"),
        ]
        indexes = [models.Index(fields=["training_version", "issued_at"], name="certificate_version_issued_idx")]

    @property
    def presentation_kind(self):
        return "premium" if self.design_id else "legacy"

    @property
    def available_languages(self):
        if not self.design_id or self.revoked_at:
            return []
        return ["en", "hi"] if self.training_title_hi_snapshot else ["en"]

    def lock_parents(self, using):
        from training.models import TrainingAssignment
        TrainingAssignment.objects.using(using).select_for_update().get(pk=self.assignment_id)

    def clean(self):
        super().clean()
        old = self.original()
        if old:
            self.require_frozen(old, except_fields=["revoked_at", "revoked_by", "revocation_reason"])
            if old.revoked_at:
                self.require_frozen(old)
        else:
            from assessments.models import AssessmentAttempt
            from assessments.qualification import qualifying_attempts
            from training.models import TrainingAssignment, TrainingVersion
            assignment = TrainingAssignment.objects.select_related("employee").get(pk=self.assignment_id)
            from training.physical_services import qualifying_participation

            version = TrainingVersion.objects.get(pk=self.training_version_id)
            require(
                assignment.status == TrainingAssignment.Status.COMPLETED and assignment.completed_at is not None,
                "Only completed assignments can be certified.",
            )
            require(
                assignment.training_version_id == version.pk and
                version.status in (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED),
                "The certificate must reference the exact assigned training version.",
            )
            require(
                bool(self.qualifying_final_attempt_id) == version.uses_digital_delivery and
                bool(self.qualifying_physical_participation_id) == version.uses_physical_delivery,
                "Certificate evidence must match the delivery requirements.",
            )
            require(self.issued_at >= assignment.completed_at, "Certificate issuance must follow completion.")
            if version.uses_digital_delivery:
                attempt = qualifying_attempts(AssessmentAttempt.objects.select_related("assessment")).filter(
                    pk=self.qualifying_final_attempt_id,
                ).first()
                require(attempt is not None, "A certificate requires a qualifying passing final-assessment attempt.")
                require(
                    attempt.assignment_id == assignment.pk and attempt.assessment.training_version_id == version.pk,
                    "The qualifying attempt must belong to the exact assignment and version.",
                )
                require(
                    attempt.assessment.kind == "FINAL" and attempt.submitted_at is not None and
                    self.issued_at >= attempt.submitted_at,
                    "Certificate issuance must follow the qualifying final-assessment attempt.",
                )
            if version.uses_physical_delivery:
                require(
                    qualifying_participation(
                        assignment, participant_id=self.qualifying_physical_participation_id,
                        evidence_cutoff=self.issued_at,
                    ) is not None,
                    "The physical record must satisfy this assignment's attendance and practical requirements.",
                )
            self.validate_design(version, assignment)
            employee = assignment.employee
            require(self.employee_code_snapshot == employee.employee_code and self.employee_name_snapshot == employee.display_name and
                    self.training_title_snapshot == version.title and self.version_number_snapshot == version.version_number,
                    "Certificate snapshots must match the employee and training version at issuance.")
        if self.revoked_at:
            require(bool(self.revocation_reason.strip()), "Revocation requires a reason.")

    def validate_design(self, version, assignment):
        if version.uses_premium_certificate:
            from training.localization import approved_hindi_content

            require(self.design_id and CertificateConfiguration.objects.filter(
                pk=1, active_design_id=self.design_id,
            ).exists(), "An authorized certificate design must be active.")
            require(self.completed_on_snapshot == timezone.localdate(assignment.completed_at)
                    and self.training_title_hi_snapshot == (approved_hindi_content(version) or {}).get("version.title", ""),
                    "The certificate must use the approved training title and completion date.")
        else:
            require(not (self.design_id or self.completed_on_snapshot or self.training_title_hi_snapshot),
                    "Historical publications retain their original certificate format.")

    def delete(self, *args, **kwargs):
        protect_delete("Revoke certificates instead of deleting them.")
