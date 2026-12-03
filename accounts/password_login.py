from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .identity import normalize_email, users_by_email
from .models import RegistrationEvent
from .registration import digest, lock_keys, source_address


@sensitive_variables('password')
@transaction.atomic
def authenticate_email(request, email, password):
    email_key = digest('login-email', normalize_email(email))
    source_key = digest('login-source', source_address(request))
    lock_keys(source_key)
    window = timedelta(minutes=settings.LOGIN_FAILURE_WINDOW_MINUTES)
    failures = RegistrationEvent.objects.filter(
        kind='login', source_key=source_key, created_at__gt=timezone.now() - window,
    )
    if (failures.count() >= settings.LOGIN_SOURCE_MAX_FAILURES
            or failures.filter(email_key=email_key).count() >= settings.LOGIN_PAIR_MAX_FAILURES):
        return None

    try:
        account = users_by_email(email).select_for_update().get()
    except (User.DoesNotExist, User.MultipleObjectsReturned):
        # Match the password hashing cost for an unrecognized address.
        make_password(password)
    else:
        user = authenticate(request, username=account.username, password=password)
        if user is not None and user.pk == account.pk:
            return user

    RegistrationEvent.objects.create(kind='login', email_key=email_key, source_key=source_key)
    return None
