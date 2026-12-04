"""Семантический роутер: динамический выбор инструментов по запросу.

Подбирает топ-8 из 127+ инструментов за <1мс через keyword matching
и категоризацию. Используется в ai_manager._schema_for().
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # только для аннотаций: os_control импортирует этот модуль
    from os_control import ToolRegistry

# ──────────────────────────────────────────────
# Категории инструментов и их ключевые слова
# ──────────────────────────────────────────────

CATEGORIES: dict[str, dict[str, Any]] = {
    "files": {
        "keywords": [
            "файл", "file", "text", "doc", "read", "write", "edit",
            "log", "лог", "расп", "поиск", "search", "grep", "glob",
            "дерево", "tree", "архив", "compress", "extract", "diff",
            "copy", "move", "delete", "remove", "create", "mkdir",
            "metadata", "permission", "append",
        ],
        "tools": [
            "read_file", "write_file", "edit_file", "file_search",
            "file_glob", "file_tree", "file_diff", "file_compress",
            "file_extract", "file_copy", "file_move", "file_delete",
            "file_create_dir", "file_remove_dir", "file_read_logs",
            "file_get_metadata", "file_set_permissions", "file_create",
            "file_append", "run_shell", "run_powershell",
            "write_and_run_script", "run_script",
        ],
    },
    "terminal": {
        "keywords": [
            "терминал", "terminal", "bash", "cmd", "command",
            "выполн", "execute", "run", "скрипт", "script",
            "python", "pip", "npm", "install", "uninstall",
            "test", "lint", "build", "compile", "ошибк", "error",
        ],
        "tools": [
            "run_shell", "run_powershell", "write_and_run_script",
            "run_script", "git_status", "git_diff", "git_add",
            "git_commit", "git_push", "git_pull", "git_branch_list",
            "git_branch_create", "git_branch_delete", "git_log",
            "git_stash", "git_stash_list", "pip_install", "pip_list",
            "pip_uninstall", "run_tests", "run_linter",
        ],
    },
    "git": {
        "keywords": [
            "git", "коммит", "commit", "пуш", "push", "пулл", "pull",
            "ветк", "branch", "стэш", "stash", "дифф", "diff",
            "репозитор", "repo",
        ],
        "tools": [
            "git_status", "git_diff", "git_add", "git_commit",
            "git_push", "git_pull", "git_branch_list",
            "git_branch_create", "git_branch_delete", "git_log",
            "git_stash", "git_stash_list",
        ],
    },
    "windows": {
        "keywords": [
            "окон", "window", "сверн", "minimize", "разверн",
            "maximize", "закрыт", "close", "перемест", "move",
            "размер", "resize", "фокус", "focus", "список окон",
            "virtual desktop", "рабочий стол", "power", "питан",
            "sleep", "restart", "shutdown", "lock", "дисплей",
            "display", "яркость", "brightness", "resolution", "экран",
        ],
        "tools": [
            "window_list", "window_focus", "window_minimize",
            "window_maximize", "window_close", "window_resize",
            "window_move", "window_get_info", "screen_get_resolution",
            "system_power", "set_brightness", "get_system_info",
        ],
    },
    "input": {
        "keywords": [
            "ввод", "type", "typing", "клик", "click", "мыш", "mouse",
            "курсор", "cursor", "клавиш", "key", "hotkey", "горяч",
            "shortcut", "press", "drag", "scroll", "скролл", "буфер",
            "clipboard", "копироват", "paste", "вставить",
            "скан-код", "sendinput", "ui automation", "элемент",
            "element", "xpath",
        ],
        "tools": [
            "type_text", "press_keys", "mouse_action", "clipboard_read",
            "clipboard_write", "clipboard_clear",
            "mouse_get_position", "mouse_click_at", "mouse_double_click",
            "mouse_right_click", "mouse_drag", "mouse_scroll",
            "keyboard_type", "keyboard_shortcut", "keyboard_send",
            "keyboard_layout", "ui_element_click", "ui_element_text",
            "ui_element_find", "ui_element_exists",
        ],
    },
    "audio": {
        "keywords": [
            "громк", "volume", "sound", "звук", "mute", "unmute",
            "brightness", "яркость", "audio", "output", "input",
            "устройство", "device", "speaker", "microphone", "mic",
            "play", "pause", "stop", "media", "музык", "music",
            "alarm", "будильник", "timer", "таймер",
        ],
        "tools": [
            "set_volume", "change_volume", "mute_audio", "set_brightness",
            "media_control", "audio_get_volume", "audio_set_output",
            "audio_set_input", "audio_get_devices", "alarm_set",
            "timer_start", "timer_cancel",
        ],
    },
    "network": {
        "keywords": [
            "нетворк", "network", "интернет", "internet", "веб", "web",
            "браузер", "browser", "поиск", "search", "google", "bing",
            "wikipedia", "wiki", "вiki", "weather", "погода", "курс",
            "rate", "currency", "news", "новость", "http", "get",
            "post", "download", "скачать", "ping", "speed", "скорость",
            "ip", "wifi", "wi-fi", "bluetooth", "bt",
        ],
        "tools": [
            "search_web", "open_url", "web_browser_navigate",
            "web_browser_click", "web_browser_fill",
            "web_browser_get_text", "web_browser_screenshot",
            "web_browser_extract_links", "web_browser_extract_images",
            "http_get", "http_post", "http_download", "network_ping",
            "network_speed_test", "network_ip", "network_wifi_list",
            "network_wifi_connect", "network_bluetooth_list",
        ],
    },
    "vision": {
        "keywords": [
            "скриншот", "screenshot", "screen", "экран", "photo",
            "фото", "camera", "webcam", "веб-камер", "ocr",
            "распозна", "capture", "захват", "look", "посмотри",
            "посмотр", "вид", "view",
        ],
        "tools": [
            "screenshot", "look_at_screen", "screenshot_area",
            "screenshot_window", "webcam_capture", "webcam_list",
            "ocr_screen", "screen_record_start", "screen_record_stop",
        ],
    },
    "media_gen": {
        "keywords": [
            "нарисуй", "нарисовать", "сгенерируй", "сгенерировать",
            "изображени", "image", "картинк", "photo", "фото", "видео",
            "video", "генерация", "generate", "flux", "sd",
            "stable diffusion", "анимация", "animation", "референс",
            "reference",
        ],
        "tools": [
            "generate_photo", "generate_video", "photo_settings",
            "video_settings",
        ],
    },
    "system": {
        "keywords": [
            "систем", "system", "информация", "info", "cpu", "ram",
            "gpu", "памят", "memory", "диск", "disk", "процесс",
            "process", "служб", "service", "task manager",
            "менеджер задач", "battery", "батарея", "temp",
            "температур",
        ],
        "tools": [
            "get_system_info", "list_processes", "kill_process",
            "disk_usage", "service_list",
        ],
    },
    "utils": {
        "keywords": [
            "калькулятор", "calculator", "convert", "конвертер",
            "notes", "заметк", "note", "reminder", "напоминани",
            "alarm", "будильник", "timer", "таймер", "time", "время",
            "date", "дата",
        ],
        "tools": [
            "calculator", "converter", "note_add", "note_list",
            "note_delete", "reminder_add", "alarm_set", "timer_start",
            "timer_cancel",
        ],
    },
}

# ──────────────────────────────────────────────
# Полный перечень всех инструментов (127 шт.)
# ──────────────────────────────────────────────

_ALL_RAW: list[str] = [
    # --- существующие 28 ---
    "change_volume",
    "edit_file",
    "get_system_info",
    "kill_process",
    "list_dir",
    "list_processes",
    "list_scripts",
    "look_at_screen",
    "media_control",
    "mouse_action",
    "mute_audio",
    "open_app",
    "open_url",
    "play_youtube",
    "press_keys",
    "read_file",
    "run_powershell",
    "run_script",
    "screenshot",
    "search_web",
    "set_brightness",
    "set_volume",
    "system_power",
    "type_text",
    "window_control",
    "write_and_run_script",
    "write_file",

    # --- файлы и код (17) ---
    "file_search",
    "file_glob",
    "file_tree",
    "file_diff",
    "file_compress",
    "file_extract",
    "file_copy",
    "file_move",
    "file_delete",
    "file_create_dir",
    "file_remove_dir",
    "file_read_logs",
    "file_get_metadata",
    "file_set_permissions",
    "file_create",
    "file_append",

    # --- Git (12) ---
    "git_status",
    "git_diff",
    "git_add",
    "git_commit",
    "git_push",
    "git_pull",
    "git_branch_list",
    "git_branch_create",
    "git_branch_delete",
    "git_log",
    "git_stash",
    "git_stash_list",

    # --- терминал / пакеты (5) ---
    "pip_install",
    "pip_list",
    "pip_uninstall",
    "run_tests",
    "run_linter",

    # --- Windows / дисплей (13) ---
    "window_list",
    "window_focus",
    "window_minimize",
    "window_maximize",
    "window_close",
    "window_resize",
    "window_move",
    "window_get_info",
    "screen_get_resolution",
    "system_power",
    "set_brightness",
    "get_system_info",
    "list_dir",

    # --- ввод / GUI (20) ---
    "clipboard_read",
    "clipboard_write",
    "clipboard_clear",
    "mouse_get_position",
    "mouse_click_at",
    "mouse_double_click",
    "mouse_right_click",
    "mouse_drag",
    "mouse_scroll",
    "keyboard_type",
    "keyboard_shortcut",
    "keyboard_send",
    "keyboard_layout",
    "ui_element_click",
    "ui_element_text",
    "ui_element_find",
    "ui_element_exists",
    "type_text",
    "press_keys",
    "mouse_action",

    # --- аудио / мультимедиа (12) ---
    "set_volume",
    "change_volume",
    "mute_audio",
    "media_control",
    "audio_get_volume",
    "audio_set_output",
    "audio_set_input",
    "audio_get_devices",
    "alarm_set",
    "timer_start",
    "timer_cancel",
    "play_youtube",

    # --- сеть / браузер (17) ---
    "search_web",
    "open_url",
    "open_app",
    "web_browser_navigate",
    "web_browser_click",
    "web_browser_fill",
    "web_browser_get_text",
    "web_browser_screenshot",
    "web_browser_extract_links",
    "web_browser_extract_images",
    "http_get",
    "http_post",
    "http_download",
    "network_ping",
    "network_speed_test",
    "network_ip",
    "network_wifi_list",

    # --- зрение / камера (10) ---
    "screenshot",
    "look_at_screen",
    "screenshot_area",
    "screenshot_window",
    "webcam_capture",
    "webcam_list",
    "ocr_screen",
    "screen_record_start",
    "screen_record_stop",

    # --- система / диск (5) ---
    "get_system_info",
    "list_processes",
    "kill_process",
    "disk_usage",
    "service_list",

    # --- утилиты (9) ---
    "calculator",
    "converter",
    "note_add",
    "note_list",
    "note_delete",
    "reminder_add",
    "alarm_set",
    "timer_start",
    "timer_cancel",

    # --- медиа-генерация (4) ---
    "generate_photo",
    "generate_video",
    "photo_settings",
    "video_settings",

    # --- power / доп. (11) ---
    "run_powershell",
    "run_shell",
    "system_power",
    "set_brightness",
    "window_control",
    "list_scripts",
    "write_file",
    "read_file",
    "edit_file",
    "write_and_run_script",
    "run_powershell",
]

# Удаляем дубликаты, сохраняя порядок
def _dedup(items: list[str]) -> list[str]:
    """Удаляет дубликаты, сохраняя порядок."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


ALL_TOOL_NAMES: list[str] = _dedup(_ALL_RAW)

# Ядро: инструменты, которые модель должна видеть при любом запросе.
# Без них роутер может отсечь базовое действие, если категории промахнулись.
_CORE_TOOLS: tuple[str, ...] = (
    "run_shell",
    "run_powershell",
    "read_file",
    "write_file",
    "edit_file",
    "list_dir",
    "open_app",
    "window_list",
    "search_tools",
    "screenshot",
)

# ──────────────────────────────────────────────
# Основные функции роутера
# ──────────────────────────────────────────────

def _normalize(text: str) -> str:
    """Нормализация запроса: регистр и схлопнутые пробелы.

    Транслитерация не нужна: ключевые слова категорий заданы и по-русски,
    и по-английски, а сопоставление идёт подстрокой.
    """
    return " ".join((text or "").lower().split())


def schemas_for_query(
    query: str,
    tools: "ToolRegistry",  # type: ignore[name-defined]
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Подбирает топ-N схем инструментов под запрос.

    Алгоритм (всё на подстроках, без ML — роутер вызывается на каждый запрос
    и обязан стоить дешевле самого запроса):
      1. скор по категориям (сколько ключевых слов совпало);
      2. скор по имени инструмента и его описанию — ловит то, чего в
         категориях нет;
      3. детерминированная сортировка (скор, затем имя): одинаковый запрос
         обязан давать одинаковый набор, иначе у llama.cpp сбрасывается кэш
         префикса промпта.
    """
    norm = _normalize(query)
    all_schemas = tools.openai_schema()
    by_name = {s["function"]["name"]: s for s in all_schemas}
    if not by_name:
        return []
    if not norm:
        return list(all_schemas)[:limit]

    words = [w for w in norm.split() if len(w) > 2]

    # 1. Категории: сколько ключевых слов категории встретилось в запросе.
    cat_score: dict[str, int] = {}
    for cat_name, cat_info in CATEGORIES.items():
        score = sum(1 for kw in cat_info["keywords"] if kw in norm)
        if score:
            cat_score[cat_name] = score
    best_cats = sorted(cat_score, key=lambda c: (-cat_score[c], c))[:3]

    ranked: dict[str, int] = {}

    def bump(name: str, points: int) -> None:
        if name in by_name:
            ranked[name] = ranked.get(name, 0) + points

    # Инструменты из выигрышных категорий.
    for cat_name in best_cats:
        for name in CATEGORIES[cat_name]["tools"]:
            bump(name, 3 + cat_score[cat_name])

    # 2. Прямое совпадение с именем/описанием инструмента.
    for name, schema in by_name.items():
        desc = str(schema["function"].get("description", "")).lower()
        low = name.lower()
        if norm and (norm in low or low in norm):
            bump(name, 12)
        for w in words:
            if w in low:
                bump(name, 4)
            elif w in desc:
                bump(name, 2)

    # Медиа-запросы без явного слова всё равно должны видеть генератор.
    if any(k in norm for k in ("нарисуй", "изобрази", "картинк", "сгенерируй")):
        for name in ("generate_photo", "generate_video"):
            bump(name, 15)

    if ranked:
        order = sorted(ranked, key=lambda n: (-ranked[n], n))
        picked = [by_name[n] for n in order[:limit]]
    else:
        picked = []

    # 3. Ядро всегда рядом: без него модель не сможет выполнить базовое
    # действие, если категории промахнулись.
    for name in _CORE_TOOLS:
        if len(picked) >= limit:
            break
        if name in by_name and all(p["function"]["name"] != name for p in picked):
            picked.append(by_name[name])

    if len(picked) < limit:
        for schema in all_schemas:
            if len(picked) >= limit:
                break
            if all(p["function"]["name"] != schema["function"]["name"] for p in picked):
                picked.append(schema)

    return picked[:limit]


def search_tools(
    query: str,
    tools: "ToolRegistry",  # type: ignore[name-defined]
    limit: int = 5,
) -> str:
    """Мета-инструмент: поиск по описаниям всех инструментов.

    Используется, когда модели нужно найти редкий инструмент.
    """
    norm = _normalize(query)
    schemas = tools.openai_schema()
    results: list[tuple[str, str, float]] = []
    for s in schemas:
        name = s["function"]["name"]
        desc = s["function"]["description"].lower()
        score = 0
        for kw in norm.split():
            if len(kw) > 2 and kw in desc:
                score += 1
        if score > 0:
            results.append((name, desc, score))
    results.sort(key=lambda x: x[2], reverse=True)
    top = results[:limit]
    if not top:
        return "Инструменты не найдены."
    lines = []
    for name, desc, _ in top:
        lines.append(f"  \u2022 {name}: {desc[:100]}")
    return "\n".join(lines)
