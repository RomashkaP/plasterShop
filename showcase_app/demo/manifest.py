import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from django.core import signing
from django.core.files.base import ContentFile
from django.core.management.base import CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction

from blog_app.images import PRIVATE_NAME
from blog_app.models import Comment, Post, PostBlock
from showcase_app.models import Category, Product, ProductCharacteristics, ProductImage

SET_ID = 'fairy-workshop-2026-12-v1'
LINK = Category.products.through
MODELS = (Category, Product, ProductCharacteristics, ProductImage, LINK, Post, PostBlock)
PUBLIC = ProductImage._meta.get_field('image').storage
PRIVATE = Post._meta.get_field('cover').storage
STORES = {'public': PUBLIC, 'private': PRIVATE}
SALT = 'showcase_app.demo.' + SET_ID


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj):
    # Popularity changes during ordinary browsing and does not change ownership.
    values = {
        field.attname: str(value) if hasattr(value, 'storage') else value
        for field in obj._meta.concrete_fields if field.name != 'views'
        for value in (getattr(obj, field.attname),)
    }
    return digest(json.dumps(values, cls=DjangoJSONEncoder, sort_keys=True).encode())


@contextmanager
def command_lock():
    if connection.vendor != 'postgresql':
        raise CommandError('Импорт и удаление требуют PostgreSQL.')
    # Hold the same session lock across the database commit and file cleanup.
    lock_key = 641276050722371804
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [lock_key])
        if not cursor.fetchone()[0]:
            raise CommandError('Другая команда уже работает с демонстрационным набором.')
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [lock_key])


def lock_tables():
    # Prevent concurrent changes to titles, related records and file references.
    tables = sorted({model._meta.db_table for model in (*MODELS, Comment)})
    quoted = ', '.join(connection.ops.quote_name(name) for name in tables)
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute(f'LOCK TABLE {quoted} IN SHARE ROW EXCLUSIVE MODE')


class Manifest:
    def __init__(self):
        self.path = Path(PRIVATE.location) / '.demo-data' / (SET_ID + '.signed')
        self.database = connection.settings_dict['NAME']

    def load(self):
        self.check_directory()
        if self.path.is_symlink():
            raise CommandError('Манифест является символической ссылкой.')
        try:
            data = signing.loads(self.path.read_text(encoding='ascii'), salt=SALT)
        except FileNotFoundError:
            return None
        except (signing.BadSignature, ValueError) as exc:
            raise CommandError('Не удалось проверить подпись манифеста.') from exc
        if data['set'] != SET_ID or data['database'] != self.database:
            raise CommandError('Манифест относится к другому набору или базе.')
        return data

    def check_directory(self):
        directory = self.path.parent
        if directory.is_symlink() or not directory.is_relative_to(Path(PRIVATE.location)):
            raise CommandError('Некорректный путь к манифесту.')
        if os.name == 'posix' and directory.exists():
            if directory.stat().st_mode & 0o077 or directory.stat().st_uid != os.geteuid():
                raise CommandError('Каталог манифеста должен принадлежать пользователю Django и иметь права 0700.')

    def write(self, data):
        directory = self.path.parent
        directory.parent.mkdir(mode=0o700, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
        self.check_directory()
        signed = signing.dumps(data, salt=SALT, compress=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='ascii', dir=directory, delete=False) as handle:
            temp_path = Path(handle.name)
            try:
                handle.write(signed)
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                handle.close()
                temp_path.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp_path, self.path)
        finally:
            temp_path.unlink(missing_ok=True)
        self.sync_directory()

    def sync_directory(self):
        if os.name == 'posix':
            descriptor = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

    def remove(self):
        self.path.unlink()
        self.sync_directory()

    def initial(self):
        return {
            'set': SET_ID, 'database': self.database,
            'phase': 'writing', 'records': {}, 'files': [], 'keep_categories': [],
        }


def store_file(manifest, data, key, payload, private):
    storage_kind = 'private' if private else 'public'
    storage = STORES[storage_kind]
    name = f'{uuid4().hex}.webp' if private else f'product_images/{key}-{uuid4().hex}.webp'
    entry = {'storage': storage_kind, 'name': name, 'digest': digest(payload), 'bytes': len(payload)}
    path = file_path(entry)
    if storage.exists(name):
        raise CommandError(f'Путь нового изображения уже занят: {name}.')
    data['files'].append(entry)
    manifest.write(data)
    actual = storage.save(name, ContentFile(payload))
    if actual != name:
        # The storage chose a different free name and owns this newly written file.
        data['files'][-1]['name'] = actual
        manifest.write(data)
        raise CommandError('Хранилище изменило имя изображения. Импорт прерван.')
    with path.open('rb') as file:
        os.fsync(file.fileno())
    return name


def file_path(entry):
    kind, name = entry['storage'], entry['name']
    storage = STORES[kind]
    if kind == 'private' and not PRIVATE_NAME.fullmatch(name):
        raise CommandError('Неверный путь к приватному файлу в манифесте.')
    path = Path(storage.path(name))
    root = Path(storage.location).resolve()
    parent = root if kind == 'private' else root / 'product_images'
    if path.parent.resolve() != parent or path.is_symlink() or path.suffix != '.webp':
        raise CommandError('Небезопасный путь к файлу в манифесте.')
    return path


def file_referenced(entry):
    name = entry['name']
    if entry['storage'] == 'private':
        return Post.objects.filter(cover=name).exists() or PostBlock.objects.filter(image=name).exists()
    return ProductImage.objects.filter(image=name).exists() or Post.objects.filter(image=name).exists()


def record(data, obj):
    rows = data['records'].setdefault(obj._meta.label_lower, {})
    rows[str(obj.pk)] = fingerprint(obj)


def owned_rows(data, model):
    return data['records'].get(model._meta.label_lower, {})


def verified_rows(data, *, allow_missing=False, keep=()):
    verified = {}
    for model in MODELS:
        signatures = owned_rows(data, model)
        ids = {int(pk) for pk in signatures}
        if model is Category:
            ids.difference_update(keep)
        rows = model.objects.in_bulk(ids)
        if not allow_missing and rows.keys() != ids:
            raise CommandError(f'Часть записей манифеста отсутствует: {model._meta.label_lower}.')
        for pk, obj in rows.items():
            if fingerprint(obj) != signatures[str(pk)]:
                raise CommandError(f'Запись {model._meta.label_lower} #{pk} изменена после импорта.')
        verified[model] = rows.keys()
    return verified


def remove_files(data, report):
    # The caller holds table locks and has committed any database removals.
    for entry in data['files']:
        path = file_path(entry)
        if not path.exists():
            continue
        if file_referenced(entry) or digest(path.read_bytes()) != entry['digest']:
            report(f'Файл сохранён (есть ссылка или изменилось содержимое): {entry["name"]}')
            continue
        STORES[entry['storage']].delete(entry['name'])


def cleanup_files(manifest, data, report):
    with transaction.atomic():
        lock_tables()
        remove_files(data, report)
    manifest.remove()
