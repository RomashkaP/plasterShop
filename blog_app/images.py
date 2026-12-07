import re
import struct
import uuid
import warnings
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import TemporaryUploadedFile
from django.db import models
from django.db.models.fields.files import FieldFile
from django.urls import reverse
from PIL import Image, ImageOps


MIB = 1024 * 1024
MAX_IMAGE_BYTES = 6 * MIB
MAX_UPLOAD_BYTES = 16 * MIB
MAX_IMAGE_SIDE = 4096
MAX_IMAGE_PIXELS = 12_000_000
IMAGE_FORMATS = {
    'JPEG': ('.jpg', 'image/jpeg', {'.jpg', '.jpeg'}),
    'PNG': ('.png', 'image/png', {'.png'}),
    'WEBP': ('.webp', 'image/webp', {'.webp'}),
}
IMAGE_TYPES = {suffix: mime for suffix, mime, _ in IMAGE_FORMATS.values()}
PRIVATE_NAME = re.compile(r'[0-9a-f]{32}\.(?:jpg|png|webp)\Z')


class PrivateBlogStorage(FileSystemStorage):
    @property
    def location(self):
        private = Path(settings.BLOG_PRIVATE_MEDIA_ROOT).resolve()
        public_roots = (settings.MEDIA_ROOT, settings.STATIC_ROOT, *settings.STATICFILES_DIRS)
        for root in public_roots:
            if not root:
                continue
            public = Path(root).resolve()
            if private.is_relative_to(public) or public.is_relative_to(private):
                raise ImproperlyConfigured('BLOG_PRIVATE_MEDIA_ROOT must be separate from public storage.')
        return str(private)

    def url(self, name):
        raise NotImplementedError('Blog files require a publication URL.')

    def get_alternative_name(self, file_root, file_ext):
        return f'{uuid.uuid4().hex}{file_ext}'


def private_blog_storage():
    return PrivateBlogStorage(file_permissions_mode=0o600, directory_permissions_mode=0o700)


def private_image_name(instance, filename):
    return f'{uuid.uuid4().hex}{Path(filename).suffix}'


class NormalizedBlogUpload(TemporaryUploadedFile):
    pass


def normalize_image(upload):
    if upload.size > MAX_IMAGE_BYTES:
        raise ValidationError('Размер файла не должен превышать 6 МБ.')

    normalized = None
    try:
        upload.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(upload, formats=tuple(IMAGE_FORMATS)) as source:
                suffix, mime, allowed_suffixes = IMAGE_FORMATS[source.format]
                declared_type = getattr(upload, 'content_type', mime)
                if Path(upload.name).suffix.lower() not in allowed_suffixes or declared_type != mime:
                    raise ValidationError('Формат файла, расширение и MIME-тип должны совпадать.')
                width, height = source.size
                if max(width, height) > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
                    raise ValidationError('Допустимо до 4096 пикселей по стороне и до 12 мегапикселей.')
                if getattr(source, 'is_animated', False):
                    raise ValidationError('Загрузите статичное изображение.')
                source.verify()

        upload.seek(0)
        with Image.open(upload, formats=tuple(IMAGE_FORMATS)) as source:
            source.load()
            ImageOps.exif_transpose(source, in_place=True)
            has_alpha = 'A' in source.getbands() or 'transparency' in source.info
            with source.convert('RGBA' if has_alpha and source.format != 'JPEG' else 'RGB') as pixels:
                pixels.info.clear()
                normalized = NormalizedBlogUpload(f'image{suffix}', mime, 0, None)
                pixels.save(normalized.file, format=source.format)
        normalized.size = normalized.tell()
        if normalized.size > 10 * MIB:
            raise ValidationError('После обработки файл превышает 10 МБ. Уменьшите изображение.')
        normalized.seek(0)
        return normalized
    except (OSError, ValueError, SyntaxError, OverflowError, EOFError, struct.error, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        if normalized is not None:
            normalized.close()
        raise ValidationError('Загрузите неповреждённое растровое изображение JPEG, PNG или WebP.') from exc
    except ValidationError:
        if normalized is not None:
            normalized.close()
        raise


class BlogImageFile(FieldFile):
    @property
    def url(self):
        self._require_file()
        if self.field.name == 'cover':
            return reverse('blog_cover', args=[self.instance.pk])
        return reverse('blog_block_image', args=[self.instance.post_id, self.instance.pk])

    def prepare_upload(self):
        if self and not self._committed and not isinstance(self.file, NormalizedBlogUpload):
            self.file = normalize_image(self.file)
            self.name = self.file.name


class BlogImageField(models.FileField):
    attr_class = BlogImageFile

    def clean(self, value, model_instance):
        value = super().clean(value, model_instance)
        value.prepare_upload()
        return value

    def pre_save(self, model_instance, add):
        value = getattr(model_instance, self.attname)
        value.prepare_upload()
        return super().pre_save(model_instance, add)
