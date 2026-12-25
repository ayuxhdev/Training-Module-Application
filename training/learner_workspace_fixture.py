"""Render the real learner workspace template for offline Chromium QA."""

import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import django
from django.conf import settings

from config import isolated_test_defaults


def _build_lesson(pk, module, position, title, content_type="VIDEO", is_required=True):
    return SimpleNamespace(
        pk=pk,
        module=module,
        module_id=module.pk,
        position=position,
        title=title,
        body="Inspect guards, sensors, and emergency stop buttons before starting the machine.",
        content_type=content_type,
        get_content_type_display="Video" if content_type == "VIDEO" else "Text",
        is_required=is_required,
        minimum_watch_percent=95,
        playback_duration_seconds=180,
        video_file="synthetic.mp4" if content_type == "VIDEO" else None,
    )


def _build_assessment(pk, kind, title, module_id=None, is_required=True):
    return SimpleNamespace(
        pk=pk,
        kind=kind,
        get_kind_display="Module quiz" if kind == "QUIZ" else "Final assessment",
        title=title,
        module_id=module_id,
        is_required=is_required,
        is_revised_final=False,
    )


def render_workspace(language, theme):
    from django.contrib.auth.models import AnonymousUser
    from django.template.loader import render_to_string
    from django.test import RequestFactory
    from django.utils.translation import override

    factory = RequestFactory()
    request = factory.get("/assignments/42/?lesson=102")
    request.user = AnonymousUser()

    with override(language):
        title = (
            "इंजेक्शन मोल्डिंग मशीन सुरक्षा"
            if language == "hi"
            else "Injection Moulding Machine Safety"
        )
        training = SimpleNamespace(catalog_title=title)
        version = SimpleNamespace(
            pk=5,
            training=training,
            title=f"{title} v2",
            version_number=2,
            status="PUBLISHED",
            uses_digital_delivery=True,
            uses_physical_delivery=False,
            feedback_questions=SimpleNamespace(exists=lambda: False),
        )
        assignment = SimpleNamespace(
            pk=42,
            status="IN_PROGRESS",
            get_status_display="प्रगति पर" if language == "hi" else "In progress",
            is_overdue=False,
            training_version=version,
            due_at=datetime(2027, 1, 15, 17, 0, tzinfo=timezone.utc),
            assigned_at=datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc),
            started_at=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc),
            completed_at=None,
            assigned_by=None,
            get_source_display="Manual assignment",
            employee=SimpleNamespace(user=None, is_active=True, display_name="Asha Patel"),
            department_at_assignment=SimpleNamespace(name="Production"),
            job_role_at_assignment=SimpleNamespace(name="Operator"),
            certificate=None,
        )

        mod_titles = [
            "Pre-start inspection",
            "Machine controls & guards",
            "Safe moulding cycle",
            "Material handling & purging",
            "Quality & defect checks",
            "Lockout-tagout procedure",
            "Emergency shutdown",
            "Housekeeping & handover",
        ]
        if language == "hi":
            mod_titles = [
                "प्रारंभ-पूर्व निरीक्षण",
                "मशीन नियंत्रण और गार्ड",
                "सुरक्षित मोल्डिंग चक्र",
                "सामग्री संचालन और पर्जिंग",
                "गुणवत्ता और दोष जाँच",
                "लॉकआउट-टैगआउट प्रक्रिया",
                "आपातकालीन बंद करना",
                "सफ़ाई और हैंडओवर",
            ]

        completed_time = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        module_items = []
        selected_lesson = None
        previous_lesson = None
        current_module_quiz = None
        for idx, mod_title in enumerate(mod_titles, start=1):
            mod = SimpleNamespace(pk=idx, position=idx, title=mod_title)
            locked_mod = idx >= 3
            reason = "Pass the required quizzes in earlier modules." if locked_mod else None
            lessons = []
            completed_count = 0
            for l_pos in range(1, 5):
                l_pk = idx * 100 + l_pos
                is_req = l_pos != 4
                l_title = (
                    f"पाठ {l_pos}: {mod_title}"
                    if language == "hi"
                    else f"Lesson {l_pos}: {mod_title}"
                )
                lesson = _build_lesson(
                    l_pk,
                    mod,
                    l_pos,
                    l_title,
                    content_type="TEXT" if l_pos == 3 else "VIDEO",
                    is_required=is_req,
                )
                is_done = idx == 1 and l_pos == 1
                if is_done:
                    completed_count += 1
                if idx == 1 and l_pos == 2:
                    selected_lesson = lesson
                if idx == 1 and l_pos == 1:
                    previous_lesson = lesson
                lessons.append({
                    "lesson": lesson,
                    "progress": SimpleNamespace(
                        completed_at=completed_time if is_done else None,
                        last_position_seconds=90 if is_done else 42,
                        progress_percent=100 if is_done else 23.3,
                        display_percent=100 if is_done else 23,
                    ),
                    "blocking_reason": reason,
                })
            quiz = _build_assessment(
                idx * 1000,
                "QUIZ",
                f"क्विज़: {mod_title}" if language == "hi" else f"Quiz: {mod_title}",
                module_id=idx,
                is_required=(idx % 2 == 1),
            )
            quiz_entry = {
                "assessment": quiz,
                "blocking_reason": "Complete required lessons first." if idx >= 2 else None,
                "passed": False,
                "in_progress": idx == 1,
                "pending_review": False,
            }
            if idx == 1:
                current_module_quiz = quiz_entry
            module_items.append({
                "module": mod,
                "lessons": lessons,
                "quizzes": [quiz_entry],
                "completed_count": completed_count,
                "total_count": len(lessons),
                "blocking_reason": reason,
            })

        final_exam = _build_assessment(
            9001,
            "FINAL",
            "अंतिम सुरक्षा परीक्षा" if language == "hi" else "Final Safety Assessment",
            module_id=None,
            is_required=True,
        )
        final_items = [{
            "assessment": final_exam,
            "blocking_reason": "Pass the required quizzes in earlier modules.",
            "passed": False,
            "in_progress": False,
            "pending_review": False,
        }]

        selected_progress = SimpleNamespace(
            completed_at=None,
            last_position_seconds=42,
            progress_percent=23.3,
            display_percent=23,
        )
        html = render_to_string(
            "training/assignment_detail.html",
            {
                "request": request,
                "user": SimpleNamespace(
                    is_authenticated=True,
                    is_active=True,
                    get_username="asha.patel",
                ),
                "shell_has_active_employee": True,
                "assignment": assignment,
                "can_learn": True,
                "can_record_progress": True,
                "can_replay_video": False,
                "module_items": module_items,
                "selected_lesson": selected_lesson,
                "selected_progress": selected_progress,
                "previous_lesson": previous_lesson,
                "next_lesson": module_items[0]["lessons"][2]["lesson"],
                "current_module_quiz": current_module_quiz,
                "next_module_lesson": None,
                "next_final_assessment": None,
                "final_assessments": final_items,
                "completed_lessons_count": 1,
                "total_lessons_count": 32,
            },
            request=request,
        )
        # Ensure data-theme matches the test matrix regardless of client script storage.
        return html.replace("<html ", f'<html data-theme="{theme}" ', 1)


if __name__ == "__main__":
    settings.configure(
        **{name: value for name, value in vars(isolated_test_defaults).items() if name.isupper()},
        SECRET_KEY="learner-workspace-fixture",
        DATABASES={"default": {"ENGINE": "django.db.backends.dummy"}},
    )
    django.setup()
    sys.stdout.buffer.write(render_workspace(sys.argv[1], sys.argv[2]).encode("utf-8"))
