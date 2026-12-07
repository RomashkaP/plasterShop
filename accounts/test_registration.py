import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from django.core import mail
from django.db import IntegrityError, close_old_connections, connections
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from requests import Response
from social_django.models import UserSocialAuth

from .models import PendingRegistration, RegistrationEvent
from .registration import RegistrationError, SESSION_KEY, confirm, issue_code, source_address


def form_data(name='newuser'):
    return dict(username=name, email=f'{name}@example.test', first_name='Test', last_name='Example',
                password1='Long-fixture-pass42', password2='Long-fixture-pass42')


def session_request(pk=None):
    request = RequestFactory().post('/')
    request.session = {SESSION_KEY: str(pk)} if pk else {}
    return request


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   PRODUCTION_EMAIL=False, DEFAULT_FROM_EMAIL='shop@example.test')
class RegistrationEmailTests(TestCase):
    def test_issue_and_resend_multipart_codes(self):
        with patch('accounts.registration.secrets.randbelow', side_effect=[51, 52]):
            self.client.post(reverse('registration'), form_data())
            pending = PendingRegistration.objects.get()
            self.assertAlmostEqual((pending.expires_at - timezone.now()).total_seconds(), 600, delta=5)
            RegistrationEvent.objects.filter(kind='send').update(created_at=timezone.now() - timedelta(minutes=2))
            self.client.post(reverse('send_conf_code_again'))
        self.assertEqual(len(mail.outbox), 2)
        for message, code in zip(mail.outbox, ('000051', '000052'), strict=True):
            self.assertEqual(message.to, [pending.email])
            self.assertIn(code, message.body)
            html, = message.alternatives
            self.assertEqual(html.mimetype, 'text/html')
            self.assertIn(code, html.content)
            for part in (message.body, html.content):
                self.assertIn('Код действует 10 минут', part)
        self.client.post(reverse('email_code_confirmation'), {'code': '000052'})
        self.assertIn('_auth_user_id', self.client.session)


class RegistrationTests(TestCase):
    def setUp(self):
        self.mail = self.enterContext(patch('accounts.registration.send_account_email'))
        self.random = self.enterContext(patch('accounts.registration.secrets.randbelow', return_value=7))

    def start(self, client=None, name='newuser'):
        client = client or self.client
        response = client.post(reverse('registration'), form_data(name))
        self.assertRedirects(response, reverse('email_code_confirmation'), fetch_redirect_response=False)
        return PendingRegistration.objects.get(pk=client.session[SESSION_KEY])

    def verify(self, code, client=None):
        return (client or self.client).post(reverse('email_code_confirmation'), {'code': code})

    def cooldown(self):
        RegistrationEvent.objects.filter(kind='send').update(created_at=timezone.now()-timedelta(minutes=2))

    def test_registration_login_and_replay(self):
        pending = self.start()
        self.assertFalse(User.objects.exists())
        self.assertTrue(check_password(form_data()['password1'], pending.password_hash))
        self.assertNotIn('000007', str(dict(self.client.session)))
        self.assertNotIn(form_data()['password1'], str(dict(self.client.session)))
        self.assertNotEqual(pending.code_digest, '000007')
        self.assertEqual(len(pending.code_digest), 64)
        self.assertIn('000007', self.mail.call_args.kwargs['html_message'])
        self.assertIn('000007', self.mail.call_args.kwargs['message'])
        self.assertIn('10 минут', self.mail.call_args.kwargs['message'])
        self.verify('000007')
        user = User.objects.get()
        self.assertEqual(user.password, pending.password_hash)
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))
        self.assertFalse(PendingRegistration.objects.exists())
        self.assertIsNone(confirm(session_request(pending.pk), '000007'))
        self.client.logout()
        self.client.post(reverse('login'), {'email': user.email.upper(), 'password': form_data()['password1']})
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))

    def test_session_scope_and_equal_codes(self):
        first = self.start()
        other = Client()
        self.verify('000007', other)
        self.assertFalse(User.objects.exists())
        second = self.start(other, 'another')
        self.assertNotEqual(first.code_digest, second.code_digest)
        self.verify('000007', other)
        self.assertEqual(User.objects.get().username, 'another')
        self.verify('000007')
        self.assertEqual(User.objects.count(), 2)

    def test_expired_and_wrong_code(self):
        p = self.start()
        self.verify('000008')
        p.refresh_from_db()
        self.assertEqual(p.attempts, 1)
        PendingRegistration.objects.update(expires_at=timezone.now())
        self.verify('000007')
        self.assertFalse(User.objects.exists())

    def test_registration_uses_django_minimum_and_keeps_password_whitespace(self):
        data = form_data()
        data.update(password1='qZ3!pV6#m', password2='qZ3!pV6#m')
        response = self.client.post(reverse('registration'), data)
        self.assertEqual(response.context['form'].errors.as_data()['password1'][0].code, 'password_too_short')
        self.mail.assert_not_called()
        password = ' qZ3!pV6#m '
        data.update(password1=password, password2=password)
        self.client.post(reverse('registration'), data)
        self.verify('000007')
        self.assertTrue(User.objects.get().check_password(password))

    def test_different_session_cannot_redeem_another_requests_code(self):
        self.start()
        other = Client()
        self.random.return_value = 8
        pending = self.start(other, 'other')
        self.verify('000007', other)
        pending.refresh_from_db()
        self.assertEqual(pending.attempts, 1)
        self.assertFalse(User.objects.exists())

    def test_attempt_budget_survives_resend_and_new_session(self):
        p = self.start()
        for _ in range(4):
            self.verify('111111')
        self.cooldown()
        self.random.return_value = 8
        self.client.post(reverse('send_conf_code_again'))
        self.verify('000007')
        self.verify('000008')
        p.refresh_from_db()
        self.assertEqual(p.attempts, 5)
        self.cooldown()
        Client().post(reverse('registration'), form_data())
        self.assertEqual(PendingRegistration.objects.count(), 1)
        self.assertFalse(User.objects.exists())

    def test_send_budget_and_new_session(self):
        self.start()
        self.client.post(reverse('send_conf_code_again'))
        Client().post(reverse('registration'), form_data())
        self.assertEqual(self.mail.call_count, 1)
        for value in range(8, 12):
            self.cooldown()
            self.random.return_value = value
            self.client.post(reverse('send_conf_code_again'))
        self.cooldown()
        Client().post(reverse('registration'), form_data())
        self.assertEqual(self.mail.call_count, 5)
        self.verify('000011')
        self.assertTrue(User.objects.exists())

    def test_smtp_failure_retry(self):
        self.mail.side_effect = OSError('internal-fixture')
        pending = self.start()
        self.assertEqual(pending.delivery, PendingRegistration.Delivery.FAILED)
        self.assertFalse(User.objects.exists())
        self.verify('000007')
        self.cooldown()
        self.mail.side_effect = None
        self.random.return_value = 9
        self.client.post(reverse('send_conf_code_again'))
        self.verify('000009')
        self.assertTrue(User.objects.exists())

    def test_existing_and_late_accounts_untouched(self):
        for n, flags in enumerate([{}, {'is_staff': True, 'is_superuser': True}, {'is_active': False}]):
            name = f'candidate{n}'
            p = self.start(name=name)
            existing = User.objects.create_user(f'existing{n}', email=p.email.upper(), **flags)
            password = existing.password
            self.verify('000007')
            self.assertFalse(User.objects.filter(username=name).exists())
            self.assertNotIn('_auth_user_id', self.client.session)
            existing.refresh_from_db()
            self.assertEqual(existing.password, password)
            self.assertEqual(existing.is_active, flags.get('is_active', True))
            before = self.mail.call_count
            self.client.post(reverse('registration'), form_data(name))
            self.assertEqual(self.mail.call_count, before)

    def test_creation_failure_can_retry(self):
        self.start()
        with patch.object(User.objects, 'create', side_effect=IntegrityError):
            self.verify('000007')
        self.assertFalse(User.objects.exists())
        self.verify('000007')
        self.assertTrue(User.objects.exists())

    def test_disabled_recovery_including_old_session(self):
        user = User.objects.create_user('existing', password='Password-before')
        for route in ('send_code_reset_password', 'confirmation_code_reset_password', 'reset_password'):
            for method in ('get', 'post'):
                session = self.client.session
                session['reset_user_id'] = user.pk
                session.save()
                response = getattr(self.client, method)(reverse(route), {'new_password1':'fixture'})
                self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)
                self.assertNotIn('reset_user_id', self.client.session)
        user.refresh_from_db()
        self.assertTrue(user.check_password('Password-before'))
        self.mail.assert_not_called()

    def test_untrusted_forwarded_header_and_source_budget(self):
        self.start()
        request = RequestFactory().get('/', HTTP_X_FORWARDED_FOR='192.0.2.1')
        self.assertEqual(source_address(request), '127.0.0.1')
        with override_settings(REGISTRATION_TRUSTED_PROXIES=['127.0.0.1']):
            self.assertEqual(source_address(request), '192.0.2.1')
        source = RegistrationEvent.objects.get().source_key
        RegistrationEvent.objects.bulk_create([
            RegistrationEvent(kind='send', email_key=str(i), source_key=source) for i in range(29)])
        Client().post(reverse('registration'), form_data('other'), HTTP_X_FORWARDED_FOR='192.0.2.2')
        self.assertEqual(self.mail.call_count, 1)

    @override_settings(SOCIAL_AUTH_YANDEX_OAUTH2_KEY='fixture', SOCIAL_AUTH_YANDEX_OAUTH2_SECRET='fixture')
    def test_yandex_login_with_mock_provider(self):
        begin = self.client.post(reverse('social:begin', args=['yandex-oauth2']))
        state = parse_qs(urlsplit(begin['Location']).query)['state'][0]

        def reply(session, method, url, **kwargs):
            response = Response()
            response.url = url
            response.status_code = 200
            if url.endswith('/token'):
                payload = {'access_token': 'mock', 'token_type': 'Bearer'}
            else:
                self.assertEqual(urlsplit(url).hostname, 'login.yandex.ru')
                payload = {'id': '123', 'default_email': 'fixture@example.test'}
            response._content = json.dumps(payload).encode()
            return response

        with patch('requests.sessions.Session.request', reply):
            self.client.get(reverse('social:complete', args=['yandex-oauth2']), {'code':'fixture', 'state':state})
        self.assertEqual(self.client.session['_auth_user_id'], str(UserSocialAuth.objects.get(uid='123').user_id))
        self.assertFalse(PendingRegistration.objects.exists())


class ConcurrentRegistrationTests(TransactionTestCase):
    def setUp(self):
        self.mail = self.enterContext(patch('accounts.registration.send_account_email'))
        with patch('accounts.registration.secrets.randbelow', return_value=7):
            issue_code(session_request(), form_data())
        self.pending = PendingRegistration.objects.get()

    def race(self, action, registration_ids=None):
        barrier = Barrier(2)
        def worker(pk):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return action(session_request(pk))
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(worker, pk) for pk in registration_ids or [self.pending.pk] * 2]
            return [future.result(timeout=15) for future in futures]

    def test_concurrent_confirmation(self):
        results = self.race(lambda request: confirm(request, '000007') is not None)
        self.assertCountEqual(results, [True, False])
        self.assertEqual(User.objects.count(), 1)

    def test_concurrent_wrong_codes_share_a_rolling_email_budget(self):
        RegistrationEvent.objects.update(created_at=timezone.now()-timedelta(minutes=2))
        data = form_data('anothername')
        data['email'] = self.pending.email
        second = session_request()
        with patch('accounts.registration.secrets.randbelow', return_value=8):
            issue_code(second, data)
        for _ in range(4):
            confirm(session_request(self.pending.pk), '000009')
        self.race(lambda req: confirm(req, '000009'),
                  [self.pending.pk, second.session[SESSION_KEY]])
        failures = RegistrationEvent.objects.filter(kind='failure')
        self.assertEqual(failures.count(), 5)
        self.assertIsNone(confirm(second, '000008'))
        failures.update(created_at=timezone.now()-timedelta(hours=1, seconds=1))
        self.assertIsNotNone(confirm(second, '000008'))

    def test_concurrent_registrations_same_email(self):
        RegistrationEvent.objects.update(created_at=timezone.now()-timedelta(minutes=2))
        data = form_data('othername')
        data['email'] = self.pending.email
        request = session_request()
        with patch('accounts.registration.secrets.randbelow', return_value=7):
            issue_code(request, data)
        results = self.race(lambda req: confirm(req, '000007') is not None,
                            [self.pending.pk, request.session[SESSION_KEY]])
        self.assertCountEqual(results, [True, False])
        self.assertEqual(User.objects.count(), 1)

    def test_concurrent_resend(self):
        RegistrationEvent.objects.update(created_at=timezone.now()-timedelta(minutes=2))
        def resend(request):
            try:
                issue_code(request)
            except RegistrationError:
                return False
            return True
        self.assertCountEqual(self.race(resend), [True, False])
        self.assertEqual(self.mail.call_count, 2)
