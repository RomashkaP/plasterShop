from django.contrib.auth.views import PasswordResetCompleteView, PasswordResetDoneView
from django.urls import path
from .password_reset import AccountPasswordResetConfirmView, AccountPasswordResetView
from .views import *
from .yandex import begin_link



urlpatterns = [
    path('link-yandex/', begin_link, name='link_yandex'),
    path('password-reset/', AccountPasswordResetView.as_view(), name='password_reset'),
    path('password-reset/done/', PasswordResetDoneView.as_view(
        template_name='accounts/password_reset_done.html'), name='password_reset_done'),
    path('password-reset/complete/', PasswordResetCompleteView.as_view(
        template_name='accounts/password_reset_complete.html'), name='password_reset_complete'),
    path('password-reset/confirm/<uidb64>/<token>/', AccountPasswordResetConfirmView.as_view(),
         name='password_reset_confirm'),
    # Страница регистрации.
    path('registration/', register, name='registration'),
    # Проверка кода подтвеждения эл.почты.
    path('email_code_confirmation/', email_code_confirmation_view, name='email_code_confirmation'),
    # Повторная отправка кода подтверждения эл.почты.
    path('send_conf_code_again/', send_confirmation_code_again, name='send_conf_code_again'),
    # Страница пользователя.
    path('profile_page/', profile_page_view, name='profile_page'),
    # Авторизация.
    path('login/', login_view, name='login'),
    # Выход из профиля.
    path('logout/', logout_view, name='logout'),
    # Отправка кода подтверждения для сброса пароля.
    path('send_code_reset_password/', password_recovery_unavailable, name='send_code_reset_password'),
    # Потверждение кода для сброса пароля.
    path('confirmation_code_reset_password/', password_recovery_unavailable, name='confirmation_code_reset_password'),
    # Смена пароля.
    path('reset_password/', password_recovery_unavailable, name='reset_password'),
    # Смена имени пользователя.
    path('change_username/', change_username, name='change_username'),
    ]
