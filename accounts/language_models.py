from django.conf import settings
from django.db import models


class LanguagePreference(models.Model):
    class Language(models.TextChoices):
        ENGLISH = "en", "English"
        HINDI = "hi", "Hindi"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="language_preference",
    )
    language = models.CharField(max_length=2, choices=Language, default=Language.ENGLISH)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(language__in=["en", "hi"]), name="account_language_supported")]
