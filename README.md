# Minecraft Bot

Модульный бот для Minecraft: Python-ядро управляет жизненным циклом и общим
состоянием, а Node.js-адаптер на [Mineflayer](https://github.com/PrismarineJS/mineflayer)
работает с игрой. Всё поведение вынесено в независимые модули-пакеты
`modules/<name>/`; ядро не знает ни их имён, ни их логики.

## Архитектура

```
main.py                     меню, ввод/вывод, точка входа
├── BotController           жизненный цикл, состояние, шина событий,
│   │                       универсальные примитивы для модулей
│   └── JSBridge            JSON-RPC через stdin/stdout
│       └── bot_server.js   Mineflayer: универсальные команды и события
└── ModuleManager           discovery, загрузка/выгрузка, агрегация status/help
    └── modules/<name>/     независимые модули (Python 3.12)
```

| Слой | Отвечает за | Не знает о |
| --- | --- | --- |
| `main.py` | меню, настройки, вывод статуса | логике модулей |
| `BotController` | подключение, HP/голод/позиция/инвентарь/игроки, примитивы, `emit` | именах и поведении модулей |
| `JSBridge` | JSON-RPC между Python и Node | Minecraft-логике |
| `bot_server.js` | Mineflayer: чат, блоки, сущности, инвентарь, pathfinder | модулях и их командах |
| `ModuleManager` | поиск, загрузка/выгрузка, `status`/`help` | конкретных модулях |
| `modules/<name>/` | команды, конфиг, состояние, статус | приватных полях других модулей |

Ключевое правило: **ядро универсально**. Новый модуль не требует правок
`bot_controller.py`, `bot_server.js` или `module_manager.py`.

## Требования

- Python 3.12+
- Node.js 22+ и npm (Mineflayer 4.39 требует Node >= 22)
- Minecraft-сервер в offline-режиме (адаптер подключается с `auth: "offline"`)

## Установка

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
npm install
```

`requirements.txt` — Python-зависимости, `package.json` — Node-зависимости
Mineflayer, pathfinder, collectblock и `minecraft-data`.

Секреты (пароль для `/login`, настройки логгера) храните в `.env`:
`cp .env.example .env` (Windows: `copy .env.example .env`). Файл `.env`
в `.gitignore` и не коммитится.

## Запуск

```bash
python main.py
```

Меню:

| Пункт | Действие |
| --- | --- |
| 1 | Подключиться к серверу |
| 2 | Отключиться |
| 3–6 | Никнейм, IP, порт, версия Minecraft |
| 7 | Показать статус (включая поля модулей) |
| 8 | Загрузить модуль по имени |
| 9 | Выгрузить модуль по имени |
| 10 | Список найденных модулей |
| 11 | Мониторинг ресурсов |
| 12 | Принудительная очистка |
| 13 | Сбросить `config.json` |
| 14 | Переключить уровень логов |
| 15 | Владельцы команд (ники через запятую) |

Модули **не загружаются автоматически**: после старта выберите пункт `8` и
введите имя модуля (например, `auto_eat`). Из меню загружать и выгружать
модули можно только пока бот остановлен.

## Быстрый старт

Сценарий «с нуля до первой команды»:

1. Установите зависимости (подробнее — раздел «Установка»):

   ```bash
   python -m venv .venv
   source .venv/bin/activate      # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   npm install
   ```

2. Создайте `.env` и задайте пароль, если сервер просит `/login`:

   ```bash
   cp .env.example .env           # Windows: copy .env.example .env
   ```

3. Запустите `python main.py`.

4. Пунктами `3`–`6` задайте ник, IP, порт и версию сервера. Версия должна
   быть из списка `MINECRAFT_VERSIONS` в `settings.py`.

5. Пунктом `15` задайте `owners` — ники, которым разрешены команды из чата.

6. Пунктом `8` загрузите нужные модули. Минимальный набор для проверки:
   `chat_responder`, `position_info`, `inventory_viewer`. Для игры добавьте
   `auto_eat`, `auto_respawn`, `follow_player`; для автоматического входа —
   `auto_login`; для переподключения — `auto_reconnect`; если сервер
   показывает капчу — `captcha_watcher`.

7. Пунктом `1` подключитесь. В логе должны появиться `player_join` и
   `spawn` (на сервере с капчей — после её прохождения), а в статусе —
   актуальные `HP`, голод и позиция.

8. Напишите в чат от имени владельца:

   ```
   !help
   !pos
   !inv
   !hp
   ```

9. Проверьте действия:

   ```
   !follow Ник        или «за мной» (за самим отправителем)
   !stop              или «стой»
   ```

10. Пункт `2` отключает бота, пункт `0` завершает программу. При отключении
    модули остаются загруженными: выгрузить их можно пунктом `9`, пока бот
    остановлен.

## Права и безопасность

Управлять ботом из чата могут только ники из списка `owners`
(`config.json`, пункт меню `15`). Список регистронезависимый, дубликаты и
лишние пробелы отбрасываются, максимум — 16 ников.

- пустой `owners` — открытый режим: команды доступны всем, при старте
  выводится предупреждение;
- информационные команды (`!help`, `!pos`, `!inv`) остаются публичными;
- команды, меняющие поведение (`!eat`, `!follow`, `!stop` и т.п.), вызывают
  `self.can_command(username)` и молча игнорируют чужих;
- отказы пишутся в лог с категорией `perm` на уровне `debug`.

Задать владельцев можно и вручную — массивом или строкой:

```json
"owners": ["Alice", "Bob"]
```

```json
"owners": "Alice, Bob"
```

## Конфигурация

### `config.json`

Настройки подключения, создаются и редактируются через меню:

```json
{
  "username": "Bot",
  "host": "127.0.0.1",
  "port": 25565,
  "version": "1.21.11",
  "owners": ["YourNick"]
}
```

`version` должна быть одной из `MINECRAFT_VERSIONS` в `settings.py`.

Файл читается как UTF-8 с необязательным BOM (`utf-8-sig`): `config.json`,
сохранённый Блокнотом Windows 11, не ломает загрузку. Битый JSON, не-объект
или неверные типы полей игнорируются — бот стартует с пустыми настройками.
Порт проверяется на диапазон `1..65535`; `true`/`false` портом не считается.
`Settings.reset()` (пункт меню `13`) очищает и `owners`.

`owners` — ники игроков, которым разрешено управлять ботом из чата
(`!eat`, `!follow`, `!stop` и т.п.). Задаётся пунктом меню `15`; правила
проверки прав и открытый режим описаны в разделе «Права и безопасность».

### `modules_config.json`

Пользовательские настройки модулей. Ключ верхнего уровня — имя модуля,
значение — словарь его настроек (пример — фрагмент, реальный файл содержит
секции всех используемых модулей):

```json
{
  "auto_eat": {
    "threshold": 17,
    "verbose": true
  },
  "follow_player": {
    "distance": 2,
    "max_dist": 10
  }
}
```

Правила:

- дефолты живут в `config_defaults` класса модуля;
- секция из `modules_config.json` переопределяет их: `{**defaults, **user}`;
- отсутствующая секция или битый JSON не ломают модуль — он работает на дефолтах;
- изменения подхватываются при следующем создании экземпляра модуля
  (выгрузите и загрузите модуль заново);
- секция `console` — настройки логгера, а не модуль.

### Секреты и `.env`

Пароли и токены не хранятся в конфигах. Они читаются из `.env` в корне
проекта (файл в `.gitignore` и не попадает в git):

```bash
cp .env.example .env        # Windows: copy .env.example .env
```

```dotenv
MC_PASSWORD=мой-пароль
```

Правила загрузки (`env_loader.py`):

- формат `KEY=VALUE`, поддержаны комментарии `#`, `export`, кавычки и BOM;
- уже заданные переменные окружения **не перезаписываются** — `.env` это
  дефолт, приоритет у реального окружения;
- отсутствие или порча файла не мешают запуску;
- правки в `.env` подхватываются при следующем запуске: уже применённая
  переменная не перезаписывается в текущем процессе;
- `main.py` загружает `.env` при старте, поэтому там же можно задать
  `BOT_LOG_LEVEL`, `BOT_LOG_COLOR`, `BOT_LOG_FILE`.

`auto_login` берёт пароль только из `MC_PASSWORD`. Если старый `password`
остался в `modules_config.json`, он игнорируется, а в консоль выводится
предупреждение — секрет нужно перенести в `.env` и удалить из конфига.
Команды `/login` и `/register` отправляются с `sensitive=True`, поэтому
пароль маскируется (`/login ***`) в консоли и файле лога.

## Модульная система

### Формат модуля

```
modules/
├── base.py                  контракт Module + загрузка конфига
├── __init__.py
├── _template/               шаблон (игнорируется discovery)
│   ├── __init__.py
│   └── module.py
└── <name>/
    ├── __init__.py          реэкспорт класса
    └── module.py            реализация
```

`modules/<name>/__init__.py`:

```python
from .module import MyModule

__all__ = ["MyModule"]
```

Правила discovery (`ModuleManager.discover`):

- модуль — только каталог с `__init__.py`; плоские `modules/<name>.py`
  больше не поддерживаются;
- каталоги, начинающиеся с `_` или `.`, пропускаются (`_template` безопасен);
- класс должен наследовать `modules.base.Module` и быть объявлен внутри
  своего пакета (`__module__` начинается с `modules.<name>`);
- поле `name` уникально, непустое и не равно `"base"`;
- при дубликате имени остаётся первый найденный модуль;
- ошибка импорта одного модуля не мешает остальным;
- максимум `MAX_MODULES = 32` одновременно загруженных модулей;
- пакет перезагружается при discovery, поэтому правки в `module.py`
  подхватываются без перезапуска процесса.

### Атрибуты модуля

| Атрибут | Назначение |
| --- | --- |
| `name` | уникальное имя; совпадает с каталогом и секцией конфига |
| `description` | строка для списка модулей |
| `version` | версия модуля |
| `config_defaults` | словарь дефолтных настроек |
| `help` | `{команда: описание}` для агрегированного `!help` |

### Config

```python
class MyModule(Module):
    name = "my_module"

    config_defaults = {
        "enabled": True,
        "interval": 30,
    }

    def __init__(self, bot):
        super().__init__(bot)          # заполняет self.config
        self._enabled = bool(self.config.get("enabled", True))
        self._interval = max(1, int(self.config.get("interval", 30)))
```

Читайте настройки в `__init__` и храните в полях модуля: `self.config` —
обычный словарь, но его изменения не сохраняются на диск.

### Статус

`status()` возвращает дополнительные поля для `bot.get_status()`:

```python
def status(self) -> dict:
    return {"Следую за": self._target or "—"}
```

Поля всех загруженных модулей объединяются; при совпадении ключей побеждает
модуль, загруженный позже. Используйте уникальные ключи.

### Help

`help` агрегируется ядром (`bot.get_help()`, `bot.help_text()`), а команда
`!help` из `chat_responder` отправляет общий список в чат:

```python
help = {
    "!pos": "координаты бота",
}
```

Команды, меняющие поведение бота, должны проверять права игрока
(список `owners` из `config.json`):

```python
async def on_chat(self, username, message):
    if not self.can_command(username):
        return
    ...
```

### Хуки жизненного цикла

Все хуки необязательны, объявляются как `async def` и вызываются ядром.

| Хук | Когда вызывается | Аргументы |
| --- | --- | --- |
| `on_load` | после создания экземпляра, до начала работы модуля | — |
| `on_unload` | перед выгрузкой | — |
| `on_connected` | вход в игру (`login`) или spawn — что наступит раньше | — |
| `on_disconnected` | разрыв соединения / кик | `reason: str \| None` |
| `on_spawn` | событие spawn от Mineflayer | — |
| `on_health_change` | изменились HP или голод | `health: float, food: int` |
| `on_chat` | сообщение в чате | `username: str, message: str` |
| `on_message` | системное сообщение сервера (не чат) | `text: str, position: str, links: list[str]` |
| `on_death` | смерть бота | — |
| `on_tick` | раз в секунду, пока бот запущен | — |
| `on_stopped` | после `bot.stop()` | — |
| `on_player_join` | игрок зашёл | `username: str` |
| `on_player_leave` | игрок вышел | `username: str` |
| `on_event` | событие шины от другого модуля | `event: str, data: dict` |

Особенности диспетчеризации:

- `on_spawn`, `on_chat`, `on_message`, `on_connected`, `on_death` и подобные
  вызываются последовательно по модулям с таймаутом `HANDLER_TIMEOUT = 8`
  секунд;
- `on_tick` вызывается fire-and-forget, модули не блокируют друг друга;
- исключение в хуке логируется и не роняет ядро и остальные модули.

`login` и `spawn` — разные события. `login` приходит при входе в play-режим,
а `spawn` может задержаться (например, пока на сервере не пройдена капча).
`on_connected` вызывается, когда наступило любое из них, поэтому при капче он
может прийти раньше `on_spawn`. Свойство `bot.is_connected` становится
`True` только после `spawn`; `on_message` приносит системные сообщения сервера
и ссылки из `clickEvent` (`open_url`), которые не попадают в `on_chat`.

`cleanup()` — синхронный хук для освобождения ресурсов при выгрузке
(отмена задач, закрытие файлов). Ядро вызывает его после `on_unload`.

`on_unload` может быть корутиной: ядро дожидается её завершения (таймаут
`UNLOAD_TIMEOUT = 10` секунд), и только потом отвязывает модуль от ядра и
вызывает `cleanup()`. Поэтому `ModuleManager.unload()` и `unload_all()` —
async; из меню, `resource_monitor` и выхода они вызываются через `await`.
Зависший `on_unload` не блокирует выгрузку дольше таймаута.

`on_load` тоже может быть корутиной: `ModuleManager.load()` — async и
дожидается его с тем же таймаутом. Если хук упал (sync или async) или не
уложился в таймаут, загрузка откатывается: модуль снимается с ядра,
вызывается `cleanup()`, а `inst.bot` сбрасывается. Поэтому загрузка из
меню тоже выполняется через `await`.

### Межмодульные события

Модули не лезут в приватные поля друг друга. Взаимодействие идёт через шину:

```python
# отправитель
self.bot.emit("follow.stop", source=self.name, username=username)

# получатель
async def on_event(self, event, data):
    if event == "follow.stop":
        self._target = None
```

`emit` доставляет событие всем загруженным модулям, переопределившим
`on_event`; синхронные и асинхронные обработчики поддерживаются. Имена
событий — договорённость модулей; ядро их не интерпретирует. Рекомендуемый
формат: `<домен>.<действие>` (`follow.stop`, `movement.claim`).

### API ядра для модулей

Свойства `BotController`:

| Свойство | Тип | Описание |
| --- | --- | --- |
| `settings` | `Settings` | `username`, `host`, `port`, `version`, `owners` |
| `is_running` | `bool` | Node-процесс запущен |
| `is_connected` | `bool` | есть активное подключение к серверу |
| `user_stopped` | `bool` | бот остановлен вручную (п.2), а не аварией |
| `bridge_dead` | `bool` | мост Python↔Node недоступен |
| `health` / `food` / `food_saturation` | `float` / `int` / `float` | состояние игрока |
| `game_mode` / `difficulty` | `str \| None` | режим и сложность |
| `hunger_blocked` | `bool` | голод не тратится (peaceful/creative/spectator) |
| `position` | `dict` | `{"x": float, "y": float, "z": float}` |
| `pathfinder_ready` | `bool` | pathfinder загружен |
| `collectblock_ready` | `bool` | collectblock доступен |
| `inventory_has_space` / `empty_slots` | `bool` / `int` | место в инвентаре |

Универсальные действия (при отсутствии соединения возвращают безопасное
пустое значение, а не бросают исключение):

| Метод | Результат |
| --- | --- |
| `await send_chat(message, sensitive=False)` | отправить сообщение в чат (`sensitive` маскирует его в логе) |
| `await jump()` | прыжок |
| `await respawn()` | респавн, `bool` |
| `await equip(name)` | экипировать предмет, `bool` |
| `await consume()` | съесть/выпить предмет в руке, `bool` |
| `await get_game_info()` | `dict` с режимом, сложностью, голодом |
| `await find_blocks(names, radius=32, count=32)` | `list[dict]` позиций блоков |
| `await blocks_at(positions)` | `list[str]` имён блоков |
| `await collect_blocks(positions, timeout=60)` | `dict` результата collectblock |
| `stop_collect()` | отменить сбор (fire-and-forget) |
| `await toss_items(names)` | выкинуть стеки, `{"stacks", "total"}` |
| `await attack_nearest(names, max_dist=3.0)` | атаковать сущность, `dict` |
| `await follow_player(username, distance=2)` | идти за игроком, `bool` |
| `await stop_pathfinding()` | остановить pathfinder, `bool` |
| `await get_entities()` | `list[dict]` сущностей вокруг |
| `await refresh_inventory()` | обновить и вернуть `dict[str, int]` |
| `get_inventory()` | кэш инвентаря `dict[str, int]` |
| `get_players()` | `{имя: {"ping": ...}}` |
| `get_player_distance(username)` | дистанция или `None` |
| `get_status()` / `get_help()` / `help_text()` | общий статус и команды |
| `is_owner(username)` | может ли игрок управлять ботом, `bool` |
| `is_module_loaded(name)` | загружен ли модуль с таким именем, `bool` |
| `request_module_unload(name, delay=0.0)` | попросить ядро выгрузить модуль без остановки бота, `bool` |
| `emit(event, **data)` | отправить событие модулям |

Примитивы `find_blocks`/`collect_blocks`/`attack_nearest` не содержат
предметной логики: список имён блоков, мобов и правила поведения задаёт модуль.

`request_module_unload` позволяет модулю выгрузить себя, пока бот работает
(например, `captcha_watcher` делает это после прохождения капчи). Выгрузка
выполняется отдельной задачей, поэтому текущий хук успевает завершиться;
повторный запрос для того же модуля игнорируется до конца выгрузки. Из меню
загрузка и выгрузка по-прежнему доступны только при остановленном боте.

## Протокол Python ↔ Node

Обмен идёт построчным JSON через stdin/stdout.

Запрос:

```json
{"id": 1, "cmd": "chat", "params": {"message": "привет"}}
```

Ответ:

```json
{"response": 1, "result": {"ok": true}, "error": null}
```

Событие:

```json
{"event": "chat", "data": {"username": "Steve", "message": "!pos"}}
```

Команды `bot_server.js`:

| Команда | Параметры |
| --- | --- |
| `connect` / `disconnect` | `host`, `port`, `username`, `version`, `auth` |
| `chat` / `status` / `game_info` | `message` / — / — |
| `get_player_distance` | `username` |
| `respawn` / `jump` | — |
| `equip` / `consume` | `name` / — |
| `find_blocks` | `names`, `radius`, `count` |
| `blocks_at` | `positions` |
| `collect_blocks` / `stop_collect` | `positions`, `timeout` / — |
| `toss_items` | `names` |
| `attack_nearest` | `names`, `max_dist` |
| `follow_player` / `stop_pathfind` | `username`, `distance` / — |
| `inventory` / `entities` | — |

### Ограничения и валидация

`bot_server.js` проверяет всё, что приходит из Python:

| Параметр | Лимит / правило |
| --- | --- |
| `chat.message` | непустая строка, ≤ 256 символов |
| `names` | ≤ 32 элементов, пустые отбрасываются |
| `positions` | ≤ 256, координаты должны быть конечными числами |
| `radius` / `count` | 1..64 |
| `timeout` | 1..300 секунд |
| `max_dist` | 0.1..32 |
| `distance` (follow) | 1..16 |
| строка JSON | ≤ 256 КБ |

`connect` требует непустые `host`/`username` и целый `port` в диапазоне
`1..65535`; повторный вызов при живом боте возвращает
`already connected`. Если `loadPlugin` падает, бот отбрасывается и не
остаётся «занятым».

Строки, не являющиеся JSON-объектом (`null`, число, массив), битый JSON и
слишком длинные строки логируются и отбрасываются — процесс не падает.
Невалидные координаты в `blocks_at`/`collect_blocks` отбрасываются.

Обратное направление (Node → Python) ограничено буфером чтения `JSBridge`
в 4 МиБ на строку: большие снимки `entities`/`status` не обрывают цикл
чтения. В событии `message` текст обрезается до 4096 символов, ссылок
передаётся не больше 32, каждая — до 1024 символов.

`collect_blocks` выполняет один сбор за раз: параллельный вызов сразу
возвращает `{"ok": false, "reason": "busy"}`. `stop_collect` отменяет
текущий сбор, а ожидающий вызов `collect_blocks` завершается с
`reason: "cancelled"`.

События из Node: `login`, `spawn`, `end`, `kicked`, `error`, `death`,
`chat`, `message`, `player_join`, `player_leave`, `status`,
`inventory_status`, `log`.

`login` приходит при входе в play-состояние; `spawn` может задержаться,
пока не пройдена капча. Событие `message` содержит `text`, `position` и
`links` — URL из `clickEvent` (`open_url`), даже если в тексте ссылка
скрыта за словами «нажмите здесь». Через `chat` приходят только обычные
чат-сообщения.

`end` и `kicked` означают, что бот отброшен: состояние сбрасывается,
следующий `connect` разрешён. При штатном `disconnect` Python сначала
снимает обработчики, поэтому `end` не приходит и остановка не выглядит
аварией. Если Node-процесс завершился сам, `JSBridge` шлёт внутреннее
событие `bridge_closed`; контроллер сбрасывает `is_connected` и кэш
состояния, затем диспатчит `on_disconnected`.

## Надёжность и жизненный цикл

- `start()` при ошибке запуска моста или подключения полностью
  откатывается через `stop()` — «полуживого» состояния не остаётся.
- Ошибка `end`/`kicked`/`error` во время старта прерывает `start()` сразу,
  не дожидаясь 60-секундного таймаута spawn.
- `stop()` отменяет фоновые задачи в два прохода (события, пришедшие до
  снятия обработчиков, могли породить новые), снимает обработчики до
  `quit()` и сбрасывает кэш HP/голода/позиции/игроков/инвентаря.
- Ручная остановка (п.2) выставляет `user_stopped`; `auto_reconnect` не
  переподключает бота. Аварийный разрыв — переподключает.
- EOF на stdin (закрытый пайп, Ctrl+D) — штатный выход, а не бесконечный
  цикл ввода.

## Windows 11

- `config.json` читается с `utf-8-sig` — BOM от Блокнота не мешает.
- stdout/stderr при старте переключаются в `errors="replace"`: рамка меню
  не роняет программу при кодировке консоли cp1251/cp866.
- Python-файлы и `bot_server.js` хранятся с CRLF.
- В Node-части нет Unix-only вызовов; сбор памяти/fd в `resource_monitor`
  использует `psutil` с fallback'ами.

## Как написать новый модуль

Модуль — это обычный Python-пакет в `modules/<name>/`. Ядро не знает о его
существовании: достаточно положить каталог, и пункт меню `10` его найдёт,
а пункт `8` загрузит.

### 1. Создайте пакет

```bash
cp -r modules/_template modules/my_module
```

```
modules/my_module/
├── __init__.py      реэкспорт класса: from .module import MyModule
└── module.py        вся логика модуля
```

Переименуйте класс и обновите `__init__.py`. Имя каталога, `name` и секция
в `modules_config.json` должны совпадать. Каталоги с `_` в начале
(`_template`) discovery пропускает.

### 2. Минимальный модуль

```python
from __future__ import annotations

from ..base import Module


class HelloModule(Module):
    name = "hello"
    description = "Отвечает на !hello"
    version = "1.0"

    config_defaults = {"reply": "Привет"}
    help = {"!hello": "поздороваться"}

    async def on_chat(self, username, message):
        if username == self.bot.settings.username:
            return
        if not self.can_command(username):
            return
        if (message or "").strip().lower() == "!hello":
            await self.bot.send_chat(f"{username}, {self.config['reply']}!")
```

Правила:

- код модуля — только Python 3.12, без JS в `modules/`;
- `name` уникален, непуст и не равен `base`;
- `help` — словарь `{команда: описание}`, он попадает в общий `!help`;
- команды, меняющие поведение, проверяют `self.can_command(username)`;
- информационные команды (`!pos`, `!inv`, `!help`) можно оставлять публичными.

### 3. Настройки

`config_defaults` — дефолты, секция модуля в `modules_config.json` их
переопределяет по правилу `{**defaults, **user}`:

```python
config_defaults = {
    "enabled": True,
    "interval": 30,
    "keywords": ["привет"],
}

def __init__(self, bot):
    super().__init__(bot)
    self._enabled = bool(self.config.get("enabled", True))
    self._interval = max(1, int(self.config.get("interval", 30)))
    self._keywords = [str(k).lower() for k in self.config.get("keywords", [])]
```

Читайте настройки в `__init__` и храните в полях: `self.config` — копия,
её изменения не сохраняются на диск. После правки `modules_config.json`
выгрузите и загрузите модуль заново.

### 4. Статус

`status()` добавляет поля в общий статус (пункт меню `7`). Ключи должны быть
уникальными: при совпадении побеждает модуль, загруженный позже.

```python
def status(self) -> dict:
    return {
        "Режим": "активен" if self._enabled else "выключен",
        "Цель": self._target or "—",
    }
```

### 5. Фоновая работа

Для периодических действий используйте `on_tick` — ядро вызывает его раз в
секунду, fire-and-forget, не блокируя другие модули:

```python
async def on_tick(self):
    if not self._enabled or not self.bot.is_connected:
        return
    if self.bot.food < int(self.config.get("threshold", 17)):
        await self.bot.send_chat("пора поесть")
```

`on_tick` не должен зависать: долгие операции (`collect_blocks`, pathfinder)
лучше запускать задачей и хранить ссылку. Свои задачи создавайте в `on_load`
или по событию и обязательно отменяйте в `cleanup()`:

```python
import asyncio

async def on_load(self):
    self._task = asyncio.create_task(self._loop())

async def _loop(self):
    while True:
        await asyncio.sleep(self._interval)
        ...

def cleanup(self):
    task = getattr(self, "_task", None)
    if task and not task.done():
        task.cancel()
```

`cleanup()` — синхронный; ядро вызывает его после `on_unload` при выгрузке,
остановке и откате неудачной загрузки. Закрывайте здесь файлы и соединения.

### 6. События между модулями

Не обращайтесь к приватным полям других модулей — используйте шину:

```python
# отправитель
self.bot.emit("follow.stop", source=self.name, username=username)

# получатель
async def on_event(self, event, data):
    if event == "follow.stop":
        self._target = None
```

`emit` доставляет событие всем загруженным модулям с `on_event`; имена
событий — договорённость модулей, ядро их не интерпретирует. Рекомендуемый
формат: `<домен>.<действие>` (`follow.stop`, `movement.claim`).

### 7. Порядок жизненного цикла

```
discovery → __init__ → on_load → connect → login → on_connected
          → on_spawn (может задержаться из-за капчи)
          → on_tick (раз в секунду) / on_chat / on_message / ...
          → on_stopped / on_disconnected → on_unload → cleanup
```

- все хуки необязательны и объявляются как `async def`;
- `on_load`/`on_unload` ядро ожидает с таймаутом 10 секунд;
  исключение или таймаут в `on_load` откатывает загрузку;
- исключение в любом хуке логируется и не роняет ядро и другие модули;
- из меню загружать и выгружать модули можно только пока бот остановлен;
  модуль может запросить собственную выгрузку и во время работы через
  `bot.request_module_unload`.

### 8. Отладка

```bash
# синтаксис
python -m compileall -q modules

# список найденных модулей и загрузка без подключения
python main.py          # пункт 10 — список, 8 — загрузить, 9 — выгрузить
```

- пункт `7` показывает поля `status()` всех модулей;
- `!help` в чате собирает команды из `help`;
- `captcha_watcher` печатает найденную ссылку на капчу в консоль и
  показывает своё состояние в поле «Капча» статуса;
- ошибки discovery и хуков пишутся в консоль с именем модуля;
- уровень логов переключается пунктом `14` или `BOT_LOG_LEVEL`;
- правки `module.py` подхватываются при повторной загрузке модуля —
  перезапуск процесса не нужен;
- если модуль не появился в списке, проверьте: каталог с `__init__.py`,
  наследование от `Module`, `__module__` внутри `modules.<name>`,
  уникальность `name`.

### 9. Частые ошибки

- блокирующий `time.sleep` или долгий цикл прямо в `on_tick` — вешает
  остальные хуки;
- нет проверки `can_command` — любой игрок управляет ботом;
- имя каталога, `name` и секции конфига не совпадают — настройки не
  применяются;
- изменение `self.config` в надежде, что оно сохранится на диск;
- обращение к `other_module._field` вместо `emit`;
- задача не отменена в `cleanup()` — после выгрузки продолжает работать;
- исключение проглочено в `try/except` без лога — модуль «молчит».

Чек-лист:

- [ ] каталог и `name` совпадают, `__init__.py` реэкспортирует класс;
- [ ] только Python, никакого JS в `modules/`;
- [ ] настройки читаются из `self.config`, дефолты — в `config_defaults`;
- [ ] команды, меняющие поведение, проверяют `self.can_command(username)`;
- [ ] `status()` возвращает уникальные ключи;
- [ ] нет обращений к приватным полям других модулей — только `emit`;
- [ ] задачи отменяются в `cleanup()`, файлы закрываются;
- [ ] модуль корректно выгружается и загружается повторно.

## Текущие модули

| Модуль | Что делает | Команды / ключевые слова |
| --- | --- | --- |
| `anti_afk` | прыгает раз в `interval` секунд | — |
| `auto_eat` | ест при голоде ниже `threshold` | `!eat`, `!eatdebug` |
| `auto_login` | `/login` или `/register` после spawn | пароль из `.env` (`MC_PASSWORD`), настройка `register` |
| `auto_reconnect` | переподключается после аварийного разрыва (не после ручного п.2) | — |
| `auto_respawn` | респавн после смерти | — |
| `captcha_watcher` | показывает ссылку на капчу в консоли и выгружается после прохождения | — |
| `chat_responder` | отвечает на служебные команды | `!help`, `!hp`, `!food`, `!game` |
| `follow_player` | идёт за игроком с лимитом дистанции | «за мной», `!follow`, «стой», `!stop` |
| `inventory_viewer` | показывает инвентарь | `!inv` |
| `position_info` | координаты бота | `!pos` |

Список конкретных ключевых слов настраивается в `modules_config.json`
(`follow_keywords`, `stop_keywords` и т.д.).

## Справочник команд

Команды работают только для загруженных модулей: если модуль не загружен,
его команды молчат и не попадают в `!help`. Сообщения самого бота
игнорируются.

| Команда / фраза | Модуль | Права | Действие |
| --- | --- | --- | --- |
| `!help` | `chat_responder` | все | список команд загруженных модулей |
| `!hp` | `chat_responder` | все | здоровье бота |
| `!food` | `chat_responder` | все | голод и сатюрация |
| `!game` | `chat_responder` | все | режим игры, сложность, голод |
| `!pos` | `position_info` | все | координаты бота |
| `!inv` | `inventory_viewer` | все | инвентарь (порциями по 5 предметов) |
| `!eat` | `auto_eat` | `owners` | принудительно поесть |
| `!eatdebug` | `auto_eat` | `owners` | диагностика еды |
| `!follow`, «за мной», «иди за мной» | `follow_player` | `owners` | идти за отправителем |
| `!follow Ник` | `follow_player` | `owners` | идти за указанным игроком |
| `!stop`, «стой», «стоп» | `follow_player` | `owners` | остановить следование (список фраз — `stop_keywords`) |

Для `follow_player` цель должна быть не дальше `max_dist` (по умолчанию
10 блоков), иначе бот попросит подойти ближе.

`!stop` обрабатывает `follow_player`: если активного следования нет, ответа
не будет.

## Рецепты настройки модулей

Все настройки — секции в `modules_config.json`. Отсутствующие ключи берут
дефолты из `config_defaults`, поэтому можно указывать только то, что нужно
изменить. После правки файла выгрузите и загрузите модуль заново.

```json
{
  "anti_afk": {"interval": 30},
  "auto_eat": {
    "threshold": 17,
    "verbose": true,
    "eat_attempts": 3,
    "retry_delay": 0.5,
    "consume_wait": 1.2
  },
  "auto_login": {"register": false, "delay": 1.0},
  "auto_reconnect": {"delay": 5.0, "max_attempts": 10},
  "captcha_watcher": {
    "scan_chat": true,
    "scan_server_messages": true,
    "unload_on_spawn": true,
    "unload_after": 900
  },
  "follow_player": {
    "distance": 2,
    "max_dist": 10,
    "follow_keywords": ["за мной", "!follow", "иди за мной"],
    "stop_keywords": ["стой", "!stop", "стоп"]
  }
}
```

Что означают ключи:

| Модуль | Ключ | Смысл |
| --- | --- | --- |
| `anti_afk` | `interval` | секунд между прыжками |
| `auto_eat` | `threshold` | есть, когда голод ниже значения (0–20) |
| | `verbose` | писать в чат, что бот ест |
| | `eat_attempts`, `retry_delay`, `consume_wait` | повторы и паузы при еде |
| `auto_login` | `register` | `true` — `/register`, `false` — `/login` |
| | `delay` | пауза после spawn перед входом |
| `auto_reconnect` | `delay`, `max_attempts` | пауза и лимит попыток после аварии |
| `captcha_watcher` | `url_regex` | regex ссылки на капчу |
| | `success_patterns` | фразы, означающие успешное прохождение |
| | `scan_chat`, `scan_server_messages` | где искать ссылку и подтверждение |
| | `unload_on_spawn` | считать `spawn` признаком пройденной капчи |
| | `unload_on_success`, `unload_delay` | автовыгрузка после успеха и пауза |
| | `unload_after` | выгрузиться, если капча не пройдена за N секунд (0 — не выгружаться) |
| `follow_player` | `distance` | дистанция, которую бот держит |
| | `max_dist` | максимальная дистанция до цели для старта |
| | `follow_keywords`, `stop_keywords` | фразы команд (регистр не важен) |

Важно: `distance` для `follow_player` ограничивается диапазоном 1–16.
Этот лимит защищает pathfinder и сервер от чрезмерных запросов.

## Проверка на живом сервере

Прогон на тестовом offline-сервере (Aternos, Minecraft 1.21.11) с ником-тестером.
Загружались `anti_afk`, `auto_eat`, `auto_login`, `auto_respawn`,
`chat_responder`, `follow_player`, `inventory_viewer`, `position_info`.

Результаты:

- подключение успешное: `connected`, `pathfinder` и `collectblock` загружены,
  спавн в `survival`, статус без ошибок;
- `!help`, `!pos`, `!inv`, `!hp`, `!food`, `!game`, `!eatdebug`, `!eat`
  отвечают корректно, `!help` показывает команды всех загруженных модулей;
- `follow_player` без второго игрока корректно отвечает «Не вижу игрока»;
- «стой!» при отсутствии активного действия ничего не отправляет;
- остановка чистая: tick-цикл остановлен, Node-процесс завершён, все модули
  выгружены, висящих процессов не осталось.

Ограничения прогона: `auto_reconnect` не загружался, чтобы не запускать цикл
переподключений; `auto_login` работал без `MC_PASSWORD`. Полноценный
`follow_player` требует второго игрока — в одиночном тесте проверен только
на отказ.

## Подключение к серверу и типовые ошибки

Бот подключается в **offline-режиме** (`auth: "offline"`): сервер должен
принимать ники без проверки у Mojang (`online-mode=false`). Для online-mode
нужна отдельная авторизация через Microsoft — её в проекте нет.

Порядок подключения:

1. Сервер уже запущен и доступен по `host:port` (для Aternos — адрес и порт
   из панели, сервер не должен спать).
2. Ник, IP, порт и версия заданы пунктами `3`–`6`.
3. Версия точно совпадает с версией сервера — иначе будет ошибка протокола.
4. Модули, которые нужны, загружены пунктом `8` **до** подключения.
5. Пункт `1`, ожидание входа (`login`) до 60 секунд. `spawn` может
   задержаться: на серверах с капчей он приходит только после проверки.

Типовые ошибки:

| Симптом | Причина | Решение |
| --- | --- | --- |
| `kicked: ... not_whitelisted` | ника нет в whitelist | `whitelist add Ник` или `whitelist off` |
| `ECONNRESET`, `ETIMEDOUT` | сервер спит, не запущен или неверный порт | запустить сервер, проверить адрес и порт |
| `нет входа за 60 сек` | сервер не пускает, прокси или неверная версия | смотреть в логе `kicked`/`error`, сверить версию |
| `вход выполнен, spawn задерживается` | сервер ждёт прохождения капчи | загрузить `captcha_watcher`, открыть ссылку из консоли и пройти проверку |
| `unsupported protocol version`, `outdated client` | версия не совпадает | выставить версию сервера пунктом `6` |
| `already connected` | бот уже запущен | пункт `2`, затем пункт `1` |
| `not connected` в логах | действие без подключения | сначала подключиться |
| `pathfinder не загружен` | не установлена Node-зависимость | `npm install` |
| бот стоит после входа | сервер требует `/login` | `auto_login` + `MC_PASSWORD` в `.env` |
| голод не уменьшается | `peaceful`, `creative` или `spectator` | сменить сложность/режим; это не ошибка бота |
| `Мост: мёртв` | Node-процесс упал или не найден | проверить `node -v`, `npm install`, переподключиться |
| кракозябры в консоли Windows | кодировка cp1251/cp866 | Windows Terminal или `chcp 65001` |

Если сервер использует плагин авторизации, бот должен быть заранее
зарегистрирован. При `register: true` модуль `auto_login` отправит
`/register`, иначе `/login`; пароль берётся только из `MC_PASSWORD`.

### Серверы с капчей

`captcha_watcher` ищет ссылку на капчу в чате и системных сообщениях (включая
`clickEvent`), печатает её в консоль и остаётся загруженным, пока проверка не
пройдена. Признак успеха — совпадение с `success_patterns` или событие
`spawn` (если включён `unload_on_spawn`). После успеха модуль выгружается сам
через `bot.request_module_unload`; если капча не пройдена за `unload_after`
секунд, он также выгружается. Ссылку нужно открыть в браузере и пройти
проверку вручную — бот её не решает.

## Логирование и диагностика

Консольный логгер (`console_logger.py`) пишет категории `info`, `event`,
`chat`, `action`, `stats`, `warn`, `error`, `debug`. Уровень задаётся в
`modules_config.json`:

```json
{
  "console": {
    "level": "info",
    "color": true,
    "file": "bot.log"
  }
}
```

Переменные окружения приоритетнее файла:

| Переменная | Значение |
| --- | --- |
| `BOT_LOG_LEVEL` | `debug`, `info`, `stats`, `chat`, `action`, `event`, `warn`, `error`, `off` |
| `BOT_LOG_COLOR` | `true` / `false` — ANSI-цвета |
| `BOT_LOG_FILE` | файл лога относительно корня проекта; пусто — без файла |

Уровень `warn` показывает только предупреждения и ошибки, `debug` — всё.
Пункт меню `14` переключает уровень по кругу:
`error → warn → event → action → chat → stats → info → debug`.

`bot.log` (или `BOT_LOG_FILE`) — консольный лог ядра и модулей.

Пароль в `/login` и `/register` маскируется как `/login ***`. Файлы логов
не ротируются автоматически — следите за размером.

Что использовать для диагностики:

- пункт `7` — статус: подключение, мост, HP, голод, позиция, игроки, задачи;
- `!eatdebug` — почему `auto_eat` не ест (голод, еда, режим);
- `follow_player` печатает дистанцию до цели и причину отказа;
- ошибки хуков и discovery выводятся с именем модуля.

## Расширение Node-моста

Если модулю не хватает готового примитива, добавьте его сквозь все слои.
Ядро при этом остаётся универсальным: в `bot_server.js` не должно быть имён
модулей и предметной логики.

1. **Node-обработчик** в `bot_server.js`:

   ```js
   async function cmd_weather() {
     const self = requireBot();
     return {
       raining: !!self.isRaining,
       thunder: !!self.thunderState,
     };
   }
   ```

2. **Регистрация** в таблице `COMMANDS`:

   ```js
   const COMMANDS = {
     // ...
     weather: cmd_weather,
   };
   ```

3. **Валидация** входящих параметров — как у существующих команд:

   ```js
   const names = limitList(p.names, LIMITS.names).filter(Boolean);
   const radius = clampInt(p.radius, 32, 1, LIMITS.radius);
   const pos = validPos(p.position) ? p.position : null;
   ```

   Новые лимиты добавляйте в `LIMITS`. Ответ должен быть JSON-сериализуемым;
   на некорректный ввод лучше вернуть пустое значение, а не бросать
   исключение. Для действий, меняющих мир, вызывайте `markActivity()`.

4. **Метод контроллера** в `bot_controller.py`:

   ```python
   async def get_weather(self) -> dict:
       if not self.is_connected:
           return {}
       try:
           result = await self._rpc("weather", _wait=3.0)
           return result if isinstance(result, dict) else {}
       except Exception as e:
           log.error(f"weather: {e}", "action")
           return {}
   ```

   Правило: без соединения метод возвращает безопасное пустое значение,
   а не бросает исключение.

5. **Использование в модуле**:

   ```python
   async def on_tick(self):
       if not self.bot.is_connected:
           return
       weather = await self.bot.get_weather()
       if weather.get("raining"):
           ...
   ```

Проверки после правок: `node --check bot_server.js` и
`python -m compileall -q bot_controller.py`. Помните про лимиты протокола:
запрос от Python — до 256 КБ, ответ Node — до 4 МиБ на строку.

## Проверка модулей без сервера

Большую часть ошибок можно поймать без Minecraft.

1. Синтаксис и discovery:

   ```bash
   python -m compileall -q modules
   printf '10\n0\n' | python main.py
   ```

2. Загрузка/выгрузка: пункт `8` для каждого модуля, затем пункт `9`.
   В консоли не должно быть `ошибка в on_load`/`on_unload`; повторная
   загрузка должна работать.

3. Прямой вызов хуков с фейковым ботом — быстрый способ проверить команду:

   ```python
   import asyncio
   from types import SimpleNamespace

   from modules.chat_responder import ChatResponderModule


   class FakeBot:
       settings = SimpleNamespace(username="Bot")
       health = 20.0
       food = 20
       food_saturation = 5.0
       game_mode = "survival"
       difficulty = "normal"
       hunger_blocked = False

       def __init__(self):
           self.sent = []

       async def send_chat(self, message):
           self.sent.append(message)

       def help_text(self):
           return "Команды: !help, !hp, !food, !game"


   async def main():
       bot = FakeBot()
       module = ChatResponderModule(bot)
       await module.on_load()
       await module.on_chat("Alice", "!hp")
       assert bot.sent == ["HP: 20.0"]
       await module.on_unload()
       module.cleanup()
       print("OK")


   asyncio.run(main())
   ```

   Для модулей, которые дергают `bot.*`, добавьте в `FakeBot` нужные методы
   и поля-заглушки. Так проверяются права, разбор команд, `status()` и
   `help` без реального сервера.

4. Чек-лист ручной проверки модуля:

   - модуль появился в списке пункта `10`;
   - загрузился без ошибок и виден в статусе пункта `7`;
   - команда есть в `!help` и отвечает только владельцам (если меняет
     поведение);
   - выгрузка во время активной задачи не оставляет ошибок;
   - повторная загрузка после выгрузки работает;
   - после остановки бота нет висящих задач и процессов Node.

## FAQ

**Бот работает на online-mode сервере?**
Нет, только offline-auth. Для online-mode нужна отдельная интеграция
Microsoft-аккаунта.

**Можно запустить несколько ботов?**
Да, но в отдельных копиях проекта: `config.json` и файл консольного лога
у них общие. Либо разведите имена файлов через настройки модулей и
`BOT_LOG_FILE`.

**Почему модули не загрузились сами?**
Так задумано: состав модулей выбирает пользователь. Загрузка — пункт `8`,
только пока бот остановлен. Исключение — модуль может выгрузить себя сам
через `bot.request_module_unload` (так делает `captcha_watcher`).

**Где хранить пароль?**
Только в `.env` (`MC_PASSWORD`). В `config.json` и `modules_config.json`
пароля быть не должно.

**Почему `follow_player` пишет «Не вижу игрока»?**
Игрок не попал в список видимых (`bot.players`): он далеко, в другом
измерении или ещё не заспавнился. Если игрок виден, но далеко, бот скажет
«слишком далеко» — тогда нужно подойти ближе `max_dist`.

**Как обновить проект?**
`git pull`, затем `pip install -r requirements.txt` и `npm install`, если
менялись зависимости.

**Работает ли на Realms?**
Нет: нужен обычный TCP-адрес `host:port`, который принимает Mineflayer.

**Как сбросить настройки?**
Пункт `13` удаляет `config.json` (включая `owners`). Настройки модулей
сбрасываются вручную в `modules_config.json`.

## Разработка и проверки

```bash
# синтаксис Python
python -m compileall -q modules module_manager.py bot_controller.py main.py

# синтаксис Node-моста
node --check bot_server.js

# запуск и список модулей без подключения
printf '10\n0\n' | python main.py

# проверка переводов строк и пробелов
git -c core.whitespace=cr-at-eol diff --check
```

Соглашения проекта:

- Python-файлы и `bot_server.js` хранятся с переводами строк **CRLF**;
- модули пишутся только на Python 3.12;
- ядро не содержит имён модулей, их команд и предметной логики;
- конфиг модулей — только `modules_config.json`;
- общение модулей — только через `emit`/`on_event`;
- новые команды `bot_server.js` валидируют типы и соблюдают лимиты из
  таблицы «Ограничения и валидация»;
- поведение и имена команд сохраняются при рефакторинге.
