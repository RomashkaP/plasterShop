"""Session-bound registration challenges. PostgreSQL is the production database."""
import secrets
from datetime import timedelta
from ipaddress import ip_address

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, connection, transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from .email import send_account_email
from .models import PendingRegistration, RegistrationEvent


SESSION_KEY = 'pending_registration_id'
HOUR = timedelta(hours=1)
LIMIT_MESSAGE = 'Лимит запросов достигнут. Попробуйте позже.'
INVALID_MESSAGE = 'Код неверен, истёк или недоступен. Проверьте код или начните регистрацию заново.'


class RegistrationError(Exception):
    """Safe message for display to the visitor."""


class DeliveryError(RegistrationError):
    """The session already has a request that can be retried."""


def source_address(request):
    peer = request.META.get('REMOTE_ADDR', '')
    if peer in getattr(settings, 'REGISTRATION_TRUSTED_PROXIES', ()):
        try:
            return str(ip_address(request.META.get('HTTP_X_FORWARDED_FOR', '')))
        except ValueError:
            pass
    return peer


def digest(namespace, value):
    return salted_hmac('accounts.registration.' + namespace, value, algorithm='sha256').hexdigest()


def lock_keys(*keys):
    # A throttle must serialize even the first request, before any event row exists.
    with connection.cursor() as cursor:
        for key in sorted(keys):
            lock_id = int.from_bytes(bytes.fromhex(key[:16]), signed=True)
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [lock_id])


def check_send_budget(email_key, source_key, now, *, kind='send'):
    sends = RegistrationEvent.objects.filter(kind=kind, created_at__gt=now - HOUR)
    by_email = sends.filter(email_key=email_key)
    if (by_email.filter(created_at__gt=now - timedelta(seconds=settings.REGISTRATION_COOLDOWN_SECONDS)).exists()
            or by_email.count() >= settings.REGISTRATION_EMAIL_SENDS_PER_HOUR
            or sends.filter(source_key=source_key).count() >= settings.REGISTRATION_SOURCE_SENDS_PER_HOUR):
        raise RegistrationError(LIMIT_MESSAGE)


def code_digest(pending, code):
    return digest('verify', f'{pending.pk}:{pending.email}:{code}')


@sensitive_variables()
def issue_code(request, data=None):
    with transaction.atomic():
        if data is None:
            pending = PendingRegistration.objects.select_for_update().filter(
                pk=request.session.get(SESSION_KEY)).first()
            if not pending or pending.created_at <= timezone.now() - HOUR or pending.attempts >= settings.REGISTRATION_MAX_ATTEMPTS:
                raise RegistrationError(INVALID_MESSAGE)
        else:
            pending = PendingRegistration(email=data['email'], username=data['username'],
                                          first_name=data['first_name'], last_name=data['last_name'])
        email_key = digest('email', pending.email)
        source_key = digest('source', source_address(request))
        lock_keys(email_key, source_key)
        now = timezone.now()
        check_send_budget(email_key, source_key, now)
        if failures(email_key, now) >= settings.REGISTRATION_MAX_ATTEMPTS:
            raise RegistrationError(LIMIT_MESSAGE)
        if data is not None:
            pending.password_hash = make_password(data['password1'])
        while True:
            code = f'{secrets.randbelow(1_000_000):06d}'
            new_digest = code_digest(pending, code)
            if new_digest != pending.code_digest:
                break
        pending.code_digest = new_digest
        pending.delivery = PendingRegistration.Delivery.SENDING
        pending.expires_at = now + timedelta(minutes=10)
        pending.sends += 1
        pending.save()
        RegistrationEvent.objects.create(kind='send', email_key=email_key, source_key=source_key)

    request.session[SESSION_KEY] = str(pending.pk)
    generation = PendingRegistration.objects.filter(pk=pending.pk, sends=pending.sends)
    try:
        send_account_email(
            subject='Подтверждение почты - Лавка Ирины Плотниковой',
            message=f'Ваш код подтверждения: {code}\nДействителен 10 минут.',
            recipient=pending.email,
            html_message=render_to_string('accounts/verification_code.html', {'code': code}),
        )
    except (OSError, RuntimeError, ValueError, ImproperlyConfigured):
        generation.update(delivery=PendingRegistration.Delivery.FAILED)
        raise DeliveryError('Не удалось отправить письмо. Попробуйте повторную отправку позже.') from None
    generation.update(delivery=PendingRegistration.Delivery.SENT)


def failures(email_key, now):
    return RegistrationEvent.objects.filter(kind='failure', email_key=email_key,
                                            created_at__gt=now - HOUR).count()


@sensitive_variables()
@transaction.atomic
def confirm(request, code):
    pending = PendingRegistration.objects.select_for_update().filter(pk=request.session.get(SESSION_KEY)).first()
    if not pending or pending.delivery != PendingRegistration.Delivery.SENT:
        return None
    email_key = digest('email', pending.email)
    lock_keys(email_key)
    now = timezone.now()
    if pending.expires_at <= now or pending.attempts >= settings.REGISTRATION_MAX_ATTEMPTS:
        return None
    if not constant_time_compare(code_digest(pending, code), pending.code_digest):
        pending.attempts += 1
        pending.save(update_fields=['attempts'])
        RegistrationEvent.objects.create(kind='failure', email_key=email_key,
                                         source_key=digest('source', source_address(request)))
        return None

    # auth_user.email has no unique constraint. Serialize this short check/insert
    # with writers outside registration (including admin and social-auth).
    with connection.cursor() as cursor:
        cursor.execute('LOCK TABLE auth_user IN SHARE ROW EXCLUSIVE MODE')
    if User.objects.filter(email__iexact=pending.email).exists() or User.objects.filter(username=pending.username).exists():
        pending.delete()
        return None
    try:
        with transaction.atomic():
            user = User.objects.create(username=pending.username, email=pending.email,
                                       first_name=pending.first_name, last_name=pending.last_name,
                                       password=pending.password_hash)
    except IntegrityError:
        return None
    pending.delete()
    return user
