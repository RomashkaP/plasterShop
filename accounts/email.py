from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import send_mail


def send_account_email(subject, message, recipient, *, html_message=None):
    backend = settings.EMAIL_BACKEND
    if settings.PRODUCTION_EMAIL and backend in {
        'django.core.mail.backends.console.EmailBackend',
        'django.core.mail.backends.dummy.EmailBackend',
        'django.core.mail.backends.filebased.EmailBackend',
        'django.core.mail.backends.locmem.EmailBackend',
    }:
        raise ImproperlyConfigured('Account email requires a delivery backend in production.')

    if not settings.DEFAULT_FROM_EMAIL.strip():
        raise ImproperlyConfigured('Set DEFAULT_FROM_EMAIL to send account email.')

    if backend == 'django.core.mail.backends.smtp.EmailBackend' and (
        not settings.EMAIL_HOST.strip()
        or settings.PRODUCTION_EMAIL
        and not (settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD)
    ):
        raise ImproperlyConfigured('SMTP connection settings are incomplete.')

    if send_mail(
        subject,
        message,
        settings.DEFAULT_FROM_EMAIL,
        [recipient],
        fail_silently=False,
        html_message=html_message,
    ) != 1:
        raise RuntimeError('The email backend did not send the account message.')
