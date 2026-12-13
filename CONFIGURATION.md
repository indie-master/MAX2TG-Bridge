# Конфигурация

Все параметры задаются в `.env` на хосте. После изменения:

```bash
cd /opt/max2tg
docker compose up -d --no-build --no-deps max2tg
```

| Переменная | Значение / назначение |
| --- | --- |
| TG_BOT_TOKEN | Обязательный токен Telegram-бота |
| TG_CHAT_ID | Обязательный ID основной супергруппы |
| TG_ALLOWED_USER_IDS | Числовые ID через запятую; обязательно при REPLY_ENABLED=true |
| TG_ALLOWED_USER_ID | Устаревший одиночный вариант ACL |
| REPLY_ENABLED | true в шаблоне; без параметра false |
| MAX_PYMAX_AUTH | qr по умолчанию или sms |
| MAX_PHONE | Номер при SMS-авторизации |
| MAX_2FA_PASSWORD | Пароль MAX, если нужен |
| MAX_PYMAX_WORK_DIR | По умолчанию state/pymax; в Compose /app/state/pymax |
| MAX_PYMAX_SESSION_NAME | pymax-qr.db или pymax-sms.db |
| MAX_CHAT_IDS | Список разрешённых MAX-чатов |
| MAX_IGNORE_CHAT_IDS | Исключения; имеют приоритет |
| MAX_CHAT_ROUTES | JSON: MAX chat ID → Telegram group ID |
| TG_PROXY | Опциональный прокси; доступность для используемого MAX-транспорта тоже проверяй |
| STATE_DIR, LOG_DIR | В Compose переопределены на /app/state и /app/logs |
| MAX_DOWNLOAD_MB | 50 |
| TG_UPLOAD_MB | 50, дополнительные лимиты Bot API могут быть ниже |
| HEALTH_PORT | 8080 в шаблоне; если не задан, HTTP health выключен |
| DEBUG | false; не включать постоянно |
| MAX_BACKFILL | false; включение догрузки и /catchup |
| MAX_BACKFILL_LIMIT | 20, максимум 200 |
| MAX_CATCHUP | false; догрузка пропущенного при подключении |
| MAX_CATCHUP_LIMIT | 50, максимум 200 |
| MAX_AUTO_ADD_CONTACTS | false |
| MAX_ALLOW_MESSAGE_DELETE | false; команда /rm |
| MAX_ALLOW_CHAT_DELETE | false; команда /del_max |
| MAX_ALLOW_MESSAGE_EDIT | false; правки текста TG → MAX |
| SYNC_DELETE_MAX_TO_TG | false; удаление известных копий при событии MAX |
| MAX_ALLOW_INTERACTIVE_AUTH | Не задавать в .env; только одноразовый `docker compose run -it -e ...=1` |

Пример маршрутизации: `MAX_CHAT_ROUTES={"-123": -1001234567890}`. Не публикуй .env.
