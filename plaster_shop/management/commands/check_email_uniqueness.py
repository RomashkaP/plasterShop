from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from accounts.identity import email_expression


class Command(BaseCommand):
    help = 'Check for conflicting nonempty user emails without printing personal data.'

    def handle(self, *args, **options):
        conflicts = (
            User.objects.annotate(email_key=email_expression())
            .exclude(email_key='')
            .values('email_key')
            .annotate(total=Count('pk'))
            .filter(total__gt=1)
            .order_by()
        )
        count = conflicts.count()
        if count:
            raise CommandError(f'Групп с конфликтующими email: {count}.')
        self.stdout.write('Конфликтов email не обнаружено.')
