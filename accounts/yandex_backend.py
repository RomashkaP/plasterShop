from social_core.backends.oauth import BaseOAuth2PKCE
from social_core.backends.yandex import YandexOAuth2


class YandexOAuth2PKCE(YandexOAuth2, BaseOAuth2PKCE):
    def user_data(self, access_token, *args, **kwargs):
        return self.get_json(
            'https://login.yandex.ru/info',
            params={'format': 'json'},
            headers={'Authorization': f'OAuth {access_token}'},
        )
