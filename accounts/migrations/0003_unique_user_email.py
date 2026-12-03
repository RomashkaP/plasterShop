from django.db import migrations


# Frozen independently of application code so this migration remains reproducible.
PADDING = (r" \t\n\013\f\r\034\035\036\037\u0085\u00a0\u1680"
           r"\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
           r"\u2028\u2029\u202f\u205f\u3000")
KEY = f"lower(btrim(email, E'{PADDING}'))"
CHECK = f"""
    SELECT count(*) FROM (
        SELECT 1 FROM auth_user WHERE {KEY} <> ''
        GROUP BY {KEY} HAVING count(*) > 1
    ) AS conflicts
"""


def check_duplicates(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(CHECK)
        count, = cursor.fetchone()
        if count:
            raise RuntimeError(f'Email uniqueness preflight failed: {count} conflicting groups.')


class Migration(migrations.Migration):
    dependencies = [('accounts', '0002_pending_registration'), ('auth', '0012_alter_user_first_name_max_length')]
    operations = [
        migrations.RunSQL('LOCK TABLE auth_user IN SHARE MODE', migrations.RunSQL.noop),
        migrations.RunPython(check_duplicates, migrations.RunPython.noop),
        migrations.RunSQL(
            f"CREATE UNIQUE INDEX accounts_user_email_key ON auth_user ({KEY}) WHERE {KEY} <> ''",
            'DROP INDEX accounts_user_email_key',
        ),
    ]
