from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class DemoCommand(BaseCommand):
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Проверить данные без изменений.')
        parser.add_argument('--allow-production', action='store_true', help='Разрешить запись при DEBUG=False.')

    def require_write_permission(self, options):
        if not settings.DEBUG and not options['dry_run'] and not options['allow_production']:
            raise CommandError('Для записи при DEBUG=False требуется --allow-production.')
