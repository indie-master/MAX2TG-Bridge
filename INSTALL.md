# Установка MAX2TG Bridge

## 1. Подготовка

Linux amd64/arm64, Docker Engine с Compose v2, Git. Используй приватную Telegram-супергруппу с включёнными темами. Создай бота в @BotFather и добавь администратором: управление темами, отправка сообщений; право удаления только если требуется соответствующая функция. Отключи анонимность администратора у пользователей, которые будут отвечать через мост.

Используй только свой MAX-аккаунт. Не передавай токены и пароль сторонним людям.

## 2. Скачивание и настройки

Для стабильной версии после её публикации:

```bash
git clone --branch v1.0.0 https://github.com/indie-master/MAX2TG-Bridge.git /opt/max2tg
cd /opt/max2tg
umask 077
cp .env.example .env
mkdir -p state logs
chmod 700 state logs
nano .env
```

Для тестового кандидата вместо `v1.0.0` выбери ветку `feature/indie2-message-compat` и проверь SHA в отчёте CI.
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

## 3. Сборка и однократная авторизация

```bash
docker compose build max2tg
docker compose stop max2tg
docker compose run --rm -it -e MAX_ALLOW_INTERACTIVE_AUTH=1 max2tg
```

В терминале пройди QR/SMS и, если требуется, 2FA. QR/коды авторизации чувствительны: не пересылай журнал, держи Telegram-группу приватной. Когда MAX подключится и сохранится сессия, останови **интерактивный** экземпляр Ctrl+C. Не запускай второй экземпляр с той же сессией одновременно.

```bash
docker compose up -d --no-build --wait --wait-timeout 120
docker compose ps
```

Отправь тестовое сообщение в MAX и ответь из соответствующего топика Telegram.

Нормальный сервис не инициирует новую авторизацию. Если сессия отсутствует или недействительна, проверь причину и повтори только явную интерактивную авторизацию.

## 4. Готовый образ

После успешной публикации релиза можно использовать `ghcr.io/indie-master/max2tg-bridge:1.0.0` вместо локальной сборки. Образ должен быть доступен в GHCR и иметь нужную архитектуру; при первом выпуске владелец может потребоваться открыть видимость пакета. Для существующей установки используй инструкцию [UPGRADE.md](UPGRADE.md), а не запускай второй контейнер.

```bash
docker pull ghcr.io/indie-master/max2tg-bridge:1.0.0
docker tag ghcr.io/indie-master/max2tg-bridge:1.0.0 max2tg-bridge:1.0.0
docker compose up -d --no-build --pull never --wait --wait-timeout 120
```
