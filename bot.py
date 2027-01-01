from telegram import Update, User, MessageEntity
from telegram.ext import ApplicationBuilder, Application, CommandHandler, MessageHandler, ContextTypes, filters, CallbackQueryHandler, TypeHandler
from telegram.constants import ParseMode
from telegram.error import RetryAfter, TelegramError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import time
import logging
import sqlite3
import os
import asyncio
import html
import re
from telethon import TelegramClient
from telethon.sessions import StringSession

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=os.environ.get("LOG_LEVEL") or "INFO"
)
# httpx на уровне INFO пишет в лог адреса запросов вместе с токеном бота
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Конфигурация
def require_env(name: str) -> str:
    """Читает обязательную настройку из переменной окружения."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Не задана переменная окружения {name} (см. README.md)")
    return value

TOKEN = require_env("BOT_TOKEN")
OWNER_ID = int(require_env("OWNER_ID"))  # /ping (только ему) и /rule34 (ему и админам)
DB_PATH = os.environ.get("DB_PATH") or "mute_bot.db"
# Ключи с my.telegram.org: с ними /all зовёт всех, без них - только тех, кого бот уже видел
API_ID = int(os.environ.get("API_ID") or 0)
API_HASH = os.environ.get("API_HASH") or ""
START_TIME = time.monotonic()
ADMIN_IDS = {int(x) for x in require_env("ADMIN_IDS").split(",")}
CHANNEL_ID = int(require_env("CHANNEL_ID"))
CHAT_IDS = [int(x) for x in require_env("CHAT_IDS").split(",")]
CHAT_ID = CHAT_IDS[0]
BOT_ID = 7808580493

# Реквизиты
PAY_MIR = require_env("PAY_MIR")
PAY_YOOMONEY = require_env("PAY_YOOMONEY")
PAY_VISA_PRICE = require_env("PAY_VISA_PRICE")
PAY_CRYPTO = "https://nowpayments.io/donation/BenDover_kys"  # публичная ссылка

# Гифки задаются командой /setgif и хранятся в базе: file_id у каждого бота свои
GIF_KINDS = {"mute": "мут", "ban": "бан", "welcome": "приветствие"}

# Перекличка /all
MENTIONS_PER_MESSAGE = 5  # при большем числе упоминаний Telegram уведомляет не всех
MENTION_DELAY = 3.5  # секунд; лимит Telegram - 20 сообщений в минуту на группу
TELEGRAM_SERVICE_ID = 777000  # от его имени приходят посты канала

RULES_MESSAGE = (
    "Правила чата:\n"
    "1. Спам, флуд, реклама — бан.\n"
    "2. Запрещён весь жёсткий и мерзкий контент: зоофилия, педофилия, гей-порно, фейки — в бан сразу. Все остальное - можно\n"
    "3. Вякнул на админа — получил нарушение.\n"
    "4. Нарушил хоть что-то — улетел без слов.\n"
    "5. Ведёшь себя неадекватно — бан моментальный\n"
    "6. Права новых участников аннулированы\n"
    "7. Нефоров в мут\n"
    "8. Фембоев вообще в концлагерь (чс)\n"
    "9. Анимешников на фарш\n"
    "10. Инцелов пускаем по кругу\n"
    "11. Гойда каждый день"
)

DONATE_MESSAGE = (
   "Реквизиты для доната:\n\n"
  f"МИР: {PAY_MIR} \n"
   f"Юмани: {PAY_YOOMONEY} \n"
    f"Visa: {PAY_VISA_PRICE} \n"
f"CRYPTO: {PAY_CRYPTO} \n"
)

PRICE_LIST = f"""💳 <b>Прайс-лист:</b>
• Размут — 150₽ ($2)
• Разбан в чате/канале — 500₽ ($7)
• Полный разбан — 800₽ ($11)
• Сигна — 500₽ ($7)
• Префка — 1000₽ ($13)
• Приватка — 1500₽ ($20)

<b>Реквизиты для оплаты:</b>
📌 МИР: {PAY_MIR}
📌 Юмани: {PAY_YOOMONEY}
📌 VISA: {PAY_VISA_PRICE}
📌 CRYPTO: {PAY_CRYPTO}

После оплаты отправьте команду /check"""

# Инициализация БД
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS muted_users (
        user_id INTEGER PRIMARY KEY,
        last_notification_time REAL,
        username TEXT,
        chat_id INTEGER
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS banned_users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        banned_in_chat INTEGER DEFAULT 0,
        banned_in_channel INTEGER DEFAULT 0
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS unban_requests (
        user_id INTEGER PRIMARY KEY,
        request_time REAL,
        unpaid_count INTEGER DEFAULT 0
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS request_history (
        request_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        admin_id INTEGER,
        action TEXT,
        timestamp REAL
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS username_cache (
        username TEXT PRIMARY KEY,
        user_id INTEGER,
        last_updated REAL
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS chat_members (
        chat_id INTEGER,
        user_id INTEGER,
        name TEXT,
        PRIMARY KEY (chat_id, user_id)
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS gifs (
        kind TEXT PRIMARY KEY,
        file_id TEXT
    )''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS mtproto_session (
        bot_id INTEGER PRIMARY KEY,
        session TEXT
    )''')
    
    conn.commit()
    conn.close()

def upgrade_db():
    """Обновляет структуру БД, добавляя недостающие колонки"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    try:
        # Проверяем существование колонки unpaid_count
        cursor.execute("PRAGMA table_info(unban_requests)")
        columns = [column[1] for column in cursor.fetchall()]
        
        if 'unpaid_count' not in columns:
            cursor.execute('ALTER TABLE unban_requests ADD COLUMN unpaid_count INTEGER DEFAULT 0')
            logger.info("Добавлена колонка unpaid_count в unban_requests")
        
        # Проверяем существование таблицы request_history
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='request_history'")
        if not cursor.fetchone():
            cursor.execute('''
            CREATE TABLE request_history (
                request_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                admin_id INTEGER,
                action TEXT,
                timestamp REAL
            )''')
            logger.info("Создана таблица request_history")
        
        # Проверяем существование таблицы username_cache
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='username_cache'")
        if not cursor.fetchone():
            cursor.execute('''
            CREATE TABLE username_cache (
                username TEXT PRIMARY KEY,
                user_id INTEGER,
                last_updated REAL
            )''')
            logger.info("Создана таблица username_cache")
        
        conn.commit()
        
    except Exception as e:
        logger.error(f"Ошибка обновления БД: {e}")
    finally:
        conn.close()

async def check_user_exists(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    Проверяет существование пользователя через несколько методов
    Возвращает True если пользователь существует, False если удален/не существует
    """
    try:
        # Метод 1: Пробуем получить информацию о пользователе через get_chat
        try:
            user_chat = await context.bot.get_chat(user_id)
            
            # Проверяем основные признаки удаленного аккаунта
            if hasattr(user_chat, 'is_deleted') and user_chat.is_deleted:
                return False
                
            # Отсутствие username - не признак удаления: иначе при каждом
            # перезапуске слетали бы муты и баны у людей без username
            if user_chat.username and user_chat.username.lower() in ['deleted', 'deletedaccount']:
                return False
            
            # Проверяем first_name - у удаленных аккаунтов может быть пустое имя
            if hasattr(user_chat, 'first_name') and (user_chat.first_name is None or user_chat.first_name == ''):
                return False
                
        except Exception as e:
            # Если не получилось через get_chat, пробуем другой метод
            pass
        
        # Метод 2: Пробуем получить как участника хотя бы одного чата
        found_in_chat = False
        for cid in CHAT_IDS:
            try:
                chat_member = await context.bot.get_chat_member(cid, user_id)
                if hasattr(chat_member.user, 'is_deleted') and chat_member.user.is_deleted:
                    return False
                user = chat_member.user
                if user.username is None or user.username == '':
                    if user.first_name is None or user.first_name == '':
                        return False
                found_in_chat = True
                break
            except Exception as e:
                error_msg = str(e).lower()
                if any(phrase in error_msg for phrase in ["user not found", "chat not found", "bot was kicked"]):
                    continue
        
        return True
        
    except Exception as e:
        logger.error(f"Ошибка проверки пользователя {user_id}: {e}")
        # В случае ошибки считаем что пользователь существует (безопасный вариант)
        return True

async def load_data(context: ContextTypes.DEFAULT_TYPE):
    data = {"muted": {}, "banned": {}, "requests": {}, "username_cache": {}}
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    try:
        # Загружаем замьюченных пользователей с проверкой аккаунтов
        cursor.execute('SELECT user_id, last_notification_time, username, chat_id FROM muted_users')
        muted_to_remove = []
        
        for row in cursor.fetchall():
            user_id, last_notification, username, chat_id = row
            username = username or f"id:{user_id}"
            
            # Проверяем существование аккаунта
            if not await check_user_exists(user_id, context):
                muted_to_remove.append(user_id)
                logger.info(f"Удален мут для несуществующего аккаунта: {username}")
                continue
                
            data["muted"][user_id] = {
                "last_notification": last_notification or 0,
                "username": username,
                "chat_id": chat_id or CHAT_ID
            }
        
        # Удаляем несуществующих пользователей из БД
        for user_id in muted_to_remove:
            cursor.execute('DELETE FROM muted_users WHERE user_id = ?', (user_id,))
        
        # Загружаем забаненных пользователей с проверкой аккаунтов
        cursor.execute('SELECT user_id, username, banned_in_chat, banned_in_channel FROM banned_users')
        banned_to_remove = []
        
        for row in cursor.fetchall():
            user_id, username, db_chat_ban, db_channel_ban = row
            username = username or f"id:{user_id}"
            
            # Проверяем существование аккаунта
            if not await check_user_exists(user_id, context):
                banned_to_remove.append(user_id)
                logger.info(f"Удален бан для несуществующего аккаунта: {username}")
                continue
                
            try:
                # Проверяем актуальный статус бана (хотя бы в одном из чатов)
                real_chat_ban = False
                for cid in CHAT_IDS:
                    try:
                        m = await context.bot.get_chat_member(cid, user_id)
                        if m.status == "kicked":
                            real_chat_ban = True
                            break
                    except Exception:
                        pass
                channel_member = await context.bot.get_chat_member(CHANNEL_ID, user_id)
                real_channel_ban = channel_member.status == "kicked"
                
                if db_chat_ban != real_chat_ban or db_channel_ban != real_channel_ban:
                    cursor.execute('''
                    UPDATE banned_users 
                    SET banned_in_chat = ?, banned_in_channel = ?
                    WHERE user_id = ?
                    ''', (1 if real_chat_ban else 0, 1 if real_channel_ban else 0, user_id))
                    conn.commit()
                
                if real_chat_ban or real_channel_ban:
                    data["banned"][user_id] = {
                        "username": username,
                        "banned_in_chat": real_chat_ban,
                        "banned_in_channel": real_channel_ban
                    }
                else:
                    cursor.execute('DELETE FROM banned_users WHERE user_id = ?', (user_id,))
                    conn.commit()
                    
            except Exception as e:
                if "user not found" in str(e).lower() or "user not participant" in str(e).lower():
                    banned_to_remove.append(user_id)
                    logger.info(f"Удален бан для несуществующего пользователя: {username}")
                else:
                    if db_chat_ban or db_channel_ban:
                        data["banned"][user_id] = {
                            "username": username,
                            "banned_in_chat": bool(db_chat_ban),
                            "banned_in_channel": bool(db_channel_ban)
                        }
        
        # Удаляем несуществующих пользователей из БД
        for user_id in banned_to_remove:
            cursor.execute('DELETE FROM banned_users WHERE user_id = ?', (user_id,))
        
        # Загружаем запросы на разбан
        cursor.execute('SELECT user_id, request_time, unpaid_count FROM unban_requests')
        for row in cursor.fetchall():
            user_id, request_time, unpaid_count = row
            data["requests"][user_id] = {
                "time": request_time or 0,
                "unpaid_count": unpaid_count or 0
            }
        
        # Загружаем кэш username
        cursor.execute('SELECT username, user_id FROM username_cache')
        for row in cursor.fetchall():
            username, user_id = row
            # Без проверки каждого: с кэшем всех участников старт шёл бы минутами.
            # Устаревшие записи отсеиваются при поиске.
            data["username_cache"][username.lower()] = user_id
        
        conn.commit()
        logger.info(f"Загружено: {len(data['muted'])} мутов, {len(data['banned'])} банов")
        
    except Exception as e:
        logger.error(f"Ошибка загрузки данных: {e}")
    finally:
        conn.close()
    
    return data

init_db()  # создаёт только недостающие таблицы
upgrade_db()

def save_mute(user_id, username, chat_id, last_notification=0):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
        INSERT OR REPLACE INTO muted_users VALUES (?, ?, ?, ?)
        ''', (user_id, last_notification, username, chat_id))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка сохранения мута для {user_id}: {e}")
    finally:
        conn.close()

def remove_mute(user_id):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM muted_users WHERE user_id = ?', (user_id,))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка удаления мута для {user_id}: {e}")
    finally:
        conn.close()

def save_ban(user_id, username, banned_in_chat=False, banned_in_channel=False):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
        INSERT OR REPLACE INTO banned_users (user_id, username, banned_in_chat, banned_in_channel)
        VALUES (?, ?, ?, ?)
        ''', (user_id, username, 1 if banned_in_chat else 0, 1 if banned_in_channel else 0))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка сохранения бана для {user_id}: {e}")
    finally:
        conn.close()

def remove_ban(user_id):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM banned_users WHERE user_id = ?', (user_id,))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка удаления бана для {user_id}: {e}")
    finally:
        conn.close()

def save_request(user_id, request_time, unpaid_count=0):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
        INSERT OR REPLACE INTO unban_requests VALUES (?, ?, ?)
        ''', (user_id, request_time, unpaid_count))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка сохранения запроса для {user_id}: {e}")
    finally:
        conn.close()

def get_unpaid_count(user_id):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute('SELECT unpaid_count FROM unban_requests WHERE user_id = ?', (user_id,))
        result = cursor.fetchone()
        return result[0] if result else 0
    except sqlite3.OperationalError:
        return 0
    finally:
        conn.close()

def update_unpaid_count(user_id, count):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute('UPDATE unban_requests SET unpaid_count = ? WHERE user_id = ?', (count, user_id))
        conn.commit()
    except sqlite3.OperationalError:
        cursor.execute('INSERT OR REPLACE INTO unban_requests (user_id, unpaid_count) VALUES (?, ?)', (user_id, count))
        conn.commit()
    finally:
        conn.close()

def save_request_history(user_id, admin_id, action):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute('''
        INSERT INTO request_history (user_id, admin_id, action, timestamp)
        VALUES (?, ?, ?, ?)
        ''', (user_id, admin_id, action, time.time()))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка сохранения истории: {e}")
    finally:
        conn.close()

def save_username_cache(username, user_id):
    """Сохраняет соответствие username -> user_id в БД"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute('''
        INSERT OR REPLACE INTO username_cache (username, user_id, last_updated)
        VALUES (?, ?, ?)
        ''', (username.lower(), user_id, time.time()))
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка сохранения кэша username: {e}")
    finally:
        conn.close()

def get_username_cache(username):
    """Получает user_id из кэша по username"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute('SELECT user_id FROM username_cache WHERE username = ?', (username.lower(),))
        result = cursor.fetchone()
        return result[0] if result else None
    except Exception as e:
        logger.error(f"Ошибка получения кэша username: {e}")
        return None
    finally:
        conn.close()

def db_query(sql, params=()):
    """Выполняет один запрос и возвращает строки результата."""
    conn = sqlite3.connect(DB_PATH)
    try:
        with conn:
            return conn.execute(sql, params).fetchall()
    finally:
        conn.close()

def get_gif(kind):
    rows = db_query('SELECT file_id FROM gifs WHERE kind = ?', (kind,))
    return rows[0][0] if rows else None

known_members = {}  # (chat_id, user_id) -> имя, чтобы не писать в базу на каждое сообщение

def remember_member(chat_id, user):
    if user.is_bot or user.id == TELEGRAM_SERVICE_ID:
        return
    not_members.discard((chat_id, user.id))
    if known_members.get((chat_id, user.id)) == user.full_name:
        return
    db_query('INSERT OR REPLACE INTO chat_members VALUES (?, ?, ?)', (chat_id, user.id, user.full_name))
    known_members[(chat_id, user.id)] = user.full_name

known_usernames = {}  # username -> user_id, чтобы не писать в базу на каждое сообщение

def remember_username(user):
    if not user or user.is_bot or not user.username:
        return
    name = user.username.lower()
    if known_usernames.get(name) == user.id:
        return
    save_username_cache(name, user.id)
    known_usernames[name] = user.id

def forget_username(username):
    known_usernames.pop(username.lower(), None)
    db_query('DELETE FROM username_cache WHERE username = ?', (username.lower(),))

not_members = set()  # (chat_id, user_id) уже проверенных и не состоящих в чате

async def remember_if_member(bot, chat_id, user):
    """Человек из старого сообщения мог уже выйти: зовём на перекличку, только если он в чате."""
    if not user or user.is_bot or (chat_id, user.id) in known_members or (chat_id, user.id) in not_members:
        return
    try:
        member = await bot.get_chat_member(chat_id, user.id)
    except TelegramError:
        return
    if member.status in ("member", "administrator", "creator") or getattr(member, "is_member", False):
        remember_member(chat_id, member.user)
    else:
        not_members.add((chat_id, user.id))

def forget_member(chat_id, user_id):
    known_members.pop((chat_id, user_id), None)
    db_query('DELETE FROM chat_members WHERE chat_id = ? AND user_id = ?', (chat_id, user_id))

async def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

async def is_self_action(user_id: int, target_id: int) -> bool:
    return user_id == target_id

async def is_bot(target_id: int) -> bool:
    return target_id == BOT_ID

async def get_target(update: Update):
    return update.message.reply_to_message.from_user if update.message.reply_to_message else None

def find_mentioned_user(message):
    """Упоминание человека без username: Telegram сам кладёт его в сообщение."""
    for entity in message.entities or ():
        if entity.type == MessageEntity.TEXT_MENTION and entity.user:
            return entity.user
    return None

async def find_in_chats(context, user_id):
    """Участник по ID в любом из наших чатов (в том числе вышедший или забаненный)."""
    for cid in CHAT_IDS:
        try:
            return (await context.bot.get_chat_member(cid, user_id)).user
        except TelegramError:
            pass
    return None

async def get_target_from_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Получает пользователя из текста команды (@username, упоминание или ID)"""
    mentioned = find_mentioned_user(update.message)
    if mentioned:
        return mentioned

    text = update.message.text.strip().split()
    if len(text) < 2:
        await update.message.reply_text("❌ Укажите @username или user_id после команды!")
        return None

    target_arg = text[1]

    if target_arg.isdigit():
        user = await find_in_chats(context, int(target_arg))
        if not user:
            await update.message.reply_text(f"❌ Пользователь с ID {target_arg} не найден в чатах!")
        return user

    target_arg = target_arg.lstrip('@')
    if not target_arg:
        await update.message.reply_text("❌ Укажите @username после команды!")
        return None

    # Telegram не даёт ботам искать людей по username: берём ID из того,
    # что бот видел в чате сам (сообщения, входы, ответы на старые сообщения)
    cached_user_id = get_username_cache(target_arg)
    if cached_user_id:
        user = await find_in_chats(context, cached_user_id)
        # Username мог смениться или перейти к другому человеку
        if user and (user.username or '').lower() == target_arg.lower():
            return user
        if user:
            forget_username(target_arg)

    await update.message.reply_text(f"❌ Пользователь @{target_arg} не найден.")
    return None

async def validate_target(update: Update, target) -> bool:
    if not target:
        await update.message.reply_text("❌ Ответьте на сообщение пользователя или укажите @username/user_id!")
        return False
    
    if await is_self_action(update.effective_user.id, target.id):
        await update.message.reply_text("❌ Нельзя выполнять действия над собой!")
        return False
    
    if await is_bot(target.id):
        await update.message.reply_text("❌ Нельзя выполнять действия с ботом!")
        return False
    
    if await is_admin(target.id):
        await update.message.reply_text("❌ Нельзя выполнять действия с администратором!")
        return False
    
    return True

async def mute_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return

    # Пытаемся получить цель из reply сообщения
    target = await get_target(update)
    
    # Если нет reply, пытаемся получить из текста команды
    if not target:
        target = await get_target_from_text(update, context)
    
    if not target:
        return

    if not await validate_target(update, target):
        return

    username = f"@{target.username}" if target.username else f"id:{target.id}"
    context.bot_data.setdefault("muted", {})[target.id] = {
        "last_notification": 0,
        "username": username,
        "chat_id": update.effective_chat.id
    }
    save_mute(target.id, username, update.effective_chat.id, 0)
    
    # Сохраняем в кэш если есть username
    if target.username:
        save_username_cache(target.username, target.id)
        if 'username_cache' in context.bot_data:
            context.bot_data['username_cache'][target.username.lower()] = target.id
    
    try:
        gif = get_gif("mute")
        if gif:
            await context.bot.send_animation(
                chat_id=update.effective_chat.id,
                animation=gif,
                caption=f"🔇 {username} получил мут!"
            )
        else:
            await update.message.reply_text(f"🔇 {username} получил мут!")
    except Exception as e:
        logger.error(f"Ошибка отправки гифки мута: {e}")
        await update.message.reply_text(f"🔇 {username} получил мут!")

async def unmute_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return

    target = await get_target(update)
    if not target:
        target = await get_target_from_text(update, context)
    
    if not target:
        return

    if not await validate_target(update, target):
        return

    muted_users = context.bot_data.get("muted", {})
    if target.id in muted_users:
        username = muted_users[target.id]["username"]
        del muted_users[target.id]
        remove_mute(target.id)
        await update.message.reply_text(f"✅ {username} размучен!")
    else:
        await update.message.reply_text("ℹ Этот пользователь не замьючен")

async def ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return

    target = await get_target(update)
    if not target:
        target = await get_target_from_text(update, context)
    
    if not target:
        return

    if not await validate_target(update, target):
        return

    username = f"@{target.username}" if target.username else f"id:{target.id}"
    
    banned_in_chat = False
    for cid in CHAT_IDS:
        try:
            # revoke_messages=True удаляет всю историю сообщений забаненного
            await context.bot.ban_chat_member(cid, target.id, revoke_messages=True)
            banned_in_chat = True
        except Exception as e:
            logger.error(f"Ошибка бана в чате {cid}: {e}")

    try:
        await context.bot.ban_chat_member(CHANNEL_ID, target.id, revoke_messages=True)
        banned_in_channel = True
    except Exception as e:
        logger.error(f"Ошибка бана в канале: {e}")
        banned_in_channel = False
    
    context.bot_data.setdefault("banned", {})[target.id] = {
        "username": username,
        "banned_in_chat": banned_in_chat,
        "banned_in_channel": banned_in_channel
    }
    save_ban(target.id, username, banned_in_chat, banned_in_channel)
    
    if target.id in context.bot_data.get("muted", {}):
        del context.bot_data["muted"][target.id]
        remove_mute(target.id)
    
    # Сохраняем в кэш если есть username
    if target.username:
        save_username_cache(target.username, target.id)
        if 'username_cache' in context.bot_data:
            context.bot_data['username_cache'][target.username.lower()] = target.id
    
    try:
        gif = get_gif("ban")
        if gif:
            await context.bot.send_animation(
                chat_id=update.effective_chat.id,
                animation=gif,
                caption=f"👋 {username} получил бан!"
            )
        else:
            await update.message.reply_text(f"👋 {username} получил бан!")
    except Exception as e:
        logger.error(f"Ошибка отправки гифки бана: {e}")
        await update.message.reply_text(f"👋 {username} получил бан!")

async def unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return

    target = await get_target(update)
    if not target:
        target = await get_target_from_text(update, context)
    
    if not target:
        await update.message.reply_text("❌ Ответьте на сообщение пользователя или укажите @username/user_id!")
        return

    banned_users = context.bot_data.get("banned", {})
    if target.id not in banned_users:
        await update.message.reply_text("ℹ Этот пользователь не забанен")
        return

    username = banned_users[target.id]["username"]
    
    if banned_users[target.id]["banned_in_chat"]:
        for cid in CHAT_IDS:
            try:
                await context.bot.unban_chat_member(cid, target.id)
            except Exception as e:
                logger.error(f"Ошибка разбана в чате {cid}: {e}")
    
    if banned_users[target.id]["banned_in_channel"]:
        try:
            await context.bot.unban_chat_member(CHANNEL_ID, target.id)
        except Exception as e:
            logger.error(f"Ошибка разбана в канале: {e}")
    
    del banned_users[target.id]
    remove_ban(target.id)
    
    await update.message.reply_text(f"✅ {username} разбанен!")

async def list_banned(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return

    try:
        banned_users = context.bot_data.get("banned", {})
        muted_users = context.bot_data.get("muted", {})
        
        if not banned_users and not muted_users:
            await update.message.reply_text("ℹ Нет пользователей в списках")
            return
        
        # Отправляем отдельные сообщения для забаненных и замьюченных
        if banned_users:
            message = ["🚷 <b>Забаненные пользователи</b>:\n"]
            for user_id, data in banned_users.items():
                chat_status = "✅" if data["banned_in_chat"] else "❌"
                channel_status = "✅" if data["banned_in_channel"] else "❌"
                # Сокращаем "чат" до "ч", "канал" до "к" и добавляем user_id
                message.append(f"• {data['username']} (ID: {user_id}) - ч: {chat_status}, к: {channel_status}")
            
            # Разбиваем на части если сообщение слишком длинное
            full_message = "\n".join(message)
            if len(full_message) > 4000:
                # Разбиваем на части по 4000 символов
                for i in range(0, len(full_message), 4000):
                    part = full_message[i:i+4000]
                    await update.message.reply_text(part, parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text(full_message, parse_mode=ParseMode.HTML)
        
        if muted_users:
            message = ["🔇 <b>Замьюченные пользователи</b>:\n"]
            for user_id, data in muted_users.items():
                message.append(f"• {data['username']} (ID: {user_id})")
            
            full_message = "\n".join(message)
            if len(full_message) > 4000:
                for i in range(0, len(full_message), 4000):
                    part = full_message[i:i+4000]
                    await update.message.reply_text(part, parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text(full_message, parse_mode=ParseMode.HTML)
                
    except Exception as e:
        logger.error(f"Ошибка списка: {e}")
        await update.message.reply_text("❌ Ошибка формирования списка")

async def price_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return
    await update.message.reply_text(PRICE_LIST, parse_mode=ParseMode.HTML)

async def handle_request_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    if not await is_admin(query.from_user.id):
        await query.message.reply_text("❌ Только администраторы могут обрабатывать запросы!")
        return
    
    data = query.data.split('_')
    action = data[1]
    user_id = int(data[2])
    username = data[3] if len(data) > 3 else f"id:{user_id}"
    
    admin_username = f"@{query.from_user.username}" if query.from_user.username else f"id:{query.from_user.id}"
    
    # Сохраняем историю действия
    save_request_history(user_id, query.from_user.id, action)
    
    # Текст для обновленного сообщения
    updated_text = ""
    
    if action == "paid":
        # Размучиваем/разбаниваем пользователя
        if user_id in context.bot_data.get("muted", {}):
            del context.bot_data["muted"][user_id]
            remove_mute(user_id)
        
        if user_id in context.bot_data.get("banned", {}):
            banned_data = context.bot_data["banned"][user_id]
            if banned_data["banned_in_chat"]:
                for cid in CHAT_IDS:
                    try:
                        await context.bot.unban_chat_member(cid, user_id)
                    except Exception as e:
                        logger.error(f"Ошибка разбана в чате {cid}: {e}")
            
            if banned_data["banned_in_channel"]:
                try:
                    await context.bot.unban_chat_member(CHANNEL_ID, user_id)
                except Exception as e:
                    logger.error(f"Ошибка разбана в канале: {e}")
            
            del context.bot_data["banned"][user_id]
            remove_ban(user_id)
        
        updated_text = (
            f"✅ <b>Запрос обработан</b>\n\n"
            f"👤 Пользователь: {username}\n"
            f"🆔 ID: {user_id}\n"
            f"👮 Админ: {admin_username}\n"
            f"📝 Действие: <b>Оплачено ✅</b>\n"
            f"🔓 Результат: Пользователь разблокирован"
        )
        
        # Уведомляем пользователя
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text="✅ Ваша оплата подтверждена! Вы были разблокированы."
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить пользователя: {e}")
    
    elif action == "unpaid":
        # Увеличиваем счетчик неоплат
        unpaid_count = get_unpaid_count(user_id) + 1
        update_unpaid_count(user_id, unpaid_count)
        
        updated_text = (
            f"❌ <b>Запрос обработан</b>\n\n"
            f"👤 Пользователь: {username}\n"
            f"🆔 ID: {user_id}\n"
            f"👮 Админ: {admin_username}\n"
            f"📝 Действие: <b>Не оплачено ❌</b>\n"
            f"📊 Счетчик неоплат: {unpaid_count}/3"
        )
        
        # Если 3 неоплаты - бан
        if unpaid_count >= 3:
            try:
                for cid in CHAT_IDS:
                    await context.bot.ban_chat_member(cid, user_id, revoke_messages=True)
                save_ban(user_id, username, True, False)
                context.bot_data.setdefault("banned", {})[user_id] = {
                    "username": username,
                    "banned_in_chat": True,
                    "banned_in_channel": False
                }
                
                updated_text += f"\n\n⚠️ <b>Пользователь забанен за 3 неоплаты!</b>"
                
                # Уведомляем пользователя
                try:
                    await context.bot.send_message(
                        chat_id=user_id,
                        text="❌ Вы получили бан в чате за многократные неоплаченные запросы."
                    )
                except Exception as e:
                    logger.error(f"Не удалось уведомить пользователя: {e}")
                    
            except Exception as e:
                logger.error(f"Ошибка бана за неоплаты: {e}")
                updated_text += f"\n\n❌ Ошибка бана: {e}"
    
    elif action == "ignore":
        updated_text = (
            f"⏸ <b>Запрос обработан</b>\n\n"
            f"👤 Пользователь: {username}\n"
            f"🆔 ID: {user_id}\n"
            f"👮 Админ: {admin_username}\n"
            f"📝 Действие: <b>Проигнорировано ⏸</b>"
        )
    
    # Обновляем сообщение у того, кто нажал кнопку
    await query.message.edit_text(
        updated_text,
        parse_mode=ParseMode.HTML
    )
    
    # Находим и обновляем исходные сообщения у всех админов
    request_key = f"request_{user_id}"
    if request_key in context.bot_data:
        for admin_id, message_id in context.bot_data[request_key].items():
            if admin_id != query.from_user.id:  # Не обновляем у того, кто нажал
                try:
                    await context.bot.edit_message_text(
                        chat_id=admin_id,
                        message_id=message_id,
                        text=updated_text,
                        parse_mode=ParseMode.HTML
                    )
                except Exception as e:
                    logger.error(f"Ошибка обновления сообщения у админа {admin_id}: {e}")
        
        # Удаляем запись после обработки
        del context.bot_data[request_key]

async def check_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    
    if await is_admin(user.id):
        return
    
    if user.id not in context.bot_data.get("banned", {}) and user.id not in context.bot_data.get("muted", {}):
        await update.message.delete()
        return
    
    current_time = time.time()
    last_request_data = context.bot_data.get("requests", {}).get(user.id, {})
    last_request_time = last_request_data.get("time", 0) if isinstance(last_request_data, dict) else last_request_data
    
    if current_time - last_request_time < 10800:
        await update.message.delete()
        return
    
    unpaid_count = get_unpaid_count(user.id)
    context.bot_data.setdefault("requests", {})[user.id] = {"time": current_time, "unpaid_count": unpaid_count}
    save_request(user.id, current_time, unpaid_count)
    username = f"@{user.username}" if user.username else f"id:{user.id}"
    
    # Получаем информацию о блокировках
    ban_info = ""
    mute_info = ""
    
    if user.id in context.bot_data.get("banned", {}):
        banned_data = context.bot_data["banned"][user.id]
        chat_status = "✅" if banned_data["banned_in_chat"] else "❌"
        channel_status = "✅" if banned_data["banned_in_channel"] else "❌"
        ban_info = f"\n🚫 Бан: чат {chat_status}, канал {channel_status}"
    
    if user.id in context.bot_data.get("muted", {}):
        mute_info = f"\n🔇 Мут: активен"
    
    # Отправляем стикер пользователю
    try:
        await context.bot.send_sticker(
            chat_id=update.effective_chat.id,
            sticker="CAACAgIAAxkBAAEfMi1ovs8n15Q9hf0wdfV4ZeVtKx73AQACin4AArbcyUnl0KE27e9CGTYE"
        )
    except Exception as e:
        logger.error(f"Ошибка отправки стикера: {e}")
    
    # Создаем клавиатуру с кнопками для админов
    keyboard = [
        [
            InlineKeyboardButton("paid👍", callback_data=f"req_paid_{user.id}_{username}"),
            InlineKeyboardButton("unpaid👎", callback_data=f"req_unpaid_{user.id}_{username}"),
            InlineKeyboardButton("ignore✍️", callback_data=f"req_ignore_{user.id}_{username}")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    # Сохраняем message_id для каждого админа
    request_key = f"request_{user.id}"
    context.bot_data[request_key] = {}
    
    # Упрощенное сообщение для админов (без прайс-листа)
    request_message = (
        f"🔔 <b>Запрос на разблокировку!</b>\n\n"
        f"👤 Пользователь: {username}\n"
        f"🆔 ID: {user.id}\n"
        f"📊 Неоплат: {unpaid_count}/3"
        f"{ban_info}{mute_info}"
    )
    
    # Отправляем запрос админам с кнопками
    for admin_id in ADMIN_IDS:
        try:
            message = await context.bot.send_message(
                chat_id=admin_id,
                text=request_message,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup
            )
            # Сохраняем message_id для каждого админа
            context.bot_data[request_key][admin_id] = message.message_id
        except Exception as e:
            logger.error(f"Ошибка отправки админу: {e}")
    
    await update.message.reply_text("✅ Ваш запрос отправлен. Ожидайте проверки.")

async def cleanup_deleted_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Очистка несуществующих аккаунтов из базы"""
    if not await is_admin(update.effective_user.id):
        await update.message.delete()
        return
    
    await update.message.reply_text("🔍 Начинаю очистку несуществующих аккаунтов...")
    
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    removed_count = 0
    
    try:
        # Проверяем замьюченных пользователей
        cursor.execute('SELECT user_id, username FROM muted_users')
        muted_to_remove = []
        
        for row in cursor.fetchall():
            user_id, username = row
            username = username or f"id:{user_id}"
            
            # Проверяем существование аккаунта
            if not await check_user_exists(user_id, context):
                muted_to_remove.append(user_id)
                logger.info(f"Удален мут для несуществующего аккаунта: {username}")
        
        # Удаляем несуществующих пользователей из БД
        for user_id in muted_to_remove:
            cursor.execute('DELETE FROM muted_users WHERE user_id = ?', (user_id,))
            if 'muted' in context.bot_data and user_id in context.bot_data['muted']:
                del context.bot_data['muted'][user_id]
            removed_count += 1
        
        # Проверяем забаненных пользователей
        cursor.execute('SELECT user_id, username FROM banned_users')
        banned_to_remove = []
        
        for row in cursor.fetchall():
            user_id, username = row
            username = username or f"id:{user_id}"
            
            # Проверяем существование аккаунта
            if not await check_user_exists(user_id, context):
                banned_to_remove.append(user_id)
                logger.info(f"Удален бан для несуществующего аккаунта: {username}")
        
        # Удаляем несуществующих пользователей из БД
        for user_id in banned_to_remove:
            cursor.execute('DELETE FROM banned_users WHERE user_id = ?', (user_id,))
            if 'banned' in context.bot_data and user_id in context.bot_data['banned']:
                del context.bot_data['banned'][user_id]
            removed_count += 1
        
        # Также очищаем кэш username для несуществующих пользователей
        cursor.execute('SELECT username, user_id FROM username_cache')
        cache_to_remove = []
        
        for row in cursor.fetchall():
            username, user_id = row
            if not await check_user_exists(user_id, context):
                cache_to_remove.append(username)
                logger.info(f"Удален кэш для несуществующего аккаунта: @{username}")
        
        for username in cache_to_remove:
            cursor.execute('DELETE FROM username_cache WHERE username = ?', (username,))
            if 'username_cache' in context.bot_data and username.lower() in context.bot_data['username_cache']:
                del context.bot_data['username_cache'][username.lower()]
        
        conn.commit()
        
        if removed_count > 0:
            await update.message.reply_text(f"✅ Очистка завершена! Удалено {removed_count} несуществующих аккаунтов.")
            
            # Обновляем список для наглядности
            banned_count = len(context.bot_data.get('banned', {}))
            muted_count = len(context.bot_data.get('muted', {}))
            await update.message.reply_text(f"📊 Текущая статистика:\n• Забанено: {banned_count}\n• Замьючено: {muted_count}")
        else:
            await update.message.reply_text("ℹ Несуществующие аккаунты не найдены.")
        
    except Exception as e:
        logger.error(f"Ошибка очистки аккаунтов: {e}")
        await update.message.reply_text(f"❌ Ошибка при очистке аккаунтов: {e}")
    finally:
        conn.close()

async def welcome_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        gif = get_gif("welcome")
        if gif and update.message and update.message.new_chat_members:
            for member in update.message.new_chat_members:
                # Приветствуем гифкой, правила - по команде /rule34
                await update.message.reply_animation(gif)
    except Exception as e:
        print(f"Ошибка: {e}")

async def is_staff(user) -> bool:
    return bool(user) and (user.id == OWNER_ID or await is_admin(user.id))

async def track_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Запоминает участников для /all: Telegram не отдаёт ботам список участников."""
    chat = update.effective_chat
    if not chat or chat.id not in CHAT_IDS:
        return
    if update.chat_member:
        member = update.chat_member.new_chat_member
        remember_username(member.user)
        if member.status in ("left", "kicked") or getattr(member, "is_member", True) is False:
            forget_member(chat.id, member.user.id)
        else:
            remember_member(chat.id, member.user)
    elif update.message:
        msg = update.message
        # Автор сообщения, на которое ответили, может писать ещё до запуска бота
        replied_to = msg.reply_to_message and msg.reply_to_message.from_user
        mentioned = find_mentioned_user(msg)
        for user in (msg.from_user, replied_to, mentioned, *(msg.new_chat_members or ())):
            remember_username(user)
        for user in (replied_to, mentioned):
            await remember_if_member(context.bot, chat.id, user)
        left = update.message.left_chat_member
        if update.message.from_user and not left:
            remember_member(chat.id, update.message.from_user)
        for user in update.message.new_chat_members or ():
            remember_member(chat.id, user)
        if left:
            forget_member(chat.id, left.id)

async def fetch_members(chat_id):
    """Полный список участников через MTProto: в обычном Bot API его нет."""
    # Сессия хранится в базе: частые входы по токену Telegram ограничивает
    rows = db_query('SELECT session FROM mtproto_session WHERE bot_id = ?', (BOT_ID,))
    client = TelegramClient(StringSession(rows[0][0] if rows else ""), API_ID, API_HASH, receive_updates=False, flood_sleep_threshold=20)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            await client.sign_in(bot_token=TOKEN)
            db_query('INSERT OR REPLACE INTO mtproto_session VALUES (?, ?)', (BOT_ID, client.session.save()))
        return [
            (user.id, " ".join(filter(None, (user.first_name, user.last_name))))
            async for user in client.iter_participants(chat_id)
            if not user.bot and not user.deleted
        ]
    finally:
        await client.disconnect()

async def send_mentions(bot, chat_id, people, header):
    """Рассылает упоминания пачками."""
    for start in range(0, len(people), MENTIONS_PER_MESSAGE):
        if start:
            await asyncio.sleep(MENTION_DELAY)
        text = header + ", ".join(
            f'<a href="tg://user?id={user_id}">{html.escape(name or "участник")}</a>'
            for user_id, name in people[start:start + MENTIONS_PER_MESSAGE]
        )
        for _ in range(3):
            try:
                await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
                break
            except RetryAfter as e:
                await asyncio.sleep(float(e.retry_after) + 1)
            except TelegramError as e:
                logger.error(f"Ошибка переклички: {e}")
                break

async def all_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/all [текст] - упоминает всех участников чата. Только админы и владелец."""
    message, chat = update.effective_message, update.effective_chat
    if not await is_staff(update.effective_user):
        return
    if chat.id not in CHAT_IDS:
        await message.reply_text("Эта команда работает только в чате.")
        return
    tasks = context.bot_data.setdefault("mention_tasks", {})
    if chat.id in tasks and not tasks[chat.id].done():
        await message.reply_text("Перекличка уже идёт. Остановить: /stopall")
        return

    members = []
    if API_ID and API_HASH:
        try:
            members = await asyncio.wait_for(fetch_members(chat.id), 60)
        except Exception as e:
            logger.error(f"Не удалось получить список участников: {type(e).__name__}")
            await message.reply_text("⚠️ Полный список получить не удалось, зову только тех, кого знаю.")
    if not members:
        for admin in await context.bot.get_chat_administrators(chat.id):
            remember_member(chat.id, admin.user)
        members = db_query('SELECT user_id, name FROM chat_members WHERE chat_id = ?', (chat.id,))
    banned = context.bot_data.get("banned", {})
    people = [
        row for row in members
        if row[0] not in banned and row[0] != update.effective_user.id
    ]
    if not people:
        await message.reply_text("Пока некого звать: я запоминаю тех, кто пишет в чат или вступает в него.")
        return
    parts = (message.text or "").split(maxsplit=1)
    note = html.escape(parts[1][:500]) if len(parts) > 1 else "Перекличка!"
    # Отдельной задачей, чтобы бот не зависал на время рассылки
    tasks[chat.id] = asyncio.create_task(send_mentions(context.bot, chat.id, people, f"📢 {note}\n"))

async def stopall_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_staff(update.effective_user):
        return
    task = context.bot_data.get("mention_tasks", {}).get(update.effective_chat.id)
    if task and not task.done():
        task.cancel()
        await update.effective_message.reply_text("Перекличка остановлена.")
    else:
        await update.effective_message.reply_text("Перекличка сейчас не идёт.")

async def setgif_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/setgif mute|ban|welcome ответом на гифку. Только владелец."""
    user, message = update.effective_user, update.effective_message
    if not user or user.id != OWNER_ID:
        return
    kind = context.args[0].lower() if context.args else ""
    replied = message.reply_to_message
    if kind not in GIF_KINDS or not replied or not replied.animation:
        await message.reply_text("Ответь на гифку командой: /setgif mute, /setgif ban или /setgif welcome")
        return
    db_query('INSERT OR REPLACE INTO gifs VALUES (?, ?)', (kind, replied.animation.file_id))
    await message.reply_text(f"✅ Гифка сохранена: {GIF_KINDS[kind]}")

async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Правила чата. Отвечает только админам и владельцу, остальным молчит."""
    if not await is_staff(update.effective_user):
        return
    await update.effective_message.reply_text(RULES_MESSAGE)

async def donate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(DONATE_MESSAGE)

report_cooldown = {}  # user_id -> время последней жалобы, чтобы /report не стал флудом

def mention_html(user):
    return f'<a href="tg://user?id={user.id}">{html.escape(user.full_name)}</a>'

def chat_message_link(chat_id, message_id):
    """Ссылка на сообщение в супергруппе: из -100<внутренний_id> в t.me/c/<id>."""
    s = str(chat_id)
    return f"https://t.me/c/{s[4:]}/{message_id}" if s.startswith("-100") else None

async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/report ответом на сообщение - жалоба владельцу и админам в личку."""
    msg, chat, reporter = update.effective_message, update.effective_chat, update.effective_user
    if not chat or chat.id not in CHAT_IDS or not reporter:
        return

    async def drop():
        try:
            await msg.delete()
        except TelegramError:
            pass

    reported = msg.reply_to_message
    if not reported or not reported.from_user:
        # Без молчаливого ответа в чат: подсказку шлём жалобщику в личку
        try:
            await context.bot.send_message(
                reporter.id, "Чтобы пожаловаться, ответьте на сообщение командой /report [причина]."
            )
        except TelegramError:
            pass
        await drop()
        return

    # Антифлуд: не чаще раза в минуту на человека
    now = time.time()
    if now - report_cooldown.get(reporter.id, 0) < 60:
        await drop()
        return
    report_cooldown[reporter.id] = now

    target = reported.from_user
    if target.id == BOT_ID or await is_staff(target):
        await drop()
        return

    parts = (msg.text or "").split(maxsplit=1)
    reason = html.escape(parts[1][:500]) if len(parts) > 1 else "не указана"
    quoted = reported.text or reported.caption or ""
    quoted = html.escape(quoted[:300]) if quoted else "(без текста)"
    link = chat_message_link(chat.id, reported.message_id)

    report = (
        f"🚨 <b>Жалоба</b>\n\n"
        f"На: {mention_html(target)} (id: {target.id})\n"
        f"От: {mention_html(reporter)} (id: {reporter.id})\n"
        f"Чат: {html.escape(chat.title or str(chat.id))}\n"
        f"Причина: {reason}\n\n"
        f"Сообщение: {quoted}"
    )
    if link:
        report += f'\n\n<a href="{link}">Перейти к сообщению</a>'

    for staff_id in {OWNER_ID, *ADMIN_IDS}:
        try:
            await context.bot.send_message(
                staff_id, report, parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )
        except TelegramError as e:
            logger.error(f"Не удалось отправить жалобу {staff_id}: {e}")

    await drop()

async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Проверка, что бот жив. Отвечает только владельцу, остальным молчит."""
    user = update.effective_user
    if not user or user.id != OWNER_ID:
        return

    started = time.perf_counter()
    reply = await update.effective_message.reply_text("🏓 Понг...")
    delay_ms = round((time.perf_counter() - started) * 1000)

    minutes = int(time.monotonic() - START_TIME) // 60
    await reply.edit_text(
        f"🏓 Бот жив!\n"
        f"Задержка: {delay_ms} мс\n"
        f"Аптайм: {minutes // 60} ч {minutes % 60} мин"
    )

async def handle_all_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    
    user = update.effective_user
    if not user:
        return
    
    # Обработка команды /check
    if update.message.text and update.message.text.startswith('/check'):
        return await check_payment(update, context)
    
    # Проверка бана
    if user.id in context.bot_data.get("banned", {}):
        await update.message.delete()
        return
    
    # Проверка мута
    if user.id in context.bot_data.get("muted", {}):
        await update.message.delete()
        
        last_notify = context.bot_data["muted"][user.id]["last_notification"]
        if time.time() - last_notify > 10800:  # 3 часа
            context.bot_data["muted"][user.id]["last_notification"] = time.time()
            save_mute(
                user.id, 
                context.bot_data["muted"][user.id]["username"], 
                context.bot_data["muted"][user.id]["chat_id"], 
                time.time()
            )
            
            # Добавляем предупреждение о 3 неоплатах - бан
            notification_text = (
                f"🔇 Сообщение от {context.bot_data['muted'][user.id]['username']} удалено. "
                f"Пользователь в муте.\n\n"
                f"⚠️ 3 неоплаты - бан\n\n"
                f"{PRICE_LIST}"
            )
            
            await context.bot.send_message(
                chat_id=context.bot_data["muted"][user.id]["chat_id"],
                text=notification_text,
                parse_mode=ParseMode.HTML
            )
        return
    
    # Удаление команд бота от не-админов
    if not await is_admin(user.id):
        bot_commands = ['/mute', '/unmute', '/ban', '/unban', '/banned', '/price']
        if update.message.text and any(update.message.text.startswith(cmd) for cmd in bot_commands):
            await update.message.delete()

async def post_init(application):
    application.bot_data.update(await load_data(application))

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Глобальный обработчик ошибок: пишет полный трейсбек в лог,
    чтобы сбои в хендлерах (например, в записи в БД) больше не пропадали молча."""
    logger.error("Необработанное исключение при обработке апдейта:", exc_info=context.error)
    # При желании можно слать трейсбек админу в личку:
    # import traceback
    # tb = "".join(traceback.format_exception(None, context.error, context.error.__traceback__))
    # try:
    #     await context.bot.send_message(chat_id=<твой_id>, text=f"⚠️ Ошибка:\n<pre>{tb[-3500:]}</pre>", parse_mode=ParseMode.HTML)
    # except Exception:
    #     pass

if __name__ == "__main__":
    app = ApplicationBuilder() \
        .token(TOKEN) \
        .post_init(post_init) \
        .build()
    
    app.add_handler(CommandHandler("ping", ping_command))
    app.add_handler(TypeHandler(Update, track_members), group=-1)
    app.add_handler(CommandHandler("rule34", rules_command))
    app.add_handler(CommandHandler("all", all_command))
    app.add_handler(CommandHandler("stopall", stopall_command))
    app.add_handler(CommandHandler("setgif", setgif_command))
    app.add_handler(CommandHandler("mute", mute_user))
    app.add_handler(CommandHandler("unmute", unmute_user))
    app.add_handler(CommandHandler("ban", ban_user))
    app.add_handler(CommandHandler("unban", unban_user))
    app.add_handler(CommandHandler("banned", list_banned))
    app.add_handler(CommandHandler("price", price_info))
    app.add_handler(CommandHandler("check", check_payment))
    app.add_handler(CommandHandler("cleanup", cleanup_deleted_accounts))
    app.add_handler(CommandHandler("donate", donate_command))
    app.add_handler(CommandHandler("report", report_command))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_member))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_all_messages))
    app.add_handler(CallbackQueryHandler(handle_request_button, pattern="^req_"))
    app.add_error_handler(error_handler)
    
    # chat_member (входы и выходы) Telegram присылает, только если его запросить
    app.run_polling(allowed_updates=Update.ALL_TYPES)
