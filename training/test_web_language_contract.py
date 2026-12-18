from ast import literal_eval
from contextlib import nullcontext
import gettext as py_gettext
import pathlib
import re
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils.translation import gettext, ngettext, override
from rest_framework.exceptions import ValidationError as APIValidationError

from accounts.system_admin_services import _link_employee, create_system_user
from api.exceptions import custom_exception_handler
from api.v1.assignment_report_serializers import AssignmentReportQuerySerializer, AssignmentReportSerializer
from api.v1.development_views import DevelopmentConflict
from api.v1.employee_login_views import EmployeeLoginAPI
from training.models import Training, TrainingAssignment, TrainingVersion
from training.templatetags.training_i18n import LITERAL_TRANSLATE_MESSAGES, training_text


class WebsiteLanguageTests(SimpleTestCase):
    def test_training_status_labels_localize_without_changing_status_values(self):
        statuses = (
            (TrainingVersion, (("DRAFT", "Draft", "मसौदा"), ("PUBLISHED", "Published", "प्रकाशित"),
                               ("RETIRED", "Retired", "सेवानिवृत्त"))),
            (TrainingAssignment, (("ASSIGNED", "Assigned", "आवंटित"), ("IN_PROGRESS", "In progress", "प्रगति पर"),
                                  ("COMPLETED", "Completed", "पूरा"), ("CANCELLED", "Cancelled", "रद्द"))),
        )
        training = Training(pk=1, catalog_title="Machine safety")
        for language, label_index in (("en", 1), ("hi", 2), ("en", 1)):
            with override(language):
                for model, choices in statuses:
                    self.assertEqual(model.Status.values, [choice[0] for choice in choices])
                    for choice in choices:
                        status, label = choice[0], choice[label_index]
                        with self.subTest(language=language, model=model.__name__, status=status):
                            record = model(status=status, pk=1)
                            self.assertEqual(record.get_status_display(), label)
                            self.assertEqual(str(record.status), status)
                            self.assertEqual(str(dict(model.Status.choices)[status]), label)
                            if model is TrainingVersion:
                                record.training = training
                                record.version_number = 1
                                record._prefetched_objects_cache = {"modules": []}
                                html = render_to_string("training/version_detail.html", {"version": record})
                                self.assertIn(f'status-{status.lower()}">{gettext("Status")}: {label}</span>', html)
                            else:
                                record.training_version = TrainingVersion(pk=1, training=training, version_number=1)
                                html = render_to_string("training/assignment_list.html", {
                                    "assignments": [record], "personal_assignments": True,
                                })
                                self.assertIn(f'status-{status.lower()}">{label}</span>', html)
                                query = AssignmentReportQuerySerializer(data={"status": status})
                                self.assertTrue(query.is_valid(), query.errors)
                                self.assertEqual(query.validated_data["status"], status)
                                fields = AssignmentReportSerializer().fields
                                self.assertEqual(fields["status"].to_representation(record.status), status)
                                self.assertEqual(fields["status_display"].to_representation(record.get_status_display()), label)

    def test_hindi_preference_control_preserves_return_path(self):
        request = RequestFactory().get("/assignments/7/", {"lesson": 3})
        with override("hi"):
            html = render_to_string("components/language_control.html", {"request": request})
        self.assertIn(reverse("accounts:language"), html)
        self.assertIn('name="next" value="/assignments/7/?lesson=3"', html)
        self.assertIn('value="hi" selected', html)
        self.assertIn("भाषा", html)

    def test_learner_content_tag_never_emits_private_grading_text(self):
        approved = {"lesson.7.title": "Approved title", "question.8.evaluation_criteria": "Private translated rubric"}
        self.assertEqual(training_text(approved, "lesson", 7, "title", "Original title"), "Approved title")
        self.assertEqual(training_text(None, "lesson", 7, "title", "Original title"), "Original title")
        self.assertEqual(training_text(approved, "question", 8, "evaluation_criteria", "Private source rubric"), "")

    def test_selected_lesson_uses_the_approved_module_title_in_both_locations(self):
        module = {"pk": 4, "title": "Original module"}
        lesson = {
            "pk": 7, "module_id": 4, "module": module, "position": 1, "title": "Original lesson",
            "content_type": "VIDEO", "video_file": "synthetic.mp4", "video_duration_seconds": 12,
        }
        with override("hi"):
            html = render_to_string("training/assignment_detail.html", {
                "assignment": {"pk": 3, "training_version": {"uses_digital_delivery": True}},
                "learning_translation": {"module.4.title": "Approved module", "lesson.7.title": "Approved lesson"},
                "can_learn": True,
                "can_record_progress": True,
                "module_items": [{"module": module, "lessons": [{"lesson": lesson}]}],
                "selected_lesson": lesson,
                "selected_progress": {},
            })

        self.assertEqual(html.count("Approved module"), 3)
        self.assertNotIn("Original module", html)
        self.assertIn(reverse("training:video-session-start", args=[3, 7]), html)

    def test_certificate_claim_action_is_offered_only_when_ready(self):
        claim_url = reverse("certifications:certificate-claim", args=[3])
        with override("en"):
            for status in ("pending_configuration", "ready"):
                with self.subTest(status=status):
                    html = render_to_string("training/assignment_detail.html", {
                        "assignment": {"pk": 3, "training_version": {}},
                        "certificate_availability": {"status": status},
                    })
                    if status == "ready":
                        self.assertIn(f'action="{claim_url}"', html)
                    else:
                        self.assertNotIn(claim_url, html)
                        self.assertIn("waiting for an authorized signature", html)

    def test_percent_strings_translate_in_standalone_templates_under_hindi(self):
        from django.utils import timezone as dj_timezone

        with override("hi"):
            summary_html = render_to_string(
                "reports/components/assignment_summary.html",
                {"metrics": {"total": 1, "completion_percent": 50, "assigned": 0, "in_progress": 0, "completed": 1, "overdue": 0}},
            )
            dept_html = render_to_string(
                "reports/components/department_summary_table.html",
                {
                    "department_summaries": [{
                        "department_name": "Operations",
                        "department_code": "OPS",
                        "is_active": True,
                        "active_employee_count": 1,
                        "total": 1,
                        "assigned": 0,
                        "in_progress": 0,
                        "completed": 1,
                        "cancelled": 0,
                        "overdue": 0,
                        "completion_percent": 100,
                    }],
                    "can_export_summary": False,
                },
            )
            overview_html = render_to_string(
                "assessments/learner_overview.html",
                {
                    "assignment": {"pk": 1, "training_version": {"training": {"catalog_title": "Safety"}}},
                    "assessment": {"pk": 1, "get_kind_display": "Final assessment", "is_revised_final": True, "attempt_limit": 3, "time_limit_minutes": 10},
                    "assessment_heading": "Exam",
                    "attempts": [],
                    "attempts_remaining": 3,
                    "passed": False,
                    "pending": False,
                    "ongoing": False,
                    "can_start": False,
                },
            )
            result_html = render_to_string(
                "assessments/exam_result.html",
                {
                    "attempt": {
                        "pk": 1,
                        "assignment_id": 1,
                        "assessment_id": 1,
                        "attempt_number": 1,
                        "status": "SUBMITTED",
                        "passed": True,
                        "score_points": "10.00",
                        "maximum_points": "10.00",
                        "submitted_at": dj_timezone.now(),
                    },
                    "exam_heading": "Exam",
                },
            )

        self.assertIn("<dt>पूर्णता (%)</dt>", summary_html)
        self.assertNotIn("Completion (%)", summary_html)
        self.assertIn('<th scope="col">पूर्णता (%)</th>', dept_html)
        self.assertNotIn("Completion (%)", dept_html)
        self.assertIn("वस्तुनिष्ठ प्रश्नों में 100% शुद्धता", overview_html)
        self.assertIn("वस्तुनिष्ठ प्रश्नों में 100% शुद्धता और वर्णनात्मक प्रश्नों में आवश्यक अंक", result_html)
        self.assertIn("Completion (%)", LITERAL_TRANSLATE_MESSAGES)
        with patch("training.templatetags.training_i18n.gettext", return_value="<script>unsafe & 100%</script>"):
            escaped = Template("{% load training_i18n %}{% literal_translate 'Completion (%)' %}").render(Context({}))
        self.assertEqual(escaped, "&lt;script&gt;unsafe &amp; 100%&lt;/script&gt;")

    def test_hindi_catalogs_compile_and_preserve_placeholders(self):
        base = pathlib.Path(settings.BASE_DIR)
        placeholder = re.compile(r"%\([A-Za-z0-9_]+\)[#0\- +]*[0-9.*]*[diouxXeEfFgGcrs]|%%|__[a-z]+__")
        for directory in ("locale", "organization/locale", "training/locale"):
            po_path = base / directory / "hi/LC_MESSAGES/django.po"
            with po_path.with_suffix(".mo").open("rb") as compiled:
                catalog = py_gettext.GNUTranslations(compiled)
            raw = po_path.read_text(encoding="utf-8")
            self.assertNotRegex(raw, r"(?m)^#,.*\bfuzzy\b")
            checked = set()
            for block in raw.split("\n\n"):
                fields = {}
                for line in block.splitlines():
                    if line.startswith('"'):
                        fields[field] += literal_eval(line)
                    elif line.startswith(("msgctxt ", "msgid ", "msgid_plural ", "msgstr ", "msgstr[")):
                        field, value = line.split(" ", 1)
                        fields[field] = literal_eval(value)
                if not fields.get("msgid"):
                    continue
                key = fields["msgid"]
                if "msgctxt" in fields:
                    key = fields["msgctxt"] + "\x04" + key
                if "msgid_plural" in fields:
                    forms = [(key, 0), (key, 1)]
                    sources = [fields["msgid"], fields["msgid_plural"]]
                    translations = [fields["msgstr[0]"], fields["msgstr[1]"]]
                else:
                    forms = [key]
                    sources = [fields["msgid"]]
                    translations = [fields["msgstr"]]
                for form, source, translated in zip(forms, sources, translations, strict=True):
                    self.assertTrue(translated, f"Empty translation for {form!r} in {po_path}")
                    self.assertCountEqual(placeholder.findall(source), placeholder.findall(translated), form)
                    self.assertEqual(catalog._catalog.get(form), translated, f"Stale compiled entry {form!r} in {po_path}")
                    self.assertNotIn(form, checked, f"Duplicate entry {form!r} in {po_path}")
                    checked.add(form)
            self.assertEqual(set(catalog._catalog) - {""}, checked)

    def test_newly_localized_templates_and_backend_messages_render_in_hindi(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        with override("hi"):
            denied_html = render_to_string("403.html", {"request": request})
            appearance_html = render_to_string("components/appearance_control.html", {"request": request})
            self.assertNotIn("Access denied", denied_html)
            self.assertIn(gettext("Access denied"), denied_html)
            self.assertNotIn("Permission denied", denied_html)
            self.assertIn("दिखावट", appearance_html)
            self.assertIn("डार्क मोड", appearance_html)
            self.assertIn('data-label-settings="दिखावट की सेटिंग: __mode__"', appearance_html)
            self.assertEqual(
                gettext("This account is already linked to an Employee. Reload the account."),
                "यह खाता पहले से एक कर्मचारी से जुड़ा है। खाता पुनः लोड करें।",
            )
            self.assertEqual(
                gettext("Select the business Groups to retain. An empty selection removes these business memberships only. Other memberships and direct permissions are preserved."),
                "रखने के लिए व्यावसायिक समूह चुनें। खाली चयन केवल इन व्यावसायिक सदस्यताओं को हटाता है। अन्य सदस्यताएँ और प्रत्यक्ष अनुमतियाँ सुरक्षित रहती हैं।",
            )
            self.assertEqual(
                ngettext("%(count)s module", "%(count)s modules", 2) % {"count": 2},
                "2 मॉड्यूल",
            )
            self.assertEqual(
                ngettext("%(count)s attempt", "%(count)s attempts", 1) % {"count": 1},
                "1 प्रयास",
            )

    def test_employee_login_conflict_status_is_independent_of_message_language(self):
        employee = SimpleNamespace(user_id=None)
        cases = {
            "en": "This account is already linked to an Employee. Existing links cannot be replaced.",
            "hi": "यह खाता पहले से एक कर्मचारी से जुड़ा है। मौजूदा लिंक बदले नहीं जा सकते।",
        }
        for language, message in cases.items():
            with self.subTest(language=language):
                view = EmployeeLoginAPI()
                view.language = language
                with patch("accounts.system_admin_services.Employee.objects.filter") as filter_employee:
                    filter_employee.return_value.exists.return_value = True
                    with self.assertRaises(DevelopmentConflict) as conflict:
                        view.link_operation(lambda: _link_employee(None, SimpleNamespace(pk=1), employee))
                response = custom_exception_handler(conflict.exception, {})
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.data["error"]["code"], "conflict")
                self.assertEqual(response.data["error"]["message"], message)

        def non_conflicting_validation():
            raise ValidationError({"employee": "Choose an eligible employee."})

        with override("hi"):
            with self.assertRaises(APIValidationError) as invalid:
                view.link_operation(non_conflicting_validation)
            response = custom_exception_handler(invalid.exception, {})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["code"], "validation_error")
        self.assertEqual(response.data["error"]["message"], "अमान्य इनपुट।")
        self.assertIn("employee", response.data["error"]["fields"])

    def test_duplicate_username_race_keeps_localized_field_validation(self):
        actor = SimpleNamespace(pk=1)
        values = {"username": "duplicate", "first_name": "", "last_name": "", "email": "", "groups": []}
        with (
            override("hi"),
            patch("accounts.system_admin_services.transaction.atomic", return_value=nullcontext()),
            patch("accounts.system_admin_services._lock_users", return_value=(actor, None)),
            patch("accounts.system_admin_services._approved_group_ids", return_value=[]),
            patch("accounts.system_admin_services.get_user_model") as get_user_model,
        ):
            model = get_user_model.return_value
            model.return_value.save.side_effect = IntegrityError(1062, "Duplicate entry")
            model.objects.filter.return_value.exists.return_value = True
            with self.assertRaises(ValidationError) as invalid:
                create_system_user(actor, values)
            message = gettext("A user with that username already exists.")
        self.assertNotEqual(message, "A user with that username already exists.")
        self.assertEqual(invalid.exception.message_dict, {"username": [message]})
