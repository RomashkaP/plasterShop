from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from .models import Post
from .tests import upload


class BlogMigrationTests(TransactionTestCase):
    previous = ('blog_app', '0003_alter_comment_options_alter_post_options_and_more')
    current = ('blog_app', '0005_migrate_legacy_posts')

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def test_migration_and_rollback_keep_legacy_records_and_urls(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        public = root / 'public'
        private = root / 'private'
        self.enterContext(override_settings(MEDIA_ROOT=public, BLOG_PRIVATE_MEDIA_ROOT=private))
        photo = public / 'post_images' / 'synthetic.png'
        photo.parent.mkdir(parents=True)
        original_bytes = upload().read()
        photo.write_bytes(original_bytes)

        user = get_user_model().objects.create(username='migration-reader')
        original_text = 'Строка\r\nВторая\n\n**Буквальные звёздочки**\n<script>x</script>\n' + 'а' * 12_001
        old_apps = self.migrate(self.previous)
        self.addCleanup(self.migrate, self.current)
        old_model = old_apps.get_model('blog_app', 'Post')
        old_post = old_model.objects.create(title='Старая статья', text=original_text, image='post_images/synthetic.png', views=17)
        old_comment = old_apps.get_model('blog_app', 'Comment').objects.create(post_id=old_post.pk, user_id=user.pk,
                                                                                text='Старый комментарий')

        self.migrate(self.current)
        migrated = Post.objects.get(pk=old_post.pk)
        self.assertEqual(migrated.status, Post.Status.PUBLISHED)
        self.assertEqual(migrated.published_at, old_post.time_in)
        self.assertEqual(migrated.time_in, old_post.time_in)
        self.assertEqual(migrated.views, 17)
        self.assertEqual(migrated.title, old_post.title)
        self.assertEqual(migrated.text, original_text)
        self.assertEqual(migrated.blocks.get().text, original_text)
        self.assertEqual(migrated.image.name, old_post.image.name)
        self.assertEqual(migrated.comments.get().pk, old_comment.pk)
        self.assertEqual(migrated.comments.get().time_in, old_comment.time_in)
        self.assertEqual(migrated.cover_url, '/media/post_images/synthetic.png')
        self.assertEqual(photo.read_bytes(), original_bytes)
        self.assertFalse(private.exists())
        url = reverse('post_detail', args=[old_post.pk])
        self.assertEqual(url, f'/blog/post_list/{old_post.pk}/')
        response = self.client.get(url)
        self.assertContains(response, '**Буквальные звёздочки**')
        self.assertContains(response, '&lt;script&gt;x&lt;/script&gt;')
        self.assertContains(response, 'Старый комментарий')
        self.assertLess(response.content.index(b'/media/post_images/synthetic.png'),
                        response.content.index('Строка'.encode()))
        self.assertContains(self.client.get(reverse('post_list')), old_post.title)

        old_apps = self.migrate(self.previous)
        restored = old_apps.get_model('blog_app', 'Post').objects.get(pk=old_post.pk)
        self.assertEqual((restored.title, restored.text, restored.time_in, restored.views, restored.image.name),
                         (old_post.title, original_text, old_post.time_in, 18, old_post.image.name))
        self.assertTrue(old_apps.get_model('blog_app', 'Comment').objects.filter(pk=old_comment.pk).exists())
        self.assertEqual(photo.read_bytes(), original_bytes)
        self.migrate(self.current)
        self.assertEqual(Post.objects.get(pk=old_post.pk).blocks.count(), 1)

    def test_rollback_refuses_new_editor_data(self):
        draft = Post.objects.create(title='Приватный черновик')
        with self.assertRaises(IrreversibleError):
            self.migrate(self.previous)
        self.assertEqual(Post.objects.get(pk=draft.pk).status, Post.Status.DRAFT)

    def test_legacy_output_without_blocks(self):
        post = Post.objects.create(title='Старый текст', text='Первая строка\nВторая строка',
                                   image='post_images/old.png', status='published')
        response = self.client.get(reverse('post_detail', args=[post.pk]))
        self.assertContains(response, '/media/post_images/old.png')
        self.assertContains(response, 'Первая строка<br>Вторая строка', html=True)
