# Telegram-бот на GitHub Actions

Бот работает запусками по 5 ч 40 мин, GitHub перезапускает его по расписанию.
`/ping` отвечает только владельцу (`OWNER_ID`), `/rule34` (правила чата) - владельцу и админам, остальным бот молчит.

- `/all [текст]` - упомянуть всех участников (без `API_ID` и `API_HASH` - только тех, кого бот уже видел); `/stopall` - остановить (админы и владелец).
- `/setgif mute`, `/setgif ban`, `/setgif welcome` ответом на гифку - поставить гифку (владелец).

> **Риск.** Правила GitHub запрещают держать на Actions постоянно работающие сервисы.
> Репозиторий могут отключить, а аккаунт заблокировать.

## 1. Узнать свой ID

Напиши в Telegram боту [@userinfobot](https://t.me/userinfobot), он пришлёт число `Id`.

## 2. Заполнить `.env`

Открой файл `.env` в этой папке (он скрытый, в Finder: Cmd+Shift+точка) и впиши:

- `BOT_TOKEN`: токен из [@BotFather](https://t.me/BotFather) (`/mybots` → бот → API Token);
- `OWNER_ID`: твой ID из шага 1.

Остальное уже заполнено. `.env` в репозиторий не попадает.

## 3. Выключить старый автозапуск на Mac

Два бота с одним токеном мешают друг другу.

```bash
launchctl disable gui/$(id -u)/com.nigga.combinedbot
```

```bash
launchctl bootout gui/$(id -u)/com.nigga.combinedbot
```

## 4. Создать репозиторий

Публичный: в приватном бесплатных 2000 минут в месяц хватит примерно на 1,5 суток.
Команды выполняй в папке `combined-bot`.

```bash
git init -b main
```

Git на этом Mac ещё не знает, кто автор коммитов. Эти данные будут видны всем,
поэтому адрес здесь служебный, от GitHub, а не личный:

```bash
git config user.name "BenDover8-D"
```

```bash
git config user.email "BenDover8-D@users.noreply.github.com"
```

```bash
git add . && git status --short
```

Проверь, что в списке **нет** `.env`, и продолжай:

```bash
git commit -m "Telegram-бот"
```

```bash
gh repo create combined-bot --public --source=. --push
```

## 5. Добавить секреты

Все сразу из `.env`:

```bash
gh secret set -f .env
```

Или вручную на GitHub: **Settings → Secrets and variables → Actions → New repository secret**.

| Секрет | Что это |
|---|---|
| `BOT_TOKEN` | токен бота |
| `OWNER_ID` | твой ID, для `/ping` и `/rule34` |
| `API_ID`, `API_HASH` | ключи с my.telegram.org, чтобы `/all` звал всех; необязательны |
| `DB_KEY` | ключ шифрования базы мутов и банов; не меняй, иначе база не откроется |
| `ADMIN_IDS` | ID админов через запятую |
| `CHANNEL_ID` | ID канала |
| `CHAT_IDS` | ID чатов через запятую |
| `PAY_MIR`, `PAY_YOOMONEY` | реквизиты |
| `PAY_VISA_PRICE` | карта Visa для `/donate` и прайса |

## 6. Запустить

```bash
gh workflow run bot.yml
```

Через минуту напиши боту `/ping`. Дальше он перезапускается сам.

## Что нужно знать

- При перезапуске бот молчит около минуты, иногда дольше. Сообщения Telegram за это время не теряются.
- Если бот упал, следующий запуск будет в течение примерно 3 часов. Быстрее: `gh workflow run bot.yml`.
- Аптайм в `/ping` считается с последнего перезапуска.
- База сохраняется в конце запуска. Если машина GitHub аварийно отключится, муты этого запуска пропадут.
- Если бот не запускался 7 дней, GitHub удалит сохранённую базу.
- Отменённые запуски (cancelled) во вкладке Actions: это нормально, лишние из очереди.
- Если 60 дней не было коммитов, GitHub отключает расписание. Включить: **Actions → bot → Enable workflow**.
- Новый код после push заработает со следующего запуска. Сразу: отмени текущий запуск в Actions и запусти заново.

## Запуск на своём компьютере

Только когда бот на GitHub остановлен:

```bash
pip3 install -r requirements.txt
```

```bash
set -a; source .env; set +a; python3 bot.py
```
