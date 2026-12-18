from django.utils.cache import add_never_cache_headers
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from accounts.language_models import LanguagePreference
from accounts.language_preferences import store_language, stored_language
from api.permissions import IsMobileAccount


class LanguagePreferenceSerializer(serializers.Serializer):
    language = serializers.ChoiceField(
        choices=LanguagePreference.Language.choices,
        error_messages={"invalid_choice": _('"{input}" is not a valid choice.')},
    )

    def validate(self, attrs):
        if set(self.initial_data) != {"language"}:
            raise serializers.ValidationError(_("Supply only the language preference."))
        return attrs


class LanguagePreferenceView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount]

    def _response(self, language):
        response = Response({"language": language})
        add_never_cache_headers(response)
        return response

    def get(self, request):
        return self._response(stored_language(request.user) or "en")

    def put(self, request):
        serializer = LanguagePreferenceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        language = serializer.validated_data["language"]
        store_language(request.user, language)
        return self._response(language)
