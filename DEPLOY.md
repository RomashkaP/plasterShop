# Развёртывание plaster_shop на VPS

План рассчитан на VPS с Ubuntu 24.04 LTS и `amd64`. Для первого запуска ориентир — 2 vCPU, 4 ГБ RAM и диск с запасом под PostgreSQL, фотографии и обновления Docker. Nginx работает на хосте и принимает HTTPS. Gunicorn доступен Nginx через `127.0.0.1:8000`. WhiteNoise раздаёт `/static/`, Nginx раздаёт `/media/`. PostgreSQL находится в сети Compose и хранит данные в именованном томе.

## Подготовка сервера

1. Настройте вход по SSH-ключу и проверьте его в отдельной сессии. В firewall провайдера и на сервере разрешите SSH с доверенных адресов и входящие TCP 80/443. Порты 5432 и 8000 публиковать наружу не требуется. Направьте DNS A домена на VPS. Добавляйте AAAA только при работающем IPv6.
2. Установите Docker Engine, Buildx и Compose из [официального репозитория Docker для Ubuntu](https://docs.docker.com/engine/install/ubuntu/#install-using-the-apt-repository). Установите `git`, `nginx` и Certbot с webroot согласно [инструкциям Certbot](https://certbot.eff.org/). Проверьте `sudo docker compose version`.
3. Подготовьте пустой каталог /srv/plaster-shop во владении пользователя деплоя и клонируйте репозиторий под этим пользователем. Из него выполните команды ниже. Замените `shop.example.com` реальным доменом.

```bash
git clone https://github.com/RomashkaP/plasterShop.git /srv/plaster-shop
cd /srv/plaster-shop
umask 077
cp .env.production.example .env.production
chmod 600 .env.production
```

В `.env.production` задайте `PROD_ALLOWED_HOSTS=shop.example.com,127.0.0.1`, `PROD_HTTPS_MODE=proxy-https` и `PROD_HSTS_SECONDS=0`. Сгенерируйте **три разных секрета** для `PROD_SECRET_KEY`, `PROD_DB_PASSWORD` и `PROD_DJANGO_DB_PASSWORD`, например `openssl rand -hex 32` для каждого. Имена администратора и роли Django должны различаться. `PROD_CSRF_TRUSTED_ORIGINS` оставьте пустым для сайта с одним origin. Внесите учётные данные SMTP и Яндекс OAuth в этот файл при настройке соответствующих функций.

На VPS приложение начинает с пустой базы и пустого каталога фотографий. При первой инициализации тома Compose создаёт администратора и базу. Скрипты в `docker/postgres/` создают ограниченную роль Django и правила SCRAM/HBA. В уже инициализированном томе эти скрипты повторно не выполняются. Смена env-пароля сама по себе не меняет пароль существующей роли PostgreSQL.

## Исходящая почта

Для RuSender используйте параметры из `.env.production.example`: `smtp.rusender.ru`, порт 465, `PROD_EMAIL_USE_SSL=True` и `PROD_EMAIL_USE_TLS=False`. После активации подключения внесите его логин и пароль в `.env.production`. Укажите в `PROD_DEFAULT_FROM_EMAIL` адрес, выбранный при создании подключения. Этот адрес задаётся отдельно от SMTP-логина. Можно указать имя отправителя, например `PROD_DEFAULT_FROM_EMAIL="Лавка Ирины Плотниковой <noreply@lavka-iriny.ru>"`. [Инструкция RuSender](https://rusender.ru/knowledge-base/email-service/email-api/kak-nachat-rabotu-s-smtp/)

Без реквизитов приложение запускается, а операции, требующие отправки кода, завершаются ошибкой. Для применения почтовых переменных пересоздайте только `web` командой `"${d[@]}" up -d --no-deps --force-recreate web` после сборки образа актуальной версии. Массив `d` определён ниже. Для локальной разработки переменные задаются в `.env` без префикса `PROD_`. Если настройки Яндекса уже заданы, добавьте явный `DEFAULT_FROM_EMAIL` с разрешённым адресом отправителя.

## Хранилище медиа и первый запуск

Подготовьте отдельное хранилище `/srv/plaster-shop-data/media` и установите `PROD_MEDIA_DIR=/srv/plaster-shop-data/media`. Репозиторий `/srv/plaster-shop` остаётся во владении пользователя деплоя. Nginx получает доступ только к отдельному хранилищу через группу `plaster-media`. Храните `.env.production` в репозитории с правами `0600` вне Git. Контейнер Django пишет с UID/GID `10001`. Убедитесь, что GID `10001` свободен либо уже назначен специально для этой задачи. Имя группы в командах — `plaster-media`.

```bash
sudo groupadd -g 10001 plaster-media
sudo install -d -m 0750 -o root -g plaster-media /srv/plaster-shop-data
sudo install -d -m 2750 -o 10001 -g plaster-media /srv/plaster-shop-data/media
sudo usermod -aG plaster-media www-data
```

После изменения групп перезапустите Nginx при его первом запуске с готовой конфигурацией. Проверьте, что `www-data` читает новое фото, а Django может записывать файлы. Режим `2750` наследует группу для новых каталогов, права файла зависят от Django и файловой системы.

```bash
d=(sudo docker compose -p plaster-shop-prod --env-file .env.production -f docker-compose.prod.yaml)
"${d[@]}" config --quiet
"${d[@]}" pull db
"${d[@]}" build web
"${d[@]}" up -d --wait db
"${d[@]}" run --rm --no-deps web python manage.py migrate --noinput
"${d[@]}" run --rm --no-deps web python manage.py createsuperuser
"${d[@]}" up -d --no-build --wait web
"${d[@]}" exec -T web python manage.py check --deploy
"${d[@]}" exec -T web python manage.py migrate --check
curl -fsS http://127.0.0.1:8000/healthz/
```

## Nginx, сертификат и проверки

1. Подготовьте каталог `/var/www/letsencrypt`. Сначала включите временный HTTP-блок из [шаблона](docker/nginx/plaster-shop.conf.example) с `location /.well-known/acme-challenge/` и ответом 404 на остальные пути. Проверьте `sudo nginx -t`, перечитайте конфигурацию и получите сертификат командой `sudo certbot certonly --webroot -w /var/www/letsencrypt -d shop.example.com`.
2. После получения сертификата включите полный шаблон. Замените домен и отключите стандартный сайт Ubuntu, если он занимает `default_server`. Шаблон отклоняет неизвестные хосты. HTTP-блок сохраняет маршрут ACME и перенаправляет остальные запросы на канонический HTTPS. Выполните `sudo nginx -t`, перезапустите Nginx и проверьте `sudo certbot renew --dry-run`. Для webroot настройте deploy hook, перечитывающий Nginx после обновления сертификата.
3. Извне проверьте HTTP→HTTPS, прямой HTTPS без цикла, отсутствие доступа к портам 8000/5432, `/static/`, `/media/` и Admin. Убедитесь, что пользовательский `X-Forwarded-Proto` не меняет обработку запроса. Шаблон задаёт этот заголовок из `$scheme`. Внутренний `/healthz/` остаётся доступным Docker по HTTP.
4. Зарегистрируйте в Яндекс ID точный HTTPS callback URL `https://shop.example.com/social-auth/complete/yandex-oauth2/`. Проверьте вход и сохранение OAuth state. После проверки сертификата и продления настройте `PROD_HSTS_SECONDS` сначала на `300`, затем на `86400` и позже на `31536000`. Django добавляет HSTS на свои ответы. Для `/media/` установите согласованный заголовок в Nginx. `includeSubDomains` и `preload` требуют отдельной проверки всех доменов.

## Резервная копия, восстановление и обновление

Храните дамп, фотографии, защищённую копию `.env.production` и версию приложения за пределами VPS и Git. Для согласованного снимка остановите запись через Django на время дампа и архивации фотографий. Выполняйте команды из каталога проекта с массивом `d`, настроенным выше.

```bash
(
set -e
umask 077
backup=$(mktemp -d /var/tmp/plaster-backup.XXXXXXXX)
"${d[@]}" stop web
trap '"${d[@]}" start web' EXIT
"${d[@]}" exec -T db sh -ec 'exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$backup/db.dump"
sudo tar -C /srv/plaster-shop-data -cf - media > "$backup/media.tar"
sha256sum "$backup/db.dump" "$backup/media.tar" > "$backup/SHA256SUMS"
printf '%s\n' "$backup"
)
```

Периодически проверяйте восстановление на отдельном Compose-проекте с новым томом, отдельным env-файлом, портом и каталогом медиа. Сверьте SHA-256. Инициализируйте чистую БД с теми же именами ролей, затем из этого проекта загрузите дамп командой `exec -T db sh -ec 'exec pg_restore --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < /path/to/db.dump`. Восстановите `media.tar` в отдельный каталог с сохранением путей и проверьте права. Сверьте записи, миграции, доступность фотографий и работоспособность входа перед использованием копии.

Перед обновлением сохраните дамп, media, Git-ревизию и тег предыдущего образа. В отдельном окружении соберите новый образ, проверьте `pip check`, `check`, `check --deploy`, `makemigrations --check --dry-run` и `migrate --plan`. После проверки на копии остановите `web`, примените согласованные миграции одноразовым контейнером, затем запустите `web` и проверьте `migrate --check`, HTTP, CSS и фотографии. При совместимой схеме для отката достаточно прежнего образа и конфигурации. При несовместимой схеме сначала проверьте восстановление в отдельной БД, затем переключайте приложение на восстановленную копию. Тома с исходными данными сохраняйте до подтверждения результата.
