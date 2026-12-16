# Telegram Parser (MTProto + web)

Парсер чатов и участников Telegram. Три режима:

- **MTProto** (`chats` / `users`) — через официальный протокол (библиотека **Telethon**), работает от имени пользовательского аккаунта, не требует бота. Нужны `api_id`/`api_hash` и телефон.
- **search** — глобальный поиск чатов по ключевому слову (MTProto). Находит публичные каналы/группы на тему, **в которых ты не состоишь**. Нужен аккаунт.
- **web** — парсит открытые страницы `https://t.me/<username>` **без аккаунта, без api_id и без .env**. Работает через стандартную библиотеку Python. Даёт только публичные чаты (см. «Режим web» ниже).

---

## Установка

```bash
# 1. Клонируй репозиторий (или создай файлы вручную)
git clone <repo-url> && cd tg_parser

# 2. Виртуальное окружение
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

# 3. Установи зависимости
pip install -r requirements.txt
```

## Получение API-ключей

1. Открой https://my.telegram.org → авторизуйся по номеру телефона.
2. Перейди в **API development tools**.
3. Нажми **Create new application**, заполни любыми данными.
4. Скопируй **api_id** (число) и **api_hash** (строка).

## Настройка .env

```bash
# Скопируй шаблон
copy .env.example .env   # Windows
cp .env.example .env     # Linux/macOS

# Отредактируй .env — заполни API_ID, API_HASH, PHONE
```

| Переменная | Описание |
|---|---|
| `API_ID` | Числовой id из my.telegram.org |
| `API_HASH` | Hash из my.telegram.org |
| `PHONE` | Номер в формате `+79001234567` |
| `SESSION_NAME` | Имя файла сессии (по умолчанию `parser_session`) |
| `MIN_DELAY` / `MAX_DELAY` | Пауза между запросами, сек |
| `CHAT_LIMIT` | Ограничение чатов за запуск (0 = без лимита) |

## Первый запуск и авторизация

```bash
python main.py chats --type all
```

Скрипт запросит код из Telegram (придёт в личные сообщения аккаунта). Если включён пароль 2FA — введи и его. Сессия сохранится в файл `.session` — повторный логин не потребуется.

## Команды

### Парсинг чатов

```bash
# Все диалоги
python main.py chats --type all

# Только группы и супергруппы
python main.py chats --type groups

# Каналы с ключевым словом
python main.py chats --type channels --search "новости"

# С кастомным разделителем (TSV)
python main.py chats --type groups --delimiter $'\t'
```

### Парсинг участников

```bash
# Один чат, 5000 участников, без ботов
python main.py users --chat @my_channel --limit 5000 --no-bots

# Несколько чатов
python main.py users --chat @chan1 --chat @chan2 --chat -100123456

# Из файла chats.txt (результат режима 1)
python main.py users --from-file output/chats.txt

# С фильтрами + продолжение с чекпоинтом
python main.py users --from-file output/chats.txt --resume \
  --no-bots --no-deleted --with-username --active-days 30 --limit 2000
```

### Все флаги

| Флаг | Режим | Описание |
|---|---|---|
| `--type` | chats | `all`, `groups`, `channels`, `private` |
| `--search` | chats | Поиск в названии |
| `--chat-limit` | chats, search | Лимит чатов за запуск |
| `--keyword` | search | Поисковый запрос |
| `--chat` | users, web | Чат (можно несколько) |
| `--from-file` | users, web | Файл со списком чатов |
| `--limit` | users, web, search | Максимум (участников на чат / сообщений) |
| `--no-bots` | users | Исключить ботов |
| `--no-deleted` | users | Исключить удалённые |
| `--with-username` | users | Только с @username |
| `--active-days N` | users | Онлайн последние N дней |
| `--resume` | users, web | Продолжить с чекпоинта |
| `--delimiter` | все | Разделитель колонок |

## Режим search (глобальный поиск чатов, MTProto)

Автоматически **находит новые публичные каналы/группы по теме** — включая
те, в которых твой аккаунт не состоит. Механизм: глобальный поиск по
содержимому сообщений (`messages.searchGlobal`). Нужен аккаунт
(`api_id`/`api_hash`/`PHONE` в `.env`).

```bash
# Найти каналы, чьи посты содержат «новости»
python main.py search --keyword "новости" --type channels

# Только группы, лимит 50 уникальных чатов
python main.py search --keyword "курс" --type groups --chat-limit 50

# Больше совпадений = больше чатов всплывёт (сканирую до 500 сообщений)
python main.py search --keyword "ai" --limit 500 --chat-limit 100

# Продолжить: пропустить уже собранные ключевые слова
python main.py search --keyword "новости" --resume
```

Результат → `output/chats_discovered.txt` (тот же формат, что `chats.txt`)
и **напрямую** используется для сбора участников найденных чатов:

```bash
python main.py users --from-file output/chats_discovered.txt --resume
```

Параметры:

| Флаг | По умолчанию | Описание |
|---|---|---|
| `--keyword` | — (обязательный) | Запрос в содержимом сообщений |
| `--type` | `channels` | `channels`, `groups`, `all`, `private` |
| `--limit` | 0 | Сколько совпадений сообщений просканировать |
| `--chat-limit` | 0 | Максимум уникальных чатов записать |
| `--resume` | нет | Пропустить ключевые слова из `data/progress_search.json` |

> Как и в `users`, поиск идёт от имени аккаунта — агрессивный массовый
> поиск может вызвать limitation. Держи паузы из `.env` (мин. 3–5 c).

---

## Режим web (t.me, без аккаунта)

Парсит открытые страницы `https://t.me/<username>` напрямую — **не нужны**
`api_id`, `api_hash`, телефон, `.env` и Telethon-сессия. Только стандартная
библиотека Python.

```bash
# Один публичный чат
python main.py web --chat @durov

# Несколько чатов (можно @username и ссылки)
python main.py web --chat @durov --chat https://t.me/telegramru

# Из файла списка чатов (тот же format, что и output/chats.txt)
python main.py web --from-file output/chats.txt --resume
```

Что собирается:
- **Строка чата** → `output/chats_web.txt`: название, @username, тип, число
  подписчиков/участников, ссылка. (Колонка `id` = 0 — веб-страница не отдаёт
  точный числовой id.)
- **Авторы последних ~20 постов** → per-chat файл + `all_users.txt` +
  `usernames.txt` + общая SQLite-база (дедупликация совпадает с MTProto-режимом).

Ограничения (задаёт сам t.me):
- Только **public-чаты с @username**. Приватные каналы и группы, числовой
  raw id (`t.me/c/…`) и скрытые участники недоступны.
- Из превью видны **только авторы последних ~20 сообщений**, а не весь
  список участников. У каннов с анонимными постами авторов может быть 0.
- Тип «unknown» означает, что страница не содержит распознаваемых меток
  (например, спецстраницы вроде `@telegramru`).

---

## Формат выходных файлов

### output/chats.txt
```
# id | title | username | type | participants_count | link
# Parsed: 2025-01-15 10:30:00 UTC
#
-1001234567890 | Моя супергруппа | mygroup | supergroup | 15230 | https://t.me/mygroup
```

### output/<chat_id>_<title>.txt
```
# user_id | username | first_name | last_name | is_bot | is_premium | status | is_admin
# Parsed: 2025-01-15 10:30:00 UTC
#
123456 | john_doe | John | Doe | no | yes | online (expires 1736934000) | no
789012 | | Jane | Smith | no | no | last seen recently | yes

──────────────────────────────────────────────────────────────
Дата парсинга: 2025-01-15 10:30:00 UTC
Чат: Моя супергруппа
Собрано участников: 42
```

### output/all_users.txt
Сводный файл всех участников из всех чатов, без дублей по `user_id`.

### output/usernames.txt
Только @username, по одному в строке.

### data/parsed_users.sqlite3
SQLite-база всех когда-либо собранных пользователей. Используется для **глобальной
дедупликации между запусками**: `all_users.txt` и `usernames.txt` никогда не будут
дублировать уже спаршенных пользователей. Для каждого user_id хранится:
username, имена, флаг бота/premium, first_seen/last_seen, сколько чатов он входит.

### data/progress.json
Чекпоинт: какие чаты уже парсились. Используется флагом `--resume`.

## Ограничения и FAQ

### Почему не работает через Bot API?
Bot API не даёт получать список участников чата — только через **MTProto** (Telethon), который работает от имени пользовательского аккаунта.

### Скрытые участники
Если администратор включил «Скрывать участников» — API вернёт ограниченный набор (обычно только админов и ~200 недавних). Скрипт предупредит об этом в консоли и логе. Обойти это невозможно на уровне API.

### FloodWait
Telegram блокирует активный парсинг на несколько секунд/минут. Скрипт автоматически ждёт нужное время и продолжает. Если получаешь FloodWait часто — увеличивай `MIN_DELAY`/`MAX_DELAY` в `.env`.

### Риск ограничения аккаунта
Агрессивный парсинг (большое число запросов в секунду, массовый спам участникам) может привести к:
- **limitation** — временное ограничение функционала на несколько часов
- **ban** — полный бан аккаунта (редко, при массовых нарушениях)

Рекомендации:
- Парси не больше 1–2 чатов в час
- Используй паузы 3–5 секунд между запросами
- Не запускай несколько параллельных сессий
- Не отправляй сообщения собранным пользователям без их согласия

### Прогресс и чекпоинт
Файл `data/progress.json` сохраняет список уже парсенных чатов. Используй флаг `--resume`, чтобы пропустить их при повторном запуске.

### База пользователей
`data/parsed_users.sqlite3` — SQLite-база всех когда-либо собранных участников.
При каждом запуске парсер загружает её в память:
- `all_users.txt` и `usernames.txt` не содержат дублей из предыдущих запусков;
- новые пользователи автоматически дописываются в базу;
- в логе выводится статистика: `+N новых, всего M`.

База игнорируется `.gitignore` — это твои личные данные.

### Продвинутые аккаунты
Аккаунты с Telegram Premium и двумя-factor авторизацией поддерживаются — код запрашивается интерактивно через консоль.
