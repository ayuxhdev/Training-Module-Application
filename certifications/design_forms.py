from django import forms
from django.utils.translation import gettext_lazy as _


class SignatureDesignForm(forms.Form):
    signatory_name = forms.CharField(label=_("Authorized Managing Director name"), max_length=150)
    signature = forms.FileField(
        label=_("Authorized signature (PNG)"),
        widget=forms.ClearableFileInput(attrs={"accept": "image/png,.png"}),
        help_text=_("Upload a verified company-authorized image, at most 512 KB."),
    )
