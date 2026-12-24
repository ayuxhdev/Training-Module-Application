from decimal import Decimal

from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils.translation import gettext as _, gettext_lazy

from training.models import Module

from .models import Assessment, AssessmentQuestion, Question, QuestionOption, QuestionRevision


class QuestionForm(forms.ModelForm):
    class Meta:
        model = Question
        fields = ["code", "topic", "is_active"]


class QuestionRevisionForm(forms.ModelForm):
    class Meta:
        model = QuestionRevision
        fields = ["question_type", "prompt", "explanation"]


class QuestionOptionForm(forms.ModelForm):
    class Meta:
        model = QuestionOption
        fields = ["text", "position", "is_correct"]


class QuestionOptionInlineFormSet(BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            allow_options = self.instance.question_type not in (
                QuestionRevision.QuestionType.BEHAVIORAL, QuestionRevision.QuestionType.DESCRIPTIVE,
            )
            self.extra = max(0, 2 - self.initial_form_count()) if allow_options else 0
            position = max((form.initial.get("position", 0) for form in self.initial_forms), default=0)
            for form in self.extra_forms:
                position += 1
                form.initial["position"] = position

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        choices = [form.cleaned_data for form in self.forms
                   if form.cleaned_data and not form.cleaned_data.get("DELETE")]
        question_type = self.instance.question_type
        if question_type in (QuestionRevision.QuestionType.BEHAVIORAL, QuestionRevision.QuestionType.DESCRIPTIVE):
            if choices:
                raise forms.ValidationError(_("Remove answer options before saving a written question."))
            return
        if question_type == QuestionRevision.QuestionType.MULTIPLE_CHOICE:
            return  # An incomplete draft can be edited, but freezing validates the whole option set.
        if len(choices) < 2:
            raise forms.ValidationError(_("Provide at least two answer options."))
        if sum(bool(choice.get("is_correct")) for choice in choices) != 1:
            raise forms.ValidationError(_("Select exactly one correct answer."))
        if self.instance.question_type == QuestionRevision.QuestionType.TRUE_FALSE and (
            len(choices) != 2 or {choice["text"].strip().lower() for choice in choices} != {"true", "false"}
        ):
            raise forms.ValidationError(_('True/False questions require exactly the "True" and "False" options.'))


QuestionOptionFormSet = inlineformset_factory(
    QuestionRevision,
    QuestionOption,
    form=QuestionOptionForm,
    formset=QuestionOptionInlineFormSet,
    extra=2,
    can_delete=True,
)


# API draft edits can be incomplete. Freezing still validates the persisted answer set.
DraftQuestionOptionFormSet = inlineformset_factory(
    QuestionRevision, QuestionOption, form=QuestionOptionForm, extra=0, can_delete=True,
)


class AssessmentForm(forms.ModelForm):
    class Meta:
        model = Assessment
        fields = [
            "kind", "module", "title", "sequence", "pass_percentage",
            "max_attempts", "time_limit_minutes", "is_required",
            "shuffle_questions", "shuffle_options",
        ]

    def __init__(self, *args, training_version, **kwargs):
        super().__init__(*args, **kwargs)
        self.training_version = training_version
        self.fields["module"].queryset = Module.objects.filter(training_version=training_version)
        self.fields["module"].required = False
        if self.instance._state.adding:
            self.initial["is_required"] = False
        self.fields["is_required"].label = gettext_lazy("Required")
        self.fields["is_required"].help_text = gettext_lazy(
            "Required module quizzes must be passed before the next module or final assessment."
        )
        self.fields["time_limit_minutes"].help_text = "Final assessments need a duration before publication."
        self.fields["pass_percentage"].help_text = "New final assessments require 100% objective accuracy."
        self.fields["shuffle_questions"].help_text = "Enabled automatically for final assessments."
        self.fields["shuffle_options"].help_text = "Enabled automatically for final assessments."

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        if kind == Assessment.Kind.QUIZ:
            if cleaned.get("module") is None:
                self.add_error("module", "A lesson quiz must belong to a module.")
        if kind == Assessment.Kind.FINAL:
            cleaned["module"] = None
            cleaned["sequence"] = 1
            cleaned["is_required"] = True
            cleaned["pass_percentage"] = Decimal("100.00")
            cleaned["shuffle_questions"] = cleaned["shuffle_options"] = True
            if cleaned.get("max_attempts") and cleaned["max_attempts"] > 3:
                self.add_error("max_attempts", "Final assessments allow at most three attempts.")
        if kind and cleaned.get("sequence") is not None:
            conflict = Assessment.objects.filter(
                training_version=self.training_version,
                kind=kind,
                sequence=cleaned["sequence"],
            ).exclude(pk=self.instance.pk)
            if conflict.exists():
                self.add_error("sequence", "This sequence is already used for this assessment kind in this version.")
        return cleaned


def format_question_revision_label(revision):
    prompt_clean = " ".join(revision.prompt.split())
    prompt_excerpt = (prompt_clean[:65] + "…") if len(prompt_clean) > 65 else prompt_clean
    topic_str = f" [{revision.question.topic}]" if revision.question.topic else ""
    return f"{revision.question.code}{topic_str} — {prompt_excerpt} (rev {revision.revision_number})"


class AssessmentQuestionForm(forms.ModelForm):
    evaluation_criteria = forms.CharField(
        max_length=4000, required=False, widget=forms.Textarea(attrs={"rows": 3}),
        help_text=gettext_lazy("Private rubric for descriptive responses only."),
    )

    class Meta:
        model = AssessmentQuestion
        fields = ["question_revision", "position", "points", "evaluation_criteria", "minimum_passing_points"]
        help_texts = {
            "minimum_passing_points": gettext_lazy("Required for descriptive questions before publication. Points sets the maximum."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        revisions = QuestionRevision.objects.filter(
            status=QuestionRevision.Status.FROZEN,
            question__is_active=True,
        ).select_related("question")
        if self.instance.assessment_id and self.instance.assessment.kind == Assessment.Kind.QUIZ:
            revisions = revisions.filter(question_type__in=(
                QuestionRevision.QuestionType.SINGLE_CHOICE, QuestionRevision.QuestionType.TRUE_FALSE,
            ))
        self.fields["question_revision"].queryset = revisions
        self.fields["question_revision"].label_from_instance = format_question_revision_label
        self.fields["question_revision"].empty_label = "Select a question revision"

    def clean(self):
        cleaned = super().clean()
        revision = cleaned.get("question_revision")
        if revision and revision.question_type != QuestionRevision.QuestionType.DESCRIPTIVE:
            for name in ("evaluation_criteria", "minimum_passing_points"):
                if cleaned.get(name):
                    self.add_error(name, "Manual grading settings apply to descriptive questions only.")
        return cleaned

    def _post_clean(self):
        if "question_revision" in self.errors and not self.instance.question_revision_id:
            return
        super()._post_clean()
