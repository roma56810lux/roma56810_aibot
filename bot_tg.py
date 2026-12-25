import hashlib
import os
import re
import threading

from flask import Flask
import requests
import telebot
from telebot import types as tg_types

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOTS_FILE = os.path.join(BASE_DIR, "bots.txt")

DEFAULT_PROFILES = [
    ("#ask", "Обычный Groq", "Ты полезный, точный и лаконичный ассистент."),
    (
        "#tr",
        "Переводчик",
        "Ты профессиональный переводчик. Если текст на русском — переведи на английский, если на другом языке — на русский. Сохраняй смысл и стиль, без лишних комментариев.",
    ),
    (
        "#fix",
        "Редактор",
        "Ты строгий редактор текста. Исправь орфографию, пунктуацию и стилистические ошибки, сохранив авторский смысл.",
    ),
    (
        "#code",
        "Программист",
        "Ты опытный программист. Пиши чистый, рабочий код и давай краткие технические пояснения.",
    ),
]

bot = telebot.TeleBot(BOT_TOKEN, parse_mode=None)
app = Flask(__name__)

user_states: dict[int, dict] = {}
last_panel_ids: dict[int, str] = {}
state_lock = threading.Lock()


def normalize_tag(raw_tag: str) -> str:
    tag = raw_tag.strip().lower()
    if not tag:
        return ""
    if not tag.startswith("#"):
        tag = "#" + tag
    tag = "#" + re.sub(r"[^a-z0-9_а-яё-]", "", tag[1:])
    return tag if len(tag) > 1 else ""


def sanitize_title(raw_title: str) -> str:
    title = raw_title.strip()
    title = re.sub(r'[\\/:*?"<>|]+', " ", title)
    title = re.sub(r"\s+", " ", title).strip()
    return title or "Профиль"


def find_profile_file(tag: str) -> tuple[str | None, str]:
    clean_tag = normalize_tag(tag)
    if not clean_tag:
        return None, ""
    prefix = clean_tag[1:] + "_"
    try:
        entries = sorted(os.listdir(BASE_DIR))
    except OSError:
        return None, clean_tag[1:]

    for name in entries:
        full_path = os.path.join(BASE_DIR, name)
        if os.path.isfile(full_path) and name.startswith(prefix) and name.endswith(".txt"):
            title = name[len(prefix) : -4]
            return full_path, title
    return None, clean_tag[1:]


def read_bots_list() -> list[str]:
    if not os.path.exists(BOTS_FILE):
        return []
    tags: list[str] = []
    with open(BOTS_FILE, "r", encoding="utf-8") as f:
        for line in f:
            tag = normalize_tag(line)
            if tag and tag not in tags:
                tags.append(tag)
    return tags


def write_bots_list(tags: list[str]) -> None:
    cleaned: list[str] = []
    for t in tags:
        norm = normalize_tag(t)
        if norm and norm not in cleaned:
            cleaned.append(norm)
    with open(BOTS_FILE, "w", encoding="utf-8") as f:
        if cleaned:
            f.write("\n".join(cleaned) + "\n")
        else:
            f.write("")


def save_profile(tag: str, title: str, instruction: str) -> str:
    clean_tag = normalize_tag(tag)
    clean_title = sanitize_title(title)

    old_path, _ = find_profile_file(clean_tag)
    new_filename = f"{clean_tag[1:]}_{clean_title}.txt"
    new_path = os.path.join(BASE_DIR, new_filename)

    if old_path and os.path.abspath(old_path) != os.path.abspath(new_path) and os.path.exists(old_path):
        os.remove(old_path)

    with open(new_path, "w", encoding="utf-8") as f:
        f.write(instruction.strip())

    tags = read_bots_list()
    if clean_tag not in tags:
        tags.append(clean_tag)
    write_bots_list(tags)
    return new_filename


def ensure_default_profiles() -> None:
    if os.path.exists(BOTS_FILE):
        return
    tags = []
    for tag, title, instruction in DEFAULT_PROFILES:
        save_profile(tag, title, instruction)
        tags.append(tag)
    write_bots_list(tags)


def load_profiles() -> list[dict]:
    ensure_default_profiles()
    tags = read_bots_list()
    profiles: list[dict] = []
    for tag in tags:
        file_path, title = find_profile_file(tag)
        instruction = ""
        filename = ""
        if file_path and os.path.exists(file_path):
            filename = os.path.basename(file_path)
            with open(file_path, "r", encoding="utf-8") as f:
                instruction = f.read().strip()
        else:
            filename = f"{tag[1:]}_{title}.txt"
        profiles.append(
            {
                "tag": tag,
                "title": title or tag[1:],
                "filename": filename,
                "path": file_path,
                "instruction": instruction,
            }
        )
    return profiles


def get_bot_username() -> str:
    try:
        me = bot.get_me()
        if me and me.username:
            return me.username
    except Exception:
        pass
    return ""


def build_panel_keyboard() -> tg_types.InlineKeyboardMarkup:
    profiles = load_profiles()
    markup = tg_types.InlineKeyboardMarkup(row_width=2)

    profile_buttons = [
        tg_types.InlineKeyboardButton(
            text=p["title"],
            switch_inline_query_current_chat=f"{p['tag']} ",
        )
        for p in profiles
    ]
    for i in range(0, len(profile_buttons), 2):
        row = profile_buttons[i : i + 2]
        markup.row(*row)

    username = get_bot_username()
    if username:
        markup.row(
            tg_types.InlineKeyboardButton(
                text="Создать / изменить",
                url=f"https://t.me/{username}?start=create",
            ),
            tg_types.InlineKeyboardButton(
                text="Удалить",
                url=f"https://t.me/{username}?start=delete",
            ),
        )
    return markup


def parse_inline_query(query: str) -> tuple[str, str]:
    text = (query or "").strip()
    if not text:
        return "#ask", ""
    parts = text.split(None, 1)
    first = parts[0].lower()
    if first.startswith("#"):
        tag = normalize_tag(first)
        prompt = parts[1].strip() if len(parts) > 1 else ""
        return tag or "#ask", prompt
    return "#ask", text


def ask_groq(system_instruction: str, prompt: str) -> str:
    if not GROQ_API_KEY:
        return "Не задан GROQ_API_KEY."

    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": prompt})

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": GROQ_MODEL,
        "messages": messages,
    }
    response = requests.post(GROQ_URL, headers=headers, json=payload, timeout=60)
    response.raise_for_status()
    data = response.json()

    choices = data.get("choices") or []
    if not choices:
        return "Пустой ответ от Groq."
    content = (choices[0].get("message") or {}).get("content") or ""
    text = content.strip()
    return text if text else "Пустой ответ от Groq."


def start_create_wizard(chat_id: int) -> None:
    with state_lock:
        user_states[chat_id] = {"step": 1}
    bot.send_message(
        chat_id,
        "Шаг 1 из 3: введите тег суб-бота (например, #sum или sum).\nДля отмены отправьте /cancel.",
    )


def send_delete_menu(chat_id: int) -> None:
    profiles = [p for p in load_profiles() if p["tag"] != "#ask"]
    if not profiles:
        bot.send_message(chat_id, "Нет суб-ботов для удаления (профиль #ask удалить нельзя).")
        return

    markup = tg_types.InlineKeyboardMarkup(row_width=1)
    for p in profiles:
        markup.add(
            tg_types.InlineKeyboardButton(
                text=f"Удалить {p['tag']} — {p['title']}",
                callback_data=f"del:{p['tag']}",
            )
        )
    bot.send_message(chat_id, "Выберите суб-бота для удаления:", reply_markup=markup)


def send_list(chat_id: int) -> None:
    profiles = load_profiles()
    if not profiles:
        bot.send_message(chat_id, "Список профилей пуст.")
        return

    lines = ["Активные профили:"]
    for p in profiles:
        instr_preview = p["instruction"] if p["instruction"] else "(пусто)"
        lines.append(
            f"\nТег: {p['tag']}\nНазвание: {p['title']}\nФайл: {p['filename']}\nИнструкция: {instr_preview}"
        )
    bot.send_message(chat_id, "\n".join(lines))


@bot.message_handler(commands=["start"])
def handle_start(message: tg_types.Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    arg = parts[1].strip().lower() if len(parts) > 1 else ""

    if arg == "create":
        start_create_wizard(message.chat.id)
        return
    if arg == "delete":
        send_delete_menu(message.chat.id)
        return

    bot.send_message(
        message.chat.id,
        "Бот готов к работе в Inline-режиме.\n\n"
        "Команды управления:\n"
        "/new — создать или изменить суб-бота (3 шага)\n"
        "/del — удалить суб-бота\n"
        "/list — список тегов, файлов и инструкций\n"
        "/cancel — отменить текущий диалог",
    )


@bot.message_handler(commands=["new"])
def handle_new(message: tg_types.Message) -> None:
    start_create_wizard(message.chat.id)


@bot.message_handler(commands=["del"])
def handle_del(message: tg_types.Message) -> None:
    send_delete_menu(message.chat.id)


@bot.message_handler(commands=["list"])
def handle_list(message: tg_types.Message) -> None:
    send_list(message.chat.id)


@bot.message_handler(commands=["cancel"])
def handle_cancel(message: tg_types.Message) -> None:
    with state_lock:
        existed = user_states.pop(message.chat.id, None) is not None
    if existed:
        bot.send_message(message.chat.id, "Создание профиля отменено.")
    else:
        bot.send_message(message.chat.id, "Нет активного диалога для отмены.")


@bot.message_handler(func=lambda m: True, content_types=["text"])
def handle_wizard_text(message: tg_types.Message) -> None:
    chat_id = message.chat.id
    text = (message.text or "").strip()

    with state_lock:
        state = user_states.get(chat_id)
        if not state:
            return
        step = state.get("step")

    if step == 1:
        tag = normalize_tag(text)
        if not tag:
            bot.send_message(chat_id, "Некорректный тег. Введите тег, например #sum:")
            return
        with state_lock:
            user_states[chat_id] = {"step": 2, "tag": tag}
        bot.send_message(chat_id, "Шаг 2 из 3: введите полное название суб-бота (например, Краткий пересказ):")
        return

    if step == 2:
        title = sanitize_title(text)
        with state_lock:
            state = user_states.get(chat_id)
            if not state:
                return
            state["step"] = 3
            state["title"] = title
        bot.send_message(chat_id, "Шаг 3 из 3: введите текст системной инструкции для модели:")
        return

    if step == 3:
        with state_lock:
            state = user_states.pop(chat_id, None)
        if not state:
            return
        tag = state["tag"]
        title = state["title"]
        filename = save_profile(tag, title, text)
        bot.send_message(
            chat_id,
            f"Профиль сохранен.\nТег: {tag}\nНазвание: {title}\nФайл: {filename}",
        )


@bot.callback_query_handler(func=lambda call: call.data and call.data.startswith("del:"))
def handle_delete_callback(call: tg_types.CallbackQuery) -> None:
    tag = normalize_tag(call.data.split(":", 1)[1])
    if not tag or tag == "#ask":
        bot.answer_callback_query(call.id, "Профиль #ask удалить нельзя.", show_alert=True)
        return

    tags = read_bots_list()
    if tag in tags:
        tags = [t for t in tags if t != tag]
        write_bots_list(tags)

    file_path, _ = find_profile_file(tag)
    if file_path and os.path.exists(file_path):
        os.remove(file_path)

    bot.answer_callback_query(call.id, f"Удалено: {tag}")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=f"Профиль {tag} удален.",
    )


@bot.chosen_inline_handler(func=lambda chosen: True)
def handle_chosen_inline(chosen: tg_types.ChosenInlineResult) -> None:
    user_id = chosen.from_user.id

    if chosen.result_id == "panel" and chosen.inline_message_id:
        with state_lock:
            last_panel_ids[user_id] = chosen.inline_message_id
        return

    with state_lock:
        panel_msg_id = last_panel_ids.pop(user_id, None)

    if panel_msg_id:
        try:
            bot.edit_message_text(
                text="✓ Выбрано",
                inline_message_id=panel_msg_id,
                reply_markup=None,
            )
        except Exception:
            pass


@bot.inline_handler(func=lambda query: True)
def handle_inline_query(inline_query: tg_types.InlineQuery) -> None:
    raw = (inline_query.query or "").strip()

    if raw == "" or raw.lower() in (".panel", "panel"):
        markup = build_panel_keyboard()
        result = tg_types.InlineQueryResultArticle(
            id="panel",
            title="Панель суб-ботов Groq",
            description="Выберите режим или перейдите в ЛС для управления",
            input_message_content=tg_types.InputTextMessageContent(
                message_text="Панель суб-ботов Groq. Выберите нужный профиль:"
            ),
            reply_markup=markup,
        )
        bot.answer_inline_query(inline_query.id, [result], cache_time=1, is_personal=True)
        return

    tag, prompt = parse_inline_query(raw)
    profiles = {p["tag"]: p for p in load_profiles()}
    profile = profiles.get(tag) or profiles.get("#ask")

    if not prompt:
        title = profile["title"] if profile else "Groq"
        active_tag = profile["tag"] if profile else "#ask"
        result = tg_types.InlineQueryResultArticle(
            id="hint",
            title=f"{active_tag} — {title}",
            description="Введите текст запроса после тега",
            input_message_content=tg_types.InputTextMessageContent(
                message_text=f"Введите запрос после тега {active_tag}."
            ),
        )
        bot.answer_inline_query(inline_query.id, [result], cache_time=1, is_personal=True)
        return

    instruction = profile["instruction"] if profile else ""
    active_tag = profile["tag"] if profile else "#ask"
    active_title = profile["title"] if profile else "Обычный Groq"

    try:
        answer = ask_groq(instruction, prompt)
    except Exception as exc:
        answer = f"Ошибка Groq: {exc}"

    formatted_text = f"{answer}\n\nВопрос: {prompt}\nОтвет сгенерирован groq/{GROQ_MODEL}. Могут быть ошибки"

    result_id = hashlib.md5(f"{active_tag}:{prompt}".encode("utf-8")).hexdigest()[:16]
    result = tg_types.InlineQueryResultArticle(
        id=result_id,
        title=f"{active_tag} ({active_title})",
        description=answer[:120],
        input_message_content=tg_types.InputTextMessageContent(
            message_text=formatted_text[:4000]
        ),
    )
    bot.answer_inline_query(inline_query.id, [result], cache_time=1, is_personal=True)


@app.route("/", methods=["GET"])
def healthcheck():
    return "OK", 200


def run_polling() -> None:
    ensure_default_profiles()
    bot.infinity_polling(skip_pending=True)


if __name__ == "__main__":
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN в переменных окружения.")
    ensure_default_profiles()
    polling_thread = threading.Thread(target=run_polling, daemon=True)
    polling_thread.start()

    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
