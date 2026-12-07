from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .email import send_account_email
from .forms import ChangeUsernameForm
from .models import RegistrationEvent
from .views import change_username


class AccountProfileTests(TestCase):
    def test_username_conflict_between_validation_and_save(self):
        user = User.objects.create_user('buyer')
        other = User.objects.create_user('other')
        self.client.force_login(user)
        validate = ChangeUsernameForm.clean_username

        def concurrent_claim(form):
            name = validate(form)
            User.objects.filter(pk=other.pk).update(username=name)
            return name

        with patch.object(ChangeUsernameForm, 'clean_username', concurrent_claim):
            response = self.client.post(reverse('change_username'), {'username': 'new-name'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('username', response.context['form'].errors)
        user.refresh_from_db()
        self.assertEqual(user.username, 'buyer')

    def test_change_username_targets_session_user(self):
        user = User.objects.create_user('buyer')
        other = User.objects.create_user('other')
        self.client.force_login(user)
        response = self.client.post(reverse('change_username'), {'username': 'chosen', 'user_id': other.pk})
        self.assertRedirects(response, reverse('profile_page'))
        self.assertTrue(User.objects.filter(pk=user.pk, username='chosen').exists())
        self.assertTrue(User.objects.filter(pk=other.pk, username='other').exists())

    def test_username_update_preserves_new_password_and_access_flags(self):
        user = User.objects.create_superuser('old', 'old@example.test', 'old-fixture-password')
        request = RequestFactory().post(reverse('change_username'), {'username': 'new'})
        request.user = user
        password = make_password('different-fixture-password')
        fields = {'password': password, 'email': 'new@example.test', 'is_active': False,
                  'is_staff': False, 'is_superuser': False}
        User.objects.filter(pk=user.pk).update(**fields)
        with patch('accounts.views.messages.success'):
            self.assertEqual(change_username(request).status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.username, 'new')
        for field, value in fields.items():
            self.assertEqual(getattr(user, field), value)


@override_settings(LOGIN_PAIR_MAX_FAILURES=1, LOGIN_SOURCE_MAX_FAILURES=2, LOGIN_FAILURE_WINDOW_MINUTES=15)
class AccountLoginTests(TestCase):
    def test_existing_short_password_with_whitespace(self):
        user = User.objects.create_user('fixture', 'fixture@example.test', ' aB!2 ')
        self.client.post(reverse('login'), {'email': user.email, 'password': ' aB!2 '})
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))

    def test_login_limits_pair_and_source_with_rolling_expiration(self):
        user = User.objects.create_user('fixture', 'fixture@example.test', 'correct-fixture-pass')

        def attempt(client, email, password, source):
            return client.post(reverse('login'), {'email': email, 'password': password}, REMOTE_ADDR=source)

        first = '192.0.2.1'
        response = attempt(self.client, user.email.upper(), 'wrong', first)
        limited = attempt(self.client, user.email, 'correct-fixture-pass', first)
        self.assertEqual(limited.url, response.url)
        self.assertNotIn('_auth_user_id', self.client.session)
        other = Client()
        attempt(other, user.email, 'correct-fixture-pass', '192.0.2.2')
        self.assertEqual(other.session['_auth_user_id'], str(user.pk))
        unknown = attempt(self.client, 'unknown@example.test', 'wrong', first)
        self.assertEqual(unknown.url, response.url)
        attempt(self.client, 'second-unknown@example.test', 'wrong', first)
        events = RegistrationEvent.objects.filter(kind='login')
        self.assertEqual(events.count(), 2)
        events.update(created_at=timezone.now() - timedelta(minutes=15, seconds=1))
        attempt(self.client, user.email, 'correct-fixture-pass', first)
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))


@override_settings(
    DEFAULT_FROM_EMAIL='Лавка <noreply@example.com>',
    EMAIL_HOST_USER='smtp-login',
)
class AccountEmailTests(SimpleTestCase):
    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        PRODUCTION_EMAIL=False,
    )
    def test_sender_is_independent_of_login_and_html_is_preserved(self):
        send_account_email('Код', '123456', 'buyer@example.com', html_message='<b>123456</b>')
        message, = mail.outbox
        self.assertEqual(message.from_email, 'Лавка <noreply@example.com>')
        self.assertEqual(message.to, ['buyer@example.com'])
        self.assertEqual(message.body, '123456')
        self.assertEqual(message.alternatives, [('<b>123456</b>', 'text/html')])

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
        EMAIL_HOST='smtp.example.com',
        EMAIL_HOST_PASSWORD='',
        PRODUCTION_EMAIL=True,
    )
    def test_missing_credentials_stop_delivery_before_connecting(self):
        with patch('accounts.email.send_mail') as send:
            with self.assertRaises(ImproperlyConfigured):
                send_account_email('Код', '123456', 'buyer@example.com')
        send.assert_not_called()

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.dummy.EmailBackend',
        PRODUCTION_EMAIL=True,
    )
    def test_non_delivery_backend_is_rejected_in_production(self):
        with self.assertRaises(ImproperlyConfigured):
            send_account_email('Код', '123456', 'buyer@example.com')

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
        EMAIL_HOST='smtp.example.com',
        EMAIL_HOST_PASSWORD='fixture',
        PRODUCTION_EMAIL=True,
    )
    def test_zero_messages_does_not_count_as_success(self):
        with patch('accounts.email.send_mail', return_value=0):
            with self.assertRaises(RuntimeError):
                send_account_email('Код', '123456', 'buyer@example.com')
