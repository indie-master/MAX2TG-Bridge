# Установка

[README](README.md) · [Конфигурация](CONFIGURATION.md) · [Обновление](UPGRADE.md)

Эта инструкция предназначена для новой установки. Для перехода с работающего локального образа используйте [UPGRADE.md](UPGRADE.md#переход-с-локальной-сборки), не создавая второй экземпляр с той же сессией.

## 1. Подготовка

- Linux amd64 или arm64, Docker Engine, Compose v2 и Git.
- Собственный аккаунт MAX.
- Приватная Telegram-супергруппа с включёнными темами.
- Бот, созданный через [BotFather](https://t.me/BotFather). Добавьте его в группу администратором с правом управления темами; удаление сообщений разрешайте только при необходимости.

Узнайте числовой ID супергруппы и ID пользователей, которым разрешено отвечать. У таких пользователей должен быть отключён режим анонимного администратора. Для служебных реакций разрешите соответствующие эмодзи в настройках группы.

## 2. Конфигурация

```bash
git clone --branch main https://github.com/indie-master/MAX2TG-Bridge.git /opt/max2tg
cd /opt/max2tg
umask 077
cp .env.example .env
mkdir -p state logs
chmod 700 state logs
nano .env
```

Заполните обязательные поля:

```dotenv
TG_BOT_TOKEN=YOUR_BOT_TOKEN
TG_CHAT_ID=-1001234567890
TG_ALLOWED_USER_IDS=123456789,987654321
REPLY_ENABLED=true
MAX_PYMAX_AUTH=qr
HEALTH_PORT=8080
```

Для SMS выберите `MAX_PYMAX_AUTH=sms` и укажите `MAX_PHONE`. Если включена двухфакторная авторизация MAX, задайте `MAX_2FA_PASSWORD`. Не меняйте режим уже работающей сессии без необходимости.

[Все переменные и значения по умолчанию](CONFIGURATION.md).

Для тестируемого non-root кандидата с UID/GID 10001 сначала подготовьте
`state/` и `logs/` для этого UID (см. [инструкцию миграции](UPGRADE.md#права-каталогов-для-non-root-кандидата)).
Не применяйте этот переход к прежней установке без согласованного бэкапа.

## 3. Однократная авторизация

Скачайте образ и запустите интерактивный экземпляр:

```bash
docker compose pull max2tg
docker compose stop max2tg
docker compose run --rm -it --no-deps --pull never -e MAX_ALLOW_INTERACTIVE_AUTH=1 max2tg
```

Следуйте указаниям для QR или SMS. При QR код может появиться в терминале и Telegram-группе. Не передавайте код, пароль и журналы третьим лицам.

После подключения MAX и сохранения сессии остановите интерактивный экземпляр через Ctrl+C. Затем запустите основной сервис:

```bash
docker compose up -d --pull never --wait --wait-timeout 120 max2tg
docker compose ps
```

Отправьте тестовое сообщение в MAX и ответьте из соответствующего топика Telegram. Обычный сервис использует сохранённую сессию и не запускает повторную авторизацию автоматически.

## 4. Версия и локальная сборка

По умолчанию используется `MAX2TG_VERSION=latest`. Для фиксации версии укажите опубликованный тег, например `MAX2TG_VERSION=1.0.0`. Проверить выбор без раскрытия секретов:

```bash
docker compose config --images
```

Готовые образы: [GHCR](https://github.com/indie-master/MAX2TG-Bridge/pkgs/container/max2tg-bridge).

Для разработки в отдельном checkout:

```bash
docker build --target test .
docker build --target runtime -t max2tg-bridge:local .
```

Используйте отдельные тестовые учётные данные, каталог состояния и имя Compose-проекта. Для локального образа укажите `image: max2tg-bridge:local` и запускайте с `--pull never`.

Не запускайте одновременно два процесса с одним MAX-аккаунтом или Telegram-ботом. Дальнейшая эксплуатация: [обновление и резервное копирование](UPGRADE.md).
