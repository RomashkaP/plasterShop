import logging

from django.conf import settings
from django.contrib.auth import views
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.http import HttpResponseRedirect
from django.template.loader import render_to_string
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .email import send_account_email
from .models import RegistrationEvent
from .identity import normalize_email, users_by_email
from .registration import RegistrationError, check_send_budget, digest, lock_keys, source_address


logger = logging.getLogger(__name__)


def eligible_user(email):
    # Include inactive and privileged records when checking ambiguity.
    matches = list(users_by_email(email).order_by('pk')[:2])
    if len(matches) != 1:
        return None
    user = matches[0]
    if user.is_active and not user.is_staff and not user.is_superuser and user.has_usable_password():
        return user
    return None


class AccountPasswordResetForm(PasswordResetForm):
    def get_users(self, email):
        user = eligible_user(email)
        if user is not None:
            yield user

    @sensitive_variables()
    def send_mail(self, subject_template_name, email_template_name, context,
                  from_email, to_email, html_email_template_name=None):
        subject = ''.join(render_to_string(subject_template_name, context).splitlines())
        body = render_to_string(email_template_name, context)
        html_body = render_to_string(html_email_template_name, context) if html_email_template_name else None
        try:
            send_account_email(subject, body, to_email, html_message=html_body)
        except (OSError, RuntimeError, ValueError, ImproperlyConfigured):
            # Match the public response for an address that cannot receive a reset.
            logger.warning('Password reset email delivery failed.')


class AccountPasswordResetView(views.PasswordResetView):
    form_class = AccountPasswordResetForm
    token_generator = default_token_generator
    template_name = 'accounts/password_reset_form.html'
    email_template_name = 'accounts/password_reset_email.txt'
    html_email_template_name = 'accounts/password_reset_email.html'
    subject_template_name = 'accounts/password_reset_subject.txt'
    success_url = reverse_lazy('password_reset_done')

    def form_valid(self, form):
        email_key = digest('reset-email', normalize_email(form.cleaned_data['email']))
        source_key = digest('reset-source', source_address(self.request))
        with transaction.atomic():
            lock_keys(email_key, source_key)
            try:
                check_send_budget(email_key, source_key, timezone.now(), kind='reset')
            except RegistrationError:
                return HttpResponseRedirect(self.get_success_url())
            RegistrationEvent.objects.create(kind='reset', email_key=email_key, source_key=source_key)

        # Commit the quota before SMTP, with no database locks held during delivery.
        domain = settings.PASSWORD_RESET_DOMAIN
        form.save(
            domain_override=domain,
            use_https=bool(domain) or self.request.is_secure(),
            token_generator=self.token_generator,
            email_template_name=self.email_template_name,
            subject_template_name=self.subject_template_name,
            html_email_template_name=self.html_email_template_name,
            request=self.request,
        )
        return HttpResponseRedirect(self.get_success_url())


class AccountPasswordResetConfirmView(views.PasswordResetConfirmView):
    template_name = 'accounts/password_reset_confirm.html'
    success_url = reverse_lazy('password_reset_complete')
    token_generator = default_token_generator
    post_reset_login = False

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        candidate = eligible_user(user.email) if user and user.email else None
        return user if candidate and candidate.pk == user.pk else None

    @sensitive_variables()
    @transaction.atomic
    def form_valid(self, form):
        locked_user = User.objects.select_for_update().filter(pk=self.user.pk).first()
        candidate = eligible_user(locked_user.email) if locked_user and locked_user.email else None
        if (candidate is None or candidate.pk != locked_user.pk
                or not self.token_generator.check_token(locked_user, self.request.session.get(views.INTERNAL_RESET_SESSION_TOKEN))):
            self.request.session.pop(views.INTERNAL_RESET_SESSION_TOKEN, None)
            self.validlink = False
            return self.render_to_response(self.get_context_data(form=None))
        form.user = locked_user
        return super().form_valid(form)
