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
        "heading": "Certificate of Training Completion",
        "intro": "This is to certify that",
        "completed": "has successfully completed the",
        "completion_date": "Completion Date",
        "reference": "Certificate No.",
        "signatory": "Managing Director",
        "signature": "Authorized signature",
        "disclaimer": "Independent machine operation requires separate practical authorization.",
    },
    "hi": {
        "heading": "प्रशिक्षण पूर्णता प्रमाणपत्र",
        "intro": "यह प्रमाणित किया जाता है कि",
        "completed": "ने सफलतापूर्वक यह प्रशिक्षण पूरा किया है",
        "completion_date": "प्रशिक्षण पूर्ण होने की तिथि",
        "reference": "प्रमाणपत्र संख्या",
        "signatory": "प्रबंध निदेशक",
        "signature": "अधिकृत हस्ताक्षर",
        "disclaimer": "मशीन का स्वतंत्र संचालन करने के लिए अलग से व्यावहारिक अनुमति आवश्यक है।",
    },
}


class RendererUnavailable(Exception):
    """The approved runtime cannot produce this PDF."""


def _verified_renderer():
    if getattr(settings, "CERTIFICATE_ENGLISH_PDF_VERIFIED", False) is not True:
        return None
    try:
        from weasyprint import HTML
        from weasyprint.text.fonts import FontConfiguration
        from weasyprint.urls import FatalURLFetchingError, URLFetcherResponse
    except (ImportError, OSError):
        return None
    return HTML, FontConfiguration, URLFetcherResponse, FatalURLFetchingError


def certificate_pdf_languages(certificate):
    """English is the only server-rendered language currently eligible for approval."""
    if "en" in certificate.available_languages and _verified_renderer() is not None:
        return ["en"]
    return []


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
    name_length = len(certificate.employee_name_snapshot)
    title_length = len(certificate.training_title_snapshot)
    hindi_title_length = len(certificate.training_title_hi_snapshot)
    signatory_length = len(design.signatory_name)
    reference_length = len(certificate.certificate_number)
    total_length = name_length + title_length + hindi_title_length + signatory_length + reference_length
    compact = (
        name_length > 70 or title_length > 90 or hindi_title_length > 90
        or signatory_length > 60 or reference_length > 45 or total_length > 220
    )
    dense = (
        name_length > 110 or title_length > 150 or hindi_title_length > 150
        or signatory_length > 100 or reference_length > 55 or total_length > 410
    )
    context = {
        "certificate": certificate,
        "language": language,
        "words": WORDS[language],
        "english": WORDS["en"],
        "hindi": WORDS["hi"],
        "compact": compact or dense,
        "dense": dense,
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
    if language != "en":
        raise RendererUnavailable
    renderer = _verified_renderer()
    if renderer is None:
        raise RendererUnavailable
    html_type, font_configuration, fetcher_response, fatal_fetch_error = renderer
    fetchable_assets = {}
    document = certificate_html(certificate, language, fetchable_assets=fetchable_assets)

    def private_assets_only(url, *args, **kwargs):
        asset = fetchable_assets.get(url)
        if asset is None:
            # Fatal errors stop rendering instead of producing a partial credential.
            raise fatal_fetch_error("Certificate assets must use the pinned asset set.")
        content, mime_type = asset
        return fetcher_response(url, content, {"Content-Type": mime_type})

    try:
        pdf = html_type(string=document, url_fetcher=private_assets_only).write_pdf(font_config=font_configuration())
    except (Exception, fatal_fetch_error) as exc:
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
