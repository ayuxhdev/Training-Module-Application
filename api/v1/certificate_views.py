from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from rest_framework import generics
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from api.permissions import IsActiveEmployee
from certifications.models import Certificate
from certifications.presentation import certificate_file_response
from certifications.services import assignment_certificate_status, issue_completed_assignment_certificate
from training.models import TrainingAssignment

from .certificate_serializers import CertificateDetailSerializer, CertificateListSerializer
from .learning_views import JWTActiveEmployeeAPIView


class PremiumCertificateUpgradeRequired(APIException):
    status_code = 426
    default_code = "certificate_upgrade_required"
    default_detail = _("Update the Android app or use the training website to access this certificate.")


def require_premium_certificate_support(request, certificate):
    if certificate.design_id and request.headers.get("X-GN-Certificate-Version") != "1":
        raise PremiumCertificateUpgradeRequired


def _employee_certificates(request):
    return Certificate.objects.filter(
        assignment__employee__user=request.user,
        assignment__employee__is_active=True,
    )


@method_decorator(never_cache, name="dispatch")
class CertificateListView(generics.ListAPIView):
    """Paginated read-only list of the authenticated employee's own certificates."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsActiveEmployee]
    serializer_class = CertificateListSerializer

    def get_queryset(self):
        return _employee_certificates(self.request).order_by("-issued_at", "-pk")


@method_decorator(never_cache, name="dispatch")
class CertificateDetailView(JWTActiveEmployeeAPIView):
    def get(self, request, certificate_id):
        certificate = get_object_or_404(_employee_certificates(request), pk=certificate_id)
        require_premium_certificate_support(request, certificate)
        return Response(CertificateDetailSerializer(certificate).data)


@method_decorator(never_cache, name="dispatch")
class CertificatePDFView(JWTActiveEmployeeAPIView):
    def get(self, request, certificate_id):
        candidates = _employee_certificates(request).filter(revoked_at__isnull=True, design__isnull=False)
        certificate = get_object_or_404(candidates.select_related("design"), pk=certificate_id)
        response = certificate_file_response(certificate, request.query_params.get("language", "en"))
        if not candidates.filter(pk=certificate_id).exists():
            raise Http404
        return response


@method_decorator(never_cache, name="dispatch")
class AssignmentCertificateView(JWTActiveEmployeeAPIView):
    def _assignment(self, request, assignment_id):
        return get_object_or_404(
            TrainingAssignment.objects.select_related("employee", "training_version"),
            pk=assignment_id, employee__user=request.user, employee__is_active=True,
        )

    def get(self, request, assignment_id):
        return Response(assignment_certificate_status(self._assignment(request, assignment_id)))

    def post(self, request, assignment_id):
        self._assignment(request, assignment_id)
        issue_completed_assignment_certificate(assignment_id, request.user, learner_claim=True)
        return Response(assignment_certificate_status(self._assignment(request, assignment_id)))
