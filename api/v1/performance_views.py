"""Mobile performance and TNI adapters over the website's scoped workflows."""

from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail, NotFound, PermissionDenied
from rest_framework.response import Response

from accounts.website_access import website_account_is_eligible
from api.pagination import StandardResultsSetPagination
from organization import performance_services as performance
from organization.performance_forms import EvaluationCreateForm, ObservationForm, TrainingNeedReviewForm
from organization.performance_models import JobRoleCompetencyTarget, PerformanceEvaluation, TrainingNeed
from training.permissions import assignable_employees

from .development_serializers import identifier
from .development_views import DevelopmentAPIView, DevelopmentConflict
from .training_management_serializers import ExplicitInputSerializer


class Search(ExplicitInputSerializer):
    search = serializers.CharField(required=False, allow_blank=True, max_length=150)


class EvaluationQuery(Search):
    status = serializers.ChoiceField(choices=PerformanceEvaluation.Status.values, required=False)
    employee_id = identifier(required=False)


class NeedQuery(EvaluationQuery):
    status = serializers.ChoiceField(choices=TrainingNeed.Status.values, required=False)
    evaluation_id = identifier(required=False)


class CreateInput(ExplicitInputSerializer):
    employee_id = identifier()
    reviewer_id = identifier(required=False, allow_null=True)
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    remarks = serializers.CharField(required=False, allow_blank=True, max_length=4000, default="")


class ObservationInput(ExplicitInputSerializer):
    id = identifier()
    observed_value = serializers.IntegerField(allow_null=True, min_value=0)
    evidence = serializers.CharField(allow_blank=True, max_length=4000)
    remarks = serializers.CharField(allow_blank=True, max_length=4000)


class EvaluationWrite(ExplicitInputSerializer):
    action = serializers.ChoiceField(choices=("save", "finalize"))
    draft_revision = serializers.IntegerField(min_value=1)
    remarks = serializers.CharField(allow_blank=True, max_length=4000)
    observations = ObservationInput(many=True, required=False)

    def validate_draft_revision(self, value):
        if isinstance(self.initial_data.get("draft_revision"), bool):
            raise serializers.ValidationError(_("A valid draft revision is required."))
        return value

    def validate_observations(self, observations):
        if len({item["id"] for item in observations}) != len(observations):
            raise serializers.ValidationError(_("Submit each competency at most once."))
        return observations


class NeedDecision(ExplicitInputSerializer):
    action = serializers.ChoiceField(choices=("approve", "reject"))
    remarks = serializers.CharField(required=False, default="", allow_blank=True, max_length=4000)
    due_date = serializers.DateField(required=False, allow_null=True)


def employee_summary(person):
    return {"id": person.pk, "name": person.display_name, "code": person.employee_code}


def evaluation_summary(item):
    return {"id": item.pk, "employee": employee_summary(item.employee), "period_start": item.period_start,
            "period_end": item.period_end, "job_role": item.job_role_name_snapshot, "status": item.status}


def criterion_summary(item):
    return {"id": item.pk, "name": item.competency_name_snapshot,
            "expected_value": item.expected_value, "expected_label": item.expected_label,
            "observed_value": item.observed_value, "observed_label": item.observed_label, "gap": item.gap}


def need_summary(need):
    evaluation = need.evaluation_item.evaluation
    return {"id": need.pk, "evaluation_id": evaluation.pk, "employee": employee_summary(evaluation.employee),
            "training": {"id": need.training_id, "title": need.training.catalog_title},
            "competency": criterion_summary(need.evaluation_item), "status": need.status}


class PerformancePagination(StandardResultsSetPagination):
    def paginate_queryset(self, queryset, request, view=None):
        try:
            return super().paginate_queryset(queryset, request, view=view)
        except NotFound as exc:
            detail = exc.detail if isinstance(exc.detail, ErrorDetail) else _("Invalid page.")
            raise NotFound(detail=ErrorDetail(str(detail), code="invalid_page")) from exc


class PerformanceAPI(DevelopmentAPIView):
    pagination_class = PerformancePagination

    def operation(self, callback):
        def run():
            try:
                return callback()
            except performance.DraftConflictError as exc:
                raise DevelopmentConflict(" ".join(exc.messages)) from exc

        return super().operation(run)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not website_account_is_eligible(request.user) or not request.user.has_perm(performance.VIEW_EVALUATIONS):
            raise PermissionDenied

    def require_evaluator(self):
        if not self.request.user.has_perm(performance.EVALUATE):
            raise PermissionDenied

    def validated(self, contract, data):
        serializer = contract(data=data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def query(self, contract):
        return self.validated(contract, {key: self.request.query_params[key]
                                         for key in contract().fields if key in self.request.query_params})

    def form(self, form):
        if not form.is_valid():
            raise serializers.ValidationError({key: list(errors) for key, errors in form.errors.items()})
        return form.cleaned_data

    def evaluations(self):
        return performance.visible_evaluations(self.request.user).select_related("employee", "evaluator", "reviewer")

    def needs(self):
        return performance.visible_training_needs(self.request.user).select_related(
            "training", "evaluation_item__evaluation__employee", "reviewed_by", "assignment__training_version",
        )

    def evaluation_detail(self, evaluation):
        actor = self.request.user
        return {**evaluation_summary(evaluation), "draft_revision": evaluation.draft_revision,
                "remarks": evaluation.remarks, "finalized_at": evaluation.finalized_at,
                "evaluator": evaluation.evaluator.get_username(),
                "reviewer": evaluation.reviewer.get_username() if evaluation.reviewer_id else None,
                "can_edit": (evaluation.status == PerformanceEvaluation.Status.DRAFT and evaluation.employee.is_active
                             and evaluation.evaluator_id == actor.pk and actor.has_perm(performance.EVALUATE)),
                "criteria": [{**criterion_summary(item), "description": item.competency_description_snapshot,
                              "scale": item.scale_name_snapshot, "rating_options": item.rating_options,
                              "evidence": item.evidence, "remarks": item.remarks} for item in evaluation.items.all()],
                "training_need_count": self.needs().filter(evaluation_item__evaluation=evaluation).count()}

    def may_review(self, need):
        actor = self.request.user
        evaluation = need.evaluation_item.evaluation
        return (actor.pk not in (evaluation.evaluator_id, evaluation.employee.user_id)
                and actor.has_perm(performance.REVIEW)
                and (actor.has_perm(performance.VIEW_COMPANY) or evaluation.reviewer_id == actor.pk))

    def need_detail(self, need):
        pending = need.status == TrainingNeed.Status.PENDING
        may_review = pending and self.may_review(need)
        can_assign = assignable_employees(self.request.user).filter(
            pk=need.evaluation_item.evaluation.employee_id,
        ).exists()
        assignment = need.assignment
        assignment_summary = None
        if assignment:
            assignment_summary = {"due_at": assignment.due_at, "version_number": assignment.training_version.version_number,
                                  "version_title": assignment.training_version.title}
            if can_assign:
                assignment_summary.update(id=assignment.pk, status=assignment.status, version_id=assignment.training_version_id)
        return {**need_summary(need), "reason": need.reason, "evidence": need.evaluation_item.evidence,
                "review_remarks": need.review_remarks, "reviewed_at": need.reviewed_at,
                "reviewed_by": need.reviewed_by.get_username() if need.reviewed_by_id else None,
                "can_reject": may_review,
                "can_approve": may_review and need.training.is_active and can_assign,
                "assignment": assignment_summary,
                "management_assignment_id": self.management_assignment_id(need)}

    def management_assignment_id(self, need):
        if need.assignment_id:
            from .assignment_monitoring_views import can_monitor_employee

            employee_id = need.evaluation_item.evaluation.employee_id
            if can_monitor_employee(self.request.user, employee_id):
                return need.assignment_id
        return None


class PerformanceEvaluations(PerformanceAPI):
    def get(self, request):
        fields = self.query(EvaluationQuery)
        rows = self.evaluations().order_by("-period_end", "-pk")
        for field in ("status", "employee_id"):
            if field in fields:
                rows = rows.filter(**{field: fields[field]})
        if search := fields.get("search"):
            rows = rows.filter(Q(employee__display_name__icontains=search) | Q(employee__employee_code__icontains=search))
        response = self.page(rows, evaluation_summary)
        response.data["can_create"] = request.user.has_perm(performance.EVALUATE)
        return response

    def post(self, request):
        self.require_evaluator()
        fields = self.validated(CreateInput, request.data)
        employee = get_object_or_404(performance.evaluation_employees(request.user), pk=fields["employee_id"])
        form_data = {"employee": employee.pk, "reviewer": fields.get("reviewer_id"),
                     "period_start": fields["period_start"], "period_end": fields["period_end"], "remarks": fields["remarks"]}
        cleaned = self.form(EvaluationCreateForm(form_data, actor=request.user, employee=employee))
        saved = self.operation(lambda: performance.create_evaluation(
            request.user, employee_id=employee.pk, reviewer_id=cleaned["reviewer"].pk if cleaned["reviewer"] else None,
            period_start=cleaned["period_start"], period_end=cleaned["period_end"], remarks=cleaned["remarks"],
        ))
        return Response(self.evaluation_detail(get_object_or_404(self.evaluations(), pk=saved.pk)), status=201)


class PerformanceSubjects(PerformanceAPI):
    def get(self, request):
        self.require_evaluator()
        query = self.query(Search)
        rows = performance.evaluation_employees(request.user).select_related("job_role").annotate(
            has_competency_targets=Exists(
                JobRoleCompetencyTarget.objects.filter(
                    job_role_id=OuterRef("job_role_id"),
                    is_active=True,
                    competency__is_active=True,
                    expected_level__scale__is_active=True,
                ),
            ),
        ).order_by("display_name", "pk")
        if search := query.get("search"):
            rows = rows.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
        return self.page(rows, lambda person: {
            **employee_summary(person),
            "job_role": person.job_role.name,
            "has_competency_targets": bool(person.has_competency_targets),
        })


class PerformanceReviewers(PerformanceAPI):
    def get(self, request, employee_pk):
        self.require_evaluator()
        employee = get_object_or_404(performance.evaluation_employees(request.user), pk=employee_pk)
        rows = performance.eligible_reviewers(request.user, employee)
        if search := self.query(Search).get("search"):
            rows = rows.filter(username__icontains=search)
        return self.page(rows, lambda reviewer: {"id": reviewer.pk, "name": reviewer.get_username()})


class PerformanceEvaluationDetail(PerformanceAPI):
    def get(self, request, pk):
        return Response(self.evaluation_detail(get_object_or_404(self.evaluations(), pk=pk)))

    def post(self, request, pk):
        self.require_evaluator()
        evaluation = get_object_or_404(self.evaluations(), pk=pk)
        if evaluation.evaluator_id != request.user.pk:
            raise PermissionDenied
        fields = self.validated(EvaluationWrite, request.data)
        observations = {}
        if fields.get("observations"):
            items = {item.pk: item for item in evaluation.items.all()}
            for row in fields.get("observations", ()):
                item = items.get(row["id"])
                if item is None:
                    raise serializers.ValidationError({"observations": ["An observation did not belong to this evaluation."]})
                form = ObservationForm({f"competency-{item.pk}-{key}": value for key, value in row.items() if key != "id"}, item=item)
                observations[item.pk] = self.form(form)
        self.operation(lambda: performance.save_observations(
            request.user, pk, observations=observations, remarks=fields["remarks"],
            expected_revision=fields["draft_revision"], finalize=fields["action"] == "finalize",
        ))
        return Response(self.evaluation_detail(get_object_or_404(self.evaluations(), pk=pk)))


class PerformanceNeeds(PerformanceAPI):
    def get(self, request):
        fields = self.query(NeedQuery)
        rows = self.needs().order_by("-pk")
        for field, lookup in (("status", "status"), ("employee_id", "evaluation_item__evaluation__employee_id"),
                              ("evaluation_id", "evaluation_item__evaluation_id")):
            if field in fields:
                rows = rows.filter(**{lookup: fields[field]})
        if search := fields.get("search"):
            rows = rows.filter(Q(evaluation_item__evaluation__employee__display_name__icontains=search)
                               | Q(evaluation_item__evaluation__employee__employee_code__icontains=search)
                               | Q(training__catalog_title__icontains=search))
        response = self.page(rows, need_summary)
        response.data["empty_state"] = performance.needs_readiness_summary(request.user)
        return response


class PerformanceNeedDetail(PerformanceAPI):
    def get(self, request, pk):
        return Response(self.need_detail(get_object_or_404(self.needs(), pk=pk)))

    def post(self, request, pk):
        need = get_object_or_404(self.needs(), pk=pk)
        if not self.may_review(need) or (need.status != TrainingNeed.Status.PENDING and need.reviewed_by_id != request.user.pk):
            raise PermissionDenied
        fields = self.form(TrainingNeedReviewForm(self.validated(NeedDecision, request.data)))
        self.operation(lambda: performance.review_training_need(
            request.user, pk, approve=fields["action"] == "approve", remarks=fields["remarks"], due_date=fields.get("due_date"),
        ))
        return Response(self.need_detail(get_object_or_404(self.needs(), pk=pk)))
