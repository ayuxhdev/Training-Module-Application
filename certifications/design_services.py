"""Stage and activate immutable certificate and signatory revisions."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission
from audit.services import record_event

from .models import CertificateConfiguration, CertificateDesign
from .signature_assets import MAX_SIGNATURE_BYTES, read_design_assets, signature_fingerprint, validate_signature_png


MANAGE_SIGNATORIES = "certifications.manage_certificate_signatories"
ACTIVATE_DESIGN = "certifications.activate_certificate_design"


def stage_certificate_design(actor, name, upload):
    if not actor.has_perm(MANAGE_SIGNATORIES):
        raise PermissionDenied
    if upload.size > MAX_SIGNATURE_BYTES:
        raise ValidationError(_("Upload a PNG signature image of at most 512 KB."))
    signature = validate_signature_png(upload.read(MAX_SIGNATURE_BYTES + 1))
    logo, regular_font, bold_font = read_design_assets()
    with transaction.atomic():
        actor = require_lifecycle_permission(actor, MANAGE_SIGNATORIES, using=CertificateDesign.objects.db)
        design = CertificateDesign.objects.create(
            signatory_name=name.strip(),
            signature_png=signature,
            signature_sha256=signature_fingerprint(signature),
            company_logo_png=logo,
            regular_font=regular_font,
            bold_font=bold_font,
            created_by=actor,
        )
        record_event(actor, "certifications.design.staged", design, after={
            "layout_key": design.layout_key, "signature_sha256": design.signature_sha256,
        })
        return design


@transaction.atomic
def activate_certificate_design(actor, design_id):
    if not actor.has_perms((MANAGE_SIGNATORIES, ACTIVATE_DESIGN)):
        raise PermissionDenied
    configuration, _created = CertificateConfiguration.objects.select_for_update().get_or_create(pk=1)
    using = configuration._state.db
    actor = require_lifecycle_permission(actor, MANAGE_SIGNATORIES, using=using)
    require_lifecycle_permission(actor, ACTIVATE_DESIGN, using=using)
    if configuration.active_design_id == design_id:
        return
    previous = configuration.active_design_id
    if design_id is not None and not CertificateDesign.objects.filter(
        pk=design_id, layout_key=CertificateDesign.MD_COMPLETION_V1,
    ).exists():
        raise Http404
    configuration.active_design_id = design_id
    configuration.save()
    record_event(actor, "certifications.design.activation_changed", configuration, before={
        "active_design_id": previous,
    }, after={"active_design_id": design_id})
