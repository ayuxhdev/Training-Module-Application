from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .localization import (
    APPROVE_TRANSLATION, AUTHOR_TRANSLATION, review_translation, save_translation, translation_source,
)
from .localization_models import TrainingVersionTranslation
from .models import TrainingVersion


class TranslationForm(forms.Form):
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    source_digest = forms.RegexField(regex=r"^[a-f0-9]{64}$", widget=forms.HiddenInput)

    def __init__(self, *args, rows, translation, digest, editing, **kwargs):
        content = translation.content if translation else {}
        super().__init__(*args, initial={
            **content, "revision": translation.revision if translation else 0, "source_digest": digest,
        }, **kwargs)
        for row in rows:
            self.fields[row.key] = forms.CharField(
                required=False, label=row.label, max_length=row.maximum_length, disabled=not editing,
                widget=forms.TextInput if row.maximum_length <= 200 else forms.Textarea(attrs={"rows": 3}),
            )


def _edit_view(request, version, *, bound=None, error=None, status=200):
    rows, digest = translation_source(version)
    translation = TrainingVersionTranslation.objects.filter(training_version=version).first()
    is_draft = version.status == TrainingVersion.Status.DRAFT
    can_edit = is_draft and request.user.has_perm(AUTHOR_TRANSLATION)
    form = bound if bound is not None and all(row.key in bound.fields for row in rows) else TranslationForm(
        rows=rows, translation=translation, digest=digest, editing=can_edit,
    )
    return render(request, "training/translation_edit.html", {
        "form": form, "version": version, "translation": translation, "translation_error": error,
        "can_edit": can_edit, "can_approve": is_draft and request.user.has_perm(APPROVE_TRANSLATION),
        "approval_stale": bool(translation and translation.source_digest != digest),
        "rows": [{"label": row.label, "source": row.source, "field": form[row.key]} for row in rows],
    }, status=status)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def edit_translation(request, version_pk):
    if not (request.user.has_perm(AUTHOR_TRANSLATION) or request.user.has_perm(APPROVE_TRANSLATION)):
        raise PermissionDenied
    version = get_object_or_404(TrainingVersion, pk=version_pk)
    if request.method == "GET":
        return _edit_view(request, version)
    if not request.user.has_perm(AUTHOR_TRANSLATION):
        raise PermissionDenied
    if version.status != TrainingVersion.Status.DRAFT:
        return _edit_view(request, version, error=_("Published translations are locked. Work from a new draft."), status=409)
    rows, digest = translation_source(version)
    translation = TrainingVersionTranslation.objects.filter(training_version=version).first()
    form = TranslationForm(request.POST, rows=rows, translation=translation, digest=digest, editing=True)
    if form.is_valid():
        try:
            save_translation(
                request.user, version_pk, content={row.key: form.cleaned_data[row.key] for row in rows},
                expected_revision=form.cleaned_data["revision"], expected_source_digest=form.cleaned_data["source_digest"],
            )
        except ValidationError as exc:
            return _edit_view(request, version, bound=form, error=" ".join(exc.messages), status=409)
        messages.success(request, _("Hindi translation saved."))
        return redirect("training:translation-edit", version_pk=version_pk)
    return _edit_view(request, version, bound=form, status=400)


@login_required
@never_cache
@require_POST
def approve_translation(request, version_pk):
    if not request.user.has_perm(APPROVE_TRANSLATION):
        raise PermissionDenied
    form = forms.Form(request.POST)
    form.fields["revision"] = forms.IntegerField(min_value=1, max_value=2_147_483_647)
    version = get_object_or_404(TrainingVersion, pk=version_pk)
    if not form.is_valid():
        return _edit_view(request, version, error=_("Reload the current translation before approving."), status=400)
    try:
        review_translation(request.user, version_pk, expected_revision=form.cleaned_data["revision"])
    except ValidationError as exc:
        return _edit_view(request, version, error=" ".join(exc.messages), status=409)
    messages.success(request, _("Hindi translation approved."))
    return redirect("training:translation-edit", version_pk=version_pk)
