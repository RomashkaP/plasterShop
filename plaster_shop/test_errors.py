from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import BadRequest, PermissionDenied
from django.db import OperationalError, connections
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import path, reverse

from .urls import urlpatterns as project_urls


def bad_request(request):
    raise BadRequest('private-error-detail')


def forbidden(request):
    raise PermissionDenied('private-error-detail')


urlpatterns = [
    path('test/bad-request/', bad_request),
    path('test/forbidden/', forbidden),
    *project_urls,
]


@override_settings(DEBUG=False, DEBUG_PROPAGATE_EXCEPTIONS=False, ROOT_URLCONF=__name__)
class ErrorPageTests(SimpleTestCase):
    def assert_home_links(self, response, status):
        self.assertContains(response, 'fw-home-link', status_code=status, count=1)
        self.assertContains(response, f'href="{reverse("showcase_list")}"', status_code=status, count=2)
        self.assertContains(response, 'aria-label="На главную" title="На главную"', status_code=status)

    def test_error_responses(self):
        for url, status in [('/test/bad-request/', 400), ('/test/forbidden/', 403), ('/missing/', 404)]:
            with self.subTest(status=status):
                response = self.client.get(url)
                self.assertTemplateUsed(response, f'{status}.html')
                self.assertContains(response, 'fw-error__code', status_code=status)
                self.assert_home_links(response, status)
                self.assertNotIn(b'private-error-detail', response.content)
                self.assertNotIn(b'Traceback', response.content)

    def test_500_during_database_outage(self):
        with patch.object(connections['default'], 'cursor', side_effect=OperationalError('private-error-detail')) as cursor:
            response = Client(raise_request_exception=False).get('/')
        self.assertTrue(cursor.called)
        self.assertTemplateUsed(response, '500.html')
        self.assertContains(response, 'fw-error__code', status_code=500)
        self.assert_home_links(response, 500)
        self.assertNotIn(b'private-error-detail', response.content)
        self.assertNotIn(b'Traceback', response.content)


@override_settings(DEBUG=False)
class CsrfFormTests(TestCase):
    def test_provider_start_requires_post_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        url = reverse('social:begin', args=['yandex-oauth2'])
        self.assertEqual(client.get(url).status_code, 405)
        self.assertContains(client.post(url), 'Обновите страницу с формой', status_code=403)

    def test_registration_rejection_and_rotation_after_login(self):
        client = Client(enforce_csrf_checks=True)
        register = reverse('registration')
        self.assertContains(client.get(register), 'csrfmiddlewaretoken')
        old_token = client.cookies['csrftoken'].value
        for data in ({}, {'csrfmiddlewaretoken': 'invalid-form-token'}):
            response = client.post(register, data)
            self.assertContains(response, 'Обновите страницу с формой', status_code=403)
            self.assertNotContains(response, 'invalid-form-token', status_code=403)
            self.assertNotContains(response, 'CSRF token', status_code=403)
        self.assertEqual(client.post(register, {'csrfmiddlewaretoken': old_token}).status_code, 200)
        user = User.objects.create_user('reader', 'reader@example.test', 'fixture-password')
        response = client.post(reverse('login'), {
            'email': user.email, 'password': 'fixture-password', 'csrfmiddlewaretoken': old_token,
        })
        self.assertRedirects(response, reverse('profile_page'))
        new_token = client.cookies['csrftoken'].value
        self.assertNotEqual(new_token, old_token)
        logout = reverse('logout')
        self.assertEqual(client.post(logout, {'csrfmiddlewaretoken': old_token}).status_code, 403)
        self.assertEqual(client.session['_auth_user_id'], str(user.pk))
        self.assertRedirects(client.post(logout, {'csrfmiddlewaretoken': new_token}), '/')
