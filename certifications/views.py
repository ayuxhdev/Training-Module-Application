from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from accounts.lifecycle_authorization import require_lifecycle_permission
from audit.models import AuditLog
from organization.models import Employee
from training.models import TrainingAssignment

from .design_forms import SignatureDesignForm
from .design_services import ACTIVATE_DESIGN, MANAGE_SIGNATORIES, activate_certificate_design, stage_certificate_design
from .models import Certificate, CertificateConfiguration, CertificateDesign
from .presentation import (
    RendererUnavailable, certificate_file_response, certificate_html, shaped_pdf_available, unavailable_response,
)
from .services import assignment_certificate_status, issue_completed_assignment_certificate


VIEW_CERTIFICATES_PERMISSION = "certifications.view_certificate"
CHANGE_CERTIFICATES_PERMISSION = "certifications.change_certificate"
MAX_REVOCATION_REASON_LENGTH = 1000
CERTIFICATE_LIST_PAGE_SIZE = 50


def _has_certificate_permission(user, permission):
	return user.is_superuser or user.has_perm(permission)


def _certificate_queryset(user):
	certificates = Certificate.objects.select_related("assignment__employee", "training_version")
	if _has_certificate_permission(user, VIEW_CERTIFICATES_PERMISSION):
		return certificates
	employee = get_object_or_404(Employee, user=user, is_active=True)
	return certificates.filter(assignment__employee=employee)


@login_required
@never_cache
def certificate_list(request):
	certificates = _certificate_queryset(request.user).order_by("-issued_at", "pk")
	paginator = Paginator(certificates, CERTIFICATE_LIST_PAGE_SIZE)
	page_obj = paginator.get_page(request.GET.get("page"))
	page_query = request.GET.copy()
	page_query.pop("page", None)
	return render(request, "certifications/certificate_list.html", {
		"certificates": page_obj.object_list,
		"page_obj": page_obj,
		"paginator": paginator,
		"page_query": page_query.urlencode(),
		"can_revoke": _has_certificate_permission(request.user, CHANGE_CERTIFICATES_PERMISSION),
	})


@login_required
@never_cache
def certificate_detail(request, pk):
	certificate = get_object_or_404(_certificate_queryset(request.user), pk=pk)
	return render(request, "certifications/certificate_detail.html", {
		"certificate": certificate,
		"pdf_available": bool(certificate.available_languages) and shaped_pdf_available(),
		"can_revoke": _has_certificate_permission(request.user, CHANGE_CERTIFICATES_PERMISSION),
	})


@login_required
@require_POST
def revoke_certificate(request, pk):
	if not _has_certificate_permission(request.user, CHANGE_CERTIFICATES_PERMISSION):
		raise PermissionDenied
	reason = request.POST.get("reason", "").strip()
	if not reason:
		return HttpResponseBadRequest("A revocation reason is required.")
	if len(reason) > MAX_REVOCATION_REASON_LENGTH:
		return HttpResponseBadRequest("The revocation reason is too long.")

	with transaction.atomic():
		reference = get_object_or_404(Certificate.objects.only("assignment_id"), pk=pk)
		# Match issuance, the API and Certificate.save(): Assignment before Certificate.
		get_object_or_404(TrainingAssignment.objects.select_for_update(), pk=reference.assignment_id)
		certificate = get_object_or_404(Certificate.objects.select_for_update(), pk=pk)
		actor = require_lifecycle_permission(
			request.user, CHANGE_CERTIFICATES_PERMISSION, using=certificate._state.db,
		)
		if certificate.revoked_at:
			return HttpResponse("This certificate is already revoked.", status=409)
		before = {"revoked_at": None}
		certificate.revoked_at = timezone.now()
		certificate.revoked_by = actor
		certificate.revocation_reason = reason
		try:
			certificate.save()
		except ValidationError as exc:
			return HttpResponseBadRequest(str(exc))
		# Preserve the revocation event's explicit snapshots in this transaction.
		AuditLog.objects.create(
			actor=actor,
			actor_label_snapshot=actor.get_username()[:150],
			action="certifications.certificate.revoked",
			entity_type=certificate._meta.label_lower,
			entity_id=str(certificate.pk),
			before_data=before,
			after_data={"revoked_at": certificate.revoked_at.isoformat(), "revoked_by_id": actor.pk},
			reason=reason,
		)
	return redirect("certifications:certificate-detail", pk=certificate.pk)


@login_required
@never_cache
@require_safe
def print_credential(request, pk):
    certificates = _certificate_queryset(request.user).filter(revoked_at__isnull=True, design__isnull=False)
    certificate = get_object_or_404(certificates.select_related("design"), pk=pk)
    language = request.GET.get("language", "en")
    try:
        page = certificate_html(certificate, language)
    except RendererUnavailable:
        return unavailable_response()
    if not certificates.filter(pk=pk).exists():
        raise Http404
    response = HttpResponse(page)
    response["Content-Security-Policy"] = (
        "default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    response["Referrer-Policy"] = "no-referrer"
    return response


@login_required
@never_cache
@require_safe
def download_credential(request, pk):
    certificates = _certificate_queryset(request.user).filter(revoked_at__isnull=True, design__isnull=False)
    certificate = get_object_or_404(certificates.select_related("design"), pk=pk)
    response = certificate_file_response(certificate, request.GET.get("language", "en"))
    if not certificates.filter(pk=pk).exists():
        raise Http404
    return response


@login_required
@require_POST
def claim_certificate(request, assignment_pk):
    assignment = get_object_or_404(
        TrainingAssignment.objects.select_related("employee", "training_version"),
        pk=assignment_pk, employee__user=request.user, employee__is_active=True,
    )
    certificate = issue_completed_assignment_certificate(assignment.pk, request.user, learner_claim=True)
    if certificate:
        return redirect("certifications:certificate-detail", pk=certificate.pk)
    assignment.refresh_from_db()
    status = assignment_certificate_status(assignment)["status"]
    if status == "pending_configuration":
        messages.info(request, _("Your training is complete. The authorized certificate design is pending."))
    else:
        messages.info(request, _("Your certificate is not available yet."))
    return redirect("training:assignment-detail", pk=assignment.pk)


@login_required
@never_cache
@require_safe
def certificate_signatories(request):
    if not request.user.has_perm(MANAGE_SIGNATORIES):
        raise PermissionDenied
    return _signatory_page(request, SignatureDesignForm())


def _signatory_page(request, form, *, status=200):
    designs = CertificateDesign.objects.only("id", "created_at", "layout_key", "signatory_name").order_by("-pk")
    return render(request, "certifications/signatories.html", {
        "form": form,
        "page_obj": Paginator(designs, 30).get_page(request.GET.get("page")),
        "active_design_id": CertificateConfiguration.objects.filter(pk=1).values_list("active_design_id", flat=True).first(),
        "can_activate": request.user.has_perm(ACTIVATE_DESIGN),
    }, status=status)


@login_required
@require_POST
@never_cache
def upload_certificate_design(request):
    if not request.user.has_perm(MANAGE_SIGNATORIES):
        raise PermissionDenied
    form = SignatureDesignForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            stage_certificate_design(request.user, form.cleaned_data["signatory_name"], form.cleaned_data["signature"])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, _("Certificate design uploaded. Activate it when authorized."))
            return redirect("certifications:certificate-signatories")
    return _signatory_page(request, form, status=400)


@login_required
@require_POST
@never_cache
def set_certificate_design(request, pk=None):
    activate_certificate_design(request.user, pk)
    messages.success(request, _("Certificate design updated for future issuance."))
    return redirect("certifications:certificate-signatories")
