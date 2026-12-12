from datetime import timedelta
from unittest.mock import Mock, patch, sentinel
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from audit.models import AuditLog
from audit.services import AuditWriteError
from config.model_test_utils import CurriculumTestCase
from training.models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment, TrainingVersion
from training.physical_models import PhysicalSessionCreationReceipt

from . import physical_session_views as views
from .physical_session_serializers import ScheduleSession, SessionFields
from .physical_session_views import PhysicalSessionAPI


def session_url(suffix="", **kwargs):
    return reverse(f"api:v1:management-physical-sessions{suffix}", kwargs=kwargs or None)


class PhysicalSessionContractTests(SimpleTestCase):
    def test_routes_resolve_to_management_views(self):
        paths = {
            "": "", "-versions": "versions/", "-trainers": "trainers/", "-detail": "7/",
            "-status": "7/status/", "-participants": "7/participants/",
            "-eligible-assignments": "7/eligible-assignments/", "-attendance": "7/participants/12/attendance/",
        }
        for suffix, path in paths.items():
            with self.subTest(path=path):
                kwargs = {"pk": 7} if path.startswith("7/") else {}
                if suffix == "-attendance":
                    kwargs["participant_pk"] = 12
                url = session_url(suffix, **kwargs)
                self.assertEqual(url, f"/api/v1/management/physical-sessions/{path}")
                self.assertTrue(issubclass(resolve(url).func.cls, PhysicalSessionAPI))

    def test_edit_contract_rejects_repinning_and_dates_outside_mysql_range(self):
        data = {"trainer_id": 1, "scheduled_at": "2026-12-15T12:00:00+05:30", "location": "Workshop"}
        create = ScheduleSession(data={**data, "training_version_id": 7, "request_id": str(uuid4())})
        self.assertTrue(create.is_valid(), create.errors)
        self.assertIsNone(create.validated_data["ends_at"])
        update = SessionFields(data={**data, "training_version_id": 8, "ends_at": "0999-01-01T00:00:00Z"})
        self.assertFalse(update.is_valid())
        self.assertIn("non_field_errors", update.errors)
        invalid_date = SessionFields(data={**data, "ends_at": "0999-01-01T00:00:00Z"})
        self.assertFalse(invalid_date.is_valid())
        self.assertIn("ends_at", invalid_date.errors)

    def test_ineligible_trainer_returns_field_error_before_session_creation(self):
        url = session_url()
        request = APIRequestFactory().post(url, {
            "request_id": str(uuid4()), "training_version_id": 7, "trainer_id": 11,
            "scheduled_at": "2026-12-15T12:00:00Z", "location": "Workshop",
        }, format="json", HTTP_ACCEPT_LANGUAGE="en")
        actor = Mock(is_authenticated=True, is_active=True)
        actor.has_perm.side_effect = lambda permission: permission == views.MANAGE_PHYSICAL_SESSIONS
        force_authenticate(request, actor)

        # Run the real view and error handler with the storage and transaction boundaries isolated.
        with (
            patch("api.permissions.can_use_mobile", return_value=True),
            patch.object(views, "website_account_is_eligible", return_value=True),
            patch.object(views, "physical_session_version_queryset"),
            patch.object(views, "get_object_or_404", return_value=sentinel.version),
            patch.object(PhysicalSessionCreationReceipt.objects, "filter") as receipts,
            patch.object(views, "eligible_physical_trainers") as trainers,
            patch.object(views, "create_physical_session") as create_session,
            patch.object(PhysicalSessionAPI, "persist_session", PhysicalSessionAPI.persist_session.__wrapped__),
        ):
            receipts.return_value.first.return_value = None
            trainers.return_value.filter.return_value.exists.return_value = False
            response = resolve(url).func(request)

        trainers.assert_called_once_with(sentinel.version)
        trainers.return_value.filter.assert_called_once_with(pk=11)
        create_session.assert_not_called()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["fields"]["trainer_id"], [
            "Choose an active trainer authorized for this version.",
        ])


class PhysicalSessionAPITests(CurriculumTestCase):
    def setUp(self):
        self.client = APIClient()
        users = get_user_model().objects
        self.scheduler = users.create_user(username="session-scheduler")
        self.trainer = users.create_user(username="session-trainer")
        self.other_trainer = users.create_user(username="session-other-trainer")
        self.ineligible = users.create_user(username="session-ineligible")
        self.inactive = users.create_user(username="session-inactive", is_active=False)
        manage = Permission.objects.get(content_type__app_label="training", codename="manage_physical_sessions")
        attendance = Permission.objects.get(content_type__app_label="training", codename="record_physical_attendance")
        self.scheduler.user_permissions.add(manage)
        group = Group.objects.create(name="API attendance trainers")
        group.permissions.add(attendance)
        self.trainer.groups.add(group)
        self.other_trainer.user_permissions.add(attendance)
        self.inactive.user_permissions.add(attendance)
        self.physical = self.physical_version(2, published=True)
        self.other_version = self.physical_version(3, published=True)
        self.draft = self.physical_version(4, published=False)
        self.physical_assignment = self.assign(self.physical)
        self.other_assignment = self.assign(self.other_version)
        self.client.force_authenticate(user=self.scheduler)

    def physical_version(self, number, *, published, practical=False):
        version = TrainingVersion.objects.create(
            training=self.training, version_number=number, title=f"Hands-on safety {number}",
            created_by=self.user, delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            attendance_required=True, physical_delivery_notes="Bring the protective equipment.",
            practical_evaluation_criteria="Demonstrate the procedure." if practical else "",
            practical_maximum_marks=20 if practical else None,
            practical_passing_marks=12 if practical else None,
        )
        if published:
            version.status = TrainingVersion.Status.PUBLISHED
            version.published_at = self.now
            version.published_by = self.user
            version.save()
        return version

    def assign(self, version):
        return TrainingAssignment.objects.create(
            employee=self.employee, training_version=version, department_at_assignment=self.department,
            job_role_at_assignment=self.role, assigned_by=self.user, assigned_at=self.now,
        )

    def schedule_fields(self, **changes):
        return {"scheduled_at": self.now.isoformat(), "trainer_id": self.trainer.pk,
                "location": "Workshop", "remarks": "Use the side entrance.", **changes}

    def create(self, *, version=None, **changes):
        return self.client.post(session_url(), self.schedule_fields(
            training_version_id=(version or self.physical).pk, request_id=str(uuid4()), **changes,
        ), format="json")

    def test_eligible_versions_and_trainers_and_schedule_retry(self):
        options = self.client.get(session_url("-versions"))
        self.assertEqual({row["id"] for row in options.data["results"]}, {self.physical.pk, self.other_version.pk})
        trainers = self.client.get(session_url("-trainers"), {"training_version_id": self.physical.pk})
        self.assertEqual({row["id"] for row in trainers.data["results"]}, {self.trainer.pk, self.other_trainer.pk})
        for version in (self.version, self.draft):
            self.assertEqual(self.create(version=version).status_code, 404)
        for trainer in (self.ineligible, self.inactive):
            response = self.create(trainer_id=trainer.pk)
            self.assertEqual(response.status_code, 400, response.data)
        payload = self.schedule_fields(training_version_id=self.physical.pk, request_id=str(uuid4()))
        created = self.client.post(session_url(), payload, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        replay = self.client.post(session_url(), payload, format="json")
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data["id"], created.data["id"])
        self.assertEqual(replay.data["version"]["id"], self.physical.pk)
        self.assertEqual(self.client.post(session_url(), {**payload, "location": "Other"}, format="json").status_code, 409)
        self.assertEqual(PhysicalTrainingSession.objects.count(), 1)
        self.assertEqual(PhysicalSessionCreationReceipt.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="training.physical_session.created").count(), 1)

    def test_trainer_scope_and_manager_only_scheduling(self):
        other = self.create(trainer_id=self.other_trainer.pk)
        own = self.create()
        self.assertEqual((other.status_code, own.status_code), (201, 201))
        self.client.force_authenticate(user=self.trainer)
        visible = self.client.get(session_url()).data["results"]
        self.assertEqual([row["id"] for row in visible], [own.data["id"]])
        self.assertEqual(self.client.get(session_url("-participants", pk=other.data["id"])).status_code, 404)
        self.assertEqual(self.client.get(session_url("-versions")).status_code, 403)
        self.assertEqual(self.create().status_code, 403)
        self.client.force_authenticate(user=self.employee_user)
        self.assertEqual(self.client.get(session_url()).status_code, 403)

    def test_rescheduling_and_lifecycle_preserve_pinned_version_and_history(self):
        future = (timezone.now() + timedelta(days=2)).isoformat()
        response = self.create(scheduled_at=future)
        self.assertEqual(response.status_code, 201, response.data)
        session_id = response.data["id"]
        detail = session_url("-detail", pk=session_id)
        transition = session_url("-status", pk=session_id)
        for invalid_status in ("COMPLETED", "SCHEDULED"):
            self.assertEqual(self.client.post(transition, {"status": invalid_status}, format="json").status_code, 400)
        self.assertEqual(self.client.put(detail, self.schedule_fields(training_version_id=self.other_version.pk),
                                         format="json").status_code, 400)
        updated = self.client.put(detail, self.schedule_fields(scheduled_at=future, location="Other workshop"), format="json")
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["location"], "Other workshop")
        self.assertEqual(updated.data["version"]["id"], self.physical.pk)
        for _ in range(2):
            self.assertEqual(self.client.post(transition, {"status": "CANCELLED"}, format="json").status_code, 200)
        self.assertEqual(AuditLog.objects.filter(action="training.physical_session.status_changed").count(), 1)
        self.assertEqual(self.client.put(detail, self.schedule_fields(), format="json").status_code, 400)
        self.assertEqual(self.client.get(session_url()).data["results"], [])
        history = self.client.get(session_url(), {"period": "history"}).data["results"]
        self.assertEqual([(item["id"], item["status"]) for item in history], [(session_id, "CANCELLED")])

    def test_roster_and_attendance_guard_scope_allow_retry_and_service_completion(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        session_id = response.data["id"]
        roster = session_url("-participants", pk=session_id)
        candidates = self.client.get(session_url("-eligible-assignments", pk=session_id)).data["results"]
        self.assertEqual([row["id"] for row in candidates], [self.physical_assignment.pk])
        self.assertEqual(self.client.post(roster, {"assignment_id": self.other_assignment.pk}, format="json").status_code, 404)
        for _ in range(2):
            added = self.client.post(roster, {"assignment_id": self.physical_assignment.pk}, format="json")
            self.assertEqual(added.status_code, 200, added.data)
        self.assertEqual(PhysicalTrainingParticipant.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="training.physical_participant.added").count(), 1)
        participant_id = added.data["id"]
        attendance = session_url("-attendance", pk=session_id, participant_pk=participant_id)
        self.assertEqual(self.client.post(attendance, {"attendance": "PRESENT"}, format="json").status_code, 403)
        other = self.create(version=self.other_version)
        self.assertEqual(other.status_code, 201, other.data)
        self.client.force_authenticate(user=self.trainer)
        self.assertEqual(self.client.post(session_url("-attendance", pk=other.data["id"], participant_pk=participant_id),
                                          {"attendance": "PRESENT"}, format="json").status_code, 404)
        self.assertEqual(self.client.post(attendance, {"attendance": "NOT_RECORDED"}, format="json").status_code, 400)
        scoped = self.client.get(roster).data["results"]
        self.assertEqual([(row["id"], row["assignment_id"]) for row in scoped], [(participant_id, self.physical_assignment.pk)])
        self.assertTrue(scoped[0]["can_record_attendance"])
        for mark in ("ABSENT", "ABSENT", "PRESENT"):
            saved = self.client.post(attendance, {"attendance": mark}, format="json")
            self.assertEqual(saved.status_code, 200, saved.data)
            self.assertEqual(saved.data["attendance"], mark)
        self.assertEqual(AuditLog.objects.filter(action="training.physical_attendance.recorded").count(), 2)
        self.physical_assignment.refresh_from_db()
        self.assertEqual(self.physical_assignment.training_version_id, self.physical.pk)
        self.assertEqual(self.physical_assignment.status, TrainingAssignment.Status.COMPLETED)
        self.assertEqual(self.client.post(attendance, {"attendance": "ABSENT"}, format="json").status_code, 400)
        self.client.force_authenticate(user=self.scheduler)
        status = session_url("-status", pk=session_id)
        self.assertEqual(self.client.post(status, {"status": "CANCELLED"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(status, {"status": "COMPLETED"}, format="json").status_code, 200)

    def test_schedule_transaction_rolls_back_its_session_audit_and_receipt(self):
        with patch.object(PhysicalSessionCreationReceipt.objects, "get_or_create", side_effect=AuditWriteError("test")):
            with self.assertRaises(AuditWriteError):
                self.create()
        self.assertFalse(PhysicalTrainingSession.objects.exists())
        self.assertFalse(PhysicalSessionCreationReceipt.objects.exists())
        self.assertFalse(AuditLog.objects.filter(action="training.physical_session.created").exists())

    def test_attendance_cannot_substitute_for_required_practical_evaluation(self):
        version = self.physical_version(5, published=True, practical=True)
        assignment = self.assign(version)
        self.assertEqual(self.create(version=version).status_code, 400)
        self.trainer.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="record_practical_evaluation",
        ))
        created = self.create(version=version)
        self.assertEqual(created.status_code, 201, created.data)
        session_id = created.data["id"]
        added = self.client.post(session_url("-participants", pk=session_id), {"assignment_id": assignment.pk},
                                 format="json")
        self.assertEqual(added.status_code, 200, added.data)
        self.client.force_authenticate(user=self.trainer)
        saved = self.client.post(session_url("-attendance", pk=session_id, participant_pk=added.data["id"]),
                                 {"attendance": "PRESENT"}, format="json")
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertTrue(saved.data["can_evaluate_practical"])
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, TrainingAssignment.Status.IN_PROGRESS)
        detail = self.client.get(session_url("-detail", pk=session_id))
        self.assertEqual((detail.data["attendance_outstanding"], detail.data["practical_outstanding"]), (0, 1))
