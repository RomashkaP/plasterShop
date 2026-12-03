import logging
import re
from urllib.parse import unquote

from django.conf import settings

from .reset_privacy import PRIVATE_AUTH_PATHS


SECRET_PARAMETER = re.compile(
    r"""(?<![\w-])(?:code|state|redirect_state|access_token|refresh_token|oauth_token|"""
    r"""code_verifier|client_secret|authorization)['"]?\s*[:=]""",
    re.IGNORECASE,
)
SOCIAL_FAILURE = 'Social authentication failure: code=%s source=%s stage=%s status=%s'


class AuthLogPrivacy(logging.Filter):
    def filter(self, record):
        if record.name == 'social' and record.msg == SOCIAL_FAILURE:
            # The library supplies controlled error metadata, but chains raw HTTP exceptions.
            record.exc_info = record.exc_text = record.stack_info = None
            return True

        request = getattr(record, 'request', None)
        path = getattr(request, 'path_info', '')
        if path.startswith(PRIVATE_AUTH_PATHS):
            return self.redact(record)
        if record.name == 'gunicorn.error' and record.getMessage().startswith('Invalid request from ip='):
            return self.redact(record)

        text = record.getMessage()
        if record.exc_info:
            text += logging.Formatter().formatException(record.exc_info)
        text += record.exc_text or ''
        text = unquote(text)
        secret = getattr(settings, 'SOCIAL_AUTH_YANDEX_OAUTH2_SECRET', None) if settings.configured else None
        if (
            any(prefix in text for prefix in PRIVATE_AUTH_PATHS)
            or SECRET_PARAMETER.search(text)
            or (secret and secret in text)
        ):
            return self.redact(record)
        return True

    @staticmethod
    def redact(record):
        exception_type = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else '-'
        record.msg = 'Request or error details omitted (status=%s, exception=%s).'
        record.args = (getattr(record, 'status_code', '-'), exception_type)
        record.exc_info = record.exc_text = record.stack_info = None
        return True
