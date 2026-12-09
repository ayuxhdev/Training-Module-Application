from django.conf import settings
from django.db import models
from django.db.models import Q

from config.model_utils import require
from .models import VersionContent


class TrainingVersionTranslation(VersionContent):
    """Version-owned Hindi content and explicit approval for that exact curriculum."""

    training_version = models.OneToOneField(
        "training.TrainingVersion", on_delete=models.CASCADE, related_name="hindi_translation",
    )
    content = models.JSONField(default=dict, blank=True)
    source_digest = models.CharField(max_length=64)
    revision = models.PositiveIntegerField(default=1)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="approved_training_translations",
    )

    class Meta:
        permissions = [
            ("change_training_translation", "Can author draft Hindi training translations"),
            ("approve_training_translation", "Can approve draft Hindi training translations"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(revision__gte=1), name="translation_revision_positive"),
            models.CheckConstraint(
                condition=(Q(approved_by__isnull=True, approved_at__isnull=True) |
                           Q(approved_by__isnull=False, approved_at__isnull=False)),
                name="translation_approval_pair",
            ),
        ]

    def get_version_id(self):
        return self.training_version_id

    def clean(self):
        from .localization import translation_source, validate_content

        super().clean()
        self.require_unchanged(self.original(), ["training_version_id"])
        if self.training_version_id:
            rows, digest = translation_source(self.training_version)
            require(self.source_digest == digest, "The source curriculum changed. Reload before saving.")
            validate_content(self.content, rows, complete=self.approved_at is not None)
