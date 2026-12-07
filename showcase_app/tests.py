from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.urls import reverse

from .models import Category, Product, ProductImage


class CatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.first = Product.objects.create(title='Ваза', description='Гипс & мел', price=200)
        cls.second = Product.objects.create(title='Фигура <А>', price=100)
        cls.third = Product.objects.create(title='Подставка', price=300)
        cls.category = Category.objects.create(title='Категория')
        cls.category.products.add(cls.first, cls.third)

    def test_category_and_order(self):
        first, second, third = self.first, self.second, self.third
        for params, expected in (
            ({}, [third, second, first]),
            ({'sort': 'price_inc'}, [second, first, third]),
            ({'sort': 'price_dec'}, [third, first, second]),
            ({'sort': 'unknown'}, [third, second, first]),
            ({'category': self.category.pk}, [third, first]),
            ({'category': self.category.pk, 'sort': 'price_inc'}, [first, third]),
            ({'category': self.category.pk, 'sort': 'price_dec'}, [third, first]),
        ):
            with self.subTest(params=params):
                response = self.client.get(reverse('showcase_list'), params)
                self.assertEqual(list(response.context['products']), expected)

    def test_invalid_or_absent_category_shows_whole_catalog(self):
        for value in ('', 'abc', '-1', '1.5', str(2**63), '9' * 4400, self.category.pk + 1):
            with self.subTest(value=str(value)[:20]):
                response = self.client.get('/', {'category': value, 'sort': 'price_inc'})
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.context['current_category'])
                self.assertEqual(list(response.context['products']), [self.second, self.first, self.third])

    def test_card_links_escaping_and_query_count(self):
        ProductImage.objects.create(product=self.third, image='product_images/test.jpg')
        ProductImage.objects.create(product=self.third, image='product_images/second.jpg')
        with self.assertNumQueries(3):
            response = self.client.get('/')
        self.assertContains(response, 'Фигура &lt;А&gt;')
        self.assertContains(response, '/media/product_images/test.jpg')
        self.assertEqual(len(response.context['products'][0].card_images), 1)
        self.assertNotContains(response, '/media/product_images/second.jpg')
        self.assertContains(response, 'Нет фотографии')
        detail = reverse('product_detail', args=[self.first.pk])
        self.assertContains(response, f'href="{detail}"')
        self.assertContains(self.client.get(detail), 'Гипс &amp; мел')
        self.assertEqual(self.client.get(reverse('product_detail', args=[self.third.pk + 1])).status_code, 404)

    def test_admin_image_url_stays_in_one_attribute(self):
        preview = admin.site.get_model_admin(Product).get_first_image_preview
        self.assertEqual(preview(self.first), 'Нет изображений')
        ProductImage.objects.create(product=self.first, image='product_images/a"b.jpg')
        self.assertIn('src="/media/product_images/a%22b.jpg"', preview(self.first))
        with patch.object(self.first, 'get_first_image', return_value='/media/a"b&c.jpg'):
            self.assertIn('src="/media/a&quot;b&amp;c.jpg"', preview(self.first))

    def test_product_admin_access(self):
        url = reverse('admin:showcase_app_product_changelist')
        user = User.objects.create_user('customer')
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 302)
        user.is_staff = True
        user.save(update_fields=['is_staff'])
        self.assertEqual(self.client.get(url).status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename='view_product', content_type__app_label='showcase_app'))
        self.assertContains(self.client.get(url), 'Ваза')
        self.assertEqual(self.client.get(reverse('admin:showcase_app_product_add')).status_code, 403)
        user.is_superuser = True
        user.save(update_fields=['is_superuser'])
        self.assertEqual(self.client.get(reverse('admin:showcase_app_product_add')).status_code, 200)
