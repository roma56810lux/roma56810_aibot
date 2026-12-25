import hashlib
import os
import re
import threading

from flask import Flask
import requests
import telebot
from telebot import types as tg_types

BOT_TOKEN = os.environ.get(
    "BOT_TOKEN", "9189165399:AAE6jBpTCQvqCBinxkNvGCP0bnBLFEay2Uo"
)
GROQ_API_KEY = os.environ.get(
    "GROQ_API_KEY", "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"
)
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
                text="Создать /
