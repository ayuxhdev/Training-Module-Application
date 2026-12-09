"""Validation and private storage preparation for certificate design assets."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

MAX_SIGNATURE_BYTES = 512 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
APP_ROOT = Path(__file__).resolve().parent.parent
COMPANY_LOGO = APP_ROOT / "accounts/static/accounts/brand/gardens_need_logo.png"
FONT_DIRECTORY = APP_ROOT / "mobile/assets/fonts"


def signature_fingerprint(content):
    return sha256(bytes(content)).hexdigest()


def validate_signature_png(content):
    if len(content) > MAX_SIGNATURE_BYTES or not content.startswith(PNG_MAGIC):
        raise ValidationError(_("Upload a PNG signature image of at most 512 KB."))
    try:
        from PIL import Image
    except (ImportError, OSError):
        raise ValidationError(_("Signature upload is unavailable until PNG validation is configured.")) from None
    try:
        with Image.open(BytesIO(content), formats=("PNG",)) as image:
            if not (16 <= image.width <= 1600 and 16 <= image.height <= 800) or image.n_frames != 1:
                raise ValidationError(_("Use a single PNG image between 16 x 16 and 1600 x 800 pixels."))
            image.verify()
        with Image.open(BytesIO(content), formats=("PNG",)) as image:
            # Store pixels only. Drop text chunks, profiles, metadata and any appended bytes.
            pixels = image.convert("RGBA")
            output = BytesIO()
            Image.frombytes("RGBA", pixels.size, pixels.tobytes()).save(output, format="PNG")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError(_("The PNG signature could not be read.")) from None
    signature = output.getvalue()
    if len(signature) > MAX_SIGNATURE_BYTES:
        raise ValidationError(_("The validated signature must be at most 512 KB."))
    return signature


def read_design_assets():
    try:
        logo = COMPANY_LOGO.read_bytes()
        regular = (FONT_DIRECTORY / "NotoSansDevanagari-Regular.ttf").read_bytes()
        bold = (FONT_DIRECTORY / "NotoSansDevanagari-Bold.ttf").read_bytes()
    except OSError:
        raise ValidationError(_("The approved certificate artwork and fonts are unavailable.")) from None
    if not logo.startswith(PNG_MAGIC) or not all(f.startswith(b"\x00\x01\x00\x00") for f in (regular, bold)):
        raise ValidationError(_("The approved certificate artwork and fonts could not be verified."))
    return logo, regular, bold
