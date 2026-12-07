from django.core.management.base import CommandError
from django.db import DatabaseError, transaction

from blog_app.models import Comment, Post, PostBlock
from showcase_app.demo.command import DemoCommand
from showcase_app.demo.manifest import (
    LINK, Manifest, SET_ID, cleanup_files, command_lock, file_path, lock_tables, verified_rows,
)
from showcase_app.models import Category, Product, ProductCharacteristics, ProductImage


class Command(DemoCommand):
    help = 'Проверить или удалить принадлежащие демонстрационному набору записи и файлы.'

    def handle(self, *args, **options):
        self.require_write_permission(options)
        manifest = Manifest()
        try:
            with command_lock():
                with transaction.atomic():
                    lock_tables()
                    data = manifest.load()
                    if data is None:
                        self.stdout.write(f'{SET_ID}: манифест отсутствует. Удалять нечего.')
                        return
                    for entry in data['files']:
                        file_path(entry)
                    keep = set(data['keep_categories'])
                    rows = verified_rows(data, allow_missing=True, keep=keep)
                    self.check_dependents(rows)
                    keep.update(
                        LINK.objects.filter(category_id__in=rows[Category]).exclude(pk__in=rows[LINK])
                        .values_list('category_id', flat=True),
                    )
                    self.stdout.write(
                        f'{SET_ID}: к удалению {len(rows[Category] - keep)} категорий, '
                        f'{len(rows[Product])} товаров, {len(rows[Post])} статей. '
                        f'Файлов к проверке: {len(data["files"])}. Категорий к сохранению: {len(keep)}.',
                    )
                    if options['dry_run']:
                        return

                    data['keep_categories'] = sorted(keep)
                    data['phase'] = 'clearing'
                    manifest.write(data)
                    Post.objects.filter(pk__in=rows[Post]).delete()
                    Product.objects.filter(pk__in=rows[Product]).delete()
                    Category.objects.filter(pk__in=rows[Category] - keep).delete()
                cleanup_files(manifest, data, self.stdout.write)
        except (DatabaseError, OSError) as exc:
            raise CommandError(
                f'Удаление прервано ({type(exc).__name__}). Проверьте состояние через --dry-run.',
            ) from exc
        self.stdout.write(self.style.SUCCESS('Удаление демонстрационного набора завершено.'))

    def check_dependents(self, rows):
        for model, filters in (
            (ProductCharacteristics, {'product_id__in': rows[Product]}),
            (ProductImage, {'product_id__in': rows[Product]}),
            (LINK, {'product_id__in': rows[Product]}),
            (PostBlock, {'post_id__in': rows[Post]}),
            (Comment, {'post_id__in': rows[Post]}),
        ):
            if model.objects.filter(**filters).exclude(pk__in=rows.get(model, ())).exists():
                raise CommandError(
                    f'Обнаружены связанные записи {model._meta.label_lower}, отсутствующие в манифесте. '
                    'Удаление остановлено.',
                )
