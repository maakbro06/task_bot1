import sqlite3
import datetime
import asyncio
import re
import logging
import os
from aiogram import Bot, Dispatcher, types, executor
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.utils.exceptions import MessageNotModified

# ----------------- Настройка логирования -----------------
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ----------------- Настройки -----------------
BOSS_ID = int(os.getenv('BOSS_ID', 6570670239))
TOKEN = os.getenv("TOKEN")

if not TOKEN:
    logger.error("BOT_TOKEN environment variable is required")
    exit(1)

bot = Bot(token=TOKEN)
storage = MemoryStorage()
dp = Dispatcher(bot, storage=storage)

# ----------------- Улучшенная работа с БД -----------------
class DatabaseManager:
    def __init__(self, db_path="advanced_tasks.db"):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.cursor = self.conn.cursor()
        self.init_database()
    
    def init_database(self):
        """Инициализация всех таблиц с обработкой ошибок"""
        try:
            # Создаем основную таблицу users сначала
            self.cursor.execute('''
                CREATE TABLE IF NOT EXISTS users(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id INTEGER UNIQUE,
                    username TEXT,
                    role TEXT DEFAULT 'subordinate',
                    status TEXT DEFAULT 'свободен',
                    status_note TEXT,
                    status_updated_at TEXT
                )
            ''')
            
            # Создаем остальные таблицы
            tables = [
                '''CREATE TABLE IF NOT EXISTS user_schedule(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    day_of_week TEXT,
                    time_slot TEXT,
                    subject TEXT,
                    created_at TEXT,
                    FOREIGN KEY(user_id) REFERENCES users(telegram_id)
                )''',
                '''CREATE TABLE IF NOT EXISTS tasks(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT,
                    creator_id INTEGER,
                    assignee_id INTEGER,
                    deadline TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at TEXT,
                    report TEXT,
                    report_attachment_type TEXT,
                    report_attachment_path TEXT,
                    attachment_type TEXT,
                    attachment_path TEXT,
                    priority TEXT DEFAULT 'medium',
                    tags TEXT
                )''',
                '''CREATE TABLE IF NOT EXISTS task_comments(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id INTEGER,
                    user_id INTEGER,
                    comment TEXT,
                    created_at TEXT,
                    FOREIGN KEY(task_id) REFERENCES tasks(id)
                )''',
                '''CREATE TABLE IF NOT EXISTS penalties(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    task_id INTEGER,
                    amount INTEGER,
                    reason TEXT,
                    created_at TEXT,
                    FOREIGN KEY(task_id) REFERENCES tasks(id)
                )''',
                '''CREATE TABLE IF NOT EXISTS periodic_reports(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    report_date TEXT,
                    report_text TEXT,
                    report_attachment_type TEXT,
                    report_attachment_path TEXT,
                    status TEXT DEFAULT 'pending',
                    submitted_at TEXT,
                    period_type TEXT DEFAULT '10_days',
                    FOREIGN KEY(user_id) REFERENCES users(telegram_id)
                )''',
                '''CREATE TABLE IF NOT EXISTS deadline_notifications(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id INTEGER,
                    user_id INTEGER,
                    notification_type TEXT,
                    sent_at TEXT,
                    FOREIGN KEY(task_id) REFERENCES tasks(id)
                )'''
            ]
            
            for table_sql in tables:
                try:
                    self.cursor.execute(table_sql)
                except Exception as e:
                    logger.error(f"Error creating table: {e}")
            
            # Проверяем и добавляем недостающие колонки в таблицу users
            try:
                self.cursor.execute("PRAGMA table_info(users)")
                existing_columns = [column[1] for column in self.cursor.fetchall()]
                
                required_columns = {
                    'status': 'TEXT DEFAULT "свободен"',
                    'status_note': 'TEXT',
                    'status_updated_at': 'TEXT'
                }
                
                for column_name, column_type in required_columns.items():
                    if column_name not in existing_columns:
                        try:
                            self.cursor.execute(f"ALTER TABLE users ADD COLUMN {column_name} {column_type}")
                            logger.info(f"Добавлена колонка: {column_name}")
                        except Exception as e:
                            logger.error(f"Error adding column {column_name}: {e}")
            except Exception as e:
                logger.error(f"Error checking user table columns: {e}")
            
            self.conn.commit()
            logger.info("Database initialized successfully")
            
        except Exception as e:
            logger.error(f"Error initializing database: {e}")
            try:
                self.conn.rollback()
            except:
                pass
    
    def execute(self, query, params=()):
        """Безопасное выполнение запроса"""
        try:
            self.cursor.execute(query, params)
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Database error in query '{query}': {e}")
            try:
                self.conn.rollback()
            except:
                pass
            return False
    
    def fetch_one(self, query, params=()):
        """Получить одну запись"""
        try:
            self.cursor.execute(query, params)
            return self.cursor.fetchone()
        except Exception as e:
            logger.error(f"Database fetch error: {e}")
            return None
    
    def fetch_all(self, query, params=()):
        """Получить все записи"""
        try:
            self.cursor.execute(query, params)
            return self.cursor.fetchall()
        except Exception as e:
            logger.error(f"Database fetch error: {e}")
            return []
    
    def get_user_role(self, user_id):
        """Получить роль пользователя"""
        result = self.fetch_one("SELECT role FROM users WHERE telegram_id=?", (user_id,))
        return result[0] if result else "subordinate"
    
    def get_user_status(self, user_id):
        """Получить статус пользователя"""
        result = self.fetch_one("SELECT status, status_note, status_updated_at FROM users WHERE telegram_id=?", (user_id,))
        return result if result else ("свободен", "", "")
    
    def update_user_status(self, user_id, status, note=""):
        """Обновить статус пользователя"""
        return self.execute(
            "UPDATE users SET status=?, status_note=?, status_updated_at=? WHERE telegram_id=?",
            (status, note, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
        )
    
    def get_user_schedule(self, user_id):
        """Получить расписание пользователя"""
        return self.fetch_all('''
            SELECT day_of_week, time_slot, subject 
            FROM user_schedule 
            WHERE user_id=? 
            ORDER BY 
                CASE day_of_week
                    WHEN 'Понедельник' THEN 1
                    WHEN 'Вторник' THEN 2
                    WHEN 'Среда' THEN 3
                    WHEN 'Четверг' THEN 4
                    WHEN 'Пятница' THEN 5
                    WHEN 'Суббота' THEN 6
                    WHEN 'Воскресенье' THEN 7
                END,
                time_slot
        ''', (user_id,))
    
    def close(self):
        """Закрыть соединение"""
        try:
            self.conn.close()
        except:
            pass

# Инициализируем менеджер БД
db = DatabaseManager()

# ----------------- Улучшенная навигация -----------------
class NavigationManager:
    def __init__(self):
        self.user_navigation = {}
    
    def get_navigation_stack(self, user_id):
        if user_id not in self.user_navigation:
            self.user_navigation[user_id] = []
        return self.user_navigation[user_id]
    
    def add_to_navigation(self, user_id, callback_data):
        stack = self.get_navigation_stack(user_id)
        stack.append(callback_data)
    
    def get_previous_navigation(self, user_id):
        stack = self.get_navigation_stack(user_id)
        return stack.pop() if stack else 'main_menu'
    
    def clear_navigation(self, user_id):
        if user_id in self.user_navigation:
            self.user_navigation[user_id] = []

navigation_manager = NavigationManager()

# ----------------- FSM для задач -----------------
class TaskStates(StatesGroup):
    waiting_for_assignee = State()
    waiting_for_task_name = State()
    waiting_for_year = State()
    waiting_for_month = State()
    waiting_for_day = State()
    waiting_for_hour = State()
    waiting_for_minute = State()
    waiting_for_attachment = State()
    waiting_for_report = State()
    waiting_for_priority = State()
    waiting_for_tags = State()
    waiting_for_comment = State()
    waiting_for_penalty = State()
    waiting_for_periodic_report = State()
    waiting_for_penalty_amount = State()
    waiting_for_employee_status = State()
    waiting_for_status_note = State()
    waiting_for_schedule_day = State()
    waiting_for_schedule_time = State()
    waiting_for_schedule_subject = State()

# ----------------- Утилиты -----------------
def is_boss(user_id):
    return user_id == BOSS_ID or db.get_user_role(user_id) == "boss"

def get_user_role(user_id):
    return db.get_user_role(user_id)

def get_user_status(user_id):
    return db.get_user_status(user_id)

def update_user_status(user_id, status, note=""):
    return db.update_user_status(user_id, status, note)

def get_user_schedule(user_id):
    return db.get_user_schedule(user_id)

def format_schedule_for_display(schedule):
    if not schedule:
        return "📭 Расписание не заполнено"
    
    days_order = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']
    schedule_by_day = {}
    
    for day, time_slot, subject in schedule:
        if day not in schedule_by_day:
            schedule_by_day[day] = []
        schedule_by_day[day].append(f"🕐 {time_slot} - {subject}")
    
    result = ""
    for day in days_order:
        if day in schedule_by_day:
            result += f"\n📅 **{day}:**\n"
            for lesson in schedule_by_day[day]:
                result += f"   {lesson}\n"
    
    return result

def get_valid_years():
    current_year = datetime.datetime.now().year
    return [current_year, current_year + 1]

def get_valid_months(year):
    current_date = datetime.datetime.now()
    if year == current_date.year:
        return list(range(current_date.month, 13))
    return list(range(1, 13))

def get_valid_days(year, month):
    current_date = datetime.datetime.now()
    if year == current_date.year and month == current_date.month:
        return list(range(current_date.day, 32))
    
    if month == 2:
        days = 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28
    elif month in [4, 6, 9, 11]:
        days = 30
    else:
        days = 31
    
    return list(range(1, days + 1))

def get_current_period_date():
    today = datetime.datetime.now()
    if today.day <= 10:
        return today.replace(day=1).strftime("%Y-%m-%d")
    elif today.day <= 20:
        return today.replace(day=11).strftime("%Y-%m-%d")
    else:
        return today.replace(day=21).strftime("%Y-%m-%d")

def get_next_period_date():
    today = datetime.datetime.now()
    if today.day <= 10:
        return today.replace(day=11).strftime("%Y-%m-%d")
    elif today.day <= 20:
        return today.replace(day=21).strftime("%Y-%m-%d")
    else:
        next_month = today.replace(day=1) + datetime.timedelta(days=32)
        return next_month.replace(day=1).strftime("%Y-%m-%d")

def validate_time_input(time_input):
    time_input = time_input.strip()
    time_range_pattern = r'^(\d{1,2}:\d{2})-(\d{1,2}:\d{2})$'
    single_time_pattern = r'^(\d{1,2}:\d{2})$'
    
    if re.match(time_range_pattern, time_input):
        return time_input
    elif re.match(single_time_pattern, time_input):
        try:
            start_time = time_input
            start_dt = datetime.datetime.strptime(start_time, "%H:%M")
            end_dt = start_dt + datetime.timedelta(hours=1, minutes=30)
            return f"{start_time}-{end_dt.strftime('%H:%M')}"
        except ValueError:
            return None
    return None

# ----------------- Улучшенное главное меню -----------------
async def main_menu(message_or_query):
    if isinstance(message_or_query, types.Message):
        user_id = message_or_query.from_user.id
        message = message_or_query
    else:
        user_id = message_or_query.from_user.id
        message = message_or_query.message
    
    navigation_manager.clear_navigation(user_id)

    keyboard = types.InlineKeyboardMarkup()
    if is_boss(user_id):
        keyboard.add(types.InlineKeyboardButton("📋 Добавить задачу", callback_data="add_task"))
        keyboard.add(types.InlineKeyboardButton("👀 Все задачи", callback_data="all_tasks"))
        keyboard.add(types.InlineKeyboardButton("👥 Подчинённые", callback_data="subordinates"))
        keyboard.add(types.InlineKeyboardButton("📈 Статистика", callback_data="stats"))
        keyboard.add(types.InlineKeyboardButton("💰 Штрафы", callback_data="penalties_menu"))
        keyboard.add(types.InlineKeyboardButton("📊 Отчеты каждые 10 дней", callback_data="periodic_reports_boss"))
        keyboard.add(types.InlineKeyboardButton("🎓 Статусы студентов", callback_data="employee_statuses"))
        keyboard.add(types.InlineKeyboardButton("📅 Расписания студентов", callback_data="employee_schedules"))
    else:
        keyboard.add(types.InlineKeyboardButton("📋 Мои задачи", callback_data="my_tasks"))
        keyboard.add(types.InlineKeyboardButton("📤 Мои отчеты", callback_data="my_reports"))
        keyboard.add(types.InlineKeyboardButton("💸 Мои штрафы", callback_data="my_penalties"))
        keyboard.add(types.InlineKeyboardButton("📝 Отчет за 10 дней", callback_data="periodic_report"))
        keyboard.add(types.InlineKeyboardButton("📚 Мое расписание", callback_data="my_schedule"))

    try:
        if isinstance(message_or_query, types.Message):
            await message.answer("🏠 Главное меню:", reply_markup=keyboard)
        else:
            await message.edit_text("🏠 Главное меню:", reply_markup=keyboard)
    except MessageNotModified:
        if isinstance(message_or_query, types.CallbackQuery):
            await message_or_query.answer("🏠 Главное меню")

# ----------------- Улучшенные обработчики -----------------
@dp.message_handler(commands=['start'])
async def start_menu(message: types.Message):
    telegram_id = message.from_user.id
    username = message.from_user.username or "Unknown"
    role = "boss" if telegram_id == BOSS_ID else "subordinate"
    
    # Сначала создаем пользователя если его нет
    db.execute(
        "INSERT OR IGNORE INTO users (telegram_id, username, role) VALUES (?, ?, ?)", 
        (telegram_id, username, role)
    )
    
    # Затем обновляем username если он изменился
    db.execute(
        "UPDATE users SET username = ? WHERE telegram_id = ?", 
        (username, telegram_id)
    )
    
    await main_menu(message)

@dp.callback_query_handler(lambda c: c.data == 'main_menu')
async def main_menu_cb(callback_query: types.CallbackQuery):
    await main_menu(callback_query)

@dp.callback_query_handler(lambda c: c.data == 'back')
async def back_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    previous = navigation_manager.get_previous_navigation(user_id)
    
    # Обработка основных навигационных случаев
    navigation_handlers = {
        'main_menu': main_menu,
        'my_tasks': my_tasks_cb,
        'my_schedule': my_schedule_cb,
        'add_schedule': add_schedule_cb,
        'employee_statuses': employee_statuses_cb,
        'employee_schedules': employee_schedules_cb,
        'subordinates': subordinates_cb,
        'stats': stats_cb,
        'penalties_menu': penalties_menu_cb,
        'periodic_reports_boss': periodic_reports_boss_cb,
        'my_reports': my_reports_cb,
        'my_penalties': my_penalties_cb,
        'periodic_report': periodic_report_cb,
        'add_task': add_task_cb,
        'all_tasks': all_tasks_cb,
    }
    
    handler = navigation_handlers.get(previous)
    if handler:
        await handler(callback_query)
    else:
        # Fallback на главное меню
        await main_menu(callback_query)

# ----------------- Мое расписание (для подчиненных) -----------------
# ----------------- Мое расписание (для подчиненных) -----------------
@dp.callback_query_handler(lambda c: c.data == 'my_schedule')
async def my_schedule_cb(callback_query: types.CallbackQuery = None, message: types.Message = None):
    if callback_query:
        user_id = callback_query.from_user.id
        message_obj = callback_query.message
    elif message:
        user_id = message.from_user.id
        message_obj = message
    else:
        return
    
    if is_boss(user_id):
        if callback_query:
            await callback_query.answer("❌ Эта функция только для подчиненных!")
            await main_menu(callback_query)
        else:
            await message.answer("❌ Эта функция только для подчиненных!")
            await main_menu(message)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    schedule = get_user_schedule(user_id)
    
    msg = "📚 Мое учебное расписание\n"
    msg += format_schedule_for_display(schedule)
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("✏️ Добавить занятие", callback_data="add_schedule"))
    if schedule:
        keyboard.add(types.InlineKeyboardButton("🗑 Очистить расписание", callback_data="clear_schedule"))
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="my_schedule"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    if callback_query:
        try:
            await callback_query.message.edit_text(msg, reply_markup=keyboard, parse_mode="Markdown")
        except MessageNotModified:
            await callback_query.answer("✅ Расписание актуально")
    else:
        await message_obj.answer(msg, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query_handler(lambda c: c.data == 'add_schedule')
async def add_schedule_cb(callback_query: types.CallbackQuery, state: FSMContext):
    user_id = callback_query.from_user.id
    
    if is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для подчиненных!")
        return
    
    navigation_manager.add_to_navigation(user_id, 'my_schedule')
    
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    days = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']
    for day in days:
        keyboard.add(types.InlineKeyboardButton(day, callback_data=f"schedule_day_{day}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("📅 Выберите день недели для добавления занятия:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📅 Выберите день")

@dp.callback_query_handler(lambda c: c.data.startswith("schedule_day_"))
async def schedule_day_selected(callback_query: types.CallbackQuery, state: FSMContext):
    user_id = callback_query.from_user.id
    day_of_week = callback_query.data.split("_")[2]
    
    await state.update_data(day_of_week=day_of_week)
    navigation_manager.add_to_navigation(user_id, 'add_schedule')
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back_from_time_input"))
    
    try:
        await callback_query.message.edit_text(
            f"📅 День: {day_of_week}\n\n"
            f"🕐 Введите время занятия в формате:\n"
            f"• <b>ЧЧ:ММ-ЧЧ:ММ</b> (например, 8:00-9:30)\n"
            f"• Или просто <b>ЧЧ:ММ</b> (например, 10:00)",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    except MessageNotModified:
        await callback_query.answer(f"📅 День: {day_of_week}")
    
    await TaskStates.waiting_for_schedule_time.set()

# Обработчик кнопки Назад из состояния ввода времени
@dp.callback_query_handler(lambda c: c.data == 'back_from_time_input', state=TaskStates.waiting_for_schedule_time)
async def back_from_time_input(callback_query: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await add_schedule_cb(callback_query, state)

@dp.message_handler(state=TaskStates.waiting_for_schedule_time)
async def schedule_time_step(message: types.Message, state: FSMContext):
    time_input = message.text.strip()
    time_slot = validate_time_input(time_input)
    
    if not time_slot:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back_from_time_input"))
        await message.answer("❌ Неверный формат времени. Используйте:\n• ЧЧ:ММ-ЧЧ:ММ (8:00-9:30)\n• Или ЧЧ:ММ (10:00)", reply_markup=keyboard)
        return
    
    await state.update_data(time_slot=time_slot)
    
    data = await state.get_data()
    day_of_week = data.get('day_of_week', '')
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back_from_subject_input"))
    
    await message.answer(
        f"📅 День: {day_of_week}\n"
        f"🕐 Время: {time_slot}\n\n"
        f"Введите название предмета или занятия:",
        reply_markup=keyboard
    )
    await TaskStates.waiting_for_schedule_subject.set()

# Обработчик кнопки Назад из состояния ввода предмета
@dp.callback_query_handler(lambda c: c.data == 'back_from_subject_input', state=TaskStates.waiting_for_schedule_subject)
async def back_from_subject_input(callback_query: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    day_of_week = data.get('day_of_week', '')
    await state.finish()
    
    # Создаем искусственный callback_query для возврата к выбору времени
    class FakeCallback:
        def __init__(self, user_id, message, day):
            self.from_user = type('User', (), {'id': user_id})()
            self.message = message
            self.data = f"schedule_day_{day}"
    
    fake_callback = FakeCallback(callback_query.from_user.id, callback_query.message, day_of_week)
    await schedule_day_selected(fake_callback, state)

@dp.message_handler(state=TaskStates.waiting_for_schedule_subject)
async def schedule_subject_step(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    data = await state.get_data()
    subject = message.text
    
    success = db.execute(
        "INSERT INTO user_schedule (user_id, day_of_week, time_slot, subject, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, data['day_of_week'], data['time_slot'], subject, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    )
    
    if success:
        await message.answer(f"✅ Занятие добавлено в расписание!\n\n📅 {data['day_of_week']}\n🕐 {data['time_slot']}\n📚 {subject}")
    else:
        await message.answer("❌ Ошибка при добавлении занятия!")
    
    await state.finish()
    await my_schedule_cb(message=message)

@dp.callback_query_handler(lambda c: c.data == 'clear_schedule')
async def clear_schedule_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для подчиненных!")
        return
    
    success = db.execute("DELETE FROM user_schedule WHERE user_id=?", (user_id,))
    
    if success:
        await callback_query.answer("✅ Расписание очищено!")
    else:
        await callback_query.answer("❌ Ошибка при очистке расписания!")
    
    await my_schedule_cb(callback_query)

# ----------------- Расписание студентов -----------------
@dp.callback_query_handler(lambda c: c.data == 'employee_schedules')
async def employee_schedules_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    employees = db.fetch_all("SELECT telegram_id, username FROM users WHERE telegram_id != ?", (BOSS_ID,))
    
    if not employees:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("👥 Нет сотрудников в системе", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("👥 Нет сотрудников в системе")
        return
    
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    for emp in employees:
        keyboard.add(types.InlineKeyboardButton(f"👤 {emp[1]}", callback_data=f"view_schedule_{emp[0]}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("📚 Выберите сотрудника для просмотра расписания:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📚 Выберите сотрудника")

@dp.callback_query_handler(lambda c: c.data.startswith("view_schedule_"))
async def view_schedule_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    employee_id = int(callback_query.data.split("_")[2])
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        return
    
    employee = db.fetch_one("SELECT username FROM users WHERE telegram_id=?", (employee_id,))
    
    if not employee:
        await callback_query.answer("❌ Сотрудник не найден!")
        return
    
    employee_name = employee[0]
    schedule = get_user_schedule(employee_id)
    
    msg = f"📚 Расписание студента: {employee_name}\n"
    msg += format_schedule_for_display(schedule)
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data=f"view_schedule_{employee_id}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="employee_schedules"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard, parse_mode="Markdown")
    except MessageNotModified:
        await callback_query.answer("✅ Расписание актуально")

# ----------------- Статусы студентов -----------------
@dp.callback_query_handler(lambda c: c.data == 'employee_statuses')
async def employee_statuses_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    employees = db.fetch_all("""
        SELECT telegram_id, username, status, status_note, status_updated_at
        FROM users 
        WHERE telegram_id != ?
        ORDER BY 
            CASE status
                WHEN 'занят' THEN 1
                WHEN 'частично занят' THEN 2
                WHEN 'свободен' THEN 3
                ELSE 4
            END,
            username
    """, (BOSS_ID,))
    
    if not employees:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("👥 Нет сотрудников в системе", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("👥 Нет сотрудников")
        return
    
    msg = "🎓 Статусы студентов:\n\n"
    
    for emp in employees:
        user_id, username, status, note, updated_at = emp
        
        status_emoji = {
            'свободен': '🟢',
            'частично занят': '🟡', 
            'занят': '🔴'
        }.get(status, '⚪')
        
        msg += f"{status_emoji} {username}\n"
        msg += f"   📊 Статус: {status}\n"
        if note:
            msg += f"   📝 Примечание: {note}\n"
        if updated_at:
            msg += f"   🕐 Обновлено: {updated_at}\n"
        msg += "\n"
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("✏️ Изменить статус", callback_data="change_employee_status"))
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="employee_statuses"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("✅ Статусы актуальны")

@dp.callback_query_handler(lambda c: c.data == 'change_employee_status')
async def change_employee_status_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        return
    
    employees = db.fetch_all("SELECT telegram_id, username FROM users WHERE telegram_id != ?", (BOSS_ID,))
    
    if not employees:
        try:
            await callback_query.message.edit_text("❌ Нет сотрудников для изменения статуса.")
        except MessageNotModified:
            await callback_query.answer("❌ Нет сотрудников")
        return
    
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    for emp in employees:
        keyboard.add(types.InlineKeyboardButton(f"👤 {emp[1]}", callback_data=f"status_employee_{emp[0]}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="employee_statuses"))
    
    try:
        await callback_query.message.edit_text("👥 Выберите сотрудника для изменения статуса:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("👥 Выберите сотрудника")

@dp.callback_query_handler(lambda c: c.data.startswith("status_employee_"))
async def status_employee_selected(callback_query: types.CallbackQuery, state: FSMContext):
    employee_id = int(callback_query.data.split("_")[2])
    
    employee = db.fetch_one("SELECT username, status, status_note FROM users WHERE telegram_id=?", (employee_id,))
    
    if not employee:
        await callback_query.answer("❌ Сотрудник не найден!")
        return
    
    username, current_status, current_note = employee
    
    await state.update_data(status_employee_id=employee_id, status_employee_name=username)
    
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton("🟢 Свободен", callback_data="status_free"),
        types.InlineKeyboardButton("🟡 Частично занят", callback_data="status_partial")
    )
    keyboard.add(
        types.InlineKeyboardButton("🔴 Занят", callback_data="status_busy"),
        types.InlineKeyboardButton("❌ Сбросить статус", callback_data="status_reset")
    )
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="change_employee_status"))
    
    try:
        await callback_query.message.edit_text(
            f"👤 Сотрудник: {username}\n"
            f"📊 Текущий статус: {current_status}\n"
            f"📝 Примечание: {current_note or 'нет'}\n\n"
            f"Выберите новый статус:",
            reply_markup=keyboard
        )
    except MessageNotModified:
        await callback_query.answer(f"👤 Сотрудник: {username}")
    await TaskStates.waiting_for_employee_status.set()

@dp.callback_query_handler(lambda c: c.data in ['status_free', 'status_partial', 'status_busy', 'status_reset'], state=TaskStates.waiting_for_employee_status)
async def employee_status_selected(callback_query: types.CallbackQuery, state: FSMContext):
    status_map = {
        'status_free': 'свободен',
        'status_partial': 'частично занят', 
        'status_busy': 'занят',
        'status_reset': 'свободен'
    }
    
    new_status = status_map[callback_query.data]
    await state.update_data(employee_new_status=new_status)
    
    data = await state.get_data()
    employee_name = data['status_employee_name']
    
    if callback_query.data == 'status_reset':
        success = update_user_status(data['status_employee_id'], new_status, "")
        
        if success:
            try:
                await callback_query.message.edit_text(f"✅ Статус сотрудника {employee_name} сброшен до 'свободен'")
            except MessageNotModified:
                await callback_query.answer(f"✅ Статус сброшен до 'свободен'")
        else:
            await callback_query.answer("❌ Ошибка при обновлении статуса!")
        
        await state.finish()
        await employee_statuses_cb(callback_query)
    else:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("⏩ Пропустить", callback_data="skip_status_note"))
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data=f"status_employee_{data['status_employee_id']}"))
        
        try:
            await callback_query.message.edit_text(
                f"👤 Сотрудник: {employee_name}\n"
                f"📊 Новый статус: {new_status}\n\n"
                f"Введите примечание к статусу (например, 'занят сессией', 'на каникулах' и т.д.) или пропустите:",
                reply_markup=keyboard
            )
        except MessageNotModified:
            await callback_query.answer(f"📊 Новый статус: {new_status}")
        await TaskStates.waiting_for_status_note.set()

@dp.callback_query_handler(lambda c: c.data == "skip_status_note", state=TaskStates.waiting_for_status_note)
async def skip_status_note_cb(callback_query: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    success = update_user_status(data['status_employee_id'], data['employee_new_status'], "")
    
    if success:
        try:
            await callback_query.message.edit_text(f"✅ Статус сотрудника {data['status_employee_name']} изменен на '{data['employee_new_status']}'")
        except MessageNotModified:
            await callback_query.answer(f"✅ Статус изменен на '{data['employee_new_status']}'")
    else:
        await callback_query.answer("❌ Ошибка при обновлении статуса!")
    
    data = await state.get_data()
    day_of_week = data.get('day_of_week', '')
    await state.finish()
    await schedule_day_selected(callback_query, state)

@dp.message_handler(state=TaskStates.waiting_for_status_note)
async def process_status_note(message: types.Message, state: FSMContext):
    data = await state.get_data()
    note = message.text
    
    success = update_user_status(data['status_employee_id'], data['employee_new_status'], note)
    
    if success:
        await message.answer(
            f"✅ Статус сотрудника {data['status_employee_name']} изменен на '{data['employee_new_status']}'\n"
            f"📝 Примечание: {note}"
        )
    else:
        await message.answer("❌ Ошибка при обновлении статуса!")
    
    await state.finish()
    await employee_statuses_cb(message=message)

# ----------------- Все задачи (для босса) -----------------
@dp.callback_query_handler(lambda c: c.data == 'all_tasks')
async def all_tasks_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    tasks = db.fetch_all("""
        SELECT t.id, t.name, t.deadline, t.status, t.created_at, u.username 
        FROM tasks t 
        JOIN users u ON t.assignee_id = u.telegram_id 
        ORDER BY t.status, t.deadline
    """)
    
    if not tasks:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("📭 Нет задач в системе", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("📭 Нет задач")
        return
    
    for i, task in enumerate(tasks):
        status_emoji = "✅" if task[3] == 'completed' else "⏳" if task[3] == 'pending' else "❌"
        msg = f"📋 Задача #{task[0]}\n\n📝 {task[1]}\n👤 Исполнитель: {task[5]}\n📅 Создана: {task[4]}\n⏰ Дедлайн: {task[2]}\n{status_emoji} Статус: {task[3]}"
        
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("👀 Посмотреть отчет", callback_data=f"view_report_{task[0]}"))
        keyboard.add(types.InlineKeyboardButton("🗑 Удалить задачу", callback_data=f"delete_task_{task[0]}"))
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        
        if i == 0:
            try:
                await callback_query.message.edit_text(msg, reply_markup=keyboard)
            except MessageNotModified:
                await callback_query.answer("📋 Список задач")
        else:
            await bot.send_message(user_id, msg, reply_markup=keyboard)

# ----------------- Добавление задачи -----------------
@dp.callback_query_handler(lambda c: c.data == 'add_task')
async def add_task_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
        
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    employees = db.fetch_all("SELECT telegram_id, username FROM users WHERE telegram_id!=?", (BOSS_ID,))
    if not employees:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("❌ Нет подчинённых для назначения задачи.", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("❌ Нет подчинённых")
        return
    
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    for emp in employees:
        status, note, updated = get_user_status(emp[0])
        status_emoji = {
            'свободен': '🟢',
            'частично занят': '🟡', 
            'занят': '🔴'
        }.get(status, '⚪')
        
        schedule = get_user_schedule(emp[0])
        has_schedule = "📚" if schedule else ""
        
        button_text = f"{status_emoji} {has_schedule} {emp[1]}"
        if note:
            button_text += f" ({note})"
            
        keyboard.add(types.InlineKeyboardButton(button_text, callback_data=f"assignee_{emp[0]}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("👥 Выберите подчинённого (с учетом статуса занятости и расписания):", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("👥 Выберите подчинённого")

@dp.callback_query_handler(lambda c: c.data.startswith("assignee_"))
async def choose_assignee(callback_query: types.CallbackQuery, state: FSMContext):
    user_id = callback_query.from_user.id
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
        
    navigation_manager.add_to_navigation(user_id, 'add_task')
    
    assignee_id = int(callback_query.data.split("_")[1])
    await state.update_data(assignee_id=assignee_id)
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("📝 Введите название задачи:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📝 Введите название задачи")
    await TaskStates.waiting_for_task_name.set()

@dp.message_handler(state=TaskStates.waiting_for_task_name)
async def task_name_step(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    if not is_boss(user_id):
        await message.answer("❌ Эта функция только для босса!")
        await main_menu(message)
        return
        
    navigation_manager.add_to_navigation(user_id, f"assignee_{(await state.get_data()).get('assignee_id', 0)}")
    
    await state.update_data(task_name=message.text)
    
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton("🔴 Высокий", callback_data="priority_high"),
        types.InlineKeyboardButton("🟡 Средний", callback_data="priority_medium")
    )
    keyboard.add(
        types.InlineKeyboardButton("🟢 Низкий", callback_data="priority_low"),
        types.InlineKeyboardButton("🚨 Срочный", callback_data="priority_urgent")
    )
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    await message.answer("🎯 Выберите приоритет задачи:", reply_markup=keyboard)
    await TaskStates.waiting_for_priority.set()

@dp.callback_query_handler(lambda c: c.data.startswith("priority_"), state=TaskStates.waiting_for_priority)
async def priority_step(callback_query: types.CallbackQuery, state: FSMContext):
    priority = callback_query.data.split("_")[1]
    await state.update_data(priority=priority)
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("⏩ Пропустить", callback_data="skip_tags"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("🏷️ Введите теги для задачи (через запятую) или пропустите:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("🏷️ Введите теги")
    await TaskStates.waiting_for_tags.set()

@dp.callback_query_handler(lambda c: c.data == "skip_tags", state=TaskStates.waiting_for_tags)
async def skip_tags_cb(callback_query: types.CallbackQuery, state: FSMContext):
    await state.update_data(tags="")
    await year_selection(callback_query, state)

@dp.message_handler(state=TaskStates.waiting_for_tags)
async def tags_step(message: types.Message, state: FSMContext):
    await state.update_data(tags=message.text)
    await year_selection(message, state)

async def year_selection(message_or_query, state: FSMContext):
    if isinstance(message_or_query, types.CallbackQuery):
        user_id = message_or_query.from_user.id
        message = message_or_query.message
    else:
        user_id = message_or_query.from_user.id
        message = message_or_query
    
    valid_years = get_valid_years()
    
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    for year in valid_years:
        keyboard.add(types.InlineKeyboardButton(str(year), callback_data=f"year_{year}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    await message.answer("📅 Выберите год дедлайна:", reply_markup=keyboard)
    await TaskStates.waiting_for_year.set()

@dp.callback_query_handler(lambda c: c.data.startswith("year_"), state=TaskStates.waiting_for_year)
async def year_selected(callback_query: types.CallbackQuery, state: FSMContext):
    year = int(callback_query.data.split("_")[1])
    await state.update_data(year=year)
    
    data = await state.get_data()
    valid_months = get_valid_months(year)
    
    keyboard = types.InlineKeyboardMarkup(row_width=3)
    for month in valid_months:
        month_name = datetime.date(1900, month, 1).strftime('%B')
        keyboard.add(types.InlineKeyboardButton(month_name, callback_data=f"month_{month}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("📅 Выберите месяц дедлайна:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📅 Выберите месяц")
    await TaskStates.waiting_for_month.set()

@dp.callback_query_handler(lambda c: c.data.startswith("month_"), state=TaskStates.waiting_for_month)
async def month_selected(callback_query: types.CallbackQuery, state: FSMContext):
    month = int(callback_query.data.split("_")[1])
    await state.update_data(month=month)
    
    data = await state.get_data()
    year = data['year']
    valid_days = get_valid_days(year, month)
    
    keyboard = types.InlineKeyboardMarkup(row_width=7)
    days_buttons = []
    for day in valid_days:
        days_buttons.append(types.InlineKeyboardButton(str(day), callback_data=f"day_{day}"))
    
    for i in range(0, len(days_buttons), 7):
        keyboard.row(*days_buttons[i:i+7])
    
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("📅 Выберите день дедлайна:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📅 Выберите день")
    await TaskStates.waiting_for_day.set()

@dp.callback_query_handler(lambda c: c.data.startswith("day_"), state=TaskStates.waiting_for_day)
async def day_selected(callback_query: types.CallbackQuery, state: FSMContext):
    day = int(callback_query.data.split("_")[1])
    await state.update_data(day=day)
    
    keyboard = types.InlineKeyboardMarkup(row_width=4)
    for hour in range(0, 24):
        keyboard.add(types.InlineKeyboardButton(f"{hour:02d}:00", callback_data=f"hour_{hour}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("⏰ Выберите час дедлайна:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("⏰ Выберите час")
    await TaskStates.waiting_for_hour.set()

@dp.callback_query_handler(lambda c: c.data.startswith("hour_"), state=TaskStates.waiting_for_hour)
async def hour_selected(callback_query: types.CallbackQuery, state: FSMContext):
    hour = int(callback_query.data.split("_")[1])
    await state.update_data(hour=hour)
    
    keyboard = types.InlineKeyboardMarkup(row_width=4)
    for minute in [0, 15, 30, 45]:
        keyboard.add(types.InlineKeyboardButton(f"{minute:02d}", callback_data=f"minute_{minute}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("⏰ Выберите минуты дедлайна:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("⏰ Выберите минуты")
    await TaskStates.waiting_for_minute.set()

@dp.callback_query_handler(lambda c: c.data.startswith("minute_"), state=TaskStates.waiting_for_minute)
async def minute_selected(callback_query: types.CallbackQuery, state: FSMContext):
    minute = int(callback_query.data.split("_")[1])
    await state.update_data(minute=minute)
    
    data = await state.get_data()
    deadline_date = datetime.datetime(
        data['year'], data['month'], data['day'], 
        data['hour'], minute
    )
    
    await state.update_data(deadline=deadline_date.strftime("%Y-%m-%d %H:%M"))
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("📎 Добавить вложение", callback_data="add_attachment"))
    keyboard.add(types.InlineKeyboardButton("⏩ Пропустить", callback_data="no_attachment"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(
            f"📅 Дедлайн установлен: {deadline_date.strftime('%Y-%m-%d %H:%M')}\n\n"
            f"Хотите добавить вложение к задаче?",
            reply_markup=keyboard
        )
    except MessageNotModified:
        await callback_query.answer("📅 Дедлайн установлен")
    await TaskStates.waiting_for_attachment.set()

@dp.callback_query_handler(lambda c: c.data == "no_attachment", state=TaskStates.waiting_for_attachment)
async def no_attachment_cb(callback_query: types.CallbackQuery, state: FSMContext):
    await state.update_data(attachment_type=None, attachment_path=None)
    await save_task(callback_query, state)

@dp.callback_query_handler(lambda c: c.data == "add_attachment", state=TaskStates.waiting_for_attachment)
async def add_attachment_cb(callback_query: types.CallbackQuery, state: FSMContext):
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(
            "📎 Отправьте файл, фото или документ для прикрепления к задаче:",
            reply_markup=keyboard
        )
    except MessageNotModified:
        await callback_query.answer("📎 Отправьте вложение")

@dp.message_handler(content_types=types.ContentType.ANY, state=TaskStates.waiting_for_attachment)
async def process_attachment(message: types.Message, state: FSMContext):
    attachment_type = None
    attachment_path = None
    
    if message.photo:
        attachment_type = 'photo'
        attachment_path = message.photo[-1].file_id
    elif message.document:
        attachment_type = 'document'
        attachment_path = message.document.file_id
    
    if attachment_type:
        await state.update_data(
            attachment_type=attachment_type,
            attachment_path=attachment_path
        )
        await message.answer("✅ Вложение добавлено!")
    else:
        await state.update_data(attachment_type=None, attachment_path=None)
        await message.answer("❌ Неподдерживаемый тип файла. Вложение не добавлено.")
    
    await save_task(message, state)

async def save_task(message_or_query, state: FSMContext):
    if isinstance(message_or_query, types.CallbackQuery):
        user_id = message_or_query.from_user.id
        message = message_or_query.message
    else:
        user_id = message_or_query.from_user.id
        message = message_or_query
    
    data = await state.get_data()
    
    success = db.execute(
        """
        INSERT INTO tasks (
            name, creator_id, assignee_id, deadline, created_at, 
            attachment_type, attachment_path, priority, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data['task_name'],
            user_id,
            data['assignee_id'],
            data['deadline'],
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            data.get('attachment_type'),
            data.get('attachment_path'),
            data.get('priority', 'medium'),
            data.get('tags', '')
        )
    )
    
    if success:
        task_id = db.cursor.lastrowid
        
        try:
            assignee_username = db.fetch_one(
                "SELECT username FROM users WHERE telegram_id=?", 
                (data['assignee_id'],)
            )[0]
            
            priority_emoji = {
                'low': '🟢', 'medium': '🟡', 'high': '🔴', 'urgent': '🚨'
            }.get(data.get('priority', 'medium'), '🟡')
            
            await bot.send_message(
                data['assignee_id'],
                f"🎯 Новая задача!\n\n"
                f"📝 {data['task_name']}\n"
                f"⏰ Дедлайн: {data['deadline']}\n"
                f"{priority_emoji} Приоритет: {data.get('priority', 'medium')}\n"
                f"🏷️ Теги: {data.get('tags', 'нет')}\n\n"
                f"Задача доступна в меню 'Мои задачи'"
            )
        except Exception as e:
            logger.error(f"Ошибка уведомления исполнителя: {e}")
        
        await message.answer(f"✅ Задача '{data['task_name']}' успешно создана и назначена!")
    else:
        await message.answer("❌ Ошибка при создании задачи!")
    
    await state.finish()
    await main_menu(message)

# ----------------- Мои задачи (для подчиненных) -----------------
@dp.callback_query_handler(lambda c: c.data == 'my_tasks')
async def my_tasks_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для подчиненных!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    tasks = db.fetch_all("""
        SELECT id, name, deadline, status, created_at, priority
        FROM tasks 
        WHERE assignee_id=?
        ORDER BY 
            CASE status
                WHEN 'pending' THEN 1
                WHEN 'overdue' THEN 2
                WHEN 'failed' THEN 3
                WHEN 'completed' THEN 4
            END,
            deadline
    """, (user_id,))
    
    if not tasks:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="my_tasks"))
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("📭 У вас нет задач", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("📭 Нет задач")
        return
    
    await show_my_task(callback_query, tasks, 0)

async def show_my_task(callback_query: types.CallbackQuery, tasks, task_index):
    task = tasks[task_index]
    task_id, name, deadline, status, created_at, priority = task
    
    status_emoji = {
        'completed': '✅',
        'pending': '⏳', 
        'failed': '❌',
        'overdue': '🚨'
    }.get(status, '⏳')
    
    priority_emoji = {
        'low': '🟢',
        'medium': '🟡',
        'high': '🔴',
        'urgent': '🚨'
    }.get(priority, '🟡')
    
    now = datetime.datetime.now()
    deadline_dt = datetime.datetime.strptime(deadline, "%Y-%m-%d %H:%M")
    is_overdue = now > deadline_dt and status == 'pending'
    
    if is_overdue:
        status = 'overdue'
        status_emoji = '🚨'
        db.execute("UPDATE tasks SET status='overdue' WHERE id=?", (task_id,))
    
    msg = (
        f"📋 Задача #{task_id}\n\n"
        f"📝 {name}\n"
        f"📅 Создана: {created_at}\n"
        f"⏰ Дедлайн: {deadline}\n"
        f"{status_emoji} Статус: {status}\n"
        f"{priority_emoji} Приоритет: {priority}\n"
    )
    
    time_left = deadline_dt - now
    if time_left.total_seconds() > 0:
        days = time_left.days
        hours = time_left.seconds // 3600
        msg += f"⏱ Осталось: {days}д {hours}ч\n"
    
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    
    if status in ['pending', 'overdue']:
        keyboard.add(types.InlineKeyboardButton("📤 Сдать отчет", callback_data=f"submit_report_{task_id}"))
    
    nav_buttons = []
    if task_index > 0:
        nav_buttons.append(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"my_task_{task_index-1}"))
    if task_index < len(tasks) - 1:
        nav_buttons.append(types.InlineKeyboardButton("Вперед ➡️", callback_data=f"my_task_{task_index+1}"))
    
    if nav_buttons:
        keyboard.row(*nav_buttons)
    
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="my_tasks"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer(f"📋 Задача #{task_id}")

@dp.callback_query_handler(lambda c: c.data.startswith("my_task_"))
async def my_task_pagination(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    task_index = int(callback_query.data.split("_")[2])
    
    tasks = db.fetch_all("""
        SELECT id, name, deadline, status, created_at, priority
        FROM tasks 
        WHERE assignee_id=?
        ORDER BY 
            CASE status
                WHEN 'pending' THEN 1
                WHEN 'overdue' THEN 2
                WHEN 'failed' THEN 3
                WHEN 'completed' THEN 4
            END,
            deadline
    """, (user_id,))
    
    await show_my_task(callback_query, tasks, task_index)

# ----------------- Сдача отчета по задаче -----------------
@dp.callback_query_handler(lambda c: c.data.startswith("submit_report_"))
async def submit_report_cb(callback_query: types.CallbackQuery, state: FSMContext):
    user_id = callback_query.from_user.id
    task_id = int(callback_query.data.split("_")[2])
    
    task = db.fetch_one("SELECT id FROM tasks WHERE id=? AND assignee_id=?", (task_id, user_id))
    
    if not task:
        await callback_query.answer("❌ Задача не найдена!")
        return
    
    await state.update_data(report_task_id=task_id)
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data=f"my_task_0"))
    
    try:
        await callback_query.message.edit_text(
            "📤 Сдача отчета по задаче\n\n"
            "Отправьте текстовый отчет о выполнении задачи. "
            "Вы также можете прикрепить фото или документ:",
            reply_markup=keyboard
        )
    except MessageNotModified:
        await callback_query.answer("📤 Сдача отчета")
    await TaskStates.waiting_for_report.set()

@dp.message_handler(content_types=types.ContentType.ANY, state=TaskStates.waiting_for_report)
async def process_report(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    data = await state.get_data()
    task_id = data['report_task_id']
    
    report_text = message.text or message.caption or ""
    attachment_type = None
    attachment_path = None
    
    if message.photo:
        attachment_type = 'photo'
        attachment_path = message.photo[-1].file_id
    elif message.document:
        attachment_type = 'document'
        attachment_path = message.document.file_id
    
    success = db.execute("""
        UPDATE tasks 
        SET report=?, report_attachment_type=?, report_attachment_path=?, status='completed'
        WHERE id=?
    """, (report_text, attachment_type, attachment_path, task_id))
    
    if success:
        try:
            task_name = db.fetch_one("SELECT name FROM tasks WHERE id=?", (task_id,))[0]
            username = db.fetch_one("SELECT username FROM users WHERE telegram_id=?", (user_id,))[0]
            
            report_msg = f"📊 Отчет по задаче!\n\nЗадача: {task_name}\nИсполнитель: {username}\n\nОтчет: {report_text}"
            
            if attachment_type == 'photo':
                await bot.send_photo(BOSS_ID, attachment_path, caption=report_msg)
            elif attachment_type == 'document':
                await bot.send_document(BOSS_ID, attachment_path, caption=report_msg)
            else:
                await bot.send_message(BOSS_ID, report_msg)
                
        except Exception as e:
            logger.error(f"Ошибка уведомления босса: {e}")
        
        await message.answer("✅ Отчет успешно отправлен!")
    else:
        await message.answer("❌ Ошибка при отправке отчета!")
    
    await state.finish()
    await main_menu(message)

# ----------------- Просмотр отчета -----------------
@dp.callback_query_handler(lambda c: c.data.startswith("view_report_"))
async def view_report_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    navigation_manager.add_to_navigation(user_id, navigation_manager.get_previous_navigation(user_id))
    
    task_id = int(callback_query.data.split("_")[2])
    
    task = db.fetch_one("""
        SELECT t.name, t.report, t.report_attachment_type, t.report_attachment_path, 
               t.status, t.deadline, u1.username as creator, u2.username as assignee,
               t.priority, t.tags, t.created_at
        FROM tasks t
        JOIN users u1 ON t.creator_id = u1.telegram_id
        JOIN users u2 ON t.assignee_id = u2.telegram_id
        WHERE t.id=?
    """, (task_id,))
    
    if not task:
        await callback_query.answer("❌ Задача не найдена!")
        return
    
    status_emoji = "✅" if task[4] == 'completed' else "⏳" if task[4] == 'pending' else "❌"
    priority_emoji = {
        'low': '🟢',
        'medium': '🟡',
        'high': '🔴', 
        'urgent': '🚨'
    }.get(task[8], '🟡')
    
    msg = (
        f"📋 Задача: {task[0]}\n"
        f"👤 Создатель: {task[6]}\n"
        f"👤 Исполнитель: {task[7]}\n"
        f"📅 Создана: {task[10]}\n"
        f"⏰ Дедлайн: {task[5]}\n"
        f"{status_emoji} Статус: {task[4]}\n"
        f"{priority_emoji} Приоритет: {task[8]}\n"
    )
    
    if task[9]:
        msg += f"🏷️ Теги: {task[9]}\n"
    
    if task[1] or task[2]:
        msg += f"\n📊 ОТЧЕТ:\n{task[1] if task[1] else 'Без текстового отчета'}"
        
        if task[2] == 'photo':
            await bot.send_photo(callback_query.from_user.id, task[3], caption=msg)
        elif task[2] == 'document':
            await bot.send_document(callback_query.from_user.id, task[3], caption=msg)
        else:
            try:
                await callback_query.message.edit_text(msg)
            except MessageNotModified:
                await callback_query.answer("📊 Отчет по задаче")
    else:
        msg += "\n\n📭 Отчет еще не отправлен"
        try:
            await callback_query.message.edit_text(msg)
        except MessageNotModified:
            await callback_query.answer("📭 Отчет не отправлен")
    
    keyboard = types.InlineKeyboardMarkup()
    if not is_boss(user_id) or user_id == BOSS_ID:
        keyboard.add(types.InlineKeyboardButton("💬 Добавить комментарий", callback_data=f"comment_{task_id}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    await bot.send_message(callback_query.from_user.id, "Выберите действие:", reply_markup=keyboard)

# ----------------- Удаление задачи -----------------
@dp.callback_query_handler(lambda c: c.data.startswith("delete_task_"))
async def delete_task_cb(callback_query: types.CallbackQuery):
    task_id = int(callback_query.data.split("_")[2])
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        return
    
    success = db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    
    if success:
        await callback_query.answer("✅ Задача удалена!")
    else:
        await callback_query.answer("❌ Ошибка при удалении задачи!")
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("✅ Задача успешно удалена", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("✅ Задача удалена")

# ----------------- Подчинённые -----------------
@dp.callback_query_handler(lambda c: c.data == 'subordinates')
async def subordinates_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    employees = db.fetch_all("""
        SELECT 
            u.telegram_id,
            u.username,
            u.status,
            u.status_note,
            COUNT(t.id) as total_tasks,
            SUM(CASE WHEN t.status='completed' THEN 1 ELSE 0 END) as completed,
            SUM(CASE WHEN t.status='failed' THEN 1 ELSE 0 END) as failed,
            SUM(CASE WHEN t.status='pending' THEN 1 ELSE 0 END) as pending,
            SUM(CASE WHEN t.status='overdue' THEN 1 ELSE 0 END) as overdue,
            COALESCE(SUM(p.amount), 0) as total_penalties
        FROM users u
        LEFT JOIN tasks t ON u.telegram_id = t.assignee_id
        LEFT JOIN penalties p ON u.telegram_id = p.user_id
        WHERE u.telegram_id != ?
        GROUP BY u.telegram_id, u.username, u.status, u.status_note
        ORDER BY 
            CASE u.status
                WHEN 'занят' THEN 1
                WHEN 'частично занят' THEN 2
                WHEN 'свободен' THEN 3
                ELSE 4
            END,
            total_tasks DESC
    """, (BOSS_ID,))
    
    if not employees:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("👥 Нет подчинённых", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("👥 Нет подчинённых")
        return
    
    msg = "👥 Отчет по сотрудникам:\n\n"
    
    for emp in employees:
        user_id, username, status, status_note, total_tasks, completed, failed, pending, overdue, total_penalties = emp
        
        status_emoji = {
            'свободен': '🟢',
            'частично занят': '🟡', 
            'занят': '🔴'
        }.get(status, '⚪')
        
        completion_rate = (completed / total_tasks * 100) if total_tasks > 0 else 0
        
        msg += f"{status_emoji} {username} [{status}]"
        if status_note:
            msg += f" - {status_note}"
        msg += f"\n"
        msg += f"   📊 Всего задач: {total_tasks}\n"
        msg += f"   ✅ Выполнено: {completed}\n"
        msg += f"   ❌ Не выполнено: {failed}\n"
        msg += f"   ⏳ В работе: {pending}\n"
        msg += f"   🚨 Просрочено: {overdue}\n"
        msg += f"   📈 Процент выполнения: {completion_rate:.1f}%\n"
        msg += f"   💰 Штрафы: {total_penalties} руб.\n\n"
    
    employees_without_tasks = db.fetch_all("""
        SELECT u.username, u.status, u.status_note
        FROM users u
        LEFT JOIN tasks t ON u.telegram_id = t.assignee_id
        WHERE u.telegram_id != ? AND t.id IS NULL
    """, (BOSS_ID,))
    
    if employees_without_tasks:
        msg += "🚫 Сотрудники без задач:\n"
        for emp in employees_without_tasks:
            status_emoji = {
                'свободен': '🟢',
                'частично занят': '🟡', 
                'занят': '🔴'
            }.get(emp[1], '⚪')
            msg += f"{status_emoji} {emp[0]} [{emp[1]}]"
            if emp[2]:
                msg += f" - {emp[2]}"
            msg += "\n"
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🎓 Управление статусами", callback_data="employee_statuses"))
    keyboard.add(types.InlineKeyboardButton("📚 Расписания", callback_data="employee_schedules"))
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="subordinates"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("✅ Отчет актуален")

# ----------------- Статистика -----------------
@dp.callback_query_handler(lambda c: c.data == 'stats')
async def stats_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    total = db.fetch_one("SELECT COUNT(*) FROM tasks")[0]
    completed = db.fetch_one("SELECT COUNT(*) FROM tasks WHERE status='completed'")[0]
    pending = db.fetch_one("SELECT COUNT(*) FROM tasks WHERE status='pending'")[0]
    failed = db.fetch_one("SELECT COUNT(*) FROM tasks WHERE status='failed'")[0]
    overdue = db.fetch_one("SELECT COUNT(*) FROM tasks WHERE status='overdue'")[0]
    
    priority_stats = db.fetch_all("SELECT priority, COUNT(*) FROM tasks GROUP BY priority")
    employee_stats = db.fetch_all("""
        SELECT u.username, 
               COUNT(t.id) as total,
               SUM(CASE WHEN t.status='completed' THEN 1 ELSE 0 END) as completed
        FROM users u
        LEFT JOIN tasks t ON u.telegram_id = t.assignee_id
        WHERE u.telegram_id != ?
        GROUP BY u.telegram_id, u.username
    """, (BOSS_ID,))
    
    completion_rate = (completed / total * 100) if total > 0 else 0
    
    msg = f"📊 Общая статистика:\n\n"
    msg += f"📋 Всего задач: {total}\n"
    msg += f"✅ Выполнено: {completed}\n"
    msg += f"⏳ В процессе: {pending}\n"
    msg += f"❌ Не выполнено: {failed}\n"
    msg += f"🚨 Просрочено: {overdue}\n"
    msg += f"📈 Процент выполнения: {completion_rate:.1f}%\n\n"
    
    msg += "🎯 По приоритетам:\n"
    for priority, count in priority_stats:
        priority_name = {
            'low': '🟢 Низкий',
            'medium': '🟡 Средний', 
            'high': '🔴 Высокий',
            'urgent': '🚨 Срочный'
        }.get(priority, priority)
        msg += f"{priority_name}: {count}\n"
    
    msg += "\n👥 По сотрудникам:\n"
    for emp in employee_stats:
        rate = (emp[2] / emp[1] * 100) if emp[1] > 0 else 0
        msg += f"👤 {emp[0]}: {emp[2]}/{emp[1]} ({rate:.1f}%)\n"
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="stats"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("✅ Статистика актуальна")

# ----------------- Штрафы меню -----------------
@dp.callback_query_handler(lambda c: c.data == 'penalties_menu')
async def penalties_menu_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("💰 Назначить штраф", callback_data="assign_penalty"))
    keyboard.add(types.InlineKeyboardButton("📊 Общая статистика штрафов", callback_data="penalties_stats"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text("💰 Управление штрафами:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("💰 Управление штрафами")

@dp.callback_query_handler(lambda c: c.data == 'assign_penalty')
async def assign_penalty_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
    
    employees = db.fetch_all("SELECT telegram_id, username FROM users WHERE telegram_id!=?", (BOSS_ID,))
    
    if not employees:
        try:
            await callback_query.message.edit_text("❌ Нет подчинённых для назначения штрафа.")
        except MessageNotModified:
            await callback_query.answer("❌ Нет подчинённых")
        return
    
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    for emp in employees:
        keyboard.add(types.InlineKeyboardButton(f"👤 {emp[1]}", callback_data=f"penalty_user_{emp[0]}"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="penalties_menu"))
    
    try:
        await callback_query.message.edit_text("👥 Выберите сотрудника для штрафа:", reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("👥 Выберите сотрудника")

@dp.callback_query_handler(lambda c: c.data.startswith("penalty_user_"))
async def penalty_user_selected(callback_query: types.CallbackQuery, state: FSMContext):
    user_id = int(callback_query.data.split("_")[2])
    await state.update_data(penalty_user_id=user_id)
    
    tasks = db.fetch_all("SELECT id, name FROM tasks WHERE assignee_id=?", (user_id,))
    
    keyboard = types.InlineKeyboardMarkup()
    for task in tasks:
        keyboard.add(types.InlineKeyboardButton(f"📝 {task[1]}", callback_data=f"penalty_task_{task[0]}"))
    keyboard.add(types.InlineKeyboardButton("❌ Без привязки к задаче", callback_data="penalty_no_task"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="assign_penalty"))
    
    username = db.fetch_one("SELECT username FROM users WHERE telegram_id=?", (user_id,))[0]
    
    try:
        await callback_query.message.edit_text(
            f"Выберите задачу для штрафа сотруднику {username}:\n"
            f"(или укажите общий штраф)",
            reply_markup=keyboard
        )
    except MessageNotModified:
        await callback_query.answer(f"Сотрудник: {username}")

@dp.callback_query_handler(lambda c: c.data.startswith("penalty_task_"))
async def penalty_task_selected(callback_query: types.CallbackQuery, state: FSMContext):
    task_id = int(callback_query.data.split("_")[2])
    await state.update_data(penalty_task_id=task_id)
    
    try:
        await callback_query.message.edit_text("💰 Введите сумму штрафа (в рублях):")
    except MessageNotModified:
        await callback_query.answer("💰 Введите сумму штрафа")
    await TaskStates.waiting_for_penalty_amount.set()

@dp.callback_query_handler(lambda c: c.data == "penalty_no_task")
async def penalty_no_task_cb(callback_query: types.CallbackQuery, state: FSMContext):
    await state.update_data(penalty_task_id=None)
    
    try:
        await callback_query.message.edit_text("💰 Введите сумму штрафа (в рублях):")
    except MessageNotModified:
        await callback_query.answer("💰 Введите сумму штрафа")
    await TaskStates.waiting_for_penalty_amount.set()

@dp.message_handler(state=TaskStates.waiting_for_penalty_amount)
async def penalty_amount_step(message: types.Message, state: FSMContext):
    try:
        amount = int(message.text)
        if amount <= 0:
            await message.answer("❌ Сумма штрафа должна быть положительным числом. Введите сумму еще раз:")
            return
        
        await state.update_data(penalty_amount=amount)
        
        await message.answer("📝 Введите причину штрафа:")
        await TaskStates.waiting_for_penalty.set()
        
    except ValueError:
        await message.answer("❌ Пожалуйста, введите корректную сумму (число). Введите сумму еще раз:")

@dp.message_handler(state=TaskStates.waiting_for_penalty)
async def save_penalty(message: types.Message, state: FSMContext):
    data = await state.get_data()
    user_id = data['penalty_user_id']
    task_id = data.get('penalty_task_id')
    amount = data['penalty_amount']
    reason = message.text
    
    success = db.execute(
        "INSERT INTO penalties (user_id, task_id, amount, reason, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, task_id, amount, reason, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    )
    
    if success:
        try:
            task_info = ""
            if task_id:
                task_name = db.fetch_one("SELECT name FROM tasks WHERE id=?", (task_id,))[0]
                task_info = f"по задаче '{task_name}'"
            
            await bot.send_message(
                user_id,
                f"🚨 Вам назначен штраф!\n\n"
                f"💰 Размер: {amount} руб.\n"
                f"📝 Причина: {reason}\n"
                f"{task_info}\n"
                f"🕐 Дата: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}"
            )
        except Exception as e:
            logger.error(f"Ошибка уведомления о штрафе: {e}")
        
        username = db.fetch_one("SELECT username FROM users WHERE telegram_id=?", (user_id,))[0]
        await message.answer(f"✅ Штраф {amount} руб. назначен сотруднику {username}")
    else:
        await message.answer("❌ Ошибка при назначении штрафа!")
    
    await state.finish()
    await main_menu(message)

@dp.callback_query_handler(lambda c: c.data == 'penalties_stats')
async def penalties_stats_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
    
    penalties_stats = db.fetch_all("""
        SELECT 
            u.username,
            COUNT(p.id) as penalty_count,
            SUM(p.amount) as total_amount,
            MAX(p.created_at) as last_penalty
        FROM users u
        LEFT JOIN penalties p ON u.telegram_id = p.user_id
        WHERE u.telegram_id != ?
        GROUP BY u.telegram_id, u.username
        HAVING penalty_count > 0
        ORDER BY total_amount DESC
    """, (BOSS_ID,))
    
    if not penalties_stats:
        msg = "💰 Штрафов пока нет"
    else:
        msg = "💰 Статистика штрафов:\n\n"
        total_company = 0
        
        for stat in penalties_stats:
            msg += f"👤 {stat[0]}:\n"
            msg += f"   📊 Количество: {stat[1]}\n"
            msg += f"   💰 Сумма: {stat[2]} руб.\n"
            msg += f"   🕐 Последний: {stat[3]}\n\n"
            total_company += stat[2]
        
        msg += f"📈 Общая сумма по компании: {total_company} руб."
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="penalties_menu"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("💰 Статистика штрафов")

# ----------------- Отчеты каждые 10 дней для босса -----------------
@dp.callback_query_handler(lambda c: c.data == 'periodic_reports_boss')
async def periodic_reports_boss_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if not is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для босса!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    current_period = get_current_period_date()
    
    reports = db.fetch_all("""
        SELECT pr.report_date, u.username, pr.status, pr.submitted_at, pr.report_text
        FROM periodic_reports pr
        JOIN users u ON pr.user_id = u.telegram_id
        WHERE pr.report_date = ?
        ORDER BY pr.submitted_at DESC
    """, (current_period,))
    
    submitted_count = 0
    if not reports:
        msg = f"📊 Отчеты за текущий период ({current_period}) отсутствуют"
    else:
        msg = f"📊 Отчеты за период {current_period}:\n\n"
        
        for report in reports:
            if report[2] == 'submitted':
                submitted_count += 1
            status_emoji = "✅" if report[2] == 'submitted' else "⏳"
            submitted = report[3] if report[3] else "Не сдан"
            preview = report[4][:50] + "..." if report[4] and len(report[4]) > 50 else report[4] or "Без текста"
            
            msg += f"{status_emoji} {report[1]}\n"
            msg += f"   📝 {preview}\n"
            msg += f"   🕐 {submitted}\n\n"
    
    total_employees = db.fetch_one("SELECT COUNT(*) FROM users WHERE telegram_id != ?", (BOSS_ID,))[0]
    pending_count = total_employees - submitted_count
    
    msg += f"📈 Статистика за текущий период:\n"
    msg += f"   ✅ Сдано: {submitted_count}/{total_employees}\n"
    msg += f"   ⏳ Ожидается: {pending_count}\n"
    msg += f"   📅 Следующий период: {get_next_period_date()}\n"
    
    if pending_count > 0:
        msg += f"\n🚨 Сотрудники не сдавшие отчет:\n"
        missing_reports = db.fetch_all("""
            SELECT u.username 
            FROM users u 
            WHERE u.telegram_id != ? 
            AND u.telegram_id NOT IN (
                SELECT pr.user_id 
                FROM periodic_reports pr 
                WHERE pr.report_date = ? AND pr.status = 'submitted'
            )
        """, (BOSS_ID, current_period))
        
        for employee in missing_reports:
            msg += f"• {employee[0]}\n"
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="periodic_reports_boss"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📊 Отчеты за период")

# ----------------- Мои отчеты по задачам -----------------
@dp.callback_query_handler(lambda c: c.data == 'my_reports')
async def my_reports_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для подчиненных!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    reports = db.fetch_all("""
        SELECT id, name, report, report_attachment_type, status, deadline
        FROM tasks 
        WHERE assignee_id=? AND (report IS NOT NULL OR report_attachment_type IS NOT NULL)
        ORDER BY deadline DESC
    """, (user_id,))
    
    if not reports:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("📭 У вас нет отправленных отчетов по задачам", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("📭 Нет отчетов")
        return
    
    msg = "📊 Мои отчеты по задачам:\n\n"
    
    for report in reports:
        task_id, name, report_text, attachment_type, status, deadline = report
        
        status_emoji = "✅" if status == 'completed' else "⏳"
        has_attachment = "📎" if attachment_type else ""
        
        preview = report_text[:100] + "..." if report_text and len(report_text) > 100 else report_text or "Без текста"
        
        msg += f"{status_emoji} {has_attachment} Задача: {name}\n"
        msg += f"   📝 {preview}\n"
        msg += f"   ⏰ Срок: {deadline}\n\n"
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="my_reports"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("📊 Мои отчеты")

# ----------------- Мои штрафы -----------------
@dp.callback_query_handler(lambda c: c.data == 'my_penalties')
async def my_penalties_cb(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    
    if is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для подчиненных!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    penalties = db.fetch_all("""
        SELECT p.amount, p.reason, p.created_at, t.name
        FROM penalties p
        LEFT JOIN tasks t ON p.task_id = t.id
        WHERE p.user_id=?
        ORDER BY p.created_at DESC
    """, (user_id,))
    
    if not penalties:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text("💰 У вас нет штрафов", reply_markup=keyboard)
        except MessageNotModified:
            await callback_query.answer("💰 Нет штрафов")
        return
    
    total_penalties = sum(p[0] for p in penalties)
    
    msg = f"💰 Мои штрафы (всего: {total_penalties} руб.):\n\n"
    
    for i, penalty in enumerate(penalties, 1):
        amount, reason, created_at, task_name = penalty
        task_info = f"по задаче '{task_name}'" if task_name else "общий штраф"
        
        msg += f"{i}. 🚨 {amount} руб.\n"
        msg += f"   📝 {reason}\n"
        msg += f"   📋 {task_info}\n"
        msg += f"   🕐 {created_at}\n\n"
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="my_penalties"))
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    try:
        await callback_query.message.edit_text(msg, reply_markup=keyboard)
    except MessageNotModified:
        await callback_query.answer("💰 Мои штрафы")

# ----------------- Отчет за 10 дней -----------------
@dp.callback_query_handler(lambda c: c.data == 'periodic_report')
async def periodic_report_cb(callback_query: types.CallbackQuery, state: FSMContext):
    user_id = callback_query.from_user.id
    
    if is_boss(user_id):
        await callback_query.answer("❌ Эта функция только для подчиненных!")
        await main_menu(callback_query)
        return
    
    navigation_manager.add_to_navigation(user_id, 'main_menu')
    
    current_period = get_current_period_date()
    
    existing_report = db.fetch_one("""
        SELECT id FROM periodic_reports 
        WHERE user_id=? AND report_date=?
    """, (user_id, current_period))
    
    if existing_report:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text(
                f"📊 Вы уже отправили отчет за текущий период ({current_period}).",
                reply_markup=keyboard
            )
        except MessageNotModified:
            await callback_query.answer("📊 Отчет уже отправлен")
        return
    
    now = datetime.datetime.now()
    if now.hour >= 11:
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
        try:
            await callback_query.message.edit_text(
                f"❌ Время отправки отчетов истекло!\n\n"
                f"Отчеты принимаются только до 11:00 утра.\n"
                f"Текущее время: {now.strftime('%H:%M')}\n\n"
                f"Ожидайте уведомление о штрафе.",
                reply_markup=keyboard
            )
        except MessageNotModified:
            await callback_query.answer("❌ Время истекло")
        return
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton("🔙 Назад", callback_data="back"))
    
    next_period = get_next_period_date()
    try:
        await callback_query.message.edit_text(
            f"📊 Отчет за период {current_period}\n"
            f"Следующий период: {next_period}\n\n"
            "Напишите ваш отчет о проделанной работе за последние 10 дней. "
            "Вы также можете прикрепить фото или документ:",
            reply_markup=keyboard
        )
    except MessageNotModified:
        await callback_query.answer("📊 Отчет за 10 дней")
    await TaskStates.waiting_for_periodic_report.set()

@dp.message_handler(content_types=types.ContentType.ANY, state=TaskStates.waiting_for_periodic_report)
async def process_periodic_report(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    
    now = datetime.datetime.now()
    if now.hour >= 11:
        await message.answer("❌ Время отправки отчетов истекло! Отчет не принят.")
        await state.finish()
        await main_menu(message)
        return
    
    report_text = message.text or message.caption or ""
    attachment_type = None
    attachment_path = None
    
    if message.photo:
        attachment_type = 'photo'
        attachment_path = message.photo[-1].file_id
    elif message.document:
        attachment_type = 'document'
        attachment_path = message.document.file_id
    
    current_period = get_current_period_date()
    
    success = db.execute("""
        INSERT INTO periodic_reports 
        (user_id, report_date, report_text, report_attachment_type, report_attachment_path, status, submitted_at, period_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id, 
        current_period, 
        report_text, 
        attachment_type, 
        attachment_path, 
        'submitted',
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        '10_days'
    ))
    
    if success:
        try:
            username = db.fetch_one("SELECT username FROM users WHERE telegram_id=?", (user_id,))[0]
            
            report_msg = f"📊 Отчет за 10 дней!\n\nСотрудник: {username}\nПериод: {current_period}\n\nОтчет: {report_text}"
            
            if attachment_type == 'photo':
                await bot.send_photo(BOSS_ID, attachment_path, caption=report_msg)
            elif attachment_type == 'document':
                await bot.send_document(BOSS_ID, attachment_path, caption=report_msg)
            else:
                await bot.send_message(BOSS_ID, report_msg)
                
        except Exception as e:
            logger.error(f"Ошибка уведомления босса: {e}")
        
        await message.answer("✅ Отчет за 10 дней успешно отправлен!")
    else:
        await message.answer("❌ Ошибка при отправке отчета!")
    
    await state.finish()
    await main_menu(message)

# ----------------- Фоновые задачи -----------------
async def check_periodic_reports():
    """Проверка отчетов каждые 10 дней"""
    while True:
        try:
            now = datetime.datetime.now()
            
            if now.day in [1, 11, 21] and now.hour == 11 and now.minute == 0:
                await process_missing_reports()
            
            await asyncio.sleep(60)
        except Exception as e:
            logger.error(f"Error in periodic reports check: {e}")
            await asyncio.sleep(300)

async def process_missing_reports():
    """Обработка пропущенных отчетов"""
    current_period = get_current_period_date()
    
    missing_reports = db.fetch_all("""
        SELECT u.telegram_id, u.username
        FROM users u
        WHERE u.telegram_id != ? 
        AND u.telegram_id NOT IN (
            SELECT pr.user_id 
            FROM periodic_reports pr 
            WHERE pr.report_date = ? AND pr.status = 'submitted'
        )
    """, (BOSS_ID, current_period))
    
    for user_id, username in missing_reports:
        try:
            penalty_amount = 1000
            reason = f"Пропуск отчета за период {current_period}"
            
            success = db.execute("""
                INSERT INTO penalties (user_id, task_id, amount, reason, created_at)
                VALUES (?, NULL, ?, ?, ?)
            """, (user_id, penalty_amount, reason, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
            
            if success:
                await bot.send_message(
                    user_id,
                    f"🚨 Вам назначен штраф!\n\n"
                    f"💰 Размер: {penalty_amount} руб.\n"
                    f"📝 Причина: {reason}\n"
                    f"🕐 Дата: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}"
                )
                
                await bot.send_message(
                    BOSS_ID,
                    f"🚨 Сотрудник {username} не сдал отчет за период {current_period}\n"
                    f"💰 Назначен штраф: {penalty_amount} руб."
                )
                
                logger.info(f"Штраф назначен сотруднику {username} за пропуск отчета")
            
        except Exception as e:
            logger.error(f"Ошибка при назначении штрафа сотруднику {username}: {e}")

async def check_deadline_notifications():
    """Проверка дедлайнов"""
    while True:
        try:
            now = datetime.datetime.now()
            
            one_hour_later = now + datetime.timedelta(hours=1)
            one_hour_tasks = db.fetch_all("""
                SELECT t.id, t.name, u.telegram_id, t.deadline 
                FROM tasks t 
                JOIN users u ON t.assignee_id = u.telegram_id 
                WHERE t.status='pending' AND t.deadline BETWEEN ? AND ?
                AND NOT EXISTS (
                    SELECT 1 FROM deadline_notifications 
                    WHERE task_id = t.id AND notification_type = '1_hour'
                )
            """, (now.strftime("%Y-%m-%d %H:%M"), one_hour_later.strftime("%Y-%m-%d %H:%M")))
            
            for task in one_hour_tasks:
                try:
                    await bot.send_message(
                        task[2],
                        f"⏰ Напоминание!\n\n"
                        f"Задача '{task[1]}' должна быть выполнена через час!\n"
                        f"Дедлайн: {task[3]}"
                    )
                    db.execute("""
                        INSERT INTO deadline_notifications (task_id, user_id, notification_type, sent_at)
                        VALUES (?, ?, ?, ?)
                    """, (task[0], task[2], '1_hour', now.strftime("%Y-%m-%d %H:%M")))
                except Exception as e:
                    logger.error(f"Ошибка отправки уведомления за 1 час: {e}")
            
            fifteen_min_later = now + datetime.timedelta(minutes=15)
            fifteen_min_tasks = db.fetch_all("""
                SELECT t.id, t.name, u.telegram_id, t.deadline 
                FROM tasks t 
                JOIN users u ON t.assignee_id = u.telegram_id 
                WHERE t.status='pending' AND t.deadline BETWEEN ? AND ?
                AND NOT EXISTS (
                    SELECT 1 FROM deadline_notifications 
                    WHERE task_id = t.id AND notification_type = '15_min'
                )
            """, (now.strftime("%Y-%m-%d %H:%M"), fifteen_min_later.strftime("%Y-%m-%d %H:%M")))
            
            for task in fifteen_min_tasks:
                try:
                    await bot.send_message(
                        task[2],
                        f"🚨 СРОЧНОЕ НАПОМИНАНИЕ!\n\n"
                        f"Задача '{task[1]}' должна быть выполнена через 15 минут!\n"
                        f"Дедлайн: {task[3]}"
                    )
                    db.execute("""
                        INSERT INTO deadline_notifications (task_id, user_id, notification_type, sent_at)
                        VALUES (?, ?, ?, ?)
                    """, (task[0], task[2], '15_min', now.strftime("%Y-%m-%d %H:%M")))
                except Exception as e:
                    logger.error(f"Ошибка отправки уведомления за 15 минут: {e}")
            
            if now.hour == 9 and now.minute == 0:
                await send_daily_reminders()
            
            await asyncio.sleep(60)
        except Exception as e:
            logger.error(f"Error in deadline notifications: {e}")
            await asyncio.sleep(300)

async def send_daily_reminders():
    """Ежедневные напоминания"""
    users_with_pending = db.fetch_all("""
        SELECT u.telegram_id, u.username, COUNT(t.id) as pending_count
        FROM users u
        LEFT JOIN tasks t ON u.telegram_id = t.assignee_id AND t.status='pending'
        WHERE u.telegram_id != ?
        GROUP BY u.telegram_id, u.username
        HAVING pending_count > 0
    """, (BOSS_ID,))
    
    for user in users_with_pending:
        try:
            tasks = db.fetch_all("""
                SELECT name, deadline 
                FROM tasks 
                WHERE assignee_id=? AND status='pending' 
                ORDER BY deadline
                LIMIT 5
            """, (user[0],))
            
            message = f"📋 Ежедневное напоминание!\n\nУ вас {user[2]} невыполненных задач:\n\n"
            for task in tasks:
                message += f"• {task[0]} (до {task[1]})\n"
            
            if user[2] > 5:
                message += f"\n... и еще {user[2] - 5} задач"
            
            await bot.send_message(user[0], message)
        except Exception as e:
            logger.error(f"Ошибка отправки ежедневного напоминания: {e}")

# ----------------- Запуск фоновых задач -----------------
async def on_startup(dp):
    asyncio.create_task(check_deadline_notifications())
    asyncio.create_task(check_periodic_reports())
    logger.info("Bot started with background tasks")

# ----------------- Запуск -----------------
if __name__ == "__main__":
    try:
        executor.start_polling(dp, skip_updates=True, on_startup=on_startup)
    except Exception as e:
        logger.error(f"Failed to start bot: {e}")
    finally:
        db.close()