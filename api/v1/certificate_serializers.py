from rest_framework import serializers

from certifications.models import Certificate
from certifications.presentation import shaped_pdf_available


class CertificatePresentationMixin:
    def to_representation(self, instance):
        response = super().to_representation(instance)
        if not instance.design_id:
            for field in ("design", "available_languages", "pdf_available"):
                response.pop(field, None)
        return response


class CertificateListSerializer(CertificatePresentationMixin, serializers.ModelSerializer):
    """Serializer for the employee certificate list endpoint."""

    training_title = serializers.CharField(source="training_title_snapshot", read_only=True)
    version_number = serializers.IntegerField(source="version_number_snapshot", read_only=True)
    is_revoked = serializers.SerializerMethodField()
    design = serializers.CharField(source="presentation_kind", read_only=True)

    class Meta:
        model = Certificate
        fields = [
            "id",
            "certificate_number",
            "training_title",
            "version_number",
            "issued_at",
            "is_revoked",
            "design",
        ]

    def get_is_revoked(self, obj):
        return obj.revoked_at is not None


class CertificateDetailSerializer(CertificatePresentationMixin, serializers.ModelSerializer):
    """Serializer for the employee certificate detail endpoint."""

    training_title = serializers.CharField(source="training_title_snapshot", read_only=True)
    version_number = serializers.IntegerField(source="version_number_snapshot", read_only=True)
    employee_name = serializers.CharField(source="employee_name_snapshot", read_only=True)
    employee_code = serializers.CharField(source="employee_code_snapshot", read_only=True)
    is_revoked = serializers.SerializerMethodField()
    design = serializers.CharField(source="presentation_kind", read_only=True)
    has_document = serializers.SerializerMethodField()
    available_languages = serializers.ListField(child=serializers.CharField(), read_only=True)
    pdf_available = serializers.SerializerMethodField()

    def get_pdf_available(self, obj):
        return bool(obj.available_languages) and shaped_pdf_available()

    class Meta:
        model = Certificate
        fields = [
            "id",
            "certificate_number",
            "training_title",
            "version_number",
            "employee_name",
            "employee_code",
            "issued_at",
            "is_revoked",
            "design",
            "revoked_at",
            "assignment_id",
            "has_document",
            "available_languages",
            "pdf_available",
        ]

    def get_is_revoked(self, obj):
        return obj.revoked_at is not None

    def get_has_document(self, obj):
        return bool(obj.document_file)
