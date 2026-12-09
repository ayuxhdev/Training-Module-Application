"""Persistent display language and shared request negotiation."""

from django.utils import translation
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.translation.trans_real import parse_accept_lang_header

from .language_models import LanguagePreference


SUPPORTED_LANGUAGES = frozenset(LanguagePreference.Language.values)


def language_code(value):
    if isinstance(value, str):
        base = value.split("-", 1)[0].lower()
        if base in SUPPORTED_LANGUAGES:
            return base
    return None


def stored_language(user):
    if user.is_authenticated:
        return LanguagePreference.objects.filter(user=user).values_list("language", flat=True).first()
    return None


def language_for_api(request):
    header = request.headers.get("Accept-Language", "")
    for token, weight in parse_accept_lang_header(header):
        code = language_code(token)
        if code and weight > 0:
            return code
    return stored_language(request.user) or "en"


def offers_content_language_metadata(request, language):
    return bool(request.headers.get("Accept-Language")) or language == "hi"


def store_language(user, language):
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError("Unsupported language")
    LanguagePreference.objects.update_or_create(user=user, defaults={"language": language})


class AccountLocaleMiddleware:
    """Prefer the account setting for authenticated HTML requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith("/api/"):
            return self.get_response(request)
        chosen = stored_language(request.user)
        if not chosen:
            return self.get_response(request)
        with translation.override(chosen):
            request.LANGUAGE_CODE = chosen
            response = self.get_response(request)
        response.headers["Content-Language"] = chosen
        patch_vary_headers(response, ("Cookie",))
        add_never_cache_headers(response)
        return response
