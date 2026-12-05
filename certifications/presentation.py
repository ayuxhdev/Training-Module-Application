"""Protected certificate rendering. Versioned layouts use pinned data URI assets."""

from base64 import b64encode
import logging

from django.conf import settings
from django.http import Http404, HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _, override

from .models import CertificateDesign
from .signature_assets import signature_fingerprint


logger = logging.getLogger(__name__)

WORDS = {
    "en": {
        "heading": "Certificate of Completion",
        "intro": "This certifies that",
        "completed": "has completed the training",
        "completion_date": "Completion date",
        "reference": "Certificate identifier",
        "signatory": "Managing Director",
    },
    "hi": {
        "heading": "प्रशिक्षण पूर्णता प्रमाणपत्र",
        "intro": "यह प्रमाणित किया जाता है कि",
        "completed": "ने यह प्रशिक्षण पूरा किया है",
        "completion_date": "प्रशिक्षण पूर्ण होने की तिथि",
        "reference": "प्रमाणपत्र संख्या",
        "signatory": "प्रबंध निदेशक",
    },
}


class RendererUnavailable(Exception):
    """The approved runtime cannot produce this PDF."""


def _verified_renderer():
    if getattr(settings, "CERTIFICATE_SHAPED_PDF_VERIFIED", False) is not True:
        return None
    try:
        from weasyprint import HTML
        from weasyprint.text.fonts import FontConfiguration
    except (ImportError, OSError):
        return None
    return HTML, FontConfiguration


def shaped_pdf_available():
    return _verified_renderer() is not None


def _asset_uri(content, mime_type):
    return f"data:{mime_type};base64,{b64encode(bytes(content)).decode('ascii')}"


def certificate_html(certificate, language, *, fetchable_assets=None):
    if language not in certificate.available_languages:
        raise Http404
    design = certificate.design
    if (
        design.layout_key != CertificateDesign.MD_COMPLETION_V1
        or design.signature_sha256 != signature_fingerprint(design.signature_png)
    ):
        raise RendererUnavailable
    context = {
        "certificate": certificate,
        "language": language,
        "words": WORDS[language],
        "training_title": (
            certificate.training_title_hi_snapshot if language == "hi" else certificate.training_title_snapshot
        ),
    }
    source_assets = {
        "company_logo": (design.company_logo_png, "image/png"),
        "signature": (design.signature_png, "image/png"),
        "font_regular": (design.regular_font, "font/ttf"),
        "font_bold": (design.bold_font, "font/ttf"),
    }
    context["assets"] = {}
    for name, (content, mime_type) in source_assets.items():
        if fetchable_assets is None:
            context["assets"][name] = _asset_uri(content, mime_type)
        else:
            url = f"gn-cert://asset/{name}"
            context["assets"][name] = url
            fetchable_assets[url] = (bytes(content), mime_type)
    with override(language):
        return render_to_string("certifications/credential_print_v1.html", context)


def certificate_pdf(certificate, language):
    if language not in certificate.available_languages:
        raise Http404
    renderer = _verified_renderer()
    if renderer is None:
        raise RendererUnavailable
    html_type, font_configuration = renderer
    fetchable_assets = {}
    document = certificate_html(certificate, language, fetchable_assets=fetchable_assets)

    def private_assets_only(url, *args, **kwargs):
        asset = fetchable_assets.get(url)
        if asset is None:
            raise ValueError("Certificate assets must use the pinned asset set.")
        content, mime_type = asset
        return {"string": content, "mime_type": mime_type, "redirected_url": url}

    try:
        pdf = html_type(string=document, url_fetcher=private_assets_only).write_pdf(font_config=font_configuration())
    except Exception as exc:
        # Render errors may include embedded assets or private certificate data.
        logger.error("The certificate PDF renderer failed (%s).", type(exc).__name__)
        raise RendererUnavailable from None
    if not pdf.startswith(b"%PDF-"):
        raise RendererUnavailable
    return pdf


def certificate_file_response(certificate, language):
    try:
        pdf = certificate_pdf(certificate, language)
    except RendererUnavailable:
        return unavailable_response()
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(
        True, f"{certificate.certificate_number}-{language}.pdf",
    )
    return response


def unavailable_response():
    return HttpResponse(_("The certificate document is currently unavailable."), status=503,
                        content_type="text/plain; charset=utf-8")
