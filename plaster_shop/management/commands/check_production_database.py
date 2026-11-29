from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection


class Command(BaseCommand):
    help = "Check production Django and PostgreSQL settings before starting Gunicorn."

    def handle(self, *args, **options):
        if settings.DEBUG is not False:
            raise CommandError("Production requires DEBUG=False.")

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT current_database(), current_user, session_user,
                           r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
                               OR r.rolreplication OR r.rolbypassrls,
                           EXISTS (
                               SELECT FROM pg_auth_members AS m WHERE m.member = r.oid
                           ),
                           pg_has_role(r.oid, 'pg_database_owner', 'MEMBER')
                    FROM pg_roles AS r
                    WHERE r.rolname = session_user
                    """
                )
                role = cursor.fetchone()
        except DatabaseError:
            raise CommandError("Could not verify the production database connection.") from None

        expected_user = connection.settings_dict["USER"]
        expected_database = connection.settings_dict["NAME"]
        if role != (expected_database, expected_user, expected_user, False, False, False):
            raise CommandError("Production database must use the expected limited Django role and database.")

        self.stdout.write("DEBUG=False. Production database role verified.")
