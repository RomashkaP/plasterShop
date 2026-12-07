from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image, PngImagePlugin

from .apps import check_private_blog_storage
from .forms import PostBlockForm
from .images import MAX_IMAGE_BYTES, MIB, normalize_image
from .models import MAX_BLOCKS, MAX_BLOCK_TEXT, Comment, Post, PostBlock


def upload(name='sample.png', mime='image/png', image_format='PNG', size=(24, 16)):
    data = BytesIO()
    with Image.new('RGB', size, '#287086') as image:
        if image_format == 'PNG':
            metadata = PngImagePlugin.PngInfo()
            metadata.add_text('author', 'synthetic metadata')
            image.save(data, format=image_format, pnginfo=metadata)
        else:
            image.save(data, format=image_format)
    return SimpleUploadedFile(name, data.getvalue(), content_type=mime)


def admin_payload(*blocks, initial=0, status='draft', **post_fields):
    data = {
        'title': 'Пробная статья', 'excerpt': 'Кратко об испытании',
        'cover_focus_x': '25', 'cover_focus_y': '75', 'status': status, '_continue': '1',
        'blocks-TOTAL_FORMS': str(len(blocks)), 'blocks-INITIAL_FORMS': str(initial),
    }
    data.update(post_fields)
    for index, block in enumerate(blocks):
        for field, value in block.items():
            data[f'blocks-{index}-{field}'] = value
    return data


def text_block(position=1, text='Пробный текст', **fields):
    return {'kind': 'text', 'position': position, 'text': text, **fields}


def image_block(position, **fields):
    return {'kind': 'image', 'position': position, 'alt_text': 'Пробная фотография', **fields}


class BlogTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_superuser(username='blog-owner', email='owner@example.test')
        cls.editor = users.create_user(username='blog-editor', is_staff=True)
        cls.reader = users.create_user(username='blog-reader', is_staff=True)
        cls.creator = users.create_user(username='blog-creator', is_staff=True)
        cls.publisher_only = users.create_user(username='blog-publisher-only', is_staff=True)
        cls.customer = users.create_user(username='blog-customer')
        permissions = Permission.objects.filter(content_type__app_label='blog_app')
        cls.editor.user_permissions.add(*permissions.filter(codename__in=['add_post', 'change_post']))
        cls.reader.user_permissions.add(permissions.get(codename='view_post'))
        cls.creator.user_permissions.add(permissions.get(codename='add_post'))
        cls.publisher_only.user_permissions.add(permissions.get(codename='publish_post'))
        cls.customer.user_permissions.add(permissions.get(codename='view_post'))

    def setUp(self):
        workspace = Path(self.enterContext(TemporaryDirectory()))
        self.private = workspace / 'private'
        self.media = workspace / 'public'
        self.enterContext(override_settings(MEDIA_ROOT=self.media, BLOG_PRIVATE_MEDIA_ROOT=self.private))


class EditorTests(BlogTestCase):
    add_url = reverse('admin:blog_app_post_add')

    def test_rolled_back_upload_remains_private_and_unreferenced(self):
        with transaction.atomic():
            post = Post.objects.create(title='Проверка отката', cover=upload())
            image_path = Path(post.cover.path)
            url = post.cover.url
            transaction.set_rollback(True)
        self.assertFalse(Post.objects.filter(pk=post.pk).exists())
        self.assertTrue(image_path.is_file())
        self.assertFalse(self.media.exists())
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_create_draft_move_images_publish_and_keep_timestamp(self):
        self.client.force_login(self.owner)
        response = self.client.post(self.add_url, admin_payload(
            text_block(), image_block(2, image=upload()), image_block(3, image=upload()), cover=upload(),
        ))
        self.assertRedirects(response, reverse('admin:blog_app_post_change', args=[Post.objects.get().pk]))
        post = Post.objects.get()
        text, first, second = post.blocks.all()
        self.assertEqual(post.status, Post.Status.DRAFT)
        self.assertIsNone(post.published_at)
        self.assertEqual([text.position, first.position, second.position], [1, 2, 3])
        self.assertEqual(len({first.image.name, second.image.name, post.cover.name}), 3)
        self.assertEqual(len(list(self.private.iterdir())), 3)
        self.assertFalse(self.media.exists())

        change_url = reverse('admin:blog_app_post_change', args=[post.pk])
        replacements = (text_block(id=text.pk), image_block(3, id=first.pk), image_block(2, id=second.pk))
        response = self.client.post(change_url, admin_payload(*replacements, initial=3))
        self.assertEqual(response.status_code, 302)
        connection.check_constraints()
        self.assertEqual(list(post.blocks.values_list('pk', flat=True)), [text.pk, second.pk, first.pk])

        response = self.client.post(change_url, admin_payload(*replacements, initial=3, status='published',
                                                              published_at='1999-01-01'))
        self.assertEqual(response.status_code, 302)
        post.refresh_from_db()
        published_at = post.published_at
        self.assertGreaterEqual(published_at, post.time_in)
        response = self.client.post(change_url, admin_payload(*replacements, initial=3, status='published',
                                                              title='Исправленный заголовок'))
        self.assertEqual(response.status_code, 302)
        post.refresh_from_db()
        self.assertEqual(post.published_at, published_at)
        self.assertContains(self.client.get(reverse('post_detail', args=[post.pk])), 'Исправленный заголовок')
        self.assertEqual(self.client.post(change_url, admin_payload(*replacements, initial=3)).status_code, 200)
        post.refresh_from_db()
        self.assertEqual(post.status, Post.Status.PUBLISHED)

    def test_invalid_formsets_never_save_partial_changes(self):
        self.client.force_login(self.owner)
        post = Post.objects.create(title='Исходный заголовок')
        first = post.blocks.create(kind='text', text='Первый', position=1)
        second = post.blocks.create(kind='text', text='Второй', position=2)
        other = Post.objects.create(title='Другая статья').blocks.create(kind='text', text='Чужой', position=1)
        url = reverse('admin:blog_app_post_change', args=[post.pk])
        valid = text_block(id=first.pk, text='Новая строка')
        for bad_form in (
            admin_payload(valid, text_block(1, id=second.pk), initial=2, cover=upload()),
            admin_payload(valid, text_block(2, id=other.pk), initial=2),
            admin_payload(valid, initial=1),
            admin_payload(valid, text_block(2, id=first.pk), initial=2),
            admin_payload(valid, image_block(2, id=second.pk), initial=2),
        ):
            with self.subTest(fields=list(bad_form)):
                response = self.client.post(url, bad_form)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['errors'])
                post.refresh_from_db()
                self.assertEqual(post.title, 'Исходный заголовок')
                self.assertEqual(list(post.blocks.values_list('text', flat=True)), ['Первый', 'Второй'])
                self.assertFalse(self.private.exists())

    def test_admin_enforces_limits_and_cover_coordinates(self):
        self.client.force_login(self.owner)
        valid_images = [image_block(index, image=upload()) for index in range(1, 31)]
        response = self.client.post(self.add_url, admin_payload(*valid_images, cover=upload()))
        self.assertContains(response, 'до 30 фотографий')
        response = self.client.post(self.add_url, admin_payload(*(text_block(index) for index in range(1, MAX_BLOCKS + 2))))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['inline_admin_formsets'][0].formset.non_form_errors())
        response = self.client.post(self.add_url, admin_payload(text_block(), cover_focus_x='101', cover_focus_y='-1'))
        self.assertIn('cover_focus_x', response.context['adminform'].form.errors)
        self.assertIn('cover_focus_y', response.context['adminform'].form.errors)
        with patch('blog_app.forms.MAX_UPLOAD_BYTES', 1):
            response = self.client.post(self.add_url, admin_payload(cover=upload()))
        self.assertContains(response, 'до 16 МБ')
        self.assertContains(self.client.post(self.add_url, admin_payload(status='published')), 'Добавьте хотя бы один блок')
        self.assertFalse(Post.objects.exists())
        self.assertFalse(self.private.exists())

    def test_model_and_forms_reject_incompatible_blocks(self):
        post = Post.objects.create(title='Валидация')
        for fields, field in (
            ({'kind': 'unknown'}, 'kind'), ({'position': 0}, 'position'), ({'position': 101}, 'position'),
            ({'text': ' '}, 'text'), ({'text': 'a' * (MAX_BLOCK_TEXT + 1)}, 'text'),
            ({'kind': 'heading', 'text': 'Строка\nЕщё строка'}, 'text'),
            ({'kind': 'bullets', 'text': ''}, 'text'), ({'decorative': True}, 'decorative'),
            ({'caption': 'Подпись к тексту'}, 'caption'), ({'kind': 'image', 'text': ''}, 'image'),
            ({'kind': 'image', 'decorative': True, 'alt_text': 'Описание'}, 'alt_text'),
        ):
            with self.subTest(fields=list(fields), field=field):
                block = PostBlock(post=post, **(text_block() | fields))
                with self.assertRaises(ValidationError) as error:
                    block.full_clean()
                self.assertIn(field, error.exception.error_dict)
        form = PostBlockForm(image_block(1, alt_text='', decorative='on'), {'image': upload()})
        self.assertTrue(form.is_valid(), form.errors)

    def test_permissions_for_creation_change_preview_publication_and_forged_posts(self):
        post = Post.objects.create(title='Закрытая статья')
        change = reverse('admin:blog_app_post_change', args=[post.pk])
        preview = reverse('admin:blog_app_post_preview', args=[post.pk])
        self.assertEqual(self.client.get(preview).status_code, 302)
        for user in (self.reader, self.publisher_only):
            self.client.force_login(user)
            self.assertEqual(self.client.post(self.add_url, admin_payload(text_block())).status_code, 403)
            self.assertEqual(self.client.post(change, admin_payload(text_block(), status='published')).status_code, 403)
        self.assertEqual(self.client.get(preview).status_code, 403)
        self.client.force_login(self.reader)
        self.assertContains(self.client.get(preview), 'Предпросмотр сохранённой статьи')
        self.client.force_login(self.creator)
        self.assertEqual(self.client.post(self.add_url, admin_payload(text_block())).status_code, 302)
        self.assertEqual(Post.objects.get(title='Пробная статья').blocks.count(), 1)
        self.assertEqual(self.client.get(preview).status_code, 403)
        self.client.force_login(self.editor)
        self.assertContains(self.client.get(preview), 'Закрытая статья')
        response = self.client.post(change, admin_payload(text_block(), status='published', published_at='2000-01-01'))
        self.assertIn('status', response.context['adminform'].form.errors)
        response = self.client.post(self.add_url, admin_payload(text_block(), status='published', _saveasnew='1'))
        self.assertIn('status', response.context['adminform'].form.errors)
        self.client.post(reverse('admin:blog_app_post_changelist'), {
            'action': 'publish_selected', '_selected_action': [post.pk], 'index': 0,
        })
        self.assertFalse(Post.objects.filter(status=Post.Status.PUBLISHED).exists())
        self.assertFalse(post.blocks.exists())
        response = self.client.post(change, admin_payload(text_block(status='published', post=post.pk)))
        self.assertEqual(response.status_code, 302)
        post.refresh_from_db()
        self.assertEqual(post.status, Post.Status.DRAFT)

        self.editor.user_permissions.add(Permission.objects.get(content_type__app_label='blog_app', codename='publish_post'))
        self.assertEqual(self.client.post(change, admin_payload(
            text_block(id=post.blocks.get().pk), initial=1, status='published',
        )).status_code, 302)
        post.refresh_from_db()
        self.assertEqual(post.status, Post.Status.PUBLISHED)

    def test_no_file_is_deleted_when_replaced_removed_or_shared(self):
        self.client.force_login(self.owner)
        post = Post.objects.create(title='Сохранение фото', cover=upload())
        previous_path = Path(post.cover.path)
        other = Post.objects.create(title='Ссылка на тот же файл', cover=post.cover.name)
        block = post.blocks.create(kind='image', position=1, image=upload(), alt_text='Фото')
        block_path = Path(block.image.path)
        response = self.client.post(reverse('admin:blog_app_post_change', args=[post.pk]), admin_payload(
            image_block(1, id=block.pk, DELETE='on'), initial=1, cover=upload(),
        ))
        self.assertEqual(response.status_code, 302)
        post.refresh_from_db()
        self.assertNotEqual(post.cover.name, other.cover.name)
        self.assertFalse(post.blocks.exists())
        self.assertTrue(previous_path.is_file())
        self.assertTrue(block_path.is_file())


class BlogAccessTests(BlogTestCase):
    def test_admin_checks_comment_length(self):
        self.client.force_login(self.owner)
        post = Post.objects.create(title='Статья', status=Post.Status.PUBLISHED)
        url = reverse('admin:blog_app_comment_add')
        fields = {'user': self.customer.pk, 'post': post.pk, '_save': '1'}
        response = self.client.post(url, {**fields, 'text': 'я' * 3001})
        self.assertIn('text', response.context['adminform'].form.errors)
        self.assertFalse(post.comments.exists())
        self.assertEqual(self.client.post(url, {**fields, 'text': 'я' * 3000}).status_code, 302)
        self.assertEqual(post.comments.count(), 1)

    def test_preview_draft_visibility_and_cached_private_routes(self):
        draft = Post.objects.create(title='Скрытый материал', cover=upload())
        block = draft.blocks.create(kind='image', position=1, image=upload(), alt_text='Проверка')
        published = Post.objects.create(title='Видимая запись', status='published', cover=upload())
        public_block = published.blocks.create(kind='image', position=1, image=upload(), decorative=True)
        preview = reverse('admin:blog_app_post_preview', args=[draft.pk])
        detail = reverse('post_detail', args=[draft.pk])
        wrong_owner = reverse('blog_block_image', args=[published.pk, block.pk])

        response = self.client.get(reverse('post_list'))
        self.assertNotContains(response, draft.title)
        self.assertEqual(response.context['paginator'].count, 1)
        self.assertEqual(self.client.get(detail).status_code, 404)
        for url in (draft.cover.url, block.image.url, wrong_owner,
                    reverse('blog_block_image', args=[draft.pk, public_block.pk]), f'/media/{draft.cover.name}'):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(block.image.url).status_code, 404)
        self.assertEqual(self.client.get(preview).status_code, 302)
        self.assertEqual(self.client.post(reverse('comment_create', args=[draft.pk]), {'comment_text': 'Текст'}).status_code, 404)
        self.assertFalse(Comment.objects.exists())

        self.client.force_login(self.publisher_only)
        self.assertEqual(self.client.get(block.image.url).status_code, 404)
        self.client.force_login(self.reader)
        response = self.client.get(preview)
        self.assertContains(response, block.image.url)
        self.assertNotContains(response, 'comment_text')
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(self.client.post(preview).status_code, 405)
        self.assertEqual(self.client.get(wrong_owner).status_code, 404)
        self.assertEqual(self.client.get(detail).status_code, 404)
        for url in (draft.cover.url, block.image.url):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn('private', response.headers['Cache-Control'])
            self.assertIn('no-store', response.headers['Cache-Control'])
            self.assertEqual(response.headers['Content-Type'], 'image/png')
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
            self.assertTrue(b''.join(response.streaming_content).startswith(b'\x89PNG'))
        draft.refresh_from_db()
        self.assertEqual(draft.views, 0)
        self.client.force_login(self.owner)
        response = self.client.post(reverse('admin:blog_app_comment_add'), {
            'user': self.customer.pk, 'post': draft.pk, 'text': 'Попытка из Admin', '_save': '1',
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('post', response.context['adminform'].form.errors)
        self.assertFalse(draft.comments.exists())
        self.client.logout()
        for url in (published.cover.url, public_block.image.url):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(b''.join(response.streaming_content).startswith(b'\x89PNG'))

    def test_csrf_only_post_for_comments_with_validation_and_escaped_output(self):
        post = Post.objects.create(title='Публикация', status='published')
        detail = reverse('post_detail', args=[post.pk])
        url = reverse('comment_create', args=[post.pk])
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.client.post(url, {'comment_text': 'Текст'}).status_code, 302)
        client.force_login(self.customer)
        self.assertEqual(client.get(url).status_code, 405)
        self.assertEqual(client.post(url, {'comment_text': 'Текст'}).status_code, 403)
        self.assertEqual(client.get(detail).status_code, 200)
        token = client.cookies['csrftoken'].value
        for invalid in (' ', 'a' * 3001):
            self.assertContains(client.post(url, {'comment_text': invalid, 'csrfmiddlewaretoken': token}),
                                'errorlist', status_code=400)
        self.assertFalse(Comment.objects.exists())
        self.assertRedirects(client.post(url, {'comment_text': ' <img onerror=alert(1)> ',
                                              'csrfmiddlewaretoken': token}), detail)
        self.assertEqual(post.comments.get().text, '<img onerror=alert(1)>')
        self.assertContains(client.get(detail), '&lt;img onerror=alert(1)&gt;')
        self.assertNotContains(client.get(detail), '<img onerror=')
        post.refresh_from_db()
        self.assertEqual(post.views, 1)
        client.force_login(self.owner)
        self.assertEqual(client.post(reverse('admin:blog_app_post_add'), admin_payload(text_block())).status_code, 403)

    def test_public_render_formats_only_expected_elements(self):
        post = Post.objects.create(title='<script>alert(1)</script>', excerpt='<svg onload=alert(1)>',
                                   status='published', cover=upload(), cover_focus_x=8, cover_focus_y=72)
        post.blocks.create(kind='text', position=1, text='**<img onerror=boom>** и *курсив*\nстрока\n\nАбзац')
        post.blocks.create(kind='heading', position=2, text='<iframe>Пример</iframe>')
        post.blocks.create(kind='image', position=3, image=upload(), caption='<b>Подпись</b>', alt_text='" onload="boom')
        post.blocks.create(kind='bullets', position=4, text='*Пункт*\n\nВторой')
        post.blocks.create(kind='numbers', position=5, text='**Раз**\nДва')
        listing = self.client.get(reverse('post_list'))
        self.assertContains(listing, 'object-position: 8% 72%')
        self.assertContains(listing, '&lt;svg onload=alert(1)&gt;')
        detail = self.client.get(reverse('post_detail', args=[post.pk]))
        self.assertContains(detail, '<strong>&lt;img onerror=boom&gt;</strong>')
        self.assertContains(detail, '<em>курсив</em>\nстрока')
        self.assertContains(detail, '<p class="fw-blog-formatted-text">Абзац</p>', html=True)
        self.assertContains(detail, '&lt;iframe&gt;Пример&lt;/iframe&gt;')
        self.assertContains(detail, '&lt;b&gt;Подпись&lt;/b&gt;')
        self.assertContains(detail, 'alt="&quot; onload=&quot;boom"')
        self.assertContains(detail, '<li><em>Пункт</em></li>', html=True)
        self.assertContains(detail, '<li><strong>Раз</strong></li>', html=True)
        self.assertNotContains(detail, '<script>alert(1)</script>')
        self.assertNotContains(detail, ' onload="boom')
        self.assertNotContains(detail, post.cover.url)

    def test_public_pagination_does_not_fetch_blocks_and_detail_fetches_once(self):
        for index in range(12):
            post = Post.objects.create(title=f'Статья {index}', excerpt='Карточка', status='published')
            for position in range(1, 6):
                post.blocks.create(kind='text', position=position, text='Содержимое блока')
                post.comments.create(user=self.customer, text='Комментарий')
        Post.objects.create(title='Лишний черновик')
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse('post_list'), {'page': 2})
        self.assertEqual(response.context['paginator'].count, 12)
        self.assertEqual(len(response.context['posts']), 2)
        self.assertEqual(sum('"blog_app_post"' in query['sql'] for query in queries), 2)
        self.assertFalse(any('blog_app_postblock' in query['sql'] for query in queries))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse('post_detail', args=[post.pk]))
        self.assertContains(response, '<p>Комментарий</p>', count=5, html=True)
        self.assertEqual(sum('FROM "blog_app_postblock"' in query['sql'] for query in queries), 1)
        self.assertEqual(sum('FROM "blog_app_comment"' in query['sql'] for query in queries), 1)


class BlogImageTests(BlogTestCase):
    def test_normalization_clears_metadata_respects_format_and_limits(self):
        for name, mime, image_format in (('foto.jpg', 'image/jpeg', 'JPEG'), ('foto.png', 'image/png', 'PNG'),
                                         ('foto.webp', 'image/webp', 'WEBP')):
            with self.subTest(image_format=image_format), normalize_image(upload(name, mime, image_format)) as file:
                with Image.open(file) as result:
                    self.assertEqual(result.format, image_format)
                    self.assertEqual(result.size, (24, 16))
                    self.assertNotIn('author', result.info)
        with Image.new('RGB', (24, 16)) as pixels:
            source = BytesIO()
            exif = pixels.getexif()
            exif[274] = 6
            exif[315] = 'synthetic author'
            pixels.save(source, 'JPEG', exif=exif)
        with normalize_image(SimpleUploadedFile('rotated.jpg', source.getvalue(), 'image/jpeg')) as file:
            with Image.open(file) as result:
                self.assertEqual(result.size, (16, 24))
                self.assertFalse(result.getexif())

        for source in (
            SimpleUploadedFile('fake.png', b'<img onerror=alert(1)>', 'image/png'),
            SimpleUploadedFile('file.svg', b'<svg/>', 'image/svg+xml'),
            upload(name='fake.jpg'), upload(mime='text/html'), upload(size=(4097, 1)), upload(size=(4000, 3100)),
            SimpleUploadedFile('huge.png', b'x' * (MAX_IMAGE_BYTES + 1), 'image/png'),
        ):
            with self.subTest(name=source.name), self.assertRaises(ValidationError):
                normalize_image(source)
        raw = upload().read()
        with self.assertRaises(ValidationError):
            normalize_image(SimpleUploadedFile('truncated.png', raw[:len(raw) // 2], 'image/png'))
        with patch.object(Image, 'MAX_IMAGE_PIXELS', 50), self.assertRaises(ValidationError):
            normalize_image(upload())
        self.assertLess(MAX_IMAGE_BYTES, 10 * MIB)

    def test_path_validation_rejects_public_storage_overlap_outside_files_and_symlinks(self):
        with override_settings(BLOG_PRIVATE_MEDIA_ROOT=self.media / 'hidden'):
            self.assertEqual(check_private_blog_storage(None)[0].id, 'blog_app.E001')
        post = Post.objects.create(title='Приватный путь', status='published', cover=upload())
        url = post.cover.url
        outside = self.private.parent / 'outside.png'
        outside.write_bytes(upload().read())
        valid_name = post.cover.name
        for invalid in ('../outside.png', 'nested/' + valid_name, 'https://example.test/photo.png', str(outside)):
            Post.objects.filter(pk=post.pk).update(cover=invalid)
            self.assertEqual(self.client.get(url).status_code, 404)
        Post.objects.filter(pk=post.pk).update(cover=valid_name)
        path = Path(post.cover.path)
        path.unlink()
        path.symlink_to(outside)
        self.assertEqual(self.client.get(url).status_code, 404)
        path.unlink()
        draft = Post.objects.create(title='Скрытая фотография', cover=upload())
        path.symlink_to(draft.cover.path)
        self.assertEqual(self.client.get(url).status_code, 404)
