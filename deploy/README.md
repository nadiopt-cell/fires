# Деплой для пользователей ООПТ (Docker + Caddy)

Сервис рассчитан на 10–50 пользователей: одно приложение, один ключ NASA FIRMS,
вход по логину/паролю, HTTPS автоматически.

## Что нужно

- VPS: **2 vCPU, 2–4 ГБ RAM, 20 ГБ диска**, Ubuntu 22.04/24.04.
- Домен или поддомен, например `fires.oopt-ivanovo.ru`.
- Docker Engine + Compose plugin (официальная инструкция:
  <https://docs.docker.com/engine/install/ubuntu/>).
- Открытые порты **80** и **443**.

Почему 2–4 ГБ: выгрузка GeoTIFF режет и склеивает каналы в памяти.
При 2 ГБ оставьте `MAX_OUTPUT_PIXELS=15000000` и `MAX_CONCURRENT_EXPORTS=1`.

## 1. DNS

В панели домена создайте A-запись:

```
fires.oopt-ivanovo.ru.   A   <IP сервера>
```

Дождитесь распространения (`nslookup fires.oopt-ivanovo.ru`).

## 2. Код на сервере

```bash
git clone <URL-репозитория> fires
cd fires
cp .env.example .env
```

Если GitHub недоступен с сервера — скачайте zip репозитория и распакуйте,
либо скопируйте папку через `scp`.

## 3. Пароль и ключ

Сгенерируйте bcrypt-хеш пароля:

```bash
docker run --rm caddy:2.8-alpine caddy hash-password --plaintext 'надёжный-пароль'
```

Скопируйте вывод (начинается с `$2a$14$...`). Заполните `.env`:

```ini
DOMAIN=fires.oopt-ivanovo.ru
AUTH_USER=oopt
AUTH_HASH='$2a$14$...'
FIRMS_MAP_KEY=ваш_ключ_nasa
```

Ключ FIRMS — один на весь сервис, пользователям его знать не нужно.
Получить: <https://firms.modaps.eosdis.nasa.gov/api/map_key/>.

> Одинарные кавычки вокруг хеша обязательны: внутри есть `$`, и Docker Compose без кавычек попытается подставить их как переменные.

Файл `.env` в `.gitignore` — не коммитьте его.

## 4. Запуск

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f caddy
```

В логах Caddy должно появиться получение сертификата Let's Encrypt.
Откройте `https://fires.oopt-ivanovo.ru` — браузер спросит логин и пароль.

Проверка без браузера:

```bash
curl -u oopt:пароль https://fires.oopt-ivanovo.ru/api/health
```

## 5. Несколько пользователей

По умолчанию один общий логин. Можно завести отдельные — добавьте строки
в `deploy/Caddyfile`:

```caddyfile
basic_auth {
    oopt-ivanovo $2a$14$...
    oopt-vologda $2a$14$...
}
```

```bash
docker compose restart caddy
```

Отдельные логины удобнее: можно отозвать доступ одной организации, не меняя
пароль остальным.

## Обновление

```bash
git pull
docker compose up -d --build
```

Сертификаты и кэш сохраняются в named volumes, пересоздание контейнеров их не теряет.

## Обслуживание

- Логи: `docker compose logs -f app`, `docker compose logs -f caddy`.
- Состояние: `docker compose ps`, `docker stats`.
- Очистить кэш GeoTIFF: `docker compose exec app rm -rf /app/output/cache/*`.
- Кэш ограничен `CACHE_MAX_GB` (по умолчанию 10 ГБ) и `CACHE_TTL_DAYS`.
- Бэкапить нужно только `.env` и репозиторий. Пользовательских данных нет,
  кэш снимков можно потерять без последствий.

## Если что-то не работает

| Симптом | Что проверить |
|---|---|
| 502 Bad Gateway | `docker compose logs app`; контейнер `app` должен быть `healthy` |
| Нет сертификата | DNS ещё не обновился; порты 80/443 закрыты firewall |
| Долгая выгрузка GeoTIFF | уменьшить `MAX_OUTPUT_PIXELS` или добавить RAM |
| «Сервер занят» | уменьшить `MAX_CONCURRENT_EXPORTS` не нужно; подождать или увеличить лимит |
| FIRMS: «ключ отклонён» | проверить `FIRMS_MAP_KEY`, перезапустить `docker compose up -d` |
| Кончилось место | уменьшить `CACHE_MAX_GB`, очистить кэш |

## Безопасность

- Наружу открыт только Caddy (80/443). Порт приложения `8765` не публикуется.
- Вход по паролю + HTTPS + HSTS.
- `read_only` контейнер, запуск от непривилегированного пользователя.
- Лимиты: параллельные выгрузки, частота запросов, размер AOI.
- Регулярно обновляйте Docker и образы: `docker compose pull && docker compose up -d`.

## Российский хостинг

Тот же `docker-compose.yml` работает на Yandex Cloud, VK Cloud, Selectel и любом
VPS с Docker. GitHub нужен только для получения кода и обновлений; можно
использовать GitVerse или обычный zip.