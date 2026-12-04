# Технический аудит перед редизайном

> Это сводка результатов задания №1 по исходникам, сохранённая для работы над редизайном. Отдельный полный файл отчёта №1 не был приложен: исходный отчёт воссоздан из ранее предоставленного ответа и не заявляется как полная копия отчёта аудита. Перечни ниже охватывают проверенные в отчёте области. Runtime, production и браузерный аудит не проводились. Внешний аудит не повторялся при создании этой документации.

## Репозиторий и окружение

- Git-репозиторий расположен во вложенной папке проекта. Базовый коммит — `8bdfb73`. В начале задания №3 активной была `master`, рабочее дерево было чистым.
- Указанный Dockerfile образ — `python:3.14.10-slim-trixie`, закреплённый digest. Локальное `venv` подтверждает Python `3.13.1`.
- `requirements.txt` фиксирует Django `5.2.19`, Pillow `13.0.0`, psycopg `3.3.9`, WhiteNoise `6.11.0`, Gunicorn `27.0.1`, `social-auth-app-django` `8.2.0` и `social-auth-core` `7.3.0`.
- Метаданные локального окружения подтверждают Django `5.2.8`, Pillow `12.1.0`, psycopg `3.2.13`, WhiteNoise `6.11.0`, Gunicorn `25.1.0`, `social-auth-app-django` `5.7.0` и `social-auth-core` `4.8.3`. Это различие конфигураций. Оно не подтверждает состояние целевого Docker или production.
- В репозитории зарегистрированы приложения `accounts`, `blog_app`, `showcase_app`, проект `plaster_shop`, Django contrib и `social_django`.
- Шаблоны находятся в общем `templates/` и в `templates/` приложений. Используется Django Template Engine и серверная выдача страниц.

## Маршруты и функциональность

Корневой URLconf — `plaster_shop/urls.py`; вложенные маршруты описаны в `accounts/urls.py`, `showcase_app/urls.py` и `blog_app/urls.py`.

| Маршрут | Имя | Представление и шаблон |
|---|---|---|
| `/` | `showcase_list` | `ShowcaseView`; `showcase_app/showcase_list.html`. Одновременно главная и каталог; GET категории и сортировка цены |
| `/<int:pk>/` | `product_detail` | `ProductDetailView`; `showcase_app/product_detail.html` |
| `/blog/post_list/` | `post_list` | `PostListView`; `blog_app/post_list.html`; 10 записей на страницу |
| `/blog/post_list/<int:pk>/` | `post_detail` | `PostDetailView`; `blog_app/post_detail.html` |
| `/blog/post_list/<int:pk>/comment/` | `comment_create` | Вход обязателен; комментарий отправляется POST |
| `/accounts/registration/` | `registration` | Регистрация; `accounts/registration_page.html` |
| `/accounts/email_code_confirmation/` | `email_code_confirmation` | Код email; `accounts/email_code_confirmation_page.html` |
| `/accounts/login/` | `login` | Локальный вход и запуск Яндекс ID; `accounts/login_page.html` |
| `/accounts/profile_page/` | `profile_page` | Профиль, смена псевдонима, выход и условная привязка Яндекс ID |
| `/accounts/change_username/` | `change_username` | `accounts/change_username_page.html` |
| `/accounts/password-reset/` и вложенные done, confirm, complete | `password_reset`, `password_reset_done`, `password_reset_confirm`, `password_reset_complete` | Восстановление Django; шаблоны `accounts/password_reset_*.html` |
| `/accounts/send_conf_code_again/` | `send_conf_code_again` | Повторная отправка кода, POST |
| `/accounts/link-yandex/` | `link_yandex` | Проверка пароля и начало привязки, POST |
| `/accounts/logout/` | `logout` | Выход, POST |
| `/accounts/send_code_reset_password/`, `/accounts/confirmation_code_reset_password/`, `/accounts/reset_password/` | Имена старых маршрутов | Временная заглушка перенаправляет на вход |
| `/social-auth/…` | namespace `social` | URL `social_django`, в том числе начало и callback OAuth |
| `/admin/` | `admin:index` | Стандартная Django Admin |
| `/healthz/` | `healthcheck` | Текстовый ответ для проверки доступности |

`main_page_view` и `templates/main_page.html` существуют, но подключённого маршрута к ним в корневом URLconf нет. Подтверждённых страниц поиска, избранного, корзины и оплаты, подписки блога, категорий блога, отдельной страницы мастерской и страницы контактов нет.

## Модели и карточки

- `showcase_app.Product`: `title`, `description`, `price`; поля даты создания нет. `ProductImage` связан через `related_name="images"`. `ProductCharacteristics` связан один-к-одному, `Category` имеет M2M-связь с товарами.
- Каталог по умолчанию сортирует продукты по `-id`; при GET `sort=price_inc` или `sort=price_dec` — по цене. Фильтр категории передаётся через GET.
- Карточка использует название, цену, первое изображение либо заглушку. Ссылка записана как относительный `href="{{ product.id }}"`, маршрут детали содержит завершающий slash.
- `blog_app.Post` содержит `title`, `text`, `time_in`, необязательное фото и `views`. `Comment` связан с пользователем и публикацией. Список аннотирует `comments_count`; DetailView передаёт `comments`, но не аннотирует `comments_count`, которое также читает шаблон.
- В списке блога используется `truncatechars_html:300|safe`; точку доверия/санитизации текста необходимо проверить до переноса или расширения такого вывода. В Admin HTML предпросмотр строится через `mark_safe` со значением URL изображения. Это точки проверки безопасности, не заключение о доказанной эксплуатации.
- У `PostDetailView` явный список комментариев отсортирован по дате; обработчик создаёт комментарий напрямую из POST без отдельной формы Django и явной проверки метода.

## Шаблоны и frontend

Общий `templates/base.html` подключает `base.css`, `header.css`, `footer.css`, Google Fonts Poppins/Open Sans и Font Awesome 6.5 CDN. В нём блоки `title`, `extra_css`, `content`, `extra_js`, общие header/footer. Каталог и блог имеют отдельные CSS-файлы, аккаунты используют `accounts.css`. Есть HTML-письмо подтверждения `accounts/templates/accounts/verification_code.html` и текстовые шаблоны письма восстановления.

Единственный найденный проектный JavaScript — inline-скрипт галереи `showcase_app/templates/showcase_app/product_detail.html`. Он зависит от `#mainImage`, `#imageModal`, `#zoomedImage`, `.zoomed` и inline `onclick`. При отсутствии главного фото элемент `#mainImage` отсутствует, скрипт обращается к свойству несуществующего элемента. Других файлов JS, AJAX, отдельного мобильного меню или анимаций прокрутки в аудированном публичном frontend не было найдено.

CSS лежит в `static/css/`: `base.css`, `header.css`, `footer.css`, `showcase.css`, `product_detail.css`, `blog.css`, `accounts.css`. CSS Custom Properties и `!important` в просмотренных файлах отсутствуют. Обнаружены повторяющиеся/пересекающиеся правила блога, повторные блоки `.modal` и `.modal-content`, повтор `.footer-contact`, переопределение `.container` в стилях каталога и кандидаты `.showcase-grid`, `.avatar-badge.login-icon`, `.thumbnail.active`, не найденные в проверенных шаблонах. Перед удалением требуется проверка подключений. Breakpoints в проверенных стилях — `520`, `600`, `768`, `900` px.

## Формы и безопасность

Формы регистрации, email-кода, входа и смены псевдонима находятся в `accounts/forms.py`. Проверка пароля, подтверждение по коду и лимиты регистрации реализуются серверным кодом. Авторизация поддерживает email и Яндекс ID. Привязка Яндекс ID требует входа и POST с повторным вводом текущего пароля. Восстановление использует штатные Django формы и токен, специфичные серверные ограничения, общий публичный ответ и таймаут 1800 секунд.

Просмотренные собственные POST-формы содержат `{% csrf_token %}`. При редизайне сохранять методы, URL, имена полей, ошибки формы и сообщений, сессионные состояния и CSRF. Наличие CSRF в шаблоне проверено по коду, полноценное прохождение тестов в этой задаче не подтверждено.

## Django Admin и Dashboard

Используется `django.contrib.admin.site`, кастомного `AdminSite` или административных шаблонов в проекте не найдено. Проектные разделы: `Product`, `Category`, `Post`, `Comment`. `auth.User` и `auth.Group` зарегистрированы штатными Django admin-классами.

`ProductAdmin` показывает название, цену, категории и HTML-предпросмотр первой картинки, поддерживает фильтр по категориям и поиск по названию/описанию. Три inline-компонента — `ProductCharacteristicsInline`, `ProductImageInline`, `ProductCategoryInline`. Изображения и характеристики также снимаются с самостоятельной регистрации. `blog_app.admin` регистрирует `Post` и `Comment` без кастомного ModelAdmin. `accounts.admin` собственных моделей не регистрирует.

Dashboard может считать записи в `Product`, `Post`, `auth.User`; последним товарам даты создания недостаёт, поэтому `-pk` означает только приблизительный порядок. Для товара нужны `title`, `price` и связанное изображение. Административные ссылки следует строить по именованным admin URL. Запросы Dashboard, права конкретных пользователей и реальные данные базы не проверялись. Счётчики и быстрые действия необходимо ограничивать по разрешениям.

## Статика, media и deployment

В `plaster_shop/settings.py`: `STATIC_URL='/static/'`, `STATIC_ROOT=BASE_DIR/'staticfiles'`, `STATICFILES_DIRS=[BASE_DIR/'static']`, `MEDIA_URL='/media/'`, `MEDIA_ROOT` задаётся окружением с локальным fallback. Статический storage настраивается через `STORAGES`: `StaticFilesStorage` при DEBUG и `CompressedManifestStaticFilesStorage` иначе. Настройки содержат также legacy `STATICFILES_STORAGE`. WhiteNoise есть в middleware. Production Compose запускает `collectstatic --noinput` перед Gunicorn. Production Compose и пример Nginx задают хранение/раздачу media отдельно от static. Для новых собственных CSS/JS/SVG/шрифтов подходят соответствующие каталоги под `static/`, административные стили нужно подключать изолированно.

## Тесты и ограничения подтверждения

В репозитории существуют `accounts/tests.py`, `accounts/test_registration.py`, `accounts/test_identity.py`, `accounts/test_password_reset.py`, `plaster_shop/test_https_settings.py`; они содержат существенные проверки регистрации, OAuth, паролей, ограничений частоты и HTTPS. `blog_app/tests.py` и `showcase_app/tests.py` — заготовки. В рамках аудита тесты не запускались. Browser/E2E, мобильные макеты, production, база данных, эффективный Admin model registry на закреплённом образе и поведение сайта в работающем окружении не проверялись. Эти ограничения нельзя трактовать как успешную runtime-валидацию.
