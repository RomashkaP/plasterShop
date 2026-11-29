import os
import runpy
from pathlib import Path
from unittest.mock import patch

from django.conf import global_settings
from django.core.exceptions import ImproperlyConfigured
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.test import Client, SimpleTestCase, override_settings
from django.urls import path

from .urls import healthcheck


def cookie_probe(request):
    request.session['test'] = True
    get_token(request)
    return JsonResponse({'secure': request.is_secure()})


urlpatterns = [path('healthz/', healthcheck), path('cookies/', cookie_probe)]

SECURITY_SETTINGS = (
    'SECURE_SSL_REDIRECT', 'SECURE_PROXY_SSL_HEADER', 'SESSION_COOKIE_SECURE',
    'CSRF_COOKIE_SECURE', 'SECURE_HSTS_SECONDS', 'SECURE_HSTS_INCLUDE_SUBDOMAINS',
    'SECURE_HSTS_PRELOAD', 'SECURE_REDIRECT_EXEMPT', 'CSRF_TRUSTED_ORIGINS',
)


def load_settings(**env):
    with patch.dict(os.environ, env, clear=True), patch('dotenv.load_dotenv'):
        return runpy.run_path(str(Path(__file__).with_name('settings.py')))


class HTTPSSettingsTests(SimpleTestCase):
    def test_development_uses_django_defaults_even_without_debug(self):
        loaded = load_settings(DEBUG='False', ALLOWED_HOSTS='dev.example,.internal')
        self.assertEqual(loaded['ALLOWED_HOSTS'], ['dev.example', '.internal'])
        for name in SECURITY_SETTINGS:
            self.assertNotIn(name, loaded)

    def test_loopback_mode(self):
        loaded = load_settings(
            PROD_HTTPS_MODE='http-loopback', PROD_HSTS_SECONDS='300',
            ALLOWED_HOSTS='localhost, 127.0.0.1, [::1]',
            PROD_CSRF_TRUSTED_ORIGINS='http://localhost:18000',
        )
        for name in SECURITY_SETTINGS[:8]:
            self.assertEqual(loaded[name], getattr(global_settings, name))
        self.assertEqual(loaded['CSRF_TRUSTED_ORIGINS'], ['http://localhost:18000'])

    def test_proxy_mode_and_origin_list(self):
        loaded = load_settings(
            PROD_HTTPS_MODE='proxy-https', ALLOWED_HOSTS='shop.example,127.0.0.1',
            PROD_CSRF_TRUSTED_ORIGINS=' https://orders.example, , https://other.example:8443 ',
        )
        self.assertTrue(loaded['SECURE_SSL_REDIRECT'])
        self.assertEqual(loaded['SECURE_PROXY_SSL_HEADER'], ('HTTP_X_FORWARDED_PROTO', 'https'))
        self.assertTrue(loaded['SESSION_COOKIE_SECURE'])
        self.assertTrue(loaded['CSRF_COOKIE_SECURE'])
        self.assertEqual(loaded['SECURE_HSTS_SECONDS'], 0)
        self.assertFalse(loaded['SECURE_HSTS_INCLUDE_SUBDOMAINS'])
        self.assertFalse(loaded['SECURE_HSTS_PRELOAD'])
        self.assertEqual(loaded['SECURE_REDIRECT_EXEMPT'], [r'^healthz/$'])
        self.assertEqual(loaded['CSRF_TRUSTED_ORIGINS'], ['https://orders.example', 'https://other.example:8443'])

    def test_rejects_invalid_mode_hsts_hosts_and_origins(self):
        invalid_values = {
            'PROD_HTTPS_MODE': ['', 'unexpected'],
            'PROD_HSTS_SECONDS': ['', '-1', '1.5', 'invalid'],
            'ALLOWED_HOSTS': ['', '*', '.example.com', '*.example.com', 'https://shop.example', 'localhost:8000'],
            'PROD_CSRF_TRUSTED_ORIGINS': [
                'http://orders.example', 'https://*.example.com', 'https://orders.example/path',
                'https://user@orders.example', 'https://orders.example:65536',
            ],
        }
        for key, values in invalid_values.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ImproperlyConfigured):
                    env = {'PROD_HTTPS_MODE': 'proxy-https', key: value}
                    load_settings(**env)
        for host in ('localhost.example', 'shop.example', '127.0.0.2'):
            with self.subTest(host=host), self.assertRaises(ImproperlyConfigured):
                load_settings(PROD_HTTPS_MODE='http-loopback', ALLOWED_HOSTS=host)


@override_settings(ROOT_URLCONF=__name__, ALLOWED_HOSTS=['localhost'],
                   SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')
class HTTPSMiddlewareTests(SimpleTestCase):
    def test_loopback_http(self):
        loaded = load_settings(PROD_HTTPS_MODE='http-loopback')
        with override_settings(**{name: loaded[name] for name in SECURITY_SETTINGS}):
            response = Client(HTTP_HOST='localhost').get('/cookies/', HTTP_X_FORWARDED_PROTO='https')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'secure': False})
            self.assertFalse(response.cookies['sessionid']['secure'])
            self.assertFalse(response.cookies['csrftoken']['secure'])

    def test_proxy_redirect_cookies_hsts_and_healthcheck(self):
        loaded = load_settings(PROD_HTTPS_MODE='proxy-https', PROD_HSTS_SECONDS='300')
        with override_settings(**{name: loaded[name] for name in SECURITY_SETTINGS}):
            client = Client(HTTP_HOST='localhost')
            response = client.get('/cookies/')
            self.assertRedirects(response, 'https://localhost/cookies/', status_code=301, fetch_redirect_response=False)
            self.assertEqual(client.get('/healthz/').status_code, 200)
            for url in ('/healthz', '/healthz/extra/', '/healthzz/'):
                self.assertEqual(client.get(url).status_code, 301)

            response = client.get('/cookies/', HTTP_X_FORWARDED_PROTO='https')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'secure': True})
            self.assertTrue(response.cookies['sessionid']['secure'])
            self.assertTrue(response.cookies['sessionid']['httponly'])
            self.assertTrue(response.cookies['csrftoken']['secure'])
            self.assertEqual(response.cookies['sessionid']['samesite'], 'Lax')
            self.assertEqual(response.cookies['csrftoken']['samesite'], 'Lax')
            self.assertEqual(response['Strict-Transport-Security'], 'max-age=300')
