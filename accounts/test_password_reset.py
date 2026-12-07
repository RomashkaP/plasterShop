from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from logging import LogRecord
from threading import Barrier
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from social_django.models import UserSocialAuth

from .models import RegistrationEvent
from .password_reset import AccountPasswordResetConfirmView
from .reset_privacy import SuppressResetPath


OLD_PASSWORD = 'Old-test-password365!'
NEW_PASSWORD = 'New-test-password987!'
NEW_PASSWORD_FORM = {'new_password1': NEW_PASSWORD, 'new_password2': NEW_PASSWORD}


def make_user(name='fixture', **fields):
    fields.setdefault('email', f'{name}@example.test')
    fields.setdefault('password', OLD_PASSWORD)
    return User.objects.create_user(name, **fields)


def reset_link(user, token=None):
    return reverse('password_reset_confirm', args=[
        urlsafe_base64_encode(force_bytes(user.pk)),
        token or default_token_generator.make_token(user),
    ])


class PasswordResetTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.mail = self.enterContext(patch('accounts.password_reset.send_account_email'))

    def submit(self, email=None, **kwargs):
        return self.client.post(reverse('password_reset'), {'email':email or self.user.email}, **kwargs)

    def test_reset_changes_password_and_invalidates_session_and_token(self):
        previous = Client()
        previous.force_login(self.user)
        self.assertRedirects(self.submit(), reverse('password_reset_done'))
        link = next(urlsplit(line).path for line in self.mail.call_args.args[1].splitlines()
                    if line.startswith('http://'))
        landing = self.client.get(link)
        self.assertEqual(landing['Referrer-Policy'], 'no-referrer')
        self.assertIn('no-store', landing['Cache-Control'])
        clean_path = landing.url
        self.assertTrue(clean_path.endswith('/set-password/'))
        self.assertNotContains(self.client.post(clean_path, NEW_PASSWORD_FORM, follow=True), 'Сохранить пароль')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertNotIn('_auth_user_id', self.client.session)
        previous.get(reverse('profile_page'))
        self.assertNotIn('_auth_user_id', previous.session)
        self.assertContains(self.client.get(link), 'Ссылка недействительна')
        self.assertContains(self.client.post(clean_path, NEW_PASSWORD_FORM), 'Ссылка недействительна')

    def test_expired_invalid_and_csrf(self):
        now = default_token_generator._now()
        with patch.object(default_token_generator, '_now', return_value=now-timedelta(seconds=1801)):
            expired = reset_link(self.user)
        for link in (expired, reset_link(self.user, 'invalid-token')):
            self.assertContains(self.client.get(link), 'Ссылка недействительна')
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse('password_reset'), {'email':self.user.email}).status_code, 403)
        path = client.get(reset_link(self.user)).url
        response = client.post(path, NEW_PASSWORD_FORM)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response['Referrer-Policy'], 'same-origin')
        self.assertIn('no-store', response['Cache-Control'])

    @override_settings(
        ALLOWED_HOSTS=['lavka-iriny.ru'],
        CSRF_COOKIE_SECURE=True,
        CSRF_TRUSTED_ORIGINS=[],
        PASSWORD_RESET_DOMAIN='lavka-iriny.ru',
        SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
    )
    def test_https_reset_forms_keep_same_origin_csrf_headers(self):
        site = 'https://lavka-iriny.ru'
        client = Client(enforce_csrf_checks=True, HTTP_HOST='lavka-iriny.ru', HTTP_X_FORWARDED_PROTO='https')
        request_url = reverse('password_reset')
        page = client.get(request_url)
        self.assertEqual(page['Referrer-Policy'], 'same-origin')
        self.assertIn('no-store', page['Cache-Control'])
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        self.assertTrue(page.cookies['csrftoken']['secure'])
        request_data = {'email': self.user.email, 'csrfmiddlewaretoken': str(page.context['csrf_token'])}
        self.assertEqual(client.post(request_url, request_data, HTTP_ORIGIN='null').status_code, 403)
        self.mail.assert_not_called()
        self.assertRedirects(client.post(request_url, request_data, HTTP_ORIGIN=site),
                             reverse('password_reset_done'), fetch_redirect_response=False)

        link = next(line for line in self.mail.call_args.args[1].splitlines() if line.startswith(site))
        landing = client.get(urlsplit(link).path)
        self.assertEqual(landing['Referrer-Policy'], 'no-referrer')
        self.assertIn('no-store', landing['Cache-Control'])
        confirm_url = landing.url
        self.assertTrue(confirm_url.endswith('/set-password/'))
        page = client.get(confirm_url)
        self.assertEqual(page['Referrer-Policy'], 'same-origin')
        self.assertIn('no-store', page['Cache-Control'])
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        confirm_data = {**NEW_PASSWORD_FORM, 'csrfmiddlewaretoken': str(page.context['csrf_token'])}
        self.assertEqual(client.post(confirm_url, confirm_data).status_code, 403)
        self.assertRedirects(client.post(confirm_url, confirm_data, HTTP_REFERER=site + confirm_url),
                             reverse('password_reset_complete'), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_password_validation(self):
        clean_path = self.client.get(reset_link(self.user)).url
        response = self.client.post(clean_path, {'new_password1':'qZ3!pV6#m','new_password2':'qZ3!pV6#m'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].errors.as_data()['new_password2'][0].code, 'password_too_short')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD_PASSWORD))
        password = ' qZ3!pV6#m '
        self.client.post(clean_path, {'new_password1': password, 'new_password2': password})
        self.client.post(reverse('login'), {'email': self.user.email, 'password': password})
        self.assertEqual(self.client.session['_auth_user_id'], str(self.user.pk))

    def test_policy_and_indistinguishable_public_responses(self):
        oauth = make_user('oauth', password=None)
        UserSocialAuth.objects.create(user=oauth, provider='yandex-oauth2', uid='fixture-oauth')
        UserSocialAuth.objects.create(user=self.user, provider='yandex-oauth2', uid='fixture-linked')
        excluded = [
            make_user('disabled', is_active=False),
            make_user('staff', is_staff=True), make_user('admin', is_superuser=True),
            oauth,
        ]
        valid = self.submit(follow=True)
        for email in [u.email for u in excluded] + ['absent@example.test']:
            response = self.submit(email, follow=True)
            self.assertEqual(response.redirect_chain, valid.redirect_chain)
            self.assertEqual(response.content, valid.content)
        self.assertEqual(self.mail.call_count, 1)
        for user in excluded:
            self.assertContains(self.client.get(reset_link(user)), 'Ссылка недействительна')
        self.client.force_login(oauth)
        profile = self.client.get(reverse('profile_page'))
        self.assertContains(profile, 'Для входа в этот аккаунт используйте Яндекс ID.')
        self.assertNotContains(profile, 'Сменить пароль по ссылке из письма')

    def test_policy_checked_again_after_opening_link(self):
        clean_path = self.client.get(reset_link(self.user)).url
        User.objects.filter(pk=self.user.pk).update(is_staff=True)
        self.assertContains(self.client.post(clean_path, NEW_PASSWORD_FORM), 'Ссылка недействительна')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD_PASSWORD))

    def test_resend_budget_survives_new_session_and_address_case(self):
        self.submit()
        Client().post(reverse('password_reset'), {'email': self.user.email.upper()})
        self.assertEqual(self.mail.call_count, 1)
        for _ in range(5):
            RegistrationEvent.objects.update(created_at=timezone.now()-timedelta(minutes=2))
            self.submit()
        self.assertEqual(self.mail.call_count, 5)

    @override_settings(REGISTRATION_SOURCE_SENDS_PER_HOUR=2)
    def test_source_budget_counts_unknown_requests(self):
        for n in range(2):
            self.submit(f'absent{n}@example.test')
        self.submit(HTTP_X_FORWARDED_FOR='192.0.2.1')
        self.mail.assert_not_called()

    def test_smtp_failure_keeps_generic_response(self):
        self.mail.side_effect = OSError('private error')
        with self.assertLogs('accounts.password_reset', level='WARNING') as events:
            sent = self.submit(follow=True)
        self.assertEqual(events.output, ['WARNING:accounts.password_reset:Password reset email delivery failed.'])
        absent = self.submit('absent@example.test', follow=True)
        self.assertEqual(sent.content, absent.content)
        self.assertNotContains(sent, 'private error')

    def test_reset_path_is_excluded_from_django_request_logs(self):
        record = LogRecord('django.server', 30, '', 0, 'GET %s HTTP/1.1', (reset_link(self.user),), None)
        self.assertFalse(SuppressResetPath().filter(record))

    def test_legacy_routes_remain_disabled(self):
        for route in ('send_code_reset_password', 'confirmation_code_reset_password', 'reset_password'):
            session = self.client.session
            session['reset_user_id'] = self.user.pk
            session.save()
            self.assertRedirects(self.client.post(reverse(route), NEW_PASSWORD_FORM), reverse('login'))
            self.assertNotIn('reset_user_id', self.client.session)
        self.mail.assert_not_called()
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD_PASSWORD))


@override_settings(
    ALLOWED_HOSTS=['alternate.example.test'],
    PASSWORD_RESET_DOMAIN='lavka-iriny.ru',
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    PRODUCTION_EMAIL=False,
    DEFAULT_FROM_EMAIL='shop@example.test',
)
class PasswordResetEmailTests(TestCase):
    def test_multipart_email_uses_one_canonical_https_link(self):
        user = make_user()
        response = self.client.post(reverse('password_reset'), {'email': user.email},
                                    HTTP_HOST='alternate.example.test')
        self.assertRedirects(response, reverse('password_reset_done'), fetch_redirect_response=False)
        message, = mail.outbox
        self.assertEqual(message.to, [user.email])
        self.assertEqual(message.message().get_content_type(), 'multipart/alternative')
        link, = [line for line in message.body.splitlines() if line.startswith('https://')]
        address = urlsplit(link)
        self.assertEqual(address.netloc, 'lavka-iriny.ru')
        html, = message.alternatives
        self.assertEqual(html.mimetype, 'text/html')
        self.assertEqual(html.content.count(f'href="{link}"'), 2)
        self.assertIn(f'>{link}</a>', html.content)
        self.assertIn('>Восстановить пароль</a>', html.content)
        self.assertIn('30 минут', html.content)
        landing = self.client.get(address.path, HTTP_HOST='alternate.example.test')
        self.assertEqual(landing.status_code, 302)
        self.assertTrue(landing.url.endswith('/set-password/'))


class ConcurrentPasswordResetTests(TransactionTestCase):
    def test_token_can_be_consumed_once(self):
        user = make_user()
        token_url = reset_link(user)
        clients = [Client(), Client()]
        paths = [client.get(token_url).url for client in clients]
        barrier = Barrier(2)
        original = AccountPasswordResetConfirmView.form_valid

        def synchronized(view, form):
            barrier.wait(timeout=10)
            return original(view, form)

        def submit(client, path):
            try:
                return client.post(path, NEW_PASSWORD_FORM).status_code
            finally:
                connections.close_all()

        with patch.object(AccountPasswordResetConfirmView, 'form_valid', synchronized):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(submit, client, path) for client, path in zip(clients, paths)]
                self.assertCountEqual([result.result(timeout=20) for result in results], [200, 302])
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW_PASSWORD))
