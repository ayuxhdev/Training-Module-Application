"""Private management API backed by the existing examination review service."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers
from rest_framework import generics, serializers
from rest_framework.exceptions import APIException
from rest_framework.parsers import JSONParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from accounts.website_access import website_account_is_eligible
from api.pagination import StandardResultsSetPagination
from api.permissions import IsMobileAccount
from assessments import exam_services
from assessments.models import AttemptAnswer, AssessmentAttempt
from .exam_review_serializers import (
    ReviewDetailSerializer, ReviewFilterSerializer, ReviewFinalizeSerializer, ReviewSummarySerializer,
)


class CanEvaluateExaminations(BasePermission):
    def has_permission(self, request, view):
        return (website_account_is_eligible(request.user)
                and request.user.has_perm(exam_services.EVALUATE_DESCRIPTIVE))


class ExaminationReviewConflict(APIException):
    status_code = 409
    default_code = "conflict"
    default_detail = "This examination no longer accepts evaluation."


class ExaminationReviewBase(generics.GenericAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, CanEvaluateExaminations, IsMobileAccount]
    parser_classes = [JSONParser]
    serializer_class = ReviewDetailSerializer

    def get_queryset(self):
        return exam_services.reviewable_attempts(self.request.user).select_related(
            "assessment", "assignment__employee", "assignment__training_version__training",
        )

    def detail(self, pk):
        if type(pk) is not int or not 1 <= pk <= 2**63 - 1:
            raise Http404
        answers = AttemptAnswer.objects.select_related(
            "assessment_question__question_revision",
        ).prefetch_related("assessment_question__question_revision__options").order_by("presented_position", "pk")
        return get_object_or_404(self.get_queryset().prefetch_related(Prefetch("answers", queryset=answers)), pk=pk)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        add_never_cache_headers(response)
        return response


class ExaminationReviewListView(ExaminationReviewBase, generics.ListAPIView):
    http_method_names = ["get", "head", "options"]
    pagination_class = StandardResultsSetPagination
    serializer_class = ReviewSummarySerializer

    def get_queryset(self):
        filters = ReviewFilterSerializer(data={"status": self.request.query_params.get("status", "pending")})
        filters.is_valid(raise_exception=True)
        queryset = super().get_queryset()
        if filters.validated_data["status"] == "recorded":
            queryset = queryset.exclude(status=AssessmentAttempt.Status.PENDING_REVIEW)
        else:
            queryset = queryset.filter(status=AssessmentAttempt.Status.PENDING_REVIEW)
        return queryset.order_by("-submitted_at", "-pk")


class ExaminationReviewDetailView(ExaminationReviewBase):
    http_method_names = ["get", "head", "options"]

    def get(self, request, pk):
        return Response(ReviewDetailSerializer(self.detail(pk)).data)


class ExaminationReviewFinalizeView(ExaminationReviewBase):
    serializer_class = ReviewFinalizeSerializer
    http_method_names = ["post", "options"]

    @transaction.atomic
    def post(self, request, pk):
        # Scope first, including self-review exclusion, before payload validation.
        self.detail(pk)
        payload = ReviewFinalizeSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        grades = {row["answer_id"]: {"marks": row["marks"], "remarks": row["remarks"]}
                  for row in payload.validated_data["grades"]}
        try:
            exam_services.finalize_review(request.user, pk, grades=grades)
        except exam_services.ExamConflict as error:
            raise ExaminationReviewConflict(" ".join(error.messages)) from None
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages) from None
        return Response(ReviewDetailSerializer(self.detail(pk)).data)
