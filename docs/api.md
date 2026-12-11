# API и маршруты

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/` | Главная панель |
| GET | `/health` | Проверка работоспособности |
| GET | `/auth/discord` | Начало OAuth2 |
| GET | `/auth/discord/callback` | OAuth2 callback |
| POST | `/servers` | Добавление локального сервера |
| POST | `/metrics` | Ручное добавление показателей |
| POST | `/import-csv` | Импорт истории CSV |
| POST | `/servers/{server_id}/delete` | Удаление сервера |

## Пример CSV
```csv
date,members,messages,active_users
2026-11-01,120,340,38
2026-11-08,128,410,44
```

`GET /health` возвращает JSON со статусом `ok` и названием приложения.
