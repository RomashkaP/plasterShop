from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.db import DatabaseError, transaction

from showcase_app.demo.command import DemoCommand
from showcase_app.demo.manifest import Manifest, SET_ID, command_lock, lock_tables
from showcase_app.demo.seed import Seed


class Command(DemoCommand):
    help = 'Проверить или импортировать демонстрационный каталог и блог Fairy Workshop.'

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument('--assets-dir', type=Path, default=Path('demo-assets'),
                            help='Каталог с 55 исходными файлами WebP.')

    def handle(self, *args, **options):
        self.require_write_permission(options)
        seed = Seed(options['assets_dir'].resolve())
        manifest = Manifest()
        try:
            seed.prepare()
            with command_lock(), transaction.atomic():
                lock_tables()
                existing = manifest.load()
                if existing is not None:
                    seed.check_installed(existing)
                    self.stdout.write(f'{SET_ID}: уже установлен. Новых записей и файлов: 0.')
                    return
                seed.assert_no_conflicts()
                size = sum(len(payload) for _, payload in seed.assets.values())
                self.stdout.write(
                    f'{SET_ID}: 5 категорий, 20 товаров, 5 опубликованных статей, 55 изображений ({size} байт).',
                )
                if options['dry_run']:
                    self.stdout.write('Предварительная проверка завершена.')
                    return
                data = manifest.initial()
                manifest.write(data)
                seed.save(manifest, data)
        except (DatabaseError, OSError, ValidationError) as exc:
            raise CommandError(
                f'Импорт прерван ({type(exc).__name__}). Если создан манифест, '
                'проверьте состояние через clear_demo_data --dry-run.',
            ) from exc
        self.stdout.write(self.style.SUCCESS('Набор записан.'))
