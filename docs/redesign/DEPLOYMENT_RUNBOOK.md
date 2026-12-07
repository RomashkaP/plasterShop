# Обновление Fairy Workshop на plotnikovashop.ru

План обновления сайта на VPS FATMETAL. Команды исходят из production-конфигурации проекта и рассчитаны на отдельное окно обновления. Действующие настройки VPS сверяются по шагу 2. Команды для VPS в задании №17.1 не запускались. [Условия выпуска](PRE_DEPLOY_CHECKLIST.md)

## 1. Схема запуска и исходные условия

| По репозиторию | На VPS перед изменениями |
|---|---|
| В `/srv/plaster-shop` рабочий вариант по инструкции — отдельный `-f docker-compose.prod.yaml`, проект `plaster-shop-prod`, env-файл `.env.production`. Сервисы `db` и `web`. `docker-compose.yaml` предназначен для разработки и запускает `migrate` автоматически. | Сверьте метки работающих контейнеров, имя проекта, Compose-файлы, override, env-файл и чистоту checkout. При расхождении адаптируйте команды к действующей конфигурации и повторите репетицию. |
| `db` использует PostgreSQL 18.7, образ закреплён digest, том `postgres_data` смонтирован в `/var/lib/postgresql`. Порт БД не публикуется. Init-скрипты роли и HBA выполняются штатным entrypoint PostgreSQL при инициализации пустого кластера. | Подтвердите имя и источник действующего тома, версию PostgreSQL, роль и владельцев объектов, настроенные HBA и журналирование. Несовпадение кластера или тома останавливает обновление. |
| `web` работает от UID/GID `10001:10001`. Публичные медиа — bind-mount `PROD_MEDIA_DIR` в `/app/media`. Gunicorn опубликован на loopback, порт задан `PROD_WEB_PORT` (по умолчанию 8000). | Сверьте фактический путь медиа и его доступность Nginx, монтирование в `web`, порт, `proxy_pass`, TLS, безопасное логирование и правила обслуживания. |
| Новый Compose-том `blog_private` смонтирован в `/var/lib/plaster-shop/blog-private`. При штатном имени проекта Docker-имя — `plaster-shop-prod_blog_private`. Compose уже задаёт `BLOG_PRIVATE_MEDIA_ROOT` тем же путём. Корень тома `0700`, файлы `0600`, владелец `10001:10001`. | Проверьте факт существования и принадлежность старого тома. Обычный Nginx не читает и не монтирует этот том. Дополнительных обязательных переменных в production env-файле для релиза нет. |
| У web-образа есть Dockerfile `CMD` с Gunicorn. Production Compose заменяет его на `check_production_database` → `collectstatic --noinput` → Gunicorn. Миграции выполняются отдельным `run --rm --no-deps web ...`. WhiteNoise читает manifest-статику из `/app/staticfiles` внутри web-контейнера. | Зафиксируйте фактические образы, стартовые команды и зависимости. Проверьте, что внешний HTTP(S) обслуживает Nginx, `/healthz/` даёт 200, а порты БД и Gunicorn снаружи закрыты. |

Оставьте штатные значения настроек SMTP, OAuth и HSTS. Сверьте `DEBUG=False`, `PROD_HTTPS_MODE=proxy-https`, разрешённые хосты и доверенные HTTPS origins, настройки доверенного прокси, канонический домен ссылок сброса и точный callback `https://plotnikovashop.ru/social-auth/complete/yandex-oauth2/`. Проверьте владельцев существующих привилегированных привязок Яндекса. Значения секретов проверяйте на месте. Отдельно подтвердите копирайт подвала. Он содержит `www.lavka-iriny.ru`, а релиз предназначен для `plotnikovashop.ru`. [Шаблон Nginx](../../docker/nginx/plaster-shop.conf.example) · [Общая инструкция](../../DEPLOY.md)

## 2. Зафиксировать исходное состояние

Команды ниже рассчитаны на Bash. Выполняйте блоки по порядку в одном сеансе на VPS и останавливайтесь при любой необъяснённой ошибке. Подставляйте параметры по результатам сверки. Отключите трассировку команд.

```bash
set +x
set -euo pipefail
umask 077
cd /srv/plaster-shop
old_commit=$(git rev-parse HEAD)
git status --short --branch
test -z "$(git status --porcelain)"
git show -s --format='%H %s' "$old_commit"

project=plaster-shop-prod
env_file="$PWD/.env.production"
compose_file="$PWD/docker-compose.prod.yaml"
d=(sudo docker compose -p "$project" --env-file "$env_file" -f "$compose_file")
sudo docker compose version
test -r "$env_file"
stat -c '%a %U %n' "$env_file"
"${d[@]}" config --quiet
"${d[@]}" ps
db_id=$("${d[@]}" ps -q db)
web_id=$("${d[@]}" ps -q web)
test -n "$db_id"
test -n "$web_id"
sudo docker inspect --format '{{.Name}} image={{.Image}} project={{index .Config.Labels "com.docker.compose.project"}} files={{index .Config.Labels "com.docker.compose.project.config_files"}} dir={{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$db_id" "$web_id"
sudo docker inspect --format '{{.Name}}{{range .Mounts}}{{printf "\n  %s %s %s -> %s" .Type .Name .Source .Destination}}{{end}}' "$db_id" "$web_id"

db_volume=$(sudo docker inspect --format '{{range .Mounts}}{{if and (eq .Type "volume") (eq .Destination "/var/lib/postgresql")}}{{.Name}}{{end}}{{end}}' "$db_id")
media_dir=$(sudo docker inspect --format '{{range .Mounts}}{{if and (eq .Type "bind") (eq .Destination "/app/media")}}{{.Source}}{{end}}{{end}}' "$web_id")
private_volume=$(sudo docker inspect --format '{{range .Mounts}}{{if and (eq .Type "volume") (eq .Destination "/var/lib/plaster-shop/blog-private")}}{{.Name}}{{end}}{{end}}' "$web_id")
expected_private="${project}_blog_private"
test "$db_volume" = "${project}_postgres_data"
test -n "$media_dir"
sudo test -d "$media_dir"
if [[ -n "$private_volume" ]]; then
    test "$private_volume" = "$expected_private"
    sudo docker volume inspect "$private_volume" >/dev/null
else
    # Возможен прежний остановленный или пробный контейнер с уже созданным томом.
    if sudo docker volume inspect "$expected_private" >/dev/null 2>&1; then
        printf '%s\n' 'Приватный том существует без штатного монтирования. Установите его происхождение.'
        exit 1
    fi
fi

old_db_image=$(sudo docker inspect --format '{{.Image}}' "$db_id")
old_web_image=$(sudo docker inspect --format '{{.Image}}' "$web_id")
sudo docker image inspect --format '{{.Id}} tags={{json .RepoTags}} digests={{json .RepoDigests}} bytes={{.Size}}' "$old_db_image" "$old_web_image"
sudo docker port "$web_id"
sudo docker port "$db_id"
sudo ss -lntp
sudo nginx -t
```

При существующем штатном томе, обнаруженном без монтирования, остановитесь и установите его назначение. Если он относится к этой БД, добавьте его в опись и бэкап после остановки его писателей. При нестандартном имени или типе монтирования используйте подтверждённую схему во всех следующих шагах. Сопоставьте `PROD_MEDIA_DIR` в env-файле с найденным bind-mount. Доступ к env-файлу должен быть ограничен (обычно `0600`). Из действующей Nginx-конфигурации выясните, где включается обслуживание и как проверить его с неразрешённого адреса. Файлы TLS, unit-файлы служб и расписания фоновых писателей определяются по факту.

Выберите защищённый каталог копии вне checkout, всех публичных корней и обновляемых томов. Проверьте байты и inode на файловых системах бэкапа, Docker и медиа. Учтите размер БД и таблиц при восстановлении, файловых архивов, двух старых образов, слоёв сборки и новых загрузок с временными файлами. На изолированном хосте отдельно зарезервируйте место под восстановление.

```bash
read -r -p 'Абсолютный путь к закрытому каталогу резервных копий: ' backup_root
[[ "$backup_root" = /* ]]
test -d "$backup_root"
test -w "$backup_root"
backup_root=$(realpath "$backup_root")
docker_root=$(sudo docker info --format '{{.DockerRootDir}}')
df -hP "$backup_root" "$media_dir" "$docker_root"
df -iP "$backup_root" "$media_dir" "$docker_root"
sudo du -sh "$media_dir"
if [[ -n "$private_volume" ]]; then
    private_source=$(sudo docker volume inspect --format '{{.Mountpoint}}' "$private_volume")
    sudo du -sh "$private_source"
    df -hP "$private_source"
    df -iP "$private_source"
fi

pgsql() {
    "${d[@]}" exec -T db sh -ec '
        export PGPASSWORD="$POSTGRES_PASSWORD"
        exec psql -X --set ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"
    ' sh "$@"
}
pgsql -c 'SELECT current_database(), current_user, version(), pg_size_pretty(pg_database_size(current_database()));'
```

## 3. Снять согласованную копию

До включения обслуживания сохраните активную конфигурацию. В массив `server_paths` впишите пути фактически используемых конфигураций снаружи `/etc/nginx`, например конфигурацию TLS/Certbot и подтверждённые systemd units или cron. При `tar -C /` пути задаются без начального `/`. Включите реальные цели внешних симлинков. Содержимое файлов конфигурации, ключи и дампы храните только в закрытом каталоге. Сам каталог должен иметь режим 0700.

```bash
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup=$(mktemp -d "$backup_root/plaster-${stamp}.XXXXXXXX")
printf '%s\n' "$old_commit" > "$backup/git-commit.txt"
git symbolic-ref --short -q HEAD > "$backup/git-branch.txt" || test "$?" -eq 1
git bundle create "$backup/source.bundle" HEAD
git bundle verify "$backup/source.bundle"
install -m 0600 "$env_file" "$backup/env.production"
install -m 0600 "$compose_file" "$backup/docker-compose.prod.yaml"
sudo nginx -T > "$backup/nginx-effective.conf" 2> "$backup/nginx-check.log"
server_paths=(etc/nginx)
if sudo test -d /etc/letsencrypt; then server_paths+=(etc/letsencrypt); fi
sudo tar --numeric-owner --acls --xattrs -cpf - -C / "${server_paths[@]}" > "$backup/server-config.tar"
sudo docker inspect --format '{{.Name}} image={{.Image}}{{range .Mounts}}{{printf "\n  %s %s %s -> %s" .Type .Name .Source .Destination}}{{end}}' "$db_id" "$web_id" > "$backup/containers.txt"
sudo docker image inspect --format '{{.Id}} tags={{json .RepoTags}} digests={{json .RepoDigests}}' "$old_db_image" "$old_web_image" > "$backup/images.txt"
web_rollback_image="plaster-shop-rollback-web:$stamp"
db_rollback_image="plaster-shop-rollback-db:$stamp"
sudo docker image tag "$old_web_image" "$web_rollback_image"
sudo docker image tag "$old_db_image" "$db_rollback_image"
printf '%s\n' "$web_rollback_image" "$db_rollback_image" > "$backup/image-tags.txt"
sudo docker image save "$web_rollback_image" "$db_rollback_image" > "$backup/images.tar"
```

Включите HTTP 503 на HTTPS-виртуальном хосте для всех внешних источников, включая `/media/`, Admin и callback. Используйте действующий механизм или добавьте `geo $plaster_maintenance { default 1; }` в контексте `http` и `if ($plaster_maintenance) { return 503; }` в контексте нужного HTTPS `server` до остальных server-level rewrite/return. Для приёмки добавьте в `geo` по строке `<подтверждённый-IP-тестировщика> 0;`. Если Nginx за прокси, используйте только адрес соединения из проверенной доверенной цепочки. Маршрут ACME действует по текущей конфигурации. Сначала проверьте и перечитайте конфигурацию, затем подтвердите 503 извне, в том числе на существующем URL фото. Если есть CDN, проверьте 503 также за ним. Дождитесь завершения запросов, остановите web и всех прочих писателей БД и файлов. До окончания копирования и репетиции запись остаётся остановленной.

```bash
sudo nginx -t
sudo systemctl reload nginx
# После проверки 503 и остановки остальных писателей:
"${d[@]}" stop -t 60 web
"${d[@]}" ps
pgsql -c "SELECT usename, application_name, state, count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() GROUP BY 1,2,3;"
```

Разберите оставшиеся подключения перед продолжением. Сохраните роли и атрибуты без хешей паролей. Комплект может содержать данные клиентов и исторические OAuth-токены. Сохраняйте каждый архив и дамп с правами 0600 и передавайте комплект только в защищённое хранилище за пределами VPS.

```bash
pgsql -At -c 'SELECT app, name FROM django_migrations ORDER BY app, name;' > "$backup/django-migrations.tsv"
pgsql -At > "$backup/counts.tsv" <<'SQL'
SELECT 'products', count(*) FROM showcase_app_product
UNION ALL SELECT 'product_images', count(*) FROM showcase_app_productimage
UNION ALL SELECT 'posts', count(*) FROM blog_app_post
UNION ALL SELECT 'comments', count(*) FROM blog_app_comment
UNION ALL SELECT 'users', count(*) FROM auth_user;
SQL
pgsql -At -c 'SELECT version(), current_database(), current_user;' > "$backup/postgres.txt"
for setting in config_file hba_file ident_file; do
    config_path=$(pgsql -At -c "SHOW $setting;")
    printf '%s\t%s\n' "$setting" "$config_path" >> "$backup/postgres-config-paths.txt"
    sudo docker cp "$db_id:$config_path" - > "$backup/pg-$setting.tar"
    tar -tf "$backup/pg-$setting.tar" >/dev/null
done
"${d[@]}" exec -T db sh -ec '
    export PGPASSWORD="$POSTGRES_PASSWORD"
    exec pg_dumpall --globals-only --no-role-passwords -U "$POSTGRES_USER" -l "$POSTGRES_DB"
' > "$backup/postgres-globals.sql"
"${d[@]}" exec -T db sh -ec '
    export PGPASSWORD="$POSTGRES_PASSWORD"
    exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"
' > "$backup/db.dump"
"${d[@]}" exec -T db pg_restore --list < "$backup/db.dump" > "$backup/db-toc.txt"
sudo tar --numeric-owner --acls --xattrs -cpf - -C "$media_dir" . > "$backup/media.tar"
if [[ -n "$private_volume" ]]; then
    printf '%s\n' "$private_volume" > "$backup/blog-private-state.txt"
    sudo docker run --rm --network none --user 0:0 --entrypoint tar \
        --mount "type=volume,src=$private_volume,dst=/snapshot,readonly,volume-nocopy" \
        "$old_db_image" --numeric-owner --acls --xattrs -cpf - -C /snapshot . > "$backup/blog-private.tar"
    tar -tf "$backup/blog-private.tar" >/dev/null
else
    printf '%s\n' 'Штатный приватный том до обновления отсутствовал.' > "$backup/blog-private-state.txt"
fi
tar -tf "$backup/media.tar" >/dev/null
tar -tf "$backup/server-config.tar" >/dev/null
test -s "$backup/db.dump"
test -s "$backup/db-toc.txt"
```

При локальных правках PostgreSQL добавьте в комплект фактически используемые include-файлы через `docker cp`. Создайте контрольные суммы, затем скопируйте комплект за пределы VPS и проверьте там `sha256sum -c SHA256SUMS`. Для заранее смонтированного защищённого внешнего хранилища можно использовать `cp -a -- "$backup" "$offsite_dir/"`, где `offsite_dir` — проверенная точка монтирования. Любая ошибка копирования, неверные права или недоступная вторая копия блокируют обновление. [Архив глобальных объектов PostgreSQL](https://www.postgresql.org/docs/18/app-pg-dumpall.html)

```bash
(
    cd "$backup"
    find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum -- > SHA256SUMS
    sha256sum -c SHA256SUMS
)
```

## 4. Проверить восстановление и миграции отдельно

Используйте отдельный хост или VM с закрытой сетью и по возможности отдельным Docker daemon. Там нужны исходный commit и образы из комплекта, своё уникальное имя Compose-проекта, новый том PostgreSQL и абсолютный отдельный каталог публичных медиа. Сеть не должна иметь доступа к рабочей БД, SMTP или OAuth, а web-порт должен остаться loopback. Создайте закрытый env-файл по production-шаблону с теми же именами БД, администратора и Django-роли для сохранения владельцев объектов и отдельными тестовыми паролями и `SECRET_KEY`. Почту направьте в `django.core.mail.backends.locmem.EmailBackend`, учётные данные OAuth оставьте пустыми. Сверьте роли и гранты с `postgres-globals.sql`. При дополнительных ролях воспроизведите нужные имена, членство и права до восстановления; файл globals служит описью.

Проверьте, что `lab_project`, `lab_env`, `lab_compose`, `lab_override` и `lab_media` указывают только на репетицию, а `copy` — на полученный комплект. `lab_media` должен совпадать с `PROD_MEDIA_DIR` в `lab_env`. Проверьте контрольные суммы, затем загрузите сохранённые образы. Возьмите старый checkout из Git или `source.bundle`. Команды ниже выполняются из этого checkout.

```bash
(cd "$copy" && sha256sum -c SHA256SUMS)
sudo docker image load -i "$copy/images.tar"
readarray -t rollback_tags < "$copy/image-tags.txt"
cat > "$lab_override" <<YAML
services:
  db:
    image: ${rollback_tags[1]}
  web:
    image: ${rollback_tags[0]}
YAML
lab=(sudo docker compose -p "$lab_project" --env-file "$lab_env" -f "$lab_compose" -f "$lab_override")
"${lab[@]}" config --quiet
# Эти ресурсы должны быть пустыми перед репетицией.
if sudo docker volume inspect "${lab_project}_postgres_data" >/dev/null 2>&1 || sudo test -e "$lab_media"; then
    printf '%s\n' 'Ресурсы репетиции уже существуют. Выберите новый проект и каталог.'
    exit 1
fi
sudo install -d -m 0750 "$lab_media"
"${lab[@]}" up -d --no-deps --no-build --pull never --wait db
"${lab[@]}" exec -T db sh -ec '
    export PGPASSWORD="$POSTGRES_PASSWORD"
    exec pg_restore --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"
' < "$copy/db.dump"
sudo tar --numeric-owner --acls --xattrs -xpf "$copy/media.tar" -C "$lab_media"
```

Восстановление выполняется в только что инициализированную БД без прикладных таблиц. Сверьте кодировку, локаль, доступность расширений, владельца и права подключения к БД, параметры базы и роли. Восстановление в существующую пустую БД сохраняет эти свойства целевой базы, поэтому отличия от источника воспроизводятся отдельно. Если `blog-private.tar` есть, создайте новый одноимённый том **в рамках проекта репетиции** и восстановите архив до запуска web и чтения фото. Проверьте имя, отсутствие прежнего тома и отсутствие bind-mount на рабочие данные. При отсутствии архива том появится при первом запуске одноразовой команды релизного web. [Восстановление архива PostgreSQL](https://www.postgresql.org/docs/18/app-pgrestore.html)

```bash
# Только на хосте репетиции, при наличии blog-private.tar.
lab_private="${lab_project}_blog_private"
if sudo docker volume inspect "$lab_private" >/dev/null 2>&1; then
    printf '%s\n' 'Том репетиции уже существует. Выберите новый проект.'
    exit 1
fi
sudo docker volume create --label "com.docker.compose.project=$lab_project" \
    --label 'com.docker.compose.volume=blog_private' "$lab_private"
sudo docker run --rm -i --network none --user 0:0 --entrypoint tar \
    --mount "type=volume,src=$lab_private,dst=/snapshot,volume-nocopy" \
    "${rollback_tags[1]}" --numeric-owner --acls --xattrs -xpf - -C /snapshot < "$copy/blog-private.tar"
```

Сверьте `django-migrations.tsv` и `counts.tsv` с восстановлением. Сравните ID, связи, даты, комментарии, счётчики и контрольные суммы выборочных медиа с исходной копией. Проверьте старый release на восстановленной схеме и старых файлах. Если старый релиз уже использовал редактор, проверьте закрытость восстановленных фото для гостя. Затем остановите его web и проверьте новый образ и миграции на этой же копии по шагам 5–7 с изолированными настройками. Зафиксируйте план миграций, время восстановления и применения, результат чтения старых записей и фото, план обратного перехода и предельное время окна. Продолжайте на VPS после успешной репетиции и проверки второй копии.

## 5. Получить релиз и подготовить том под 503

У владельца заранее должен быть точный полный хеш релиза и источник, из которого этот локальный коммит будет получен на VPS. В будущем окне используйте уже согласованный опубликованный Git ref или проверенный Git bundle с веткой `feature/fairy-workshop-redesign`. Проверьте, что полученный объект равен согласованному хешу, а старый release — его предок. Если история разошлась, остановитесь до смены checkout. Поддерживайте 503 и остановку писателей. В командах ниже `release_source` — имя проверенного Git remote или путь к проверенному bundle, `release_ref` — ожидаемый ref в этом источнике, `release_commit` — полный согласованный SHA.

```bash
test -z "$(git status --porcelain)"
git fetch "$release_source" "$release_ref"
test "$(git rev-parse 'FETCH_HEAD^{commit}')" = "$release_commit"
git merge-base --is-ancestor "$old_commit" "$release_commit"
git switch --detach "$release_commit"
"${d[@]}" config --quiet
"${d[@]}" config --volumes
```

Сверьте прежнюю пару `db_volume`/bind-mount `media_dir` с конфигурацией релиза. PostgreSQL в этом изменении Compose не менялся относительно `89b7db6`. Если фактическая БД работает на требуемом образе с требуемыми параметрами, оставьте контейнер запущенным. Иначе разберите расхождение и отрепетируйте переход на том же major. При согласованной пересборке контейнера БД загрузите закреплённый образ, повторно сверьте источник тома, затем выполните `"${d[@]}" up -d --no-deps --no-build --wait db` и подтвердите прежний том, ожидаемую версию и исходные записи. Пустой кластер, другой том или неожиданный запуск init-скриптов требуют остановки.

```bash
"${d[@]}" build web
marker=$("${d[@]}" run --rm --no-deps -T web sh -ec '
    dir=/var/lib/plaster-shop/blog-private
    test "$(id -u):$(id -g)" = 10001:10001
    test "$BLOG_PRIVATE_MEDIA_ROOT" = "$dir"
    test -r /app/media && test -w /app/media && test -x /app/media || exit 1
    test "$(stat -c "%u:%g:%a" "$dir")" = 10001:10001:700
    umask 077
    marker=$(mktemp "$dir/.release-check.XXXXXXXX")
    printf "%s\n" release-volume-check > "$marker"
    test "$(stat -c "%u:%g:%a" "$marker")" = 10001:10001:600
    printf "%s\n" "${marker##*/}"
')
sudo docker volume inspect --format '{{.Name}} {{index .Labels "com.docker.compose.project"}} {{index .Labels "com.docker.compose.volume"}}' "$expected_private"
```

При первом выпуске Compose создаёт именованный том на `run` и инициализирует его каталогом из образа. Ожидаются имя `$expected_private`, метка проекта `$project` и метка тома `blog_private`. Существующий том используется повторно. При неверных правах проверьте источник и его принадлежность. После подтверждения для пустого тома разрешено исправить только корень тем же production-образом через `run --rm --no-deps --user 0:0 web sh -ec 'chown 10001:10001 /var/lib/plaster-shop/blog-private; chmod 0700 /var/lib/plaster-shop/blog-private'`. Для непустого тома сначала проверьте опись, бэкап и права файлов. Повторите проверку от UID приложения.

## 6. Применить миграции один раз и запустить web

До выполнения `migrate` сопоставьте вывод с репетицией. Обычный переход с `blog_app.0003_alter_comment_options_alter_post_options_and_more` применяет `0004_blog_editor` (поля, таблица блоков, индекс, ограничения), затем `0005_migrate_legacy_posts` (старые статьи получают статус published, дату из `time_in`, краткое описание и первый текстовый блок). Старые фото остаются в `/app/media`. Разрешение `blog_app.publish_post` создаётся Django при `post_migrate`. Если на VPS ещё не применена `accounts.0004_remove_yandex_tokens`, она очищает сохранённые токены с сохранением привязок. Проверьте её и любую более раннюю миграцию в фактическом плане на восстановленной копии.

```bash
manage() { "${d[@]}" run --rm --no-deps -T web python manage.py "$@"; }
manage check_production_database
manage check_email_uniqueness
manage check --deploy
manage showmigrations
manage migrate --plan
# Продолжайте после сверки плана с репетицией.
manage migrate --noinput
manage migrate --check
"${d[@]}" up -d --no-deps --no-build --wait web
"${d[@]}" ps
"${d[@]}" exec -T web python manage.py migrate --check
```

При `PROD_HSTS_SECONDS=0` ожидается `security.W004`. Любое иное необъяснённое предупреждение, ошибка БД, миграций, сборки статики или healthcheck оставляет сайт под 503. Ручной `collectstatic` в одноразовом контейнере не нужен: startup собирает статику в файловой системе того контейнера, который будет её обслуживать. Проверьте manifest и сохранность маркера после старта нового web. Удалите только созданный проверочный маркер.

```bash
new_web_id=$("${d[@]}" ps -q web)
sudo docker inspect --format '{{range .Mounts}}{{printf "%s %s %s -> %s\n" .Type .Name .Source .Destination}}{{end}}' "$new_web_id"
test "$expected_private" = "$(sudo docker inspect --format '{{range .Mounts}}{{if and (eq .Type "volume") (eq .Destination "/var/lib/plaster-shop/blog-private")}}{{.Name}}{{end}}{{end}}' "$new_web_id")"
[[ "$marker" =~ ^\.release-check\.[a-zA-Z0-9]+$ ]]
"${d[@]}" exec -T web sh -ec '
    test -s /app/staticfiles/staticfiles.json
    marker="$BLOG_PRIVATE_MEDIA_ROOT/$1"
    test "$(cat "$marker")" = release-volume-check
    rm -- "$marker"
' sh "$marker"
"${d[@]}" port web 8000
# Подставьте подтверждённый host-порт из вывода предыдущей команды.
curl --fail --silent --show-error "http://127.0.0.1:$web_port/healthz/"
```

## 7. Приёмка под 503 и открытие сайта

Сверьте активную конфигурацию Nginx. `/media/` указывает только на подтверждённый публичный bind-mount; `/static/`, `/admin/`, `/blog/post_list/<id>/cover/` и `/blog/post_list/<id>/images/<block_id>/` идут к Django. Убедитесь в отсутствии `alias`, `root`, симлинков и CDN-маршрутов к приватному тому. Для Admin и маршрутов приватных фото отсутствует общий proxy cache. Сверьте `Host`, `X-Forwarded-Proto` из схемы соединения, замену клиентских forwarding headers, safe log format и предел тела запроса (в примере 20 МиБ при лимите Django 16 МиБ на одну загрузку набора файлов). Выполните `sudo nginx -t` и при необходимости перечитайте конфигурацию с сохранением режима 503. Проверьте профили доступа и ошибку CSRF 403.

Из браузера на разрешённом адресе проверьте на реальном домене, одновременно подтвердив 503 для внешних адресов без допуска. Все изменения на этом этапе ограничены согласованными тестовыми аккаунтами и статьёй; сначала закончите проверки без записей. GET старой статьи может увеличить счётчик просмотров. Зафиксируйте момент первой записи после бэкапа и тестовые IDs в закрытой описи.

- [ ] HTTPS, сертификат, HTTP → HTTPS, главная, каталог, фильтрация, статика из manifest, изображения товаров и старых публикаций. Сверить исходные количества, выбранные записи и старые URL. На детальной странице товара проверить наличие кнопки Telegram с подтверждённым контактом.
- [ ] Обычный вход. Регистрация на служебный адрес, доставка HTML и текстовой частей письма, внешний вид, подтверждение адреса и полный процесс восстановления пароля.
- [ ] Вход тестового пользователя через Яндекс ID с production callback, правильный профиль и выход. При редиректе по сбросу пароля или OAuth в журналах отсутствуют токены, коды, параметры запроса и полный путь подтверждения.
- [ ] Сохранение тестовой статьи с обложкой и фото в черновике. Предпросмотр и фото доступны редактору с соответствующими правами. Гость и staff без прав блога получают 404 на публичной детали и фото. Успешный ответ на фото содержит корректный MIME, `nosniff` и `Cache-Control: private, no-store`. Прямой публичный URL к файлу тома отсутствует.
- [ ] Публикация тестовой статьи с `blog_app.publish_post` и HTTP 200 на разрешённом маршруте статьи и фото без входа. Учтите тестовую статью до открытия, чтобы посетители увидели только согласованные публикации.
- [ ] Нет необработанных ошибок в проверенных журналах Nginx, Gunicorn/Django и PostgreSQL. Смотрите `"${d[@]}" logs --since 30m web db` в закрытом терминале. В отчёт включайте только результаты и данные без секретов.

Открывайте трафик после всех блокирующих проверок и подтверждения владельцем. Верните обычные правила доступа, выполните `sudo nginx -t` и `sudo systemctl reload nginx`. С внешнего адреса подтвердите HTTPS и публичные страницы, оставьте внутренние порты закрытыми. Следите за HTTP 5xx, количеством ошибок приложения, SMTP и OAuth, свободным местом БД и файловых хранилищ.

## 8. Откат

При сбое оставьте HTTP 503, остановите web и остальных писателей, сохраните диагностику и текущее состояние БД, медиа и приватного тома отдельным согласованным комплектом. Сверьте `git-commit.txt`, сохранённые Docker image ID и теги, исходные Compose/env/Nginx и историю миграций. Текущие данные, volumes и секреты остаются в защищённом хранении.

| Момент сбоя | Действия |
|---|---|
| До миграций и новых записей | По подтверждённым старым SHA и image ID верните старый checkout и web. Сохраните исходные монтирования. Если БД пересоздавалась, верните только проверенный совместимый образ с прежним томом. Под 503 повторите smoke-проверку. |
| После миграций, до записи редакторских или иных новых данных | Исследуйте откат на копии состояния сбоя. Старый код не фильтрует черновики, а его модель создания записи не заполняет новые обязательные поля. Совместимость старого образа и новой схемы нельзя считать подтверждённой. Если все изменения схемы обратимы и проверены на копии, новым образом под 503 проверьте `manage migrate blog_app 0003_alter_comment_options_alter_post_options_and_more --plan` и примените этот целевой переход. Сверьте другие новые миграции с сохранённым списком по приложениям. Обратная `accounts.0004` не возвращает токены. После обратной миграции проверьте схему через старый образ. |
| После редакторских записей, даже под 503, или после открытия трафика | Предпочтительно исправление вперёд с текущими данными. `0005` проверяет статьи и блоки и отклоняет обратный переход при несовместимых редакторских данных. Оставьте эту защиту действующей. При необходимости восстановления старого релиза согласуйте с владельцем все записи после снимка (аккаунты, комментарии, публикации, файлы) и способ их переноса либо допустимую потерю. Храните свежий комплект отдельно от исходного. |

Для проверенного возврата старого кода и образа на совместимую БД используйте `git switch --detach "$old_commit"`, затем добавьте к старой команде Compose временный override с `web.image` из `image-tags.txt` (и `db.image`, только если её тоже требуется вернуть). Выполните `up -d --no-deps --no-build --pull never --wait web` этим Compose. Сверьте ID, монтирования, `migrate --check`, статус контейнера и приёмку под 503.

Если обратная миграция неприменима или старый образ требует точной старой схемы, восстановите согласованный снимок в **отдельном** PostgreSQL-кластере с новыми томами и отдельных файловых корнях по шагу 4. Восстановите публичные медиа того же снимка и приватный архив, если он тогда существовал. Проверьте старым образом схему, файлы, маршруты и сохранность данных. Затем, после согласования, переключите Nginx на проверенный восстановленный экземпляр с соответствующим bind-mount медиа через отдельную конфигурацию. Сохраните действовавшую БД и все тома для сверки данных. Запрещены восстановление поверх рабочей БД, `migrate --fake`, удаление блоков для обхода миграции, удаление томов, `docker compose down -v` и `docker system prune`.
