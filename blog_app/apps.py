from django.apps import AppConfig
from django.core.checks import Error, register
from django.core.exceptions import ImproperlyConfigured


class BlogAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'blog_app'
    verbose_name = 'Блог'

    def ready(self):
        register(check_private_blog_storage)


def check_private_blog_storage(app_configs, **kwargs):
    from .images import private_blog_storage

    try:
        private_blog_storage().location
    except (ImproperlyConfigured, OSError, RuntimeError) as exc:
        return [Error(str(exc), id='blog_app.E001')]
    return []
