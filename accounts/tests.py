from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from .email import send_account_email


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
