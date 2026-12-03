from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0003_unique_user_email'),
        ('social_django', '0022_nonce_timestamp_index'),
    ]
    operations = [
        migrations.RunSQL(
            """
            UPDATE social_auth_usersocialauth
            SET extra_data = extra_data - ARRAY['access_token', 'refresh_token', 'oauth_token']
            WHERE provider = 'yandex-oauth2'
              AND jsonb_typeof(extra_data) = 'object'
              AND extra_data ?| ARRAY['access_token', 'refresh_token', 'oauth_token']
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
