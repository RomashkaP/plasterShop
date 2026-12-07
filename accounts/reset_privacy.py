import logging

from django.utils.cache import add_never_cache_headers


RESET_PATH = '/accounts/password-reset/'
PRIVATE_AUTH_PATHS = (RESET_PATH, '/social-auth/', '/accounts/link-yandex/')


def reset_privacy(get_response):
    def middleware(request):
        response = get_response(request)
        if request.path_info.startswith(PRIVATE_AUTH_PATHS):
            match = request.resolver_match
            reset_form_url = request.path_info == RESET_PATH or (
                match is not None
                and match.url_name == 'password_reset_confirm'
                and match.kwargs.get('token') == 'set-password'
            )
            # Same-origin form submissions need Origin or Referer for Django's CSRF check.
            # The initial reset link contains the secret and keeps no-referrer.
            response['Referrer-Policy'] = 'same-origin' if reset_form_url else 'no-referrer'
            add_never_cache_headers(response)
        return response

    return middleware


class SuppressResetPath(logging.Filter):
    def filter(self, record):
        request = getattr(record, 'request', None)
        return not (
            getattr(request, 'path_info', '').startswith(RESET_PATH)
            or RESET_PATH in record.getMessage()
        )
