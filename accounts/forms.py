from django import forms
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.contrib.auth.password_validation import validate_password
from .identity import normalize_email, users_by_email

# Форма для регистрации пользователя.
class CustomRegisterForm(forms.Form):
    first_name = forms.CharField(max_length=35, label='Имя')
    last_name = forms.CharField(max_length=35, label='Фамилия')
    username = forms.CharField(max_length=50, label='Псевдоним')
    email = forms.EmailField(max_length=254, label='Email')
    password1 = forms.CharField(
        label='Пароль',
        widget=forms.PasswordInput,
        strip=False,
    )
    password2 = forms.CharField(
        label='Подтверждение пароля',
        widget=forms.PasswordInput,
        strip=False,
    )

    def clean_username(self):
        username = User.normalize_username(self.cleaned_data['username'])
        if len(username) > 50:
            raise ValidationError('Псевдоним слишком длинный.')
        if User.objects.filter(username=username).exists():
            raise ValidationError('Пользователь с таким псевдонимом уже зарегистрирован.')
        return username

    def clean_email(self):
        email = normalize_email(self.cleaned_data['email'])
        if users_by_email(email).exists():
            raise ValidationError('Пользователь с таким email уже зарегистрирован.')
        return email

    def clean(self):
        data = super().clean()
        if 'password1' in data:
            user = User(**{field: data[field] for field in
                           ('username', 'email', 'first_name', 'last_name') if field in data})
            try:
                validate_password(data['password1'], user)
            except ValidationError as exc:
                self.add_error('password1', exc)
        return data

    def clean_password2(self):
        password1 = self.cleaned_data.get('password1')
        password2 = self.cleaned_data.get('password2')
        if password1 and password2 and password1 != password2:
            raise ValidationError('Пароли не совпадают.')
        return password2

# Форма для кода подтверждения.
class EmailVerificationForm(forms.Form):
    code = forms.RegexField(regex=r'^[0-9]{6}\Z',
        label='Код подтверждения',
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={'placeholder': '123456'})
    )

# Форма для логина.
class LoginForm(forms.Form):
    email = forms.EmailField(max_length=254, label='Email')
    password = forms.CharField(
        label='Пароль',
        widget=forms.PasswordInput,
        strip=False,
    )

# Форма для ввода нового имени пользователя
class ChangeUsernameForm(forms.Form):
    username = forms.CharField(max_length=50, label='Новое имя пользователя')

    def clean_username(self):
        username = self.cleaned_data['username']
        if User.objects.filter(username=username).exists():
            raise ValidationError('Пользователь с таким именем уже зарегистрирован.')
        return username
