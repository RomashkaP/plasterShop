from time import time
from urllib.parse import parse_qs, urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST
from social_core.pipeline.user import get_username
from social_django import views as social_views
from social_django.models import UserSocialAuth

from .identity import normalize_email, users_by_email
from .registration import digest, lock_keys


PROVIDER = 'yandex-oauth2'
INTENT = 'yandex_link_intent'
LINK_TTL = 300


def refuse(request, message):
    messages.error(request, message)
    return redirect('profile_page' if request.user.is_authenticated else 'login')


def can_link(user):
    return user.is_active and not user.is_staff and not user.is_superuser and user.has_usable_password()


@login_required
@require_POST
@sensitive_post_parameters('password')
def begin_link(request):
    user = request.user
    request.session.pop(INTENT, None)
    if not can_link(user) or not user.check_password(request.POST.get('password', '')):
        return refuse(request, 'Привязка недоступна. Проверьте локальный пароль.')
    if UserSocialAuth.objects.filter(user=user, provider=PROVIDER).exists():
        return refuse(request, 'Яндекс ID уже привязан.')
    response = social_views.auth(request, backend=PROVIDER)
    if response.status_code == 302:
        states = parse_qs(urlsplit(response.url).query).get('state', [])
        if len(states) == 1:
            request.session[INTENT] = {
                'state': states[0], 'user': user.pk, 'session': request.session.session_key,
                'expires': time() + LINK_TTL,
            }
    return response


def provider_email(backend, response):
    # Read the provider profile obtained server-to-server by the backend.
    raw = backend.get_user_details(response).get('email')
    if not isinstance(raw, str) or not raw or len(raw) > 254 or '\x00' in raw:
        return None
    email = normalize_email(raw)
    try:
        validate_email(email)
    except ValidationError:
        return None
    return email if len(email) <= 254 else None


@transaction.atomic
def resolve_identity(strategy, backend, uid, id_key, response, details, user=None, **kwargs):
    request = strategy.request
    intent = request.session.get(INTENT)
    linking = intent is not None and intent['state'] == backend.get_request_state()
    if linking:
        # The library has atomically consumed this state's nonce before the pipeline.
        request.session.pop(INTENT)
        if (not user or intent['user'] != user.pk or intent['session'] != request.session.session_key
                or intent['expires'] <= time()):
            return refuse(request, 'Запрос привязки истёк. Начните его заново в профиле.')
    elif user is not None:
        return refuse(request, 'Для привязки Яндекс ID используйте форму в профиле.')

    lock_keys(digest('yandex-uid', uid))
    links = UserSocialAuth.objects.filter(provider=PROVIDER)
    social = links.filter(uid=uid).first()
    if social:
        backend.validate_social_auth(social, response)
        owner = User.objects.select_for_update().filter(pk=social.user_id).first()
        if not owner or not owner.is_active or (linking and (owner.pk != user.pk or not can_link(owner))):
            return refuse(request, 'Вход или привязка этого Яндекс ID недоступны.')
        return {'user': owner, 'social': social, 'is_new': False, 'new_association': False}

    email = provider_email(backend, response)
    if not email:
        return refuse(request, 'Яндекс не предоставил подходящий email. Проверьте разрешения или войдите по паролю.')
    if linking:
        user = User.objects.select_for_update().filter(pk=user.pk).first()
        if (not user or not can_link(user) or normalize_email(user.email) != email
                or links.filter(user=user).exists()):
            return refuse(request, 'Проверьте, что адрес Яндекс ID совпадает с адресом аккаунта и привязка доступна.')
    elif users_by_email(email).exists():
        return refuse(request, 'Войдите в существующий аккаунт и привяжите Яндекс ID в профиле.')

    try:
        with transaction.atomic():
            if not linking:
                username = get_username(strategy, details, backend)['username']
                user = User.objects.create_user(username=username, email=email)
            social = UserSocialAuth.create_social_auth(user, uid, PROVIDER, id_key=id_key)
    except IntegrityError:
        return refuse(request, 'Не удалось создать аккаунт или привязку. Войдите в существующий аккаунт или повторите вход.')
    return {'user': user, 'social': social, 'is_new': not linking, 'new_association': True}
