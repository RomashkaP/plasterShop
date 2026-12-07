from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from .forms import ChangeUsernameForm, CustomRegisterForm, EmailVerificationForm, LoginForm
from .registration import DeliveryError, INVALID_MESSAGE, SESSION_KEY, RegistrationError, confirm, issue_code
from .password_login import authenticate_email
from .yandex import PROVIDER, can_link


@sensitive_post_parameters('password1', 'password2')
def register(request):
    form = CustomRegisterForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            issue_code(request, form.cleaned_data)
        except DeliveryError as exc:
            messages.error(request, str(exc))
            return redirect('email_code_confirmation')
        except RegistrationError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, 'Проверьте почту и введите код подтверждения.')
            return redirect('email_code_confirmation')
    return render(request, 'accounts/registration_page.html', {'form': form})


@sensitive_post_parameters('code')
def email_code_confirmation_view(request):
    form = EmailVerificationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        user = confirm(request, form.cleaned_data['code'])
        if user is not None:
            request.session.pop(SESSION_KEY, None)
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            return redirect('profile_page')
        form.add_error('code', INVALID_MESSAGE)
    return render(request, 'accounts/email_code_confirmation_page.html', {'form': form})


@require_POST
def send_confirmation_code_again(request):
    try:
        issue_code(request)
    except RegistrationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Код отправлен.')
    return redirect('email_code_confirmation')


# Представление для страницы профиля.
@login_required
def profile_page_view(request):
    linked = request.user.social_auth.filter(provider=PROVIDER).exists()
    return render(request, 'accounts/profile_page.html', {'can_link_yandex': can_link(request.user) and not linked})


# Представление для авторизации
@sensitive_post_parameters('password')
def login_view(request):
    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            password = form.cleaned_data['password']
            user = authenticate_email(request, email, password)

            if user is not None:# Если пользователь существует и пароли совпадают:
                login(request, user)# Логиним.
                return redirect('profile_page')
            else:
                messages.error(request, 'Неверно введен email или пароль. Попробуйте снова.')
                return redirect('login')
    else:
        form = LoginForm()
    return render(request, 'accounts/login_page.html', {'form': form})


# Представление для выхода из профиля.
@require_POST
def logout_view(request):
    logout(request)
    return redirect('showcase_list')


def password_recovery_unavailable(request):
    request.session.pop('reset_user_id', None)
    messages.info(request, 'Восстановление пароля временно недоступно.')
    return redirect('login')

# Представление для смены имени пользователя                
@login_required
def change_username(request):
    if request.method == 'POST':
        form = ChangeUsernameForm(request.POST)
        if form.is_valid():
            new_username = form.cleaned_data['username']
            user = request.user
            user.username = new_username
            try:
                with transaction.atomic():
                    user.save(update_fields=['username'])
            except IntegrityError as exc:
                if exc.__cause__.diag.constraint_name != 'auth_user_username_key':
                    raise
                user.refresh_from_db(fields=['username'])
                form.add_error('username', 'Пользователь с таким именем уже зарегистрирован.')
            else:
                messages.success(request, 'Имя пользователя успешно изменено.')
                return redirect('profile_page')
    else:
        form = ChangeUsernameForm()
    return render(request, 'accounts/change_username_page.html', {'form': form})




