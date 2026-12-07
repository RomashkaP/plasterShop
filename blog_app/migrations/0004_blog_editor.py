import blog_app.images
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('blog_app', '0003_alter_comment_options_alter_post_options_and_more')]

    operations = [
        migrations.AlterModelOptions(
            name='post',
            options={
                'permissions': [('publish_post', 'Может публиковать записи блога')],
                'verbose_name': 'Запись блога', 'verbose_name_plural': 'Записи блога',
            },
        ),
        migrations.AddField(
            model_name='post', name='cover',
            field=blog_app.images.BlogImageField(
                blank=True, storage=blog_app.images.private_blog_storage,
                upload_to=blog_app.images.private_image_name, verbose_name='Обложка',
            ),
        ),
        migrations.AddField(
            model_name='post', name='cover_focus_x',
            field=models.PositiveSmallIntegerField(
                default=50, help_text='0 — левый край, 50 — центр, 100 — правый край.',
                validators=[django.core.validators.MaxValueValidator(100)],
                verbose_name='Фокус обложки по горизонтали, %',
            ),
        ),
        migrations.AddField(
            model_name='post', name='cover_focus_y',
            field=models.PositiveSmallIntegerField(
                default=50, help_text='0 — верх, 50 — центр, 100 — низ.',
                validators=[django.core.validators.MaxValueValidator(100)],
                verbose_name='Фокус обложки по вертикали, %',
            ),
        ),
        migrations.AddField(
            model_name='post', name='excerpt',
            field=models.CharField(blank=True, max_length=300, verbose_name='Краткое описание'),
        ),
        migrations.AddField(
            model_name='post', name='published_at',
            field=models.DateTimeField(editable=False, null=True, verbose_name='Дата публикации'),
        ),
        migrations.AddField(
            model_name='post', name='status',
            field=models.CharField(choices=[('draft', 'Черновик'), ('published', 'Опубликовано')],
                                   default='draft', max_length=9, verbose_name='Статус'),
        ),
        migrations.AlterField(model_name='post', name='text', field=models.TextField(blank=True, verbose_name='Текст')),
        migrations.AddIndex(
            model_name='post',
            index=models.Index(fields=['status', '-published_at', '-id'], name='blog_post_public_order'),
        ),
        migrations.AddConstraint(
            model_name='post',
            constraint=models.CheckConstraint(
                condition=models.Q(status='draft', published_at__isnull=True)
                | models.Q(status='published', published_at__isnull=False),
                name='blog_post_status_date',
            ),
        ),
        migrations.AddConstraint(
            model_name='post',
            constraint=models.CheckConstraint(condition=models.Q(cover_focus_x__lte=100, cover_focus_y__lte=100),
                                              name='blog_post_cover_focus_range'),
        ),
        migrations.CreateModel(
            name='PostBlock',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('post', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                           related_name='blocks', to='blog_app.post')),
                ('kind', models.CharField(
                    choices=[('text', 'Текст'), ('heading', 'Подзаголовок'), ('image', 'Фотография'),
                             ('bullets', 'Маркированный список'), ('numbers', 'Нумерованный список')],
                    max_length=8, verbose_name='Тип блока',
                )),
                ('position', models.PositiveSmallIntegerField(
                    help_text='От 1 до 100. Для перестановки поменяйте числа местами и сохраните статью.',
                    validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(100)],
                    verbose_name='Позиция',
                )),
                ('text', models.TextField(
                    blank=True, help_text='Пустая строка начинает абзац. **Жирный** и *курсив* в тексте и списках. '
                    'В списке вводите каждый пункт с новой строки. Подзаголовок занимает одну строку.',
                    verbose_name='Содержимое',
                )),
                ('image', blog_app.images.BlogImageField(
                    blank=True, storage=blog_app.images.private_blog_storage,
                    upload_to=blog_app.images.private_image_name, verbose_name='Фотография',
                )),
                ('caption', models.CharField(blank=True, max_length=300, verbose_name='Подпись')),
                ('alt_text', models.CharField(blank=True, help_text='Кратко опишите, что изображено.',
                                              max_length=300, verbose_name='Альтернативный текст')),
                ('decorative', models.BooleanField(default=False, verbose_name='Декоративное изображение')),
                ('plain_text', models.BooleanField(default=False, editable=False)),
            ],
            options={
                'verbose_name': 'Блок статьи', 'verbose_name_plural': 'Блоки статьи',
                'ordering': ['position', 'pk'], 'default_permissions': (),
                'constraints': [
                    models.CheckConstraint(condition=models.Q(position__range=(1, 100)), name='blog_block_position_range'),
                    models.UniqueConstraint(fields=['post', 'position'], deferrable=models.Deferrable.DEFERRED,
                                            name='blog_block_unique_position'),
                    models.CheckConstraint(condition=models.Q(kind__in=['text', 'heading', 'image', 'bullets', 'numbers']),
                                           name='blog_block_known_kind'),
                ],
            },
        ),
    ]
