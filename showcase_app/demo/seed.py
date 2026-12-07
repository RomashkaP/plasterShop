from collections import Counter
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import CommandError
from django.utils import timezone

from blog_app.images import MAX_IMAGE_BYTES, normalize_image
from blog_app.models import Post, PostBlock
from showcase_app.models import Category, Product, ProductCharacteristics, ProductImage

from .articles import ARTICLES
from .catalog import CARE, CATEGORY_TITLES, PRODUCTS
from .manifest import LINK, digest, file_path, record, store_file, verified_rows


PRODUCT_NOTE = 'Демонстрационная модель. Цена и характеристики условные. Изделие не продаётся. Фотографии сгенерированы.'
ARTICLE_NOTE = 'Демонстрационная публикация. Изображения сгенерированы.'
SUFFIX = ' · демо'


class Seed:
    def __init__(self, assets):
        self.source = assets
        self.categories = []
        self.products = []
        self.posts = []
        self.assets = {}
        self.source_digests = set()

    def image(self, key, *, private=False):
        path = self.source / f'{key}.webp'
        if path.resolve().parent != self.source or not path.is_file():
            raise CommandError(f'Отсутствует изображение {path.name}.')
        with path.open('rb') as file:
            original = file.read(MAX_IMAGE_BYTES + 1)
        signature = digest(original)
        if signature in self.source_digests:
            raise CommandError(f'Изображение повторяется: {path.name}.')
        self.source_digests.add(signature)
        upload = SimpleUploadedFile(path.name, original, content_type='image/webp')
        with normalize_image(upload) as normalized:
            self.assets[key] = (private, normalized.read() if private else original)
        return path.name

    def prepare(self):
        for title, products, care in zip(CATEGORY_TITLES, PRODUCTS, CARE, strict=True):
            category = Category(title=title + SUFFIX)
            category.full_clean()
            self.categories.append(category)
            for key, title, price_text, height, width, depth, weight, color, intro, use in products:
                price = Decimal(price_text)
                if not price.is_finite() or price <= 0 or price != price.to_integral_value():
                    raise CommandError(f'Цена товара «{title}» должна быть целой суммой в рублях.')
                description = (
                    f'{PRODUCT_NOTE} {intro}\n\n{use}\n\n'
                    f'Цвет — {color}. Размеры (В × Ш × Г) — {height} × {width} × {depth} см. {care}'
                )
                product = Product(title=title + SUFFIX, description=description, price=int(price))
                product.full_clean()
                characteristics = ProductCharacteristics(
                    height=height, width=width, weight=weight, material='Декоративный гипс',
                )
                characteristics.full_clean(exclude=['product'])
                images = [ProductImage(image=self.image(f'{key}-{view}')) for view in ('main', 'alt')]
                for image in images:
                    image.full_clean(exclude=['product'])
                self.products.append((category, product, characteristics, images))

        for title, excerpt, cover_key, specs in ARTICLES:
            post = Post(
                title=title, excerpt=f'{ARTICLE_NOTE} {excerpt}', status=Post.Status.PUBLISHED,
                published_at=timezone.now(), cover=self.image(cover_key, private=True),
            )
            post.full_clean()
            blocks = [PostBlock(kind=PostBlock.Kind.TEXT, text=f'**{ARTICLE_NOTE}**')]
            for kind, value, *metadata in specs:
                if kind == PostBlock.Kind.IMAGE:
                    caption, alt_text = metadata
                    blocks.append(PostBlock(
                        kind=kind, image=self.image(value, private=True), caption=caption, alt_text=alt_text,
                    ))
                else:
                    blocks.append(PostBlock(kind=kind, text=value))
            for position, block in enumerate(blocks, 1):
                block.position = position
                block.full_clean(exclude=['post'])
            self.posts.append((post, blocks))

        counts = Counter(category.title for category, *_ in self.products)
        if (len(self.categories) != 5 or set(counts.values()) != {4} or len(counts) != 5
                or len(self.posts) != 5 or len(self.assets) != 55
                or any(sum(block.kind == PostBlock.Kind.IMAGE for block in blocks) != 2
                       for _, blocks in self.posts)):
            raise CommandError('Комплект должен содержать 5 категорий, 20 товаров, 5 статей и 55 изображений.')

    def assert_no_conflicts(self):
        for model, titles in (
            (Category, [category.title for category in self.categories]),
            (Product, [product.title for _, product, *_ in self.products]),
            (Post, [post.title for post, _ in self.posts]),
        ):
            for title in titles:
                if model.objects.filter(title__iexact=title).exists():
                    raise CommandError(f'Конфликт названия в {model._meta.label_lower}: «{title}».')

    def check_installed(self, data):
        if data['phase'] != 'ready':
            raise CommandError('Незавершённая операция. Проверьте манифест командой clear_demo_data --dry-run.')
        verified_rows(data)
        if len(data['files']) != len(self.assets):
            raise CommandError('В манифесте неполный список изображений.')
        for entry in data['files']:
            path = file_path(entry)
            if not path.is_file() or digest(path.read_bytes()) != entry['digest']:
                raise CommandError(f'Файл из манифеста отсутствует или изменился: {entry["name"]}.')

    def save(self, manifest, data):
        def save_object(obj):
            obj.full_clean()
            obj.save(force_insert=True)
            record(data, obj)

        def save_image(obj, field):
            key = getattr(obj, field).name.removesuffix('.webp')
            private, payload = self.assets[key]
            setattr(obj, field, store_file(manifest, data, key, payload, private))
            save_object(obj)

        for category in self.categories:
            save_object(category)
        for category, product, characteristics, images in self.products:
            save_object(product)
            save_object(LINK(category=category, product=product))
            characteristics.product = product
            save_object(characteristics)
            for image in images:
                image.product = product
                save_image(image, 'image')
        for post, blocks in self.posts:
            save_image(post, 'cover')
            for block in blocks:
                block.post = post
                if block.kind == PostBlock.Kind.IMAGE:
                    save_image(block, 'image')
                else:
                    save_object(block)
        data['phase'] = 'ready'
        manifest.write(data)
