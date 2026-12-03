"""Use PostgreSQL's own collation for both comparisons and the unique index."""
from django.contrib.auth.models import User
from django.db import connection
from django.db.models import F, Func, Value
from django.db.models.functions import Lower


# Match str.strip(), which Django's email form fields apply before validation.
EMAIL_PADDING = (' \t\n\v\f\r\x1c\x1d\x1e\x1f\x85\xa0\u1680'
                 '\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a'
                 '\u2028\u2029\u202f\u205f\u3000')


def normalize_email(value):
    with connection.cursor() as cursor:
        cursor.execute('SELECT lower(btrim(%s, %s))', [value, EMAIL_PADDING])
        return cursor.fetchone()[0]


def email_expression():
    return Lower(Func(F('email'), Value(EMAIL_PADDING), function='BTRIM'))


def users_by_email(value):
    canonical = normalize_email(value)
    if not canonical:
        return User.objects.none()
    return User.objects.alias(email_key=email_expression()).exclude(email_key='').filter(email_key=canonical)
