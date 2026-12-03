from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import PendingRegistration, RegistrationEvent


class Command(BaseCommand):
    help = 'Remove expired pending registrations and throttle events older than two hours.'

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(hours=2)
        pending, _ = PendingRegistration.objects.filter(created_at__lt=cutoff).delete()
        events, _ = RegistrationEvent.objects.filter(created_at__lt=cutoff).delete()
        self.stdout.write(f'Removed {pending} expired registrations and {events} throttle events.')
