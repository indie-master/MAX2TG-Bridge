# Установка MAX2TG Bridge

## 1. Подготовка

Linux amd64/arm64, Docker Engine с Compose v2, Git. Используй приватную Telegram-супергруппу с включёнными темами. Создай бота в @BotFather и добавь администратором: управление темами, отправка сообщений; право удаления только если требуется соответствующая функция. Отключи анонимность администратора у пользователей, которые будут отвечать через мост.

Используй только свой MAX-аккаунт. Не передавай токены и пароль сторонним людям.

## 2. Скачивание и настройки

Для установки с готовым стабильным образом скачай актуальную конфигурацию:

```bash
git clone --branch main https://github.com/indie-master/MAX2TG-Bridge.git /opt/max2tg
cd /opt/max2tg
umask 077
cp .env.example .env
mkdir -p state logs
chmod 700 state logs
nano .env
```

Заполни обязательные поля:

```ini
TG_BOT_TOKEN=токен_своего_бота
TG_CHAT_ID=-100...
TG_ALLOWED_USER_IDS=123456789,987654321
REPLY_ENABLED=true
MAX_PYMAX_AUTH=qr
HEALTH_PORT=8080
```

Вариант SMS: `MAX_PYMAX_AUTH=sms` и `MAX_PHONE=+7...`; если настроен пароль MAX, укажи его в `.env`. Не меняй режим авторизации уже работающей установки без необходимости.

## 3. Загрузка образа и однократная авторизация

```bash
docker compose pull max2tg
docker compose stop max2tg
docker compose run --rm -it --no-deps --pull never -e MAX_ALLOW_INTERACTIVE_AUTH=1 max2tg
```

В терминале пройди QR/SMS и, если требуется, 2FA. QR/коды авторизации чувствительны: не пересылай журнал, держи Telegram-группу приватной. Когда MAX подключится и сохранится сессия, останови **интерактивный** экземпляр Ctrl+C. Не запускай второй экземпляр с той же сессией одновременно.

```bash
docker compose up -d --pull never --wait --wait-timeout 120
docker compose ps
```

Отправь тестовое сообщение в MAX и ответь из соответствующего топика Telegram.

Нормальный сервис не инициирует новую авторизацию. Если сессия отсутствует или недействительна, проверь причину и повтори только явную интерактивную авторизацию.

## 4. Выбор версии

По умолчанию `MAX2TG_VERSION=latest` в `.env` выбирает последний стабильный образ. Для фиксации версии укажи `MAX2TG_VERSION=1.0.0` (или другой опубликованный тег). Можно также указать точный тег непосредственно в `image:` файла Compose. Проверь выбор командой `docker compose config --images` (без вывода секретов).

Образы amd64/arm64 публикуются в [GHCR](https://github.com/indie-master/MAX2TG-Bridge/pkgs/container/max2tg-bridge). Если pull не проходит, проверь существование тега и публичность пакета. Не запускай второй экземпляр со старой сессией.

## 5. Сборка из исходников (для разработки)

Используй отдельный checkout и не запускай его с production-сессией:

```bash
docker build --target runtime -t max2tg-bridge:local .
```

Для отдельной тестовой установки замени `image:` на `max2tg-bridge:local` и запускай Compose с `--pull never`. Обычная установка не требует сборки.

[Обновление и переход с локального образа](UPGRADE.md).
