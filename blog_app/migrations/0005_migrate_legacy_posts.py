from itertools import islice

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import F
from django.utils.text import Truncator


def legacy_excerpt(text):
    return Truncator(text.strip()).chars(180)


def copy_legacy_posts(apps, schema_editor):
    alias = schema_editor.connection.alias
    posts = apps.get_model('blog_app', 'Post').objects.using(alias)
    blocks = apps.get_model('blog_app', 'PostBlock').objects.using(alias)
    old_posts = posts.filter(status='draft')
    source = old_posts.only('id', 'text', 'time_in').order_by('pk').iterator(chunk_size=100)
    while batch := list(islice(source, 100)):
        for post in batch:
            post.status = 'published'
            post.published_at = post.time_in
            post.excerpt = legacy_excerpt(post.text)
        blocks.bulk_create([
            blocks.model(post_id=post.pk, kind='text', position=1, text=post.text, plain_text=True)
            for post in batch
        ])
        posts.bulk_update(batch, ['status', 'published_at', 'excerpt'])


def restore_legacy_schema(apps, schema_editor):
    alias = schema_editor.connection.alias
    posts = apps.get_model('blog_app', 'Post').objects.using(alias)
    blocks = apps.get_model('blog_app', 'PostBlock').objects.using(alias)
    compatible_posts = posts.filter(status='published', published_at=F('time_in'), cover='',
                                    cover_focus_x=50, cover_focus_y=50, blocks__plain_text=True)
    original_blocks = blocks.filter(kind='text', position=1, text=F('post__text'), plain_text=True,
                                    image='', caption='', alt_text='', decorative=False)
    if (posts.exclude(pk__in=compatible_posts.values('pk')).exists()
            or blocks.exclude(pk__in=original_blocks.values('pk')).exists()
            or any(post.excerpt != legacy_excerpt(post.text)
                   for post in posts.only('excerpt', 'text').iterator(chunk_size=100))):
        raise IrreversibleError('The blog contains editor data. Restore from a verified backup before downgrading.')

    blocks.filter(plain_text=True).delete()
    posts.update(status='draft', published_at=None, excerpt='')


class Migration(migrations.Migration):
    dependencies = [('blog_app', '0004_blog_editor')]

    operations = [migrations.RunPython(copy_legacy_posts, restore_legacy_schema)]
