import re

from django.utils.translation import get_language, gettext, override

from .models import Notification


_ASSIGNED = re.compile(
    r'You have been assigned "(?P<title>.*)" \(version (?P<version>\d+)\)\.',
    re.DOTALL,
)
_COMPLETED = re.compile(
    r'You have completed "(?P<title>.*)" \(version (?P<version>\d+)\)\.',
    re.DOTALL,
)
_DEADLINE = re.compile(
    r'"(?P<title>.*)" \(version (?P<version>\d+)\) is due at (?P<deadline>.+)\.',
    re.DOTALL,
)


def localized_notification_copy(notification, language=None):
    """Translate event copy while retaining stored business values verbatim."""
    original = (notification.title, notification.message)
    language = (language or get_language() or "en").split("-", 1)[0].lower()
    if language != "hi":
        return original

    event_type = notification.event_type
    if event_type == Notification.EventType.ASSIGNED:
        title_key, pattern, message_key = (
            "New training assigned",
            _ASSIGNED,
            'You have been assigned "%(title)s" (version %(version)s).',
        )
    elif event_type == Notification.EventType.COMPLETED:
        title_key, pattern, message_key = (
            "Training completed",
            _COMPLETED,
            'You have completed "%(title)s" (version %(version)s).',
        )
    elif event_type in (Notification.EventType.APPROACHING, Notification.EventType.OVERDUE):
        title_key = (
            "Training due soon"
            if event_type == Notification.EventType.APPROACHING
            else "Training overdue"
        )
        pattern = _DEADLINE
        message_key = '"%(title)s" (version %(version)s) is due at %(deadline)s.'
    elif event_type == Notification.EventType.FOLLOW_UP:
        expected = "A development follow-up was scheduled. Open Development to see the details."
        if notification.message != expected:
            return original
        title_key = "Development follow-up"
        message_key = expected
        pattern = None
    else:
        return original

    values = {} if pattern is None else pattern.fullmatch(notification.message)
    if values is None:
        return original

    with override(language):
        title = gettext(title_key)
        message = gettext(message_key)
        if pattern is not None:
            message %= values.groupdict()
    return title, message
