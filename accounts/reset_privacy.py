import logging

from django.utils.cache import add_never_cache_headers


RESET_PATH = '/accounts/password-reset/'


def reset_privacy(get_response):
    def middleware(request):
        response = get_response(request)
        if request.path_info.startswith(RESET_PATH):
            response['Referrer-Policy'] = 'no-referrer'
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
