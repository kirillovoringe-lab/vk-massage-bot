# VK Massage Bot (Render + PostgreSQL)

## Что это
VK-бот для группы, который записывает на массаж и сохраняет записи в PostgreSQL (Render Postgres).

## Как задеплоить на Render (самый простой путь)
1) Создай репозиторий на GitHub и залей туда файлы:
- bot.py
- requirements.txt
- render.yaml

2) В Render:
- Dashboard → **New** → **Blueprint**
- Выбери репозиторий
- Render создаст:
  - Background Worker (service)
  - Postgres database

3) В процессе создания Blueprint Render попросит значения:
- `VK_GROUP_TOKEN` (токен сообщества ВК)
- `ADMIN_VK_ID` (твой числовой id)

4) После deploy бот начнёт работать.

## Где взять токен VK_GROUP_TOKEN
В группе ВК: Управление → Настройки → Работа с API → Ключи доступа → Создать ключ (Сообщения сообщества).

## Важно
- Для работы Long Poll у группы должны быть включены сообщения и Long Poll API.
- Для продаваемого продукта следующим шагом обычно делают:
  - хранение состояния диалога в БД (а не в памяти)
  - multi-tenant (несколько клиентов/токенов на одном сервисе)

