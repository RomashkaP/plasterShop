import base64
import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier, local
from time import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connections, transaction, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from requests import Response
from requests.exceptions import ConnectionError as ProviderConnectionError
from social_core.backends.yandex import YandexOAuth2
from social_django.models import UserSocialAuth

from .identity import normalize_email, users_by_email
from .models import PendingRegistration
from .password_reset import eligible_user
from .test_registration import form_data
from .yandex import INTENT


PASSWORD = 'fixture-identity-password!'
EMAIL = 'first.last+news@example.test'
PROVIDER = 'yandex-oauth2'


class ProviderFixture:
    def setUp(self):
        super().setUp()
        self.thread_data = local()
        self.profile = {'id': '123', 'default_email': EMAIL, 'display_name': 'example'}
        self.enterContext(override_settings(SOCIAL_AUTH_YANDEX_OAUTH2_KEY='fixture',
                                           SOCIAL_AUTH_YANDEX_OAUTH2_SECRET='fixture'))
        self.provider = self.enterContext(
            patch('requests.sessions.Session.request', autospec=True, side_effect=self.reply)
        )
        self.enterContext(patch('accounts.registration.send_account_email'))

    def reply(self, session, method, url, **kwargs):
        host = urlsplit(url).hostname
        if host == 'oauth.yandex.com' and url.endswith('/token'):
            payload = {'access_token': 'mock-access', 'refresh_token': 'mock-refresh', 'token_type': 'Bearer'}
        else:
            self.assertEqual(host, 'login.yandex.ru')
            self.assertEqual(kwargs['params'], {'format': 'json'})
            self.assertEqual(kwargs['headers']['Authorization'], 'OAuth mock-access')
            payload = getattr(self.thread_data, 'profile', self.profile)
        response = Response()
        response.url = url
        response.status_code = 200
        response._content = json.dumps(payload).encode()
        return response

    def begin(self, client, link=False):
        url = reverse('link_yandex') if link else reverse('social:begin', args=[PROVIDER])
        response = client.post(url, {'password': PASSWORD} if link else {})
        return parse_qs(urlsplit(response.url).query)['state'][0]

    def complete(self, client, state):
        return client.get(reverse('social:complete', args=[PROVIDER]), {'state': state, 'code': 'fixture'})

    def complete_with_profile(self, client, state, **fields):
        self.thread_data.profile = {**self.profile, **fields}
        return self.complete(client, state)

    def register_pending(self, client):
        data = {**form_data(), 'email': EMAIL.upper()}
        with patch('accounts.registration.secrets.randbelow', return_value=7):
            client.post(reverse('registration'), data)
        self.assertTrue(PendingRegistration.objects.filter(email=EMAIL).exists())


class IdentityTests(ProviderFixture, TestCase):
    def test_index_and_lookup_share_normalization(self):
        owner = User.objects.create_user('one', email=EMAIL)
        User.objects.filter(pk=owner.pk).update(email='\u00a0\t' + EMAIL.upper() + '\u2009')
        self.assertEqual(users_by_email(EMAIL).get(), owner)
        self.assertEqual(normalize_email(EMAIL.upper()), EMAIL)
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user('two', email=EMAIL)
        User.objects.create_user('noemail')
        User.objects.create_user('spaces', email=' ')
        User.objects.create_user('different', email='firstlast@example.test')

    def test_existing_link_survives_email_change_and_block(self):
        self.complete(self.client, self.begin(self.client))
        link = UserSocialAuth.objects.get()
        self.assertFalse(link.user.has_usable_password())
        self.assertEqual(link.user.email, EMAIL)
        self.profile['default_email'] = 'new@example.test'
        another = Client()
        self.complete(another, self.begin(another))
        self.assertEqual(another.session['_auth_user_id'], str(link.user_id))
        link.user.refresh_from_db()
        self.assertEqual(link.user.email, EMAIL)
        User.objects.filter(pk=link.user_id).update(is_active=False)
        blocked = Client()
        self.complete(blocked, self.begin(blocked))
        self.assertNotIn('_auth_user_id', blocked.session)
        self.assertEqual(User.objects.count(), 1)

    def test_no_auto_merge_even_for_admin_or_blocked(self):
        owner = User.objects.create_user('local', email=EMAIL.upper(), password=PASSWORD)
        for flags in ({}, {'is_staff':True, 'is_superuser':True}, {'is_active':False}):
            User.objects.filter(pk=owner.pk).update(**flags)
            self.complete(self.client, self.begin(self.client))
            self.assertNotIn('_auth_user_id', self.client.session)
            self.assertFalse(UserSocialAuth.objects.exists())
        self.assertEqual(User.objects.count(), 1)

    def test_missing_or_invalid_email(self):
        for email in ('', None, 'broken'):
            self.profile['default_email'] = email
            self.complete(self.client, self.begin(self.client))
        self.assertFalse(User.objects.exists())

    def test_local_login_normalizes_email_and_rejects_invalid_input(self):
        user = User.objects.create_user('local', email=EMAIL.upper(), password=PASSWORD)
        url = reverse('login')
        self.assertEqual(self.client.post(url, {'email': 'invalid', 'password': PASSWORD}).status_code, 200)
        self.client.post(url, {'email': EMAIL, 'password': PASSWORD})
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))

    def test_pending_is_not_an_account_or_proof_of_ownership(self):
        pending_client = Client()
        self.register_pending(pending_client)
        self.complete(self.client, self.begin(self.client))
        pending_client.post(reverse('email_code_confirmation'), {'code':'000007'})
        self.assertNotIn('_auth_user_id', pending_client.session)
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(User.objects.get().has_usable_password())

    def test_link_authentication_and_conflicts(self):
        user = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        self.client.force_login(user)
        self.complete(self.client, self.begin(self.client))
        self.assertFalse(UserSocialAuth.objects.exists())
        self.client.post(reverse('link_yandex'), {'password':'wrong'})
        self.assertNotIn(INTENT, self.client.session)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(user)
        self.assertEqual(csrf.post(reverse('link_yandex'), {'password':PASSWORD}).status_code, 403)
        self.assertEqual(self.client.get(reverse('link_yandex')).status_code, 405)
        self.profile['default_email'] = 'different@example.test'
        self.complete(self.client, self.begin(self.client, link=True))
        self.assertFalse(UserSocialAuth.objects.exists())
        self.profile['default_email'] = EMAIL.upper()
        state = self.begin(self.client, link=True)
        self.complete(self.client, state)
        self.assertEqual(UserSocialAuth.objects.get().user_id, user.pk)
        self.assertNotIn(INTENT, self.client.session)
        self.assertEqual(self.complete(self.client, state).status_code, 403)
        other = User.objects.create_user('other', email='other@example.test', password=PASSWORD)
        self.client.force_login(other)
        self.profile['default_email'] = other.email
        self.complete(self.client, self.begin(self.client, link=True))
        self.assertEqual(UserSocialAuth.objects.get().user_id, user.pk)

    def test_intent_requires_same_session_state_and_freshness(self):
        user = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        self.client.force_login(user)
        state = self.begin(self.client, link=True)
        other = Client()
        other.force_login(user)
        self.assertEqual(self.complete(other, state).status_code, 403)
        self.complete(self.client, self.begin(self.client))
        self.assertFalse(UserSocialAuth.objects.exists())
        state = self.begin(self.client, link=True)
        session = self.client.session
        session[INTENT] = {**session[INTENT], 'expires':0}
        session.save()
        self.complete(self.client, state)
        self.assertFalse(UserSocialAuth.objects.exists())

    def test_privileged_links_cannot_be_created(self):
        user = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        self.client.force_login(user)
        state = self.begin(self.client, link=True)
        User.objects.filter(pk=user.pk).update(is_staff=True)
        self.complete(self.client, state)
        self.assertFalse(UserSocialAuth.objects.exists())
        for flags in ({'is_staff':True}, {'is_staff':False, 'is_superuser':True}):
            User.objects.filter(pk=user.pk).update(**flags)
            self.client.post(reverse('link_yandex'), {'password':PASSWORD})
            self.assertNotIn(INTENT, self.client.session)

    def test_existing_privileged_link_keeps_its_owner(self):
        user = User.objects.create_user('operator', email=EMAIL, password=PASSWORD, is_staff=True)
        UserSocialAuth.create_social_auth(user, self.profile['id'], PROVIDER, id_key='id')
        self.profile['default_email'] = ''
        self.complete(self.client, self.begin(self.client))
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))
        self.assertEqual(UserSocialAuth.objects.get().user_id, user.pk)


class OAuthRegressionTests(ProviderFixture, TestCase):
    def test_pkce_uses_verifier_from_the_requested_state(self):
        url = reverse('social:begin', args=[PROVIDER])
        first, second = (
            parse_qs(urlsplit(self.client.post(url).url).query) for _ in range(2)
        )
        transactions = self.client.session
        first_state, second_state = first['state'][0], second['state'][0]
        first_verifier = transactions[YandexOAuth2().transaction_key(first_state)]['code_verifier']
        second_verifier = transactions[YandexOAuth2().transaction_key(second_state)]['code_verifier']
        self.assertNotEqual(first_verifier, second_verifier)
        self.assertRegex(first_verifier, r'^[A-Za-z0-9._~-]{43,128}$')
        challenge = base64.urlsafe_b64encode(hashlib.sha256(first_verifier.encode()).digest())
        self.assertEqual(first['code_challenge'], [challenge.decode().rstrip('=')])
        self.assertEqual(first['code_challenge_method'], ['S256'])
        self.assertNotIn('code_verifier', first)

        def reply(session, method, url, **kwargs):
            if url.endswith('/token'):
                self.assertEqual(method, 'POST')
                self.assertEqual(kwargs['data']['code_verifier'], first_verifier)
                self.assertIsNone(kwargs['params'])
            return self.reply(session, method, url, **kwargs)

        self.provider.side_effect = reply
        self.complete(self.client, first_state)
        self.assertIn('_auth_user_id', self.client.session)
        self.assertNotIn(YandexOAuth2().transaction_key(first_state), self.client.session)

    def test_missing_pkce_verifier_stops_before_provider_requests(self):
        state = self.begin(self.client)
        session = self.client.session
        key = YandexOAuth2().transaction_key(state)
        transaction_data = session[key]
        del transaction_data['code_verifier']
        session[key] = transaction_data
        session.save()
        with patch('requests.sessions.Session.request') as provider:
            self.assertEqual(self.complete(self.client, state).status_code, 403)
        provider.assert_not_called()
        self.assert_no_identity(self.client)

    def test_tokens_are_not_stored_on_first_or_repeat_login(self):
        self.complete(self.client, self.begin(self.client))
        link = UserSocialAuth.objects.get(provider=PROVIDER, uid=self.profile['id'])
        self.assertEqual(link.extra_data, {})
        link.extra_data = {'metadata': 'keep'}
        link.save(update_fields=['extra_data'])
        other = Client()
        self.complete(other, self.begin(other))
        self.assertEqual(other.session['_auth_user_id'], str(link.user_id))
        link.refresh_from_db()
        self.assertEqual(link.extra_data, {'metadata': 'keep'})

    def test_explicit_link_does_not_store_tokens(self):
        owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        self.client.force_login(owner)
        self.complete(self.client, self.begin(self.client, link=True))
        link = UserSocialAuth.objects.get(provider=PROVIDER, uid=self.profile['id'])
        self.assertEqual(link.user_id, owner.pk)
        self.assertEqual(link.extra_data, {})

    def test_logout_requires_post_and_csrf_and_invalidates_link_intent(self):
        owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        profile = client.get(reverse('profile_page'))
        csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertContains(profile, f'method="post" action="{reverse("logout")}"')
        begin = client.post(reverse('link_yandex'), {'password': PASSWORD}, HTTP_X_CSRFTOKEN=csrf)
        state = parse_qs(urlsplit(begin.url).query)['state'][0]
        self.assertIn(INTENT, client.session)

        self.assertEqual(client.get(reverse('logout')).status_code, 405)
        self.assertEqual(client.post(reverse('logout')).status_code, 403)
        self.assertEqual(client.session['_auth_user_id'], str(owner.pk))
        self.assertIn(INTENT, client.session)

        logged_out = client.post(reverse('logout'), HTTP_X_CSRFTOKEN=csrf)
        self.assertRedirects(logged_out, reverse('showcase_list'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', client.session)
        self.assertNotIn(INTENT, client.session)
        with patch('requests.sessions.Session.request') as provider:
            self.assertEqual(self.complete(client, state).status_code, 403)
        provider.assert_not_called()
        self.assertFalse(UserSocialAuth.objects.exists())

    @override_settings(SOCIAL_AUTH_YANDEX_OAUTH2_SECRET='client-secret-marker')
    def test_auth_secrets_are_excluded_from_console_logs(self):
        stream = StringIO()
        console = logging.getLogger().handlers[0]
        with patch.object(console, 'stream', stream):
            state = self.begin(self.client)
            with patch('requests.sessions.Session.request', side_effect=ProviderConnectionError(
                'unstructured-provider-marker'
            )):
                response = self.complete(self.client, state)
            self.assertGreaterEqual(response.status_code, 500)
            logging.getLogger('django.server').warning(
                'GET /social-auth/complete/yandex-oauth2/?code=code-marker&state=%s HTTP/1.1', state
            )
            logging.getLogger('urllib3.connectionpool').warning(
                "request failed: {'access_token': 'access-marker', 'refresh_token': 'refresh-marker'}"
            )
            logging.getLogger('django.security.DisallowedHost').error(
                'https://example.test/accounts/password-reset/confirm/uid/reset-marker/'
            )
            logging.getLogger('accounts.test').warning('ordinary diagnostic message')
        logs = stream.getvalue()
        for secret in (state, 'code-marker', 'access-marker', 'refresh-marker', 'client-secret-marker',
                       'reset-marker', 'unstructured-provider-marker'):
            self.assertNotIn(secret, logs)
        self.assertIn('Social authentication failure:', logs)
        self.assertIn('ordinary diagnostic message', logs)

    def assert_no_identity(self, client):
        self.assertNotIn('_auth_user_id', client.session)
        self.assertFalse(User.objects.exists())
        self.assertFalse(UserSocialAuth.objects.exists())

    def test_unchanged_uid_logs_into_same_account(self):
        self.complete(self.client, self.begin(self.client))
        link = UserSocialAuth.objects.get()
        returning = Client()
        self.complete(returning, self.begin(returning))
        self.assertEqual(returning.session['_auth_user_id'], str(link.user_id))
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(UserSocialAuth.objects.get().pk, link.pk)

    def test_new_oauth_user_has_no_administrative_permissions(self):
        self.profile.update(is_staff=True, is_superuser=True)
        self.complete(self.client, self.begin(self.client))
        user = UserSocialAuth.objects.get().user
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.groups.exists())
        self.assertFalse(user.user_permissions.exists())
        self.assertFalse(user.has_perm('auth.change_user'))

    def test_missing_and_invalid_state_stop_before_provider_requests(self):
        for case in ('missing_parameter', 'missing_session', 'mismatch'):
            with self.subTest(case=case):
                client = Client()
                state = self.begin(client) if case != 'missing_session' else 'unknown-state'
                params = {'code': 'fixture'}
                if case != 'missing_parameter':
                    params['state'] = state if case == 'missing_session' else state + '-wrong'
                with patch('requests.sessions.Session.request') as provider:
                    response = client.get(reverse('social:complete', args=[PROVIDER]), params)
                self.assertEqual(response.status_code, 400 if case == 'missing_parameter' else 403)
                provider.assert_not_called()
                self.assert_no_identity(client)

    @override_settings(SOCIAL_AUTH_YANDEX_OAUTH2_STATE_LIFETIME=60)
    def test_expired_state_stops_before_provider_requests(self):
        state = self.begin(self.client)
        with patch('social_core.backends.oauth._time', return_value=int(time()) + 61):
            with patch('requests.sessions.Session.request') as provider:
                response = self.complete(self.client, state)
        self.assertEqual(response.status_code, 403)
        provider.assert_not_called()
        self.assert_no_identity(self.client)

    def test_state_from_another_active_session_is_rejected(self):
        state = self.begin(self.client)
        other = Client()
        self.begin(other)
        with patch('requests.sessions.Session.request') as provider:
            response = self.complete(other, state)
        self.assertEqual(response.status_code, 403)
        provider.assert_not_called()
        self.assert_no_identity(other)
        # A rejected callback must not consume the initiating session's state.
        self.complete(self.client, state)
        self.assertIn('_auth_user_id', self.client.session)

    def test_login_callback_cannot_be_reused(self):
        state = self.begin(self.client)
        self.complete(self.client, state)
        link = UserSocialAuth.objects.get()
        with patch('requests.sessions.Session.request') as provider:
            response = self.complete(self.client, state)
        self.assertEqual(response.status_code, 403)
        provider.assert_not_called()
        self.assertEqual(self.client.session['_auth_user_id'], str(link.user_id))
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(UserSocialAuth.objects.get().pk, link.pk)

    def test_external_next_is_rejected_at_begin_and_callback(self):
        for next_url in ('https://attacker.example/steal', '//attacker.example/steal',
                         r'/\attacker.example/steal'):
            for stage in ('begin', 'callback'):
                with self.subTest(next=next_url, stage=stage):
                    client = Client()
                    response = client.post(reverse('social:begin', args=[PROVIDER]),
                                           {'next': next_url} if stage == 'begin' else {})
                    state = parse_qs(urlsplit(response.url).query)['state'][0]
                    params = {'state': state, 'code': 'fixture'}
                    if stage == 'callback':
                        params['next'] = next_url
                    response = client.get(reverse('social:complete', args=[PROVIDER]), params)
                    self.assertIn('_auth_user_id', client.session)
                    self.assertRedirects(response, '/', fetch_redirect_response=False)

    def test_provider_permission_denial_has_no_identity_side_effects(self):
        for linking in (False, True):
            with self.subTest(linking=linking):
                client = Client()
                if linking:
                    owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
                    client.force_login(owner)
                state = self.begin(client, link=linking)
                with patch('requests.sessions.Session.request') as provider:
                    response = client.get(reverse('social:complete', args=[PROVIDER]),
                                          {'state': state, 'error': 'access_denied'})
                self.assertEqual(response.status_code, 403)
                provider.assert_not_called()
                self.assertFalse(UserSocialAuth.objects.exists())
                if linking:
                    self.assertEqual(User.objects.count(), 1)
                    self.assertEqual(client.session['_auth_user_id'], str(owner.pk))
                else:
                    self.assert_no_identity(client)

    def test_link_intent_cannot_be_transferred_to_another_session(self):
        owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        self.client.force_login(owner)
        state = self.begin(self.client, link=True)
        other = Client()
        other.force_login(owner)
        # Preserve valid OAuth context so rejection exercises the intent's session binding.
        session = other.session
        key = YandexOAuth2().transaction_key(state)
        session[key] = self.client.session[key]
        session[INTENT] = self.client.session[INTENT]
        session.save()
        self.complete(other, state)
        self.assertFalse(UserSocialAuth.objects.exists())
        self.assertEqual(other.session['_auth_user_id'], str(owner.pk))
        self.assertNotIn(INTENT, other.session)

    def test_link_intent_rejects_changed_user_with_valid_oauth_context(self):
        owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        other = User.objects.create_user('other', email='other@example.test', password=PASSWORD)
        self.client.force_login(owner)
        state = self.begin(self.client, link=True)
        session = self.client.session
        session['_auth_user_id'] = str(other.pk)
        session['_auth_user_hash'] = other.get_session_auth_hash()
        session.save()
        self.profile['default_email'] = other.email
        self.complete(self.client, state)
        self.assertFalse(UserSocialAuth.objects.exists())
        self.assertEqual(self.client.session['_auth_user_id'], str(other.pk))
        self.assertNotIn(INTENT, self.client.session)

    def test_link_callback_rejects_logout_or_user_switch(self):
        owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        other = User.objects.create_user('other', email='other@example.test', password=PASSWORD)
        for action in ('logout', 'switch_user'):
            with self.subTest(action=action):
                client = Client()
                client.force_login(owner)
                state = self.begin(client, link=True)
                if action == 'logout':
                    client.logout()
                else:
                    client.force_login(other)
                with patch('requests.sessions.Session.request') as provider:
                    response = self.complete(client, state)
                self.assertEqual(response.status_code, 403)
                provider.assert_not_called()
                self.assertFalse(UserSocialAuth.objects.exists())
                self.assertNotIn(INTENT, client.session)
                if action == 'logout':
                    self.assertNotIn('_auth_user_id', client.session)
                else:
                    self.assertEqual(client.session['_auth_user_id'], str(other.pk))


class IdentityRaceTests(ProviderFixture, TransactionTestCase):
    def race(self, first, second):
        barrier = Barrier(2)
        def worker(action):
            try:
                barrier.wait(timeout=10)
                return action().status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker, action) for action in (first, second)]
            statuses = [future.result(timeout=20) for future in futures]
        self.assertTrue(all(status < 500 for status in statuses), statuses)
        return statuses

    def test_simultaneous_reuse_of_link_intent(self):
        owner = User.objects.create_user('local', email=EMAIL, password=PASSWORD)
        a, b = Client(), Client()
        a.force_login(owner)
        state = self.begin(a, link=True)
        b.cookies.update(a.cookies)
        statuses = self.race(lambda: self.complete(a, state), lambda: self.complete(b, state))
        self.assertCountEqual(statuses, [302, 403])
        self.assertEqual(UserSocialAuth.objects.get().user_id, owner.pk)

    def test_simultaneous_first_login(self):
        a, b = Client(), Client()
        first, second = self.begin(a), self.begin(b)
        self.race(lambda: self.complete(a, first), lambda: self.complete(b, second))
        self.assertEqual(User.objects.count(), 1)
        link = UserSocialAuth.objects.get()
        self.assertEqual(a.session['_auth_user_id'], str(link.user_id))
        self.assertEqual(b.session['_auth_user_id'], str(link.user_id))

    def test_oauth_and_local_confirmation(self):
        a, b = Client(), Client()
        self.register_pending(b)
        state = self.begin(a)
        self.race(lambda: self.complete(a, state),
                  lambda: b.post(reverse('email_code_confirmation'), {'code':'000007'}))
        owner = User.objects.get()
        self.assertNotEqual(owner.has_usable_password(), UserSocialAuth.objects.filter(user=owner).exists())
        self.assertNotEqual('_auth_user_id' in a.session, '_auth_user_id' in b.session)

    def test_distinct_provider_ids_cannot_claim_same_email(self):
        a, b = Client(), Client()
        first, second = self.begin(a), self.begin(b)
        self.race(lambda: self.complete_with_profile(a, first, id='111'),
                  lambda: self.complete_with_profile(b, second, id='222'))
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(UserSocialAuth.objects.count(), 1)
        self.assertNotEqual('_auth_user_id' in a.session, '_auth_user_id' in b.session)

    def test_concurrent_explicit_link(self):
        alice = User.objects.create_user('a', email=EMAIL, password=PASSWORD)
        bob = User.objects.create_user('b', email='other@example.test', password=PASSWORD)
        a, b = Client(), Client()
        a.force_login(alice)
        b.force_login(bob)
        first, second = self.begin(a, link=True), self.begin(b, link=True)
        self.race(lambda: self.complete_with_profile(a, first, default_email=alice.email),
                  lambda: self.complete_with_profile(b, second, default_email=bob.email))
        self.assertIn(UserSocialAuth.objects.get().user_id, {alice.pk, bob.pk})
        self.assertEqual(a.session['_auth_user_id'], str(alice.pk))
        self.assertEqual(b.session['_auth_user_id'], str(bob.pk))


class EmailMigrationTests(TransactionTestCase):
    def migrate(self, name):
        MigrationExecutor(connection).migrate([('accounts', name)])

    def test_conflicts_stop_migration_and_preserve_records(self):
        current = '0003_unique_user_email'
        self.migrate('0002_pending_registration')
        first = User.objects.create_user('local', email=EMAIL)
        second = User.objects.create_user('legacy', email=EMAIL.upper())
        before = list(User.objects.order_by('pk').values())
        try:
            with self.assertRaisesRegex(CommandError, 'email: 1'):
                call_command('check_email_uniqueness', stdout=StringIO())
            with self.assertRaisesRegex(RuntimeError, '1 conflicting groups'):
                self.migrate(current)
            self.assertEqual(list(User.objects.order_by('pk').values()), before)
            self.assertIsNone(eligible_user(EMAIL))
            self.assertFalse(MigrationExecutor(connection).recorder.applied_migrations().get(('accounts', current)))
        finally:
            User.objects.filter(pk=second.pk).update(email='resolved@example.test')
            self.migrate('0004_remove_yandex_tokens')
        self.assertEqual(users_by_email(EMAIL).get(), first)
        call_command('check_email_uniqueness', stdout=StringIO())


class OAuthTokenMigrationTests(TransactionTestCase):
    def test_cleanup_preserves_links_and_nonsensitive_metadata(self):
        previous = [('accounts', '0003_unique_user_email')]
        current = [('accounts', '0004_remove_yandex_tokens')]
        MigrationExecutor(connection).migrate(previous)
        try:
            owner = User.objects.create_user('local', email=EMAIL)
            extra_data = {'access_token': 'old-access', 'refresh_token': 'old-refresh',
                          'oauth_token': 'old-oauth', 'metadata': {'keep': True}}
            yandex = UserSocialAuth.objects.create(
                user=owner, provider=PROVIDER, uid='legacy', id_key='id', extra_data=extra_data
            )
            other = UserSocialAuth.objects.create(
                user=owner, provider='other', uid='legacy', extra_data=extra_data
            )
        finally:
            MigrationExecutor(connection).migrate(current)
        yandex.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((yandex.provider, yandex.uid, yandex.user_id, yandex.id_key),
                         (PROVIDER, 'legacy', owner.pk, 'id'))
        self.assertEqual(yandex.extra_data, {'metadata': {'keep': True}})
        self.assertEqual(other.extra_data, extra_data)
