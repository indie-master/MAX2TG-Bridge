<div align="center">

# MAX2TG Bridge

![MAX2TG Bridge — New Year](assets/banner-new-year.gif)

**Два мессенджера. Единое пространство общения.**

Двусторонний мост между MAX и Telegram через форум-топики.

[![Release](https://img.shields.io/github/v/release/indie-master/MAX2TG-Bridge?label=release)](https://github.com/indie-master/MAX2TG-Bridge/releases)
[![Release build](https://github.com/indie-master/MAX2TG-Bridge/actions/workflows/release-on-version-bump.yml/badge.svg?branch=main)](https://github.com/indie-master/MAX2TG-Bridge/actions/workflows/release-on-version-bump.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](Dockerfile)
[![Docker](https://img.shields.io/badge/Docker-amd64%20%2F%20arm64-2496ED?logo=docker&logoColor=white)](INSTALL.md)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Установка](INSTALL.md) · [Настройки](CONFIGURATION.md) · [Обновление](UPGRADE.md) · [Диагностика](TROUBLESHOOTING.md) · [English](README.en.md)

</div>

> **MAX2TG Bridge** — независимый проект на базе upstream v0.11.5. Неофициальный проект, не связанный с владельцами MAX или Telegram.

## Как это работает

**MAX ↔ MAX2TG Bridge ↔ Telegram (форум-топики)**

Мост подключается к MAX через PyMax, к Telegram через Bot API и хранит постоянное состояние в SQLite.

Каждому чату MAX соответствует топик в приватной Telegram-супергруппе.
Поддерживаются несколько разрешённых пользователей Telegram, маршрутизация в несколько групп и отправка от одного общего аккаунта MAX.
Состояние, сессия и очередь доставки сохраняются в `state/`.

## Возможности

| Формат / действие | MAX → Telegram | Telegram → MAX |
| --- | --- | --- |
| Текст, Unicode, форматирование | Да | Да |
| Фото, видео, документы, альбомы | Да | Да |
| Голосовые, видеокружки | Нативно при поддержке API | Нативно при поддержке API |
| GIF и анимации | Анимация / медиа | Медиа / файл |
| Стикеры | Стикер или совместимый формат | Статические как изображение, TGS/WebM как GIF |
| Кастомные эмодзи | Доступное представление | Изолированный эмодзи как медиа, в тексте Unicode |
| Опросы | Нативный интерфейс для совместимых опросов, иначе кнопки | Создание MAX-опроса и уведомления о результатах |
| Реакции и ответы | Да | Да |
| Геолокация / контакты | Нативно при наличии данных | Текстовое представление |
| Редактирование | Да | Текст, отдельное разрешение |
| Удаление | Уведомление или opt-in удаление известных копий | Ответ командой `/rm`, opt-in |
| История | `/catchup` и догрузка при подключении | Не пересылает собственные эхо |

При недоступности нативного формата мост использует совместимое представление, если оно предусмотрено.
Это не обещание идентичности всех вложений или гарантии доставки каждого типа сообщения.
Временные ошибки обрабатываются постоянной очередью; при неопределённом результате запроса возможны повторные сообщения.

### Опросы

- MAX → Telegram: совместимые обычные опросы отображаются нативно, включая множественный выбор. Первый голос разрешённого пользователя передаётся от общего MAX-аккаунта. Кнопка «Обновить результаты MAX» запрашивает актуальные результаты оригинала.
- Telegram → MAX: обычный опрос создаётся в MAX, изменения результатов приходят ответом в исходный топик. Мониторинг выполняется примерно каждые 20 секунд, в течение 30 дней; видимые имена и ответы сообщаются только для неанонимных опросов.
- **Счётчики нативного опроса Telegram локальные.** Изменить их голосами MAX через Bot API нельзя. Чтобы получать событие голосования, бот создаёт технически неанонимную Telegram-копию, о чём предупреждает даже для анонимного оригинала MAX. Кто голосует в копии, видно в Telegram. Анонимные данные оригинала не раскрываются.

### Безопасность

Нормальный запуск использует сохранённую MAX-сессию и не запрашивает SMS/QR автоматически. Новая авторизация разрешается только явно в интерактивном терминале.
Ответы требуют `TG_ALLOWED_USER_IDS`. Автодобавление контактов, удаление и правки из Telegram по умолчанию выключены.
Автоматического удаления MAX при обычном удалении в интерфейсе Telegram нет: Bot API не предоставляет такие события в супергруппах. Используй `/rm` только осознанно. Подробнее в [SECURITY.md](SECURITY.md).

## Быстрый старт

1. Создай бота через [@BotFather](https://t.me/BotFather), приватную супергруппу с темами и добавь туда бота администратором.
2. Установи Docker Engine, Docker Compose v2 и Git.
3. Следуй [INSTALL.md](INSTALL.md): скачай конфигурацию, настрой `.env`, получи готовый образ и один раз авторизуй MAX в терминале.

## Обновление Docker

```bash
cd /opt/max2tg
docker compose pull max2tg && docker compose up -d --pull never --wait --wait-timeout 120 max2tg
```

По умолчанию используется `latest` (последний стабильный релиз). Для фиксации версии укажи `MAX2TG_VERSION=1.0.0` в `.env` или точный тег в `image:`. `pull` не меняет выбранный тег и сам не пересоздаёт контейнер. Состояние и сессия сохраняются в `state/`.

Для перехода со старого локального образа, резервного копирования и отката см. [UPGRADE.md](UPGRADE.md). Образы: [GHCR](https://github.com/indie-master/MAX2TG-Bridge/pkgs/container/max2tg-bridge).

## Команды

| Команда | Назначение |
| --- | --- |
| `/list` | Список известных чатов MAX |
| `/add <ссылка или ID>`, `/bind <ID>` | Привязка чата к топику |
| `/profile`, `/intro` | Информация и карточка чата |
| `/catchup` | Повторная загрузка недавней истории (до 200 сообщений) |
| `/read` | Отметить MAX-чат прочитанным |
| `/poll`, `/vote 1 3` | Результаты / голосование в текстовом опросе |
| `/contact` | Добавить контакт MAX |
| `/rm` | Ответом удалить связанное сообщение, если явно включено |
| `/del`, `/del_max` | Действия с топиком / чатом MAX; опасные команды |
| `/help` | Справка |

## Разработка

```bash
docker build --target test .
docker build --target runtime -t max2tg-bridge:local .
```

Тестовый этап выполняется без сетевого доступа. [CI](https://github.com/indie-master/MAX2TG-Bridge/actions) проверяет тесты и зависимости.
[CHANGELOG.md](CHANGELOG.md) описывает изменения версии. [Приёмка v1.0.0](docs/RELEASE-ACCEPTANCE.md) фиксирует реальные проверки и известные ограничения. История upstream доступна в [исходном changelog](https://github.com/indie-master/MAX2TG-Bridge/blob/87e0bcc092effc6121b9b2feca66aaa293f93836/CHANGELOG.md).

## Авторы и благодарности

История проекта сохранена. Этот форк развивается независимо, без присвоения авторства первоисточников.

<p>
  <a href="https://github.com/indie-master"><img src="https://github.com/indie-master.png?size=64" width="48" height="48" alt="indie-master" title="indie-master" /></a>
  <a href="https://github.com/miharoot"><img src="https://github.com/miharoot.png?size=64" width="48" height="48" alt="miharoot" title="miharoot" /></a>
  <a href="https://github.com/ircitdev"><img src="https://github.com/ircitdev.png?size=64" width="48" height="48" alt="ircitdev" title="ircitdev" /></a>
  <a href="https://github.com/Aist"><img src="https://github.com/Aist.png?size=64" width="48" height="48" alt="Aist" title="Aist" /></a>
  <a href="https://github.com/Pmmlabs"><img src="https://github.com/Pmmlabs.png?size=64" width="48" height="48" alt="Pmmlabs" title="Pmmlabs" /></a>
</p>

- [indie-master](https://github.com/indie-master) — сопровождающий этого форка.
- [miharoot/MAX2TG-Bridge](https://github.com/miharoot/MAX2TG-Bridge) — непосредственный upstream.
- [ircitdev/MAX2TG-Bridge](https://github.com/ircitdev/MAX2TG-Bridge) — предшествующий форк с форум-топиками.
- [Aist/max2tg](https://github.com/Aist/max2tg) — исходный проект.
- [Pmmlabs](https://github.com/Pmmlabs) и остальные участники — вклад в историю проекта.
- [MaxApiTeam/PyMax](https://github.com/MaxApiTeam/PyMax) — библиотека протокола MAX.
- В истории коммитов также присутствует автоматизированный вклад Claude; при разработке расширенной версии использовался ChatGPT.

[Полный список контрибьюторов](https://github.com/indie-master/MAX2TG-Bridge/graphs/contributors) · [История коммитов](https://github.com/indie-master/MAX2TG-Bridge/commits/)

Лицензия [MIT](LICENSE). Исходные copyright-уведомления сохранены. Использование неофициального API может быть ограничено правилами сервисов; применяй проект только с собственными аккаунтами и с согласия участников.
