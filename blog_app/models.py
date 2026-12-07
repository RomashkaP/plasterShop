from pathlib import PurePosixPath

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

from .images import BlogImageField, private_blog_storage, private_image_name


MAX_BLOCKS = 100
MAX_ARTICLE_IMAGES = 30
MAX_BLOCK_TEXT = 12_000


class Post(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        PUBLISHED = 'published', 'Опубликовано'

    title = models.CharField(max_length=150, verbose_name="Заголовок")
    text = models.TextField(verbose_name="Текст", blank=True)
    time_in = models.DateTimeField(auto_now_add=True)
    image = models.ImageField(upload_to='post_images/', blank=True, null=True, verbose_name="Изображение")
    views = models.PositiveIntegerField(default=0, verbose_name="Просмотры")
    excerpt = models.CharField('Краткое описание', max_length=300, blank=True)
    cover = BlogImageField('Обложка', storage=private_blog_storage, upload_to=private_image_name, blank=True)
    cover_focus_x = models.PositiveSmallIntegerField(
        'Фокус обложки по горизонтали, %', default=50,
        validators=[MaxValueValidator(100)], help_text='0 — левый край, 50 — центр, 100 — правый край.',
    )
    cover_focus_y = models.PositiveSmallIntegerField(
        'Фокус обложки по вертикали, %', default=50,
        validators=[MaxValueValidator(100)], help_text='0 — верх, 50 — центр, 100 — низ.',
    )
    status = models.CharField('Статус', max_length=9, choices=Status, default=Status.DRAFT)
    published_at = models.DateTimeField('Дата публикации', null=True, editable=False)

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if (self.status == self.Status.PUBLISHED and self.published_at is None
                and (update_fields is None or 'status' in update_fields)):
            self.published_at = timezone.now()
            if update_fields is not None:
                kwargs['update_fields'] = {*update_fields, 'published_at'}
        super().save(*args, **kwargs)

    @property
    def legacy_image_url(self):
        if self.image:
            name = self.image.name
            path = PurePosixPath(name)
            if (len(path.parts) > 1 and path.parts[0] == 'post_images' and '..' not in path.parts
                    and '\\' not in name and ':' not in name and not any(ord(char) < 32 for char in name)):
                return self.image.url
        return ''

    @property
    def cover_url(self):
        return self.cover.url if self.cover else self.legacy_image_url

    @property
    def display_date(self):
        return self.published_at or self.time_in

    class Meta:
        verbose_name = "Запись блога"
        verbose_name_plural = "Записи блога"
        permissions = [('publish_post', 'Может публиковать записи блога')]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(status='draft', published_at__isnull=True)
                           | models.Q(status='published', published_at__isnull=False)),
                name='blog_post_status_date',
            ),
            models.CheckConstraint(
                condition=models.Q(cover_focus_x__lte=100, cover_focus_y__lte=100),
                name='blog_post_cover_focus_range',
            ),
        ]
        indexes = [models.Index(fields=['status', '-published_at', '-id'], name='blog_post_public_order')]


class PostBlock(models.Model):
    class Kind(models.TextChoices):
        TEXT = 'text', 'Текст'
        HEADING = 'heading', 'Подзаголовок'
        IMAGE = 'image', 'Фотография'
        BULLETS = 'bullets', 'Маркированный список'
        NUMBERS = 'numbers', 'Нумерованный список'

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='blocks')
    kind = models.CharField('Тип блока', max_length=8, choices=Kind)
    position = models.PositiveSmallIntegerField(
        'Позиция', validators=[MinValueValidator(1), MaxValueValidator(MAX_BLOCKS)],
        help_text='От 1 до 100. Для перестановки поменяйте числа местами и сохраните статью.',
    )
    text = models.TextField(
        'Содержимое', blank=True,
        help_text='Пустая строка начинает абзац. **Жирный** и *курсив* в тексте и списках. '
                  'В списке вводите каждый пункт с новой строки. Подзаголовок занимает одну строку.',
    )
    image = BlogImageField('Фотография', storage=private_blog_storage, upload_to=private_image_name, blank=True)
    caption = models.CharField('Подпись', max_length=300, blank=True)
    alt_text = models.CharField('Альтернативный текст', max_length=300, blank=True,
                                help_text='Кратко опишите, что изображено.',)
    decorative = models.BooleanField('Декоративное изображение', default=False)
    plain_text = models.BooleanField(default=False, editable=False)

    def __str__(self):
        return f'{self.position}. {self.get_kind_display()}'

    def clean(self):
        errors = {}
        if self.kind == self.Kind.IMAGE:
            if not self.image:
                errors['image'] = 'Загрузите фотографию.'
            if self.text:
                errors['text'] = 'Для текста к фотографии используйте поле «Подпись».'
            if bool(self.alt_text.strip()) == self.decorative:
                errors['alt_text'] = 'Заполните альтернативный текст или отметьте фото как декоративное.'
        elif self.kind in self.Kind.values:
            if not self.text.strip() and not (self.kind == self.Kind.TEXT and self.plain_text):
                errors['text'] = 'Заполните содержимое блока.'
            if self.kind == self.Kind.HEADING and (len(self.text.strip()) > 150 or len(self.text.splitlines()) > 1):
                errors['text'] = 'Введите подзаголовок в одну строку, не длиннее 150 символов.'
            for field, message in (
                ('image', 'Загрузка доступна только для блока «Фотография».'),
                ('caption', 'Подпись доступна только для фотографии.'),
                ('alt_text', 'Альтернативный текст доступен только для фотографии.'),
                ('decorative', 'Признак доступен только для фотографии.'),
            ):
                if getattr(self, field):
                    errors[field] = message
        if len(self.text) > MAX_BLOCK_TEXT and not (
            self.kind == self.Kind.TEXT and self.plain_text and self.post_id and self.text == self.post.text
        ):
            errors['text'] = f'Допустимо до {MAX_BLOCK_TEXT} символов на блок.'
        if errors:
            raise ValidationError(errors)

    class Meta:
        ordering = ['position', 'pk']
        default_permissions = ()
        verbose_name = 'Блок статьи'
        verbose_name_plural = 'Блоки статьи'
        constraints = [
            models.CheckConstraint(condition=models.Q(position__range=(1, MAX_BLOCKS)), name='blog_block_position_range'),
            models.UniqueConstraint(fields=['post', 'position'], deferrable=models.Deferrable.DEFERRED,
                                    name='blog_block_unique_position'),
            models.CheckConstraint(condition=models.Q(kind__in=['text', 'heading', 'image', 'bullets', 'numbers']),
                                   name='blog_block_known_kind'),
        ]


class Comment(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    text = models.TextField(verbose_name="Текст комметария")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='comments')
    time_in = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Комментарий"
        verbose_name_plural = "Комментарии"
