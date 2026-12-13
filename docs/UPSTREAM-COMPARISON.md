# Сравнение исходных проектов

Базовый снимок основных веток на 14 декабря 2026 года; колонка этого форка также учитывает последующие изменения, описанные в конце документа. Сравнение ограничено прямой историей проекта, а не всеми публичными форками. Источники: README, конфигурация, зарегистрированные обработчики команд, история коммитов и документация приёмки.

| Репозиторий | Проверенный commit |
| --- | --- |
| [Aist/max2tg](https://github.com/Aist/max2tg) | [0451c0e1](https://github.com/Aist/max2tg/tree/0451c0e1dd32f7bb80efe33f516dea79ea869279) |
| [ircitdev/MAX2TG-Bridge](https://github.com/ircitdev/MAX2TG-Bridge) | [2ae31aef](https://github.com/ircitdev/MAX2TG-Bridge/tree/2ae31aef667b5136748d3edba7692eaf7ba30c34) |
| [miharoot/MAX2TG-Bridge](https://github.com/miharoot/MAX2TG-Bridge) | [3b934a3b](https://github.com/miharoot/MAX2TG-Bridge/tree/3b934a3b7df328bbf0f1a773f7ef6748ab76155d) |
| [indie-master/MAX2TG-Bridge](https://github.com/indie-master/MAX2TG-Bridge) | [f17489c5](https://github.com/indie-master/MAX2TG-Bridge/tree/f17489c578ee14bd9044b7682f97d76a1926de52) |

| Возможность | [Aist](https://github.com/Aist/max2tg) | [ircitdev](https://github.com/ircitdev/MAX2TG-Bridge) | [miharoot](https://github.com/miharoot/MAX2TG-Bridge) | Этот форк |
| --- | --- | --- | --- | --- |
| Транспорт MAX | WebSocket v10 | WebSocket v10 | PyMax | PyMax 2.5.0 |
| Авторизация | Токен и ID устройства | Токен и ID устройства | QR/SMS | QR/SMS, явный интерактивный вход |
| Маршрутизация | Один Telegram-чат | Топики одной группы | Топики нескольких групп | Топики нескольких групп |
| Отправка из Telegram | Кнопка «Ответить» | Сообщения в топиках | Сообщения в топиках | Сообщения в топиках |
| Постоянная очередь SQLite | Не подтверждена | Не подтверждена | В обе стороны | В обе стороны, исправления повторов |
| История и `/catchup` | Не подтверждены | `/sync` создаёт топики | Есть | Есть; `/sync` с предпросмотром |
| Ответы, правки, реакции по ID сообщения | Цитаты/ответ через кнопку | Цитаты | Есть | Есть; опасные правки по разрешению |
| Голосовые TG → MAX | Вложения | OGG-файл | Нативные | Нативные, дополнительные пути восстановления |
| Опросы MAX и передача голосов в MAX | Нативная Telegram-копия без передачи голоса в MAX | Обработчик не найден | Обработчик не найден | Нативные/текстовые копии, передача голоса и обновление результатов |
| Геолокация и контакты MAX → Telegram | Текст | Текст | Текст | Нативные вложения, текстовый fallback |
| Анимация из MAX PHOTO | Статичное фото | Статичное фото | Статичное фото | Исходная MP4/GIF вместо превью |
| Удаление известных копий по событию MAX | Не подтверждено | Не подтверждено | Уведомление | Опционально |
| Ограничение пользователей | Не подтверждено | Один ID | Несколько ID | Несколько ID; обязательны для ответов |
| Контейнеры | Docker | Docker | Docker | GHCR amd64/arm64, стабильный/фиксированный тег |

## Происхождение функций

- Aist: базовый мост MAX → Telegram с обратной отправкой через кнопку, WebSocket, прокси и медиа. В исходнике также есть отдельные параметры MAX-прокси, Telegram Bot API URL и таймаутов; текущий форк не следует считать совместимым с этими параметрами.
- ircitdev: топики, карточки, команды `/bind`, `/add`, `/profile`, `/intro`, `/del`, `/help`; в актуальном HEAD есть `/sync` и собственный бинарный транспорт v10.
- miharoot: PyMax, несколько групп, очередь SQLite, история, фильтрация эха, расширенный `/add`, `/list`, `/read`, `/catchup`, `/contact`, `/rm`, `/del_max`, реакции и привязки сообщений, нативная загрузка голоса, healthcheck, ограничения скачивания и повторные попытки подключения Telegram.
- indie-master: явная авторизация и обязательный ACL, opt-in опасные действия, дополнительные медиа-форматы и обработка ошибок, опросы, анимации, расширенные тесты, публикация образов и документация эксплуатации.

## Команды в проверенных версиях

| Команда | Aist | ircitdev | miharoot | Этот форк |
| --- | --- | --- | --- | --- |
| `/cancel` | Есть | — | — | — |
| `/bind`, `/add`, `/profile`, `/intro`, `/del`, `/help` | — | Есть | Есть | Есть |
| `/sync` | — | Есть | — | Есть, с фильтрами и подтверждением |
| `/list`, `/catchup`, `/read`, `/contact` | — | — | Есть | Есть |
| `/rm`, `/del_max` | — | — | Есть | По отдельным разрешениям |
| `/vote`, `/poll` | — | — | — | Есть |

Таблица составлена по регистрации обработчиков команд, а не только по README. Нативный опрос в Aist создаётся через `send_poll`, но обработчика ответов на опрос, передающего голос в MAX, в проверенной версии не найдено.

### Проверенные участки исходного кода

| Проект | Конфигурация и команды | Медиа и опросы |
| --- | --- | --- |
| Aist | [config.py](https://github.com/Aist/max2tg/blob/0451c0e1dd32f7bb80efe33f516dea79ea869279/app/config.py), [tg_handler.py](https://github.com/Aist/max2tg/blob/0451c0e1dd32f7bb80efe33f516dea79ea869279/app/tg_handler.py) | [max_listener.py](https://github.com/Aist/max2tg/blob/0451c0e1dd32f7bb80efe33f516dea79ea869279/app/max_listener.py), [tg_sender.py](https://github.com/Aist/max2tg/blob/0451c0e1dd32f7bb80efe33f516dea79ea869279/app/tg_sender.py) |
| ircitdev | [config.py](https://github.com/ircitdev/MAX2TG-Bridge/blob/2ae31aef667b5136748d3edba7692eaf7ba30c34/app/config.py), [tg_handler.py](https://github.com/ircitdev/MAX2TG-Bridge/blob/2ae31aef667b5136748d3edba7692eaf7ba30c34/app/tg_handler.py) | [max_listener.py](https://github.com/ircitdev/MAX2TG-Bridge/blob/2ae31aef667b5136748d3edba7692eaf7ba30c34/app/max_listener.py), [tg_sender.py](https://github.com/ircitdev/MAX2TG-Bridge/blob/2ae31aef667b5136748d3edba7692eaf7ba30c34/app/tg_sender.py) |
| miharoot | [config.py](https://github.com/miharoot/MAX2TG-Bridge/blob/3b934a3b7df328bbf0f1a773f7ef6748ab76155d/app/config.py), [tg_handler.py](https://github.com/miharoot/MAX2TG-Bridge/blob/3b934a3b7df328bbf0f1a773f7ef6748ab76155d/app/tg_handler.py) | [max_listener.py](https://github.com/miharoot/MAX2TG-Bridge/blob/3b934a3b7df328bbf0f1a773f7ef6748ab76155d/app/max_listener.py), [tg_sender.py](https://github.com/miharoot/MAX2TG-Bridge/blob/3b934a3b7df328bbf0f1a773f7ef6748ab76155d/app/tg_sender.py) |

## Что стоит предлагать предыдущим проектам

Список кандидатов, а не утверждение, что вся реализация отсутствует во всех исходных ветках. Перед каждым PR требуется проверка конкретных обработчиков, открытых PR и тестов целевой ветки.

| Кандидат | Ближайшая целевая ветка | Условия переноса |
| --- | --- | --- |
| Авторизация только по явному запросу; ACL | miharoot | Проверить жизненный цикл PyMax и совместимость существующих конфигураций |
| Опциональные опасные операции | miharoot | Сохранить документированное поведение либо явно обсудить изменение defaults |
| Анимированные PHOTO: исходная GIF/MP4 вместо превью | miharoot | Проверить sender, модель вложений, обработку отказов и тесты |
| Опросы и мониторинг результатов | miharoot | Переносить отдельно с SQLite-миграциями, ACL и ограничениями анонимности |
| Улучшения нативного голоса и реакций | miharoot | Отделить исправления от уже реализованных возможностей |
| Небольшие независимые улучшения форматов и доставки | ircitdev / Aist | Адаптировать к их WebSocket и другой модели маршрутизации, не переносить PyMax целиком |

Не переносить оформление README, собственные номера релизов, ссылки на пакеты indie-master или полный merge форка в upstream. Наличие подтверждённой реализации у получателя исключает соответствующее предложение. Данные живой приёмки относятся к версии этого форка, не к будущему порту на другую архитектуру.

## Первые независимые порты

На дату сравнения подготовлены два небольших изменения. Они используют актуальные ветки получателей, не требуют обновления этого форка и не содержат его релизной инфраструктуры.

| Цель | Изменение | Проверки |
| --- | --- | --- |
| ircitdev | [PR #10: нативные контакты и геолокация](https://github.com/ircitdev/MAX2TG-Bridge/pull/10) | [219 тестов, 3 предупреждения](https://github.com/indie-master/MAX2TG-Bridge/actions/runs/49170436346) |
| miharoot | [Ветка: анимация вместо статичного PHOTO](https://github.com/indie-master/MAX2TG-Bridge/tree/upstream/miharoot-preserve-animated-photo) | [97 тестов](https://github.com/indie-master/MAX2TG-Bridge/actions/runs/49170121405) |

Второе изменение отправлено вручную после отказа интеграции GitHub: [miharoot PR #1](https://github.com/miharoot/MAX2TG-Bridge/pull/1). Оба порта проверены автоматически без использования реальных аккаунтов.

Для проверки функций в этом форке: [README](../README.md), [история изменений](../CHANGELOG.md), [приёмка](RELEASE-ACCEPTANCE.md).

## Развитие после v1.0.0

- `/sync`: идея из [ircitdev 2ae31aef](https://github.com/ircitdev/MAX2TG-Bridge/commit/2ae31aef667b5136748d3edba7692eaf7ba30c34), адаптация к PyMax, ACL и маршрутизации нескольких групп.
- Настройки уведомлений, подписи и заголовков вдохновлены [PR #4](https://github.com/ircitdev/MAX2TG-Bridge/pull/4), [#8](https://github.com/ircitdev/MAX2TG-Bridge/pull/8), [#9](https://github.com/ircitdev/MAX2TG-Bridge/pull/9). Исправление отображения постов без автора учитывает [PR #5](https://github.com/ircitdev/MAX2TG-Bridge/pull/5).
