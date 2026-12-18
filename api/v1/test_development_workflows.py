"""Development API contracts and focused MySQL regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import IntegrityError, models
from django.db.models.lookups import IsNull
from django.http import Http404
from django.test import SimpleTestCase, TestCase
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from config.model_test_utils import CurriculumTestCase
from audit.models import AuditLog
from audit.services import AuditWriteError
from notifications.models import Notification
from organization.competency_models import DevelopmentFollowUp
from organization.development_models import LearningPath, LearningPathEnrollment, TrainingRequest
from organization.development_services import localized_path_description, path_version_token, save_path
from organization.models import Employee
from organization.performance_models import (
    Competency, JobRoleCompetencyTarget, RatingLevel, RatingScale, TrainingCompetencyMapping, TrainingNeed,
)
from organization.performance_services import (
    ConfigurationConflictError, create_evaluation, save_configuration, save_observations,
)
from organization import development_services, performance_services
from organization.test_development_workflows import physical_training
from training import delivery_services
from training.models import PhysicalTrainingSession, PracticalEvaluation, TrainingAssignment, TrainingVersion
from training.physical_services import add_physical_participant, create_physical_session, record_physical_attendance
from training.test_delivery_workflows import delivery_setup

from . import development_views
from .development_serializers import (
    FeedbackSerializer, MilestoneRemoveSerializer, PathDraftEditSerializer, PathDraftSerializer,
    PlanDraftEditSerializer, TrainingRequestSerializer,
)
from .development_management_views import LearningPathOptionsView
from .test_m21_concurrency import MySQLConcurrencyFixtures


def development_url(route, *args):
    return reverse(f"api:v1:development:{route}", args=args)


class DevelopmentPayloadTests(SimpleTestCase):
    def assert_practical_marks_filter(self, queryset):
        field = TrainingVersion._meta.get_field("practical_maximum_marks")
        conditions = [
            condition for condition in queryset.query.where.children
            if isinstance(condition, IsNull) and getattr(condition.lhs, "target", None) is field
        ]
        self.assertEqual([condition.rhs for condition in conditions], [False])

    def test_practical_participant_filter_matches_the_version_property(self):
        for marks in (None, Decimal("0.00"), Decimal("20.00")):
            version = TrainingVersion(practical_maximum_marks=marks)
            self.assertEqual(version.requires_practical_evaluation, marks is not None)
        actor = Mock(pk=7)
        sessions = PhysicalTrainingSession.objects.filter(trainer_id=actor.pk)
        with patch.object(development_views, "manageable_physical_sessions", return_value=sessions):
            self.assert_practical_marks_filter(development_views._practical_participants(actor))

    def test_practical_checklist_builds_a_database_compatible_query(self):
        actor = Mock(pk=7)
        sessions = PhysicalTrainingSession.objects.filter(trainer_id=actor.pk)
        with (
            patch.object(delivery_services, "website_account_is_eligible", return_value=True),
            patch("training.physical_services.manageable_physical_sessions", return_value=sessions),
            patch.object(models.QuerySet, "first", autospec=True, return_value=None) as first,
        ):
            with self.assertRaises(Http404):
                delivery_services.practical_checklist(actor, 1)
        self.assert_practical_marks_filter(first.call_args.args[0])

    def test_hindi_learning_path_description_falls_back_independently_of_title(self):
        path = SimpleNamespace(title_hi="हिन्दी शीर्षक", description_hi="", description="English description")
        self.assertEqual(localized_path_description(path, "hi"), "English description")
        path.title_hi, path.description_hi = "", "हिन्दी विवरण"
        self.assertEqual(localized_path_description(path, "hi"), "हिन्दी विवरण")
        self.assertEqual(localized_path_description(path, "en"), "English description")

    def test_only_the_expected_configuration_duplicate_is_translated(self):
        actor = Mock()
        form = Mock()
        form.save.return_value.pk = None
        for model, key, outcome in (
            (Competency, "organization_competency.name", ConfigurationConflictError),
            (Competency, "another_key", IntegrityError),
            (RatingLevel, "perf_unique_rating_value", ConfigurationConflictError),
            (RatingLevel, "organization_ratinglevel.perf_unique_rating_value", ConfigurationConflictError),
            (RatingLevel, "organization_competency.perf_unique_rating_value", IntegrityError),
            (RatingLevel, "perf_unique_role_target", IntegrityError),
        ):
            form._meta.model = model
            with (
                self.subTest(model=model, key=key),
                patch.object(performance_services, "website_account_is_eligible", return_value=True),
                patch.object(performance_services, "_lock_actor", return_value=actor),
                patch.object(performance_services, "record_event") as audit,
            ):
                form.save.return_value.save.side_effect = IntegrityError(1062, f"Duplicate entry 'same' for key '{key}'")
                # Skip only the wrapper that opens the real database transaction.
                with self.assertRaises(outcome):
                    save_configuration.__wrapped__(actor, form)
                audit.assert_not_called()

    def test_only_the_expected_path_revision_duplicate_is_translated(self):
        actor = get_user_model()(pk=1, username="path-test")
        for key, outcome in (("previous_revision_id", development_services.StaleDevelopmentError),
                             ("another_key", IntegrityError)):
            with (
                self.subTest(key=key),
                patch.object(development_services, "_can_use", return_value=True),
                patch.object(development_services, "_require_actor", return_value=actor),
                patch.object(development_services, "record_event") as audit,
                patch.object(LearningPath, "save", side_effect=IntegrityError(1062, f"Duplicate entry '1' for key '{key}'")),
            ):
                with self.assertRaises(outcome):
                    save_path.__wrapped__(actor, title="Next revision", previous_revision_id=1)
                audit.assert_not_called()

    def test_new_write_contracts_require_revision_on_edit(self):
        token = "a" * 24
        plan = {"title": "Plan", "objectives": "Practice"}
        self.assertFalse(PlanDraftEditSerializer(data=plan).is_valid())
        self.assertTrue(PlanDraftEditSerializer(data={**plan, "version_token": token}).is_valid())
        self.assertFalse(MilestoneRemoveSerializer(data={"version_token": ""}).is_valid())
        self.assertTrue(PathDraftSerializer(data={"title": "Path"}).is_valid())
        self.assertFalse(PathDraftEditSerializer(data={"title": "Path"}).is_valid())
        for name, args in (
            ("competency-history", (1, 2)), ("plan-milestones", (1,)),
            ("path-enroll", (1,)), ("followup-reviewers", ()),
        ):
            self.assertEqual(resolve(development_url(name, *args)).url_name, name)

    def test_request_transport_rejects_unknown_fields_and_out_of_range_identity(self):
        valid = {"employee_id": 1, "requested_title": "Workshop", "justification": "Needed"}
        serializer = TrainingRequestSerializer(data={**valid, "status": "APPROVED"})
        self.assertFalse(serializer.is_valid())
        serializer = TrainingRequestSerializer(data={**valid, "employee_id": 2**63})
        self.assertFalse(serializer.is_valid())

    def test_feedback_transport_bounds_response_map(self):
        serializer = FeedbackSerializer(data={"answers": {str(index): "test" for index in range(41)}})
        self.assertFalse(serializer.is_valid())

    def test_path_picker_labels_latest_using_the_eligible_catalog(self):
        training = SimpleNamespace(code="SAFE", catalog_title="Safety")
        older = SimpleNamespace(pk=2, training_id=9, training=training, version_number=1, title="Original")
        view = LearningPathOptionsView()
        view.paginate_queryset = Mock(return_value=[older])
        view.get_paginated_response = lambda rows: rows
        request = SimpleNamespace(user=object(), query_params={"search": "Original"})
        with (
            patch("api.v1.development_management_views._require_path_configure"),
            patch("api.v1.development_management_views.TrainingVersion.objects.filter") as catalog,
            patch("api.v1.development_management_views.latest_published_version_ids", return_value={3}) as latest,
        ):
            result = view.get(request)
            latest.assert_called_once_with(catalog.return_value.filter.return_value)
            catalog.return_value.filter.assert_called_once_with(training_id__in={9})
        self.assertEqual(result[0]["id"], older.pk)
        self.assertFalse(result[0]["is_latest"])


class DevelopmentApiScopeTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.outsider_user = get_user_model().objects.create_user(username="a92-outsider")
        cls.outsider = Employee.objects.create(
            employee_code="A92-OTHER", display_name="Other employee", user=cls.outsider_user,
            department=cls.department, job_role=cls.role, date_joined=cls.employee.date_joined,
        )

    def authenticate(self, user):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")

    def url(self, route, *args):
        return development_url(route, *args)

    def test_auth_and_private_cache_headers(self):
        self.client = APIClient()
        self.assertEqual(self.client.get(self.url("capabilities")).status_code, 401)
        self.authenticate(self.employee_user)
        response = self.client.get(self.url("capabilities"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(response.data["may_request"])
        self.assertFalse(response.data["may_review_requests"])

    def test_repeat_personal_request_keeps_identity_and_cross_employee_is_denied(self):
        self.authenticate(self.employee_user)
        route = self.url("requests")
        data = {
            "employee_id": self.employee.pk,
            "requested_title": "Specialized workshop",
            "justification": "Development assignment",
        }
        first = self.client.post(route, data, format="json")
        self.assertEqual(first.status_code, 200)
        repeat = self.client.post(route, data, format="json")
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(repeat.data["id"], first.data["id"])
        self.assertEqual(TrainingRequest.objects.filter(employee=self.employee).count(), 1)
        self.assertEqual(self.client.post(route, {**data, "employee_id": self.outsider.pk}, format="json").status_code, 403)
        review_route = self.url("request-review", first.data["id"])
        self.assertEqual(self.client.post(review_route, {"approve": True, "reason": "Synthetic"}, format="json").status_code, 403)
        self.authenticate(self.outsider_user)
        self.assertEqual(self.client.get(review_route).status_code, 404)
        foreign = self.client.get(route, {"employee_id": self.employee.pk})
        self.assertEqual(foreign.data["results"], [])

    def test_calendar_rejects_unbounded_range(self):
        self.authenticate(self.employee_user)
        self.assertEqual(self.client.get(self.url("calendar"), {
            "start": "2026-10-01", "end": "2027-10-01",
        }).status_code, 400)


class PracticalEvaluationAPITests(TestCase):
    def setUp(self):
        self.operator, self.learner, self.assignment, self.session, self.participant, self.criterion, _ = (
            delivery_setup(practical=True)
        )
        self.client = APIClient()
        self.client.force_authenticate(self.operator)
        self.list_url = development_url("practical-participants")
        self.detail_url = development_url("practical", self.participant.pk)

    def listed_participants(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200, response.data)
        return {row["id"] for row in response.data["results"]}

    def test_listing_and_checklist_exclude_attendance_only_versions(self):
        _, version = physical_training("P03-ATTENDANCE", self.operator)
        assignment = TrainingAssignment.objects.create(
            employee=self.assignment.employee, training_version=version, assigned_by=self.operator,
            department_at_assignment=self.assignment.department_at_assignment,
            job_role_at_assignment=self.assignment.job_role_at_assignment,
        )
        session = create_physical_session(
            self.operator, version.pk, trainer_id=self.operator.pk, location="Attendance training",
            scheduled_at=self.session.scheduled_at,
        )
        participant = add_physical_participant(self.operator, session.pk, assignment_id=assignment.pk)

        self.assertFalse(version.requires_practical_evaluation)
        self.assertEqual(self.listed_participants(), {self.participant.pk})
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["participant_id"], self.participant.pk)
        self.assertEqual([row["id"] for row in response.data["criteria"]], [self.criterion.pk])
        self.assertEqual(response.data["answers"], {})
        self.assertEqual(response.data["status"], "PENDING")
        ineligible_url = development_url("practical", participant.pk)
        self.assertEqual(self.client.get(ineligible_url).status_code, 404)
        self.assertEqual(self.client.post(ineligible_url, {
            "marks_obtained": "12.00", "checklist_answers": {}, "finalize": True,
        }, format="json").status_code, 404)
        self.assertFalse(PracticalEvaluation.objects.exists())

    def test_submission_reconciles_completion_and_returns_finalized_checklist(self):
        version = self.assignment.training_version
        version.status = TrainingVersion.Status.RETIRED
        version.save()
        self.assertEqual(self.listed_participants(), {self.participant.pk})
        record_physical_attendance(self.operator, self.participant.pk, attendance="PRESENT")
        answers = {str(self.criterion.pk): True}
        payload = {"marks_obtained": "12.00", "remarks": "Safe demonstration", "checklist_answers": answers}

        pending = self.client.post(self.detail_url, {**payload, "finalize": False}, format="json")
        self.assertEqual(pending.status_code, 200, pending.data)
        self.assertEqual(pending.data["status"], "PENDING")
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, TrainingAssignment.Status.IN_PROGRESS)
        for invalid in (
            {**payload, "marks_obtained": "20.01", "finalize": True},
            {**payload, "checklist_answers": {}, "finalize": True},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.post(self.detail_url, invalid, format="json").status_code, 400)
        evidence = PracticalEvaluation.objects.get(participant=self.participant)
        self.assertEqual(evidence.status, PracticalEvaluation.Status.PENDING)
        self.assertEqual(AuditLog.objects.filter(action="training.practical_evaluation.recorded").count(), 1)

        final = self.client.post(self.detail_url, {**payload, "finalize": True}, format="json")
        self.assertEqual(final.status_code, 200, final.data)
        self.assertEqual(final.data["status"], "FINALIZED")
        self.assertEqual(final.data["answers"], answers)
        self.assertEqual(final.data["marks_obtained"], "12.00")
        self.assignment.refresh_from_db()
        evidence.refresh_from_db()
        self.assertTrue(evidence.passed)
        self.assertEqual(self.assignment.status, TrainingAssignment.Status.COMPLETED)
        self.assertEqual(self.assignment.training_version_id, version.pk)
        self.assertEqual(self.listed_participants(), set())
        self.assertEqual(self.client.get(self.detail_url).data, final.data)
        self.assertEqual(self.client.post(self.detail_url, {**payload, "finalize": True}, format="json").status_code, 404)
        self.assertEqual(AuditLog.objects.filter(action="training.practical_evaluation.recorded").count(), 2)
        self.assertEqual(AuditLog.objects.filter(action="training.trainingassignment.completed").count(), 1)
        self.assertEqual(Notification.objects.filter(assignment=self.assignment, event_type="COMPLETED").count(), 1)

    def test_effective_permissions_and_session_scope_prevent_foreign_and_self_evaluations(self):
        users = get_user_model().objects
        trainer = users.create_user(username="practical-assigned-trainer")
        permissions = Permission.objects.filter(
            content_type__app_label="training",
            codename__in=("record_physical_attendance", "record_practical_evaluation"),
        )
        group = Group.objects.create(name="Practical evaluator group")
        group.permissions.add(*permissions)
        trainer.groups.add(group)
        session = create_physical_session(
            self.operator, self.session.training_version_id, trainer_id=trainer.pk,
            location="Assigned trainer", scheduled_at=self.session.scheduled_at,
        )
        assigned_participant = add_physical_participant(
            self.operator, session.pk, assignment_id=self.assignment.pk,
        )
        self.assertEqual(self.listed_participants(), {self.participant.pk, assigned_participant.pk})
        payload = {"marks_obtained": "12.00", "checklist_answers": {str(self.criterion.pk): True}, "finalize": True}
        self.client.force_authenticate(trainer)
        self.assertEqual(self.listed_participants(), {assigned_participant.pk})
        self.assertEqual(self.client.get(development_url("practical", assigned_participant.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        self.assertEqual(self.client.post(self.detail_url, payload, format="json").status_code, 404)

        manager = users.create_user(username="practical-reporting-manager")
        manager.groups.add(Group.objects.get(name="Manager"))
        manager.user_permissions.add(*permissions)
        employee = self.assignment.employee
        manager_employee = Employee.objects.create(
            user=manager, employee_code="P03-MGR", display_name="Manager",
            department=employee.department, job_role=employee.job_role, date_joined=employee.date_joined,
        )
        employee.reporting_manager = manager_employee
        employee.save()
        self.client.force_authenticate(manager)
        self.assertEqual(self.listed_participants(), set())
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        self.assertEqual(self.client.post(self.detail_url, payload, format="json").status_code, 404)

        self.client.force_authenticate(self.learner)
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.assertEqual(self.client.get(self.detail_url).status_code, 403)
        self.assertEqual(self.client.post(self.detail_url, payload, format="json").status_code, 404)
        self.learner.user_permissions.add(*permissions)
        self.learner = users.get(pk=self.learner.pk)
        own_session = create_physical_session(
            self.operator, self.session.training_version_id, trainer_id=self.learner.pk,
            location="Self evaluation", scheduled_at=self.session.scheduled_at,
        )
        own_participant = add_physical_participant(
            self.operator, own_session.pk, assignment_id=self.assignment.pk,
        )
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.listed_participants(), set())
        own_url = development_url("practical", own_participant.pk)
        self.assertEqual(self.client.get(own_url).status_code, 404)
        self.assertEqual(self.client.post(own_url, payload, format="json").status_code, 404)
        self.assertFalse(PracticalEvaluation.objects.exists())
        self.assertFalse(AuditLog.objects.filter(action="training.practical_evaluation.recorded").exists())


class DevelopmentManagementAPITests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.owner = users.create_user(username="mobile-development-owner", is_superuser=True)
        cls.reviewer = users.create_user(username="mobile-development-reviewer", is_superuser=True)
        cls.configurator = users.create_user(username="mobile-competency-configurator")
        group = Group.objects.create(name="Mobile competency configuration")
        group.permissions.add(Permission.objects.get(
            content_type__app_label="organization", codename="configure_performance",
        ))
        cls.configurator.groups.add(group)
        cls.skill = Competency.objects.create(name="Safe inspection")
        cls.scale = RatingScale.objects.create(name="Inspection proficiency")
        RatingLevel.objects.create(scale=cls.scale, value=1, label="Learning")
        cls.level = RatingLevel.objects.create(scale=cls.scale, value=2, label="Independent")
        JobRoleCompetencyTarget.objects.create(job_role=cls.role, competency=cls.skill, expected_level=cls.level)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def get(self, route, *args, **query):
        return self.client.get(development_url(route, *args), query)

    def post(self, route, data, *args, expected=200):
        response = self.client.post(development_url(route, *args), data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def test_group_configuration_and_authoritative_observation_history(self):
        self.client.force_authenticate(self.configurator)
        scale = self.post("competency-config", {"name": "Group scale"}, "rating-scales")
        self.post("competency-config-detail", {"name": "No token"}, "rating-scales", scale["id"], expected=400)
        update = {"name": "Updated scale", "version_token": scale["version_token"]}
        self.post("competency-config-detail", update, "rating-scales", scale["id"])
        self.post("competency-config-detail", update, "rating-scales", scale["id"], expected=409)
        self.post("competency-config", {"scale_id": 2**40, "value": 3, "label": "Invalid"}, "rating-levels", expected=400)
        self.client.force_authenticate(self.employee_user)
        self.assertEqual(self.get("competency-config", "rating-scales").status_code, 403)
        self.client.force_authenticate(self.owner)
        values = {"assignment_id": self.assignment.pk, "competency_id": self.skill.pk, "phase": "BASELINE",
                  "rating": 2, "evaluated_on": (timezone.localdate(self.now) - timedelta(days=1)).isoformat()}
        self.post("observations", {**values, "rating": 3}, expected=400)
        observation = self.post("observations", values)
        repeated = self.post("observations", values)
        self.assertEqual(observation["id"], repeated["id"])
        history = self.get("competency-history", self.employee.pk, self.skill.pk)
        self.assertEqual(history.status_code, 200)
        self.assertEqual([row["id"] for row in history.data["observations"]], [observation["id"]])
        self.assertEqual(self.get("competency-history", self.employee.pk, self.skill.pk, page=2).status_code, 404)

    def test_plan_milestone_revision_scope_and_lifecycle(self):
        today = timezone.localdate()
        draft = self.post("plans", {
            "employee_id": self.employee.pk, "reviewer_id": self.reviewer.pk, "title": "Inspection plan",
            "objectives": "Practice safely", "period_start": today.isoformat(),
            "period_end": (today + timedelta(days=30)).isoformat(),
        })
        pk = draft["id"]
        self.client.force_authenticate(self.employee_user)
        self.assertEqual(self.get("plan-detail", pk).status_code, 404)
        self.client.force_authenticate(self.owner)
        token = draft["version_token"]
        self.post("plan-transition", {"action": "submit", "version_token": token}, pk, expected=400)
        milestone = {"title": "Practice", "activity": "Inspect independently", "target_date": today.isoformat(),
                     "version_token": token}
        self.post("plan-milestones", {**milestone, "training_need_id": 2**40}, pk, expected=400)
        draft = self.post("plan-milestones", milestone, pk)
        self.post("plan-detail", {"title": "Stale", "objectives": "Stale", "version_token": token}, pk, expected=409)
        review = self.post("plan-transition", {"action": "submit", "version_token": draft["version_token"]}, pk)
        self.post("plan-transition", {"action": "approve", "version_token": review["version_token"]}, pk, expected=403)
        self.client.force_authenticate(self.reviewer)
        approved = self.post("plan-transition", {"action": "approve", "version_token": review["version_token"]}, pk)
        self.client.force_authenticate(self.owner)
        active = self.post("plan-transition", {"action": "activate", "version_token": approved["version_token"]}, pk)
        updated = self.post("plan-milestone-progress", {
            "status": "COMPLETED", "version_token": active["version_token"],
        }, pk, active["milestones"][0]["id"])
        done = self.post("plan-transition", {"action": "complete", "version_token": updated["version_token"]}, pk)
        self.assertEqual(done["status"], "COMPLETED")
        self.assertFalse(done["milestones"][0]["may_update_progress"])

    def test_milestone_options_and_writes_require_same_employee_tni(self):
        today = timezone.localdate()
        other = Employee.objects.create(
            employee_code="MILESTONE-OTHER", display_name="Other employee",
            department=self.department, job_role=self.role, date_joined=self.employee.date_joined,
        )
        TrainingCompetencyMapping.objects.create(training=self.training, competency=self.skill)

        def recommend(employee):
            evaluation = create_evaluation(
                self.owner, employee_id=employee.pk, period_start=today - timedelta(days=30), period_end=today,
            )
            save_observations(
                self.owner, evaluation.pk, expected_revision=evaluation.draft_revision, finalize=True, remarks="",
                observations={evaluation.items.get().pk: {"observed_value": 1, "evidence": "Observed", "remarks": ""}},
            )
            return TrainingNeed.objects.get(evaluation_item__evaluation=evaluation)

        own_need = recommend(self.employee)
        foreign_need = recommend(other)
        plan = self.post("plans", {
            "employee_id": self.employee.pk, "reviewer_id": self.reviewer.pk, "title": "Develop safely",
            "objectives": "Practice", "period_start": today.isoformat(), "period_end": today.isoformat(),
        })
        pk = plan["id"]
        options = self.get("plan-milestone-options", pk, kind="needs")
        self.assertEqual(options.status_code, 200)
        self.assertEqual([row["id"] for row in options.data["results"]], [own_need.pk])
        payload = {"title": "Practice", "activity": "Inspect", "target_date": today.isoformat(),
                   "version_token": plan["version_token"]}
        self.post("plan-milestones", {**payload, "training_need_id": foreign_need.pk}, pk, expected=400)
        attached = self.post("plan-milestones", {**payload, "training_need_id": own_need.pk}, pk)
        self.assertEqual(attached["milestones"][0]["training_need_id"], own_need.pk)
        self.assertEqual(attached["milestones"][0]["training_id"], self.training.pk)

    def test_path_publication_and_idempotent_enrollment_keep_pinned_step(self):
        options = self.get("path-options", kind="versions", search=self.training.code)
        self.assertEqual(options.status_code, 200)
        self.assertIn(self.version.pk, [row["id"] for row in options.data["results"] if row["is_latest"]])
        path = self.post("path-catalog", {"title": "Equipment learning"})
        pk = path["id"]
        self.post("path-transition", {"action": "publish", "version_token": path["version_token"]}, pk, expected=400)
        self.post("prerequisites", {
            "training_id": self.training.pk, "required_training_id": self.training.pk,
        }, expected=400)
        path = self.post("path-steps", {
            "training_version_id": self.version.pk, "position": 1, "version_token": path["version_token"],
        }, pk)
        self.client.force_authenticate(self.employee_user)
        self.post("path-transition", {"action": "publish", "version_token": path["version_token"]}, pk, expected=403)
        self.client.force_authenticate(self.owner)
        published = self.post("path-transition", {"action": "publish", "version_token": path["version_token"]}, pk)
        first = self.post("path-enroll", {"employee_id": self.employee.pk}, pk)
        again = self.post("path-enroll", {"employee_id": self.employee.pk}, pk)
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(LearningPathEnrollment.objects.filter(path_id=pk).count(), 1)
        self.assertEqual(first["steps"][0]["training_version_id"], self.version.pk)
        self.assertEqual(first["steps"][0]["assignment_id"], self.assignment.pk)
        self.post("path-transition", {"action": "retire", "version_token": published["version_token"]}, pk)
        self.client.force_authenticate(self.employee_user)
        self.assertEqual(self.get("path-detail", first["id"]).data["steps"][0]["assignment_id"], self.assignment.pk)

    def test_followup_scoped_schedule_and_audit_rollback(self):
        data = {"employee_id": self.employee.pk, "reviewer_id": self.reviewer.pk, "title": "Review practice",
                "objective": "Observe inspection", "interval_days": 10, "competency_id": self.skill.pk,
                "assignment_id": self.assignment.pk}
        reviewers = self.get("followup-reviewers", employee_id=self.employee.pk)
        self.assertIn(self.reviewer.pk, [row["id"] for row in reviewers.data["results"]])
        self.client.force_authenticate(self.employee_user)
        self.post("follow-ups", data, expected=403)
        self.client.force_authenticate(self.owner)
        self.post("follow-ups", {**data, "scheduled_for": timezone.localdate().isoformat()}, expected=400)
        self.post("follow-ups", {**data, "assignment_id": 2**40}, expected=400)
        notifications = Notification.objects.count()
        with patch("organization.competency_services.record_event", side_effect=AuditWriteError("Synthetic failure")):
            with self.assertRaises(AuditWriteError):
                self.post("follow-ups", data)
        self.assertFalse(DevelopmentFollowUp.objects.filter(employee=self.employee).exists())
        self.assertEqual(Notification.objects.count(), notifications)
        saved = self.post("follow-ups", data)
        self.assertEqual(saved["scheduled_for"], (timezone.localdate() + timedelta(days=10)).isoformat())
        self.assertEqual(Notification.objects.count(), notifications + 1)
        self.assertEqual(AuditLog.objects.filter(action="organization.developmentfollowup.created").count(), 1)


class DevelopmentManagementConcurrencyTests(MySQLConcurrencyFixtures):
    def test_competing_path_edits_with_one_revision_write_once(self):
        owner = self.create_user("path-owner", is_superuser=True)
        path = save_path(owner, title="Concurrent draft")
        self.addCleanup(
            models.QuerySet(LearningPath, using="default").filter(pk=path.pk)._raw_delete, "default",
        )
        token = path_version_token(path)
        barrier = Barrier(2, timeout=10)

        def edit(title):
            actor = get_user_model().objects.get(pk=owner.pk)
            client = APIClient()
            client.force_authenticate(actor)
            barrier.wait()
            return client.post(development_url("path-catalog-detail", path.pk), {
                "title": title, "version_token": token,
            }, format="json").status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.worker, lambda: edit("First draft"))
            second = pool.submit(self.worker, lambda: edit("Second draft"))
            self.assertCountEqual([first.result(timeout=30), second.result(timeout=30)], [200, 409])
        path.refresh_from_db()
        self.assertIn(path.title, ("First draft", "Second draft"))
        self.assertEqual(AuditLog.objects.filter(
            actor=owner, action="organization.learningpath.saved", entity_id=str(path.pk),
        ).count(), 2)

    def race_creates_after_validation(self, model, selected, url, payload):
        first = self.create_user("race-first", is_superuser=True)
        second = self.create_user("race-second", is_superuser=True)
        barrier = Barrier(2, timeout=10)
        full_clean = model.full_clean

        def synchronize(instance, *args, **kwargs):
            full_clean(instance, *args, **kwargs)
            if selected(instance) and kwargs.get("validate_unique", True):
                barrier.wait()

        def post(actor):
            client = APIClient()
            client.force_authenticate(actor)
            return client.post(url, payload, format="json")

        with patch.object(model, "full_clean", synchronize), ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(self.worker, lambda actor=actor: post(actor)) for actor in (first, second)]
            responses = [future.result(timeout=25) for future in pending]
        # These catalog POSTs use the established 200 success contract for
        # writes. The duplicate must still be a conflict with exactly one row.
        self.assertCountEqual([response.status_code for response in responses], [200, 409])
        loser = next(response for response in responses if response.status_code == 409)
        self.assertEqual(loser.data["error"]["code"], "conflict")

    def test_concurrent_duplicate_competency_uses_exact_mysql_unique_key(self):
        name = f"{self.marker} competency"
        queryset = models.QuerySet(Competency, using="default").filter(name=name)
        self.addCleanup(queryset._raw_delete, "default")
        self.race_creates_after_validation(
            Competency, lambda row: row.name == name, development_url("competency-config", "competencies"),
            {"name": name, "is_active": True},
        )
        self.assertEqual(queryset.count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            actor_id__in=self.users, action="organization.performance_configuration.saved",
        ).count(), 1)

    def test_concurrent_duplicate_rating_level_uses_compound_mysql_key(self):
        scale = RatingScale.objects.create(name=f"{self.marker} ratings")
        levels = models.QuerySet(RatingLevel, using="default").filter(scale=scale)
        self.addCleanup(models.QuerySet(RatingScale, using="default").filter(pk=scale.pk)._raw_delete, "default")
        self.addCleanup(levels._raw_delete, "default")
        self.race_creates_after_validation(
            RatingLevel, lambda row: row.scale_id == scale.pk, development_url("competency-config", "rating-levels"),
            {"scale_id": scale.pk, "value": 2, "label": "Developing"},
        )
        self.assertEqual(levels.count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            actor_id__in=self.users, action="organization.performance_configuration.saved",
        ).count(), 1)

    def test_concurrent_learning_path_successors_create_one_revision(self):
        owner = self.create_user("previous", is_superuser=True)
        predecessor = save_path(owner, title=f"{self.marker} previous")
        previous = models.QuerySet(LearningPath, using="default").filter(pk=predecessor.pk)
        successors = models.QuerySet(LearningPath, using="default").filter(previous_revision=predecessor)
        self.addCleanup(previous._raw_delete, "default")
        self.addCleanup(successors._raw_delete, "default")
        # The retired fixture has no steps because the race only exercises
        # uniqueness of the link to a previous revision.
        previous.update(status=LearningPath.Status.RETIRED)
        self.race_creates_after_validation(
            LearningPath, lambda row: row.previous_revision_id == predecessor.pk, development_url("path-catalog"),
            {"title": f"{self.marker} next", "previous_revision_id": predecessor.pk},
        )
        self.assertEqual(successors.count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            actor_id__in=self.users, action="organization.learningpath.saved",
        ).exclude(entity_id=str(predecessor.pk)).count(), 1)
