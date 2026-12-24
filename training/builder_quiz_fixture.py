"""Render the real website builder for database-free quiz authoring checks."""

import sys
from unittest.mock import patch

import django
from django.conf import settings

from config import isolated_test_defaults as defaults


def render_builder(language):
    from django.contrib.auth.models import AnonymousUser
    from django.template.loader import render_to_string
    from django.test import RequestFactory
    from django.utils.translation import override

    from training.builder_forms import (
        get_delivery_type_choices, get_lesson_content_type_choices, get_question_type_choices,
    )
    from training.builder_services import build_empty_builder_state
    from training.builder_views import _builder_template_context, _normalize_builder_state_for_ui

    state = build_empty_builder_state(include_question_bank=False)
    state["modules"][0].update(
        title="Existing module",
        quiz={"id": 1, "title": "Existing quiz", "is_required": True, "questions": []},
    )
    state["modules"].append({
        "client_key": "module-2", "title": "New module", "position": 2,
        "lessons": [], "quiz": None,
    })
    request = RequestFactory().get("/builder/")
    request.user = AnonymousUser()
    metadata = {
        "job_roles": [], "existing_categories": [],
        "delivery_types": get_delivery_type_choices(),
        "lesson_content_types": get_lesson_content_type_choices(),
        "question_types": get_question_type_choices(),
    }
    with override(language), patch("training.builder_views.get_builder_metadata", return_value=metadata):
        context = _builder_template_context(
            request, builder_state=_normalize_builder_state_for_ui(state),
            builder_mode="create", submit_url="/save/",
        )
        return render_to_string("training/course_builder.html", context, request=request)


if __name__ == "__main__":
    settings.configure(
        **{name: value for name, value in vars(defaults).items() if name.isupper()},
        SECRET_KEY="builder-quiz-fixture",
        SIMPLE_JWT=defaults.jwt_settings("builder-quiz-fixture"),
        DATABASES={"default": {"ENGINE": "django.db.backends.dummy"}},
    )
    django.setup()
    sys.stdout.buffer.write(render_builder(sys.argv[1]).encode("utf-8"))
