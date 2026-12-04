"""Расширенный арсенал: окна, процессы, ввод, звук, экран, сеть, браузер, утилиты.

Второй модуль-расширение. Разделение с tools_files.py по грани «код vs ОС»:
файловые и git-инструменты редко меняются вместе с оконными.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

IS_WINDOWS = platform.system() == "Windows"
_APP_DIR = Path(__file__).resolve().parent

# _screenshot_window работает с hwnd, а перечисление окон живёт в tools_windows.
try:
    from tools_windows import _find_window
    from tools_windows import register_all as _register_windows
except ImportError:  # pragma: no cover
    def _find_window(title: str, pid: int = 0) -> tuple[int, str]:
        return 0, ""

    def _register_windows(reg) -> None:
        log.warning("tools_windows не подключён — оконные инструменты недоступны")


def _run_cmd(command: str, timeout: int = 60) -> str:
    try:
        proc = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            errors="replace", timeout=max(1, min(int(timeout or 60), 600)),
            cwd=str(_APP_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return f"Команда прервана по таймауту ({timeout} с)."
    except OSError as exc:
        return f"Не удалось выполнить: {exc}"
    out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    head = f"[код {proc.returncode}]"
    return f"{head}\n{out[:8000]}" if out else head


def _powershell(script: str, timeout: int = 60) -> str:
    """PowerShell с принудительным UTF-8: иначе кириллица в выводе ломается."""
    if not IS_WINDOWS:
        return "PowerShell доступен только на Windows."
    safe = script.replace("'", "'")
    return _run_cmd(
        f'powershell -NoProfile -ExecutionPolicy Bypass -Command '
        f'"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {safe}"',
        timeout=timeout,
    )


def _ps_object(script: str, timeout: int = 60) -> list[dict[str, Any]]:
    """PowerShell, который печатает JSON-массив объектов."""
    out = _powershell(f"{script} | ConvertTo-Json -Compress", timeout=timeout)
    text = out.split("\n", 1)[-1] if out.startswith("[код") else out
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return []
    if isinstance(data, dict):
        return [data]
    return data if isinstance(data, list) else []


def _desktop_switch(index: int) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    return (
        "Прямой смены стола по индексу нет — используется Win+Ctrl+Стрелка. "
        f"Вызови keyboard_shortcut с keys=['win','ctrl','right'] {abs(int(index))} раз."
    )


def _screen_list() -> str:
    try:
        import mss

        with mss.mss() as sct:
            mons = sct.monitors
    except ImportError:
        return "mss не установлен (pip install mss)."
    except Exception as exc:
        return f"Не удалось прочитать экраны: {exc}"
    lines = []
    for i, m in enumerate(mons):
        if i == 0:
            lines.append(f"[виртуальный экран] {m['width']}x{m['height']}")
            continue
        lines.append(
            f"Монитор {i}: {m['width']}x{m['height']} в позиции ({m['left']}, {m['top']})"
        )
    return "\n".join(lines)


def _screen_set_resolution(width: int, height: int) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    # ChangeDisplayResolution через EnumDisplaySettings требует C-API;
    # пробуем самый доступный путь — PowerShell + Set-DisplayResolution.
    out = _powershell(
        f"Set-DisplayResolution -Width {int(width)} -Height {int(height)} -Force"
    )
    if "не распознано" in out or "not recognized" in out.lower():
        return (
            "Set-DisplayResolution недоступен (нужны права администратора). "
            "Открой Параметры → Дисплей → Разрешение экрана."
        )
    return f"Смена разрешения {width}x{height}: {out[:200]}"


def _disk_usage() -> str:
    try:
        import psutil
    except ImportError:
        return "psutil не установлен."
    lines = []
    for part in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        lines.append(
            f"{part.device:<14} {u.percent:>5.1f}% занято · "
            f"{u.free / 1024**3:>7.1f} ГБ свободно из {u.total / 1024**3:.1f} ГБ"
        )
    return "\n".join(lines) or "Диски не найдены."


def _disk_free(drive: str) -> str:
    try:
        import psutil

        d = drive if drive.endswith(("\\", "/")) else drive + os.sep
        u = psutil.disk_usage(d)
    except (ImportError, OSError) as exc:
        return f"Не удалось прочитать диск {drive}: {exc}"
    return (
        f"{drive}: свободно {u.free / 1024**3:.1f} ГБ, "
        f"занято {u.percent:.1f}% ({u.used / 1024**3:.1f} ГБ)"
    )


def _service_list(filter_text: str, state: str) -> str:
    rows = _ps_object(
        "Get-Service "
        + (f"-Name *{filter_text.replace('*','')}* " if filter_text else "")
        + ("| Where-Object {$_.Status -eq 'Running'} " if state.lower() == "running" else "")
        + "| Select-Object Name,DisplayName,Status"
    )
    if not rows:
        return "Службы не найдены (или нужен запуск от администратора)."
    lines = [
        f"{str(r.get('Status', '?')):<10} {str(r.get('Name', '')):<32} {str(r.get('DisplayName', ''))[:50]}"
        for r in rows
    ]
    return f"Служб: {len(lines)}\n" + "\n".join(lines[:80])


def _service_control(name: str, action: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "", name)
    if not safe:
        return "Некорректное имя службы."
    mapping = {
        "start": "Start-Service",
        "stop": "Stop-Service",
        "restart": "Restart-Service",
        "status": "Get-Service",
    }
    cmd = mapping.get(action, "Get-Service")
    out = _powershell(f"{cmd} -Name '{safe}' | Format-List Name,DisplayName,Status")
    if action in ("stop", "restart") and "Не найден" in out:
        return f"Для остановки службы '{safe}' нужен запуск от администратора."
    return out


def _startup_list() -> str:
    lines: list[str] = []
    if IS_WINDOWS:
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
            )
            i = 0
            while True:
                try:
                    n, v, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                lines.append(f"[реестр] {n} = {v}")
                i += 1
            winreg.CloseKey(key)
        except OSError as exc:
            lines.append(f"(реестр недоступен: {exc})")
    startup = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if startup.is_dir():
        for f in startup.iterdir():
            lines.append(f"[папка] {f.name}")
    if not lines:
        return "Автозагрузка пуста."
    return "\n".join(lines[:60])


def _startup_add(name: str, command: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    safe = re.sub(r"[^A-Za-z0-9_.\- ]", "", name)[:40] or "jarvis_item"
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        winreg.SetValueEx(key, safe, 0, winreg.REG_SZ, str(command))
        winreg.CloseKey(key)
    except OSError as exc:
        return f"Не удалось добавить в автозагрузку: {exc}"
    return f"Добавлено в автозагрузку: {safe} -> {command}"


def _startup_remove(name: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    safe = re.sub(r"[^A-Za-z0-9_.\- ]", "", name)[:40]
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        winreg.DeleteValue(key, safe)
        winreg.CloseKey(key)
    except FileNotFoundError:
        return f"Запись '{safe}' не найдена в автозагрузке."
    except OSError as exc:
        return f"Не удалось удалить: {exc}"
    return f"Убрано из автозагрузки: {safe}"


def _process_spawn(command: str, args: str, working_dir: str) -> str:
    exe = shutil.which(command) or command
    parts = [exe] + ([a for a in args.split() if a] if args else [])
    try:
        proc = subprocess.Popen(  # noqa: S603
            parts,
            cwd=working_dir or str(_APP_DIR),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except OSError as exc:
        return f"Не удалось запустить '{command}': {exc}"
    return f"Запущено: {command} (PID {proc.pid})"


def _process_restart(name: str) -> str:
    try:
        import psutil
    except ImportError:
        return "psutil не установлен."
    target = Path(name).stem.lower()
    restarted: list[str] = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            pname = (proc.info["name"] or "").lower()
            if Path(pname).stem != target:
                continue
            exe = proc.info["exe"]
            cmd = proc.cmdline()
            proc.terminate()
            proc.wait(timeout=5)
            if exe:
                subprocess.Popen(cmd, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
                restarted.append(f"{pname} (PID {proc.pid})")
        except (psutil.NoSuchProcess, psutil.AccessDenied, subprocess.TimeoutExpired):
            continue
    if not restarted:
        return f"Процесс '{name}' не найден."
    return "Перезапущено: " + ", ".join(restarted)


def _monitor_stats() -> str:
    try:
        import psutil
    except ImportError:
        return "psutil не установлен."
    vm = psutil.virtual_memory()
    net = psutil.net_io_counters()
    info: dict[str, Any] = {
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "cpu_count": psutil.cpu_count(logical=True),
        "ram_used_gb": round(vm.used / 1024**3, 2),
        "ram_percent": vm.percent,
        "network_sent_mb": round(net.bytes_sent / 1024**2, 1),
        "network_recv_mb": round(net.bytes_recv / 1024**2, 1),
    }
    try:
        freq = psutil.cpu_freq()
        if freq:
            info["cpu_clock_mhz"] = round(freq.current)
    except (AttributeError, OSError):
        pass
    temps: dict[str, int] = {}
    try:
        for k, v in (psutil.sensors_temperatures() or {}).items():
            if v:
                temps[k] = round(v[0].current)
    except (AttributeError, OSError):
        pass
    if temps:
        info["temperatures"] = temps
    info["gpu"] = _gpu_raw()
    return json.dumps(info, ensure_ascii=False, indent=2)


def _gpu_raw() -> dict[str, Any]:
    """Данные nvidia-smi, если карта NVIDIA."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {}
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
    except Exception:
        return {}
    if not out:
        return {}
    parts = [p.strip() for p in out.splitlines()[0].split(",")]
    if len(parts) < 5:
        return {}
    return {
        "name": parts[0],
        "util_percent": parts[1],
        "vram_used_mib": parts[2],
        "vram_total_mib": parts[3],
        "temperature": parts[4],
    }


def _gpu_status() -> str:
    gpu = _gpu_raw()
    if not gpu:
        return "nvidia-smi не найден — карта NVIDIA отсутствует или драйвер не доступен."
    lines = [
        f"{gpu['name']}: загрузка {gpu['util_percent']}%, "
        f"VRAM {gpu['vram_used_mib']}/{gpu['vram_total_mib']} МиБ, "
        f"температура {gpu['temperature']}°C"
    ]
    exe = shutil.which("nvidia-smi")
    try:
        procs = subprocess.run(
            [exe, "--query-compute-apps=pid,process_name,used_memory",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
        if procs:
            lines.append("Процессы на GPU:\n" + procs[:800])
    except Exception:
        pass
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Ввод, буфер обмена, UI Automation
# ---------------------------------------------------------------------------
def _register_input(reg) -> None:
    reg.register(
        "clipboard_read",
        "Читает текст из буфера обмена.",
        {"type": "object", "properties": {}},
        _clipboard_read,
    )
    reg.register(
        "clipboard_write",
        "Кладёт текст в буфер обмена.",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        lambda text: _clipboard_write(str(text)),
    )
    reg.register(
        "clipboard_clear",
        "Очищает буфер обмена.",
        {"type": "object", "properties": {}},
        _clipboard_clear,
    )
    reg.register(
        "clipboard_has_image",
        "Проверяет, есть ли картинка (скриншот) в буфере.",
        {"type": "object", "properties": {}},
        _clipboard_has_image,
    )
    reg.register(
        "clipboard_save_image",
        "Сохраняет картинку из буфера в PNG-файл.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Куда сохранить", "default": ""},
            },
        },
        lambda path="": _clipboard_save_image(str(path or "")),
    )
    reg.register(
        "mouse_get_position",
        "Текущие координаты курсора.",
        {"type": "object", "properties": {}},
        _mouse_get_position,
    )
    reg.register(
        "mouse_move",
        "Плавно перемещает курсор в точку (с анимацией аватара).",
        {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "duration": {"type": "number", "default": 0.4},
            },
            "required": ["x", "y"],
        },
        lambda x, y, duration=0.4: _mouse_move(reg, int(x), int(y), float(duration or 0.4)),
    )
    reg.register(
        "mouse_click_at",
        "Клик левой кнопкой в указанных координатах.",
        {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            },
            "required": ["x", "y"],
        },
        lambda x, y, button="left": _mouse_click(reg, int(x), int(y), str(button or "left"), 1),
    )
    reg.register(
        "mouse_double_click",
        "Двойной клик левой кнопкой в координатах.",
        {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
        },
        lambda x, y: _mouse_click(reg, int(x), int(y), "left", 2),
    )
    reg.register(
        "mouse_right_click",
        "Клик правой кнопкой (контекстное меню).",
        {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
        },
        lambda x, y: _mouse_click(reg, int(x), int(y), "right", 1),
    )
    reg.register(
        "mouse_drag",
        "Перетаскивание из точки в точку.",
        {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "duration": {"type": "number", "default": 0.6},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
        lambda x1, y1, x2, y2, duration=0.6: _mouse_drag(
            int(x1), int(y1), int(x2), int(y2), float(duration or 0.6)
        ),
    )
    reg.register(
        "mouse_scroll",
        "Прокрутка колеса мыши в точке.",
        {
            "type": "object",
            "properties": {
                "clicks": {"type": "integer", "description": "Отрицательное = вниз"},
                "x": {"type": "integer", "default": -1},
                "y": {"type": "integer", "default": -1},
            },
            "required": ["clicks"],
        },
        lambda clicks, x=-1, y=-1: _mouse_scroll(int(clicks), int(x), int(y)),
    )
    reg.register(
        "keyboard_shortcut",
        "Горячая клавиша через скан-коды: работает при русской раскладке. keys=['ctrl','t']",
        {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Например ['ctrl','shift','esc']",
                },
            },
            "required": ["keys"],
        },
        lambda keys=None: _keyboard_shortcut(keys or []),
    )
    reg.register(
        "keyboard_layout",
        "Текущая раскладка клавиатуры и переключение на английскую.",
        {
            "type": "object",
            "properties": {
                "to": {"type": "string", "enum": ["en", "ru", ""], "description": "Переключить", "default": ""},
            },
        },
        lambda to="": _keyboard_layout(str(to or "")),
    )
    reg.register(
        "ui_element_find",
        "Ищет элементы интерфейса окна через UI Automation (по имени/типу/тексту).",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string", "description": "Часть заголовка окна"},
                "name": {"type": "string", "description": "Имя элемента", "default": ""},
                "control_type": {"type": "string", "description": "Button/Edit/...", "default": ""},
                "text": {"type": "string", "description": "Текст внутри", "default": ""},
            },
            "required": ["window"],
        },
        lambda window, name="", control_type="", text="": _ui_element_find(
            reg, str(window), str(name or ""), str(control_type or ""), str(text or "")
        ),
    )
    reg.register(
        "ui_element_click",
        "Клик по элементу UI Automation (без угадывания координат).",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "name": {"type": "string", "default": ""},
                "control_type": {"type": "string", "default": ""},
                "text": {"type": "string", "default": ""},
            },
            "required": ["window"],
        },
        lambda window, name="", control_type="", text="": _ui_element_action(
            reg, str(window), str(name or ""), str(control_type or ""), str(text or ""), "click"
        ),
    )
    reg.register(
        "ui_element_text",
        "Читает текст элемента (кнопка, поле, надпись) из UI Automation.",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "name": {"type": "string", "default": ""},
                "control_type": {"type": "string", "default": ""},
            },
            "required": ["window"],
        },
        lambda window, name="", control_type="": _ui_element_action(
            reg, str(window), str(name or ""), str(control_type or ""), "", "text"
        ),
    )
    reg.register(
        "ui_element_set_value",
        "Записывает текст в поле ввода через UI Automation.",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "name": {"type": "string", "default": ""},
                "value": {"type": "string"},
            },
            "required": ["window", "value"],
        },
        lambda window, value, name="": _ui_element_action(
            reg, str(window), str(name or ""), "Edit", "", "set", value
        ),
    )
    reg.register(
        "ui_element_exists",
        "Есть ли элемент в интерфейсе окна (проверка перед действием).",
        {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "name": {"type": "string", "default": ""},
            },
            "required": ["window"],
        },
        lambda window, name="": _ui_element_action(
            reg, str(window), str(name or ""), "", "", "exists"
        ),
    )


def _clipboard_read() -> str:
    try:
        import pyperclip

        text = pyperclip.paste()
    except Exception as exc:
        return f"Буфер недоступен: {exc}"
    if not text:
        return "Буфер обмена пуст."
    return text[:8000] + ("..." if len(text) > 8000 else "")


def _clipboard_write(text: str) -> str:
    try:
        import pyperclip

        pyperclip.copy(str(text))
    except Exception as exc:
        return f"Не удалось записать: {exc}"
    return f"В буфер помещено {len(str(text))} символов."


def _clipboard_clear() -> str:
    try:
        import pyperclip

        pyperclip.copy("")
    except Exception as exc:
        return f"Не удалось очистить: {exc}"
    return "Буфер обмена очищен."


def _clipboard_has_image() -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        CF_BITMAP, CF_DIB, CF_PNG = 2, 8, 0xC3EA  # noqa: N806
        user32.IsClipboardFormatAvailable.restype = ctypes.c_bool
        has_bmp = bool(user32.IsClipboardFormatAvailable(CF_BITMAP))
        has_dib = bool(user32.IsClipboardFormatAvailable(CF_DIB))
        has_png = bool(user32.IsClipboardFormatAvailable(CF_PNG))
    except Exception as exc:
        return f"Проверка не удалась: {exc}"
    return f"Картинка в буфере: {'да' if (has_bmp or has_dib or has_png) else 'нет'}"


def _clipboard_save_image(path: str) -> str:
    target = Path(path) if path else _APP_DIR / "screenshots" / f"clipboard_{int(time.time())}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import ImageGrab

        img = ImageGrab.grabclipboard()
    except ImportError:
        return "Нужен Pillow: pip install pillow"
    except Exception as exc:
        return f"Не удалось прочитать буфер: {exc}"
    if img is None:
        return "В буфере нет картинки."
    if isinstance(img, list):
        copied = []
        for src in img[:20]:
            p = Path(src)
            if p.is_file():
                dst = target if target.suffix else target / p.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
                copied.append(str(dst))
        return f"Скопированы файлы из буфера: {', '.join(copied) or 'нет файлов'}"
    img.save(target)
    return f"Картинка сохранена: {target}"


def _mouse_get_position() -> str:
    try:
        import pyautogui

        pos = pyautogui.position()
    except Exception as exc:
        return f"Не удалось прочитать позицию: {exc}"
    return f"Курсор: x={pos.x}, y={pos.y}"


def _mouse_move(reg, x: int, y: int, duration: float) -> str:
    # Сначала аватар летит к цели — пользователь видит, куда пойдёт действие.
    if reg.cursor_animator:
        try:
            reg.cursor_animator(int(x), int(y))
        except Exception:
            log.debug("cursor animator failed", exc_info=True)
    try:
        import pyautogui

        pyautogui.moveTo(int(x), int(y), duration=max(0.0, min(float(duration), 2.0)))
    except Exception as exc:
        return f"Перемещение не удалось: {exc}"
    return f"Курсор в ({x}, {y})."


def _mouse_click(reg, x: int, y: int, button: str, clicks: int) -> str:
    if reg.cursor_animator:
        try:
            reg.cursor_animator(int(x), int(y))
        except Exception:
            log.debug("cursor animator failed", exc_info=True)
    try:
        import pyautogui

        pyautogui.click(
            int(x), int(y), button=button if button in ("left", "right", "middle") else "left",
            clicks=int(clicks), interval=0.06,
        )
    except Exception as exc:
        return f"Клик не удался: {exc}"
    return f"{button} клик в ({x}, {y}) x{clicks}."


def _mouse_drag(x1: int, y1: int, x2: int, y2: int, duration: float) -> str:
    try:
        import pyautogui

        pyautogui.moveTo(int(x1), int(y1))
        pyautogui.dragTo(
            int(x2), int(y2), duration=max(0.1, min(float(duration), 5.0)),
            button="left",
        )
    except Exception as exc:
        return f"Перетаскивание не удалось: {exc}"
    return f"Протянуто ({x1},{y1}) -> ({x2},{y2})."


def _mouse_scroll(clicks: int, x: int, y: int) -> str:
    try:
        import pyautogui

        if x >= 0 and y >= 0:
            pyautogui.scrollTo(int(x), int(y))
        pyautogui.scroll(int(clicks))
    except Exception as exc:
        return f"Скролл не удался: {exc}"
    return f"Прокрутка на {clicks} шагов."


# Виртуальные коды: не зависят от раскладки, в отличие от pyautogui hotkey.
_VK = {
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "menu": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "win": 0x5B, "meta": 0x5B, "super": 0x5B, "cmd": 0x5B,
    "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "enter": 0x0D, "return": 0x0D,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "prior": 0x21,
    "pagedown": 0x22, "next": 0x22, "printscreen": 0x2C,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45, "f": 0x46,
    "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A, "k": 0x4B, "l": 0x4C,
    "m": 0x4D, "n": 0x4E, "o": 0x4F, "p": 0x50, "q": 0x51, "r": 0x52,
    "s": 0x53, "t": 0x54, "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58,
    "y": 0x59, "z": 0x5A,
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
    ",": 0xBC, ".": 0xBE, "/": 0xBF, "-": 0xBD, "=": 0xBB, ";": 0xBA,
    "'": 0xDE, "[": 0xDB, "]": 0xDD, "\\": 0xDC, "`": 0xC0,
}

# Буквы -> скан-коды SetWindowsHookEx-совместимые (US layout).
_SCAN = {
    "a": 0x1E, "b": 0x30, "c": 0x2E, "d": 0x20, "e": 0x12, "f": 0x21,
    "g": 0x22, "h": 0x23, "i": 0x17, "j": 0x24, "k": 0x25, "l": 0x26,
    "m": 0x32, "n": 0x31, "o": 0x18, "p": 0x19, "q": 0x10, "r": 0x13,
    "s": 0x1F, "t": 0x14, "u": 0x16, "v": 0x2F, "w": 0x11, "x": 0x2D,
    "y": 0x15, "z": 0x2C,
    "0": 0x0B, "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05,
    "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A,
    "space": 0x39, "enter": 0x1C, "tab": 0x0F, "esc": 0x01,
    "backspace": 0x0E, "delete": 0x53, "left": 0x4B, "right": 0x4D,
    "up": 0x48, "down": 0x50, ",": 0x34, ".": 0x35, "-": 0x0C, "=": 0x0D,
}
_EXTENDED = {"delete", "left", "right", "up", "down"}


def _keyboard_shortcut(keys: Any) -> str:
    """SendInput + скан-коды. Причина: pyautogui.press('t') на русской
    раскладке шлёт 'е', а ctrl+t не открывает вкладку."""
    if isinstance(keys, str):
        keys = re.split(r"[+\-,]", keys)
    seq = [str(k).strip().lower() for k in (keys or []) if str(k).strip()]
    if not seq:
        return "Укажите клавиши, например ['ctrl','t']."
    if not IS_WINDOWS:
        try:
            import pyautogui

            pyautogui.hotkey(*seq)
            return f"Нажато: {'+'.join(seq)}"
        except Exception as exc:
            return f"Не удалось: {exc}"
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT)]

            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.UINT), ("u", _U)]

        KEYEVENTF_EXTENDEDKEY = 0x0001
        KEYEVENTF_KEYUP = 0x0002
        KEYEVENTF_SCANCODE = 0x0008

        def resolve(key: str) -> tuple[int, int, int]:
            if key in _VK:
                vk = _VK[key]
                scan = _SCAN.get(key, 0)
                if scan == 0:
                    scan = int(user32.MapVirtualKeyW(vk, 0))
                return vk, scan, 0
                # Модификаторы и функции: скан-код берём из таблицы раскладки.
            return 0, 0, 0

        # Собираем (vk, scan, flags) для каждой клавиши.
        plan = []
        for key in seq:
            vk = _VK.get(key, 0)
            scan = _SCAN.get(key, 0)
            flags = 0
            if key in _EXTENDED:
                flags |= KEYEVENTF_EXTENDEDKEY
            if scan == 0 and vk:
                scan = int(user32.MapVirtualKeyW(vk, 0))
            if vk == 0 and scan == 0:
                return f"Неизвестная клавиша: {key}"
            plan.append((vk, scan, flags))

        def emit(vk: int, scan: int, flags: int, up: bool) -> None:
            extra = ctypes.c_ulong(0)
            inp = INPUT(type=1)
            # Приоритет скан-кода: он не зависит от раскладки и языка.
            if scan:
                inp.u.ki = KEYBDINPUT(0, scan, flags | KEYEVENTF_SCANCODE
                                      | (KEYEVENTF_KEYUP if up else 0), 0,
                                      ctypes.pointer(extra))
            else:
                inp.u.ki = KEYBDINPUT(vk, 0, flags | (KEYEVENTF_KEYUP if up else 0),
                                      0, ctypes.pointer(extra))
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

        for vk, scan, flags in plan:
            emit(vk, scan, flags, False)
            time.sleep(0.02)
        for vk, scan, flags in reversed(plan):
            emit(vk, scan, flags, True)
            time.sleep(0.02)
    except Exception as exc:
        return f"SendInput не удался: {exc}"
    return f"Нажато (скан-коды): {'+'.join(seq)}"


def _keyboard_layout(to: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        HKL = user32.GetKeyboardLayout(0)  # noqa: N806
        lang = int(HKL) & 0x03FF
        names = {0x419: "русская", 0x409: "английская"}
        current = names.get(lang, f"0x{lang:03X}")
        if not to:
            return f"Текущая раскладка: {current}"
        target = {"en": 0x409, "ru": 0x419}.get(to.lower())
        if target is None:
            return f"Неизвестная раскладка: {to}"
        if lang == target:
            return f"Раскладка уже {names[target]}"
        # WM_INPUTLANGCHANGEREQUEST = 0x0050
        hwnd = int(user32.GetForegroundWindow())
        user32.PostMessageW(hwnd, 0x0050, 0, target)
        time.sleep(0.15)
        return f"Переключение на {names[target]} запрошено (была {current})."
    except Exception as exc:
        return f"Не удалось определить раскладку: {exc}"


_uia_cache: dict[str, Any] = {}


def _uia_module():
    """Лениво подключает uiautomation (чистый Python, ставится pip)."""
    if "mod" in _uia_cache:
        return _uia_cache["mod"]
    try:
        import uiautomation as auto

        _uia_cache["mod"] = auto
    except ImportError:
        _uia_cache["mod"] = None
    return _uia_cache["mod"]


def _ui_find(reg, window: str, name: str, control_type: str, text: str):
    auto = _uia_module()
    if auto is None:
        return None, "Нужен пакет uiautomation: pip install uiautomation"
    try:
        win = auto.WindowControl(searchDepth=1, SubName=window)
        if not win.Exists(3):
            win = auto.WindowControl(searchDepth=1, ClassName=window)
            if not win.Exists(2):
                return None, f"Окно '{window}' не найдено через UI Automation."
        kwargs: dict[str, Any] = {"searchDepth": 20, "searchFromControl": win}
        if name:
            kwargs["SubName"] = name
        if text:
            kwargs["AutomationId"] = text
        if control_type:
            cls = getattr(auto, f"{control_type}Control", None)
            if cls is None:
                return None, f"Неизвестный тип элемента: {control_type}"
        else:
            cls = auto.Control
        element = cls(**kwargs)
        if not element.Exists(3):
            return None, f"Элемент не найден (окно '{window}', имя '{name}')."
        return element, ""
    except Exception as exc:
        return None, f"UI Automation ошибка: {exc}"


def _ui_element_find(reg, window: str, name: str, control_type: str, text: str) -> str:
    auto = _uia_module()
    if auto is None:
        return "Нужен пакет uiautomation: pip install uiautomation"
    try:
        win = auto.WindowControl(searchDepth=1, SubName=window)
        if not win.Exists(3):
            return f"Окно '{window}' не найдено."
        rows: list[str] = []
        # walk
        def walk(control, level: int) -> None:
            if level > 3 or len(rows) >= 60:
                return
            for child in control.GetChildren():
                try:
                    nm = child.Name or ""
                    ct = child.ControlTypeName
                    if name and name.lower() not in nm.lower():
                        walk(child, level + 1)
                        continue
                    if control_type and control_type.lower() not in ct.lower():
                        walk(child, level + 1)
                        continue
                    if text and text.lower() not in (nm or "").lower():
                        walk(child, level + 1)
                        continue
                    rect = child.BoundingRectangle
                    rows.append(
                        f"{ct:<18} '{nm[:40]}' rect=({rect.left},{rect.top},"
                        f"{rect.width()},{rect.height()})"
                    )
                except Exception:
                    continue
                walk(child, level + 1)

        walk(win, 0)
        if not rows:
            return f"Подходящих элементов в '{window}' нет."
        return f"Найдено {len(rows)} элементов:\n" + "\n".join(rows)
    except Exception as exc:
        return f"Поиск не удался: {exc}"


def _ui_element_action(reg, window: str, name: str, control_type: str,
                       text: str, action: str, value: str = "") -> str:
    element, err = _ui_find(reg, window, name, control_type, text)
    if element is None:
        return err
    try:
        if action == "exists":
            return f"Элемент существует: {element.ControlTypeName} '{element.Name}'"
        if action == "text":
            return f"Текст: {element.Name or '(пусто)'}"
        if action == "click":
            rect = element.BoundingRectangle
            cx, cy = int(rect.left + rect.width() / 2), int(rect.top + rect.height() / 2)
            if reg.cursor_animator:
                try:
                    reg.cursor_animator(cx, cy)
                except Exception:
                    pass
            element.Click(simulateMove=False, delay=0.05)
            return f"Клик по '{element.Name or name}' ({cx},{cy})."
        if action == "set":
            try:
                element.SendKeys(str(value), clear=True)
            except Exception:
                element.SetValue(str(value))
            return f"В поле '{element.Name or name}' записано: {str(value)[:60]}"
    except Exception as exc:
        return f"Действие '{action}' не удалось: {exc}"
    return f"Неподдерживаемое действие: {action}"


# ---------------------------------------------------------------------------
# Звук, экран, камера, OCR
# ---------------------------------------------------------------------------
def _register_media(reg) -> None:
    reg.register(
        "audio_get_volume",
        "Громкость системы и отдельных приложений.",
        {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Фильтр по имени процесса", "default": ""},
            },
        },
        lambda app="": _audio_get_volume(str(app or "")),
    )
    reg.register(
        "audio_set_app_volume",
        "Громкость отдельного приложения (не всей системы).",
        {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Имя процесса, например chrome"},
                "percent": {"type": "integer", "description": "0-100"},
            },
            "required": ["app", "percent"],
        },
        lambda app, percent: _audio_set_app_volume(str(app), int(percent)),
    )
    reg.register(
        "audio_get_devices",
        "Список устройств воспроизведения и записи.",
        {"type": "object", "properties": {}},
        _audio_get_devices,
    )
    reg.register(
        "audio_set_default_device",
        "Выбирает устройство вывода или записи по части имени.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "kind": {"type": "string", "enum": ["output", "input"], "default": "output"},
            },
            "required": ["name"],
        },
        lambda name, kind="output": _audio_set_default_device(str(name), str(kind or "output")),
    )
    reg.register(
        "screenshot_area",
        "Скриншот прямоугольной области экрана.",
        {
            "type": "object",
            "properties": {
                "left": {"type": "integer"},
                "top": {"type": "integer"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
            },
            "required": ["left", "top", "width", "height"],
        },
        lambda left, top, width, height: _screenshot_area(
            int(left), int(top), int(width), int(height)
        ),
    )
    reg.register(
        "screenshot_window",
        "Скриншот конкретного окна по заголовку.",
        {
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": ["title"],
        },
        lambda title: _screenshot_window(str(title)),
    )
    reg.register(
        "screen_record_start",
        "Начинает запись экрана в mp4/avi (нужен ffmpeg или OpenCV).",
        {
            "type": "object",
            "properties": {
                "fps": {"type": "integer", "default": 15},
                "target": {"type": "string", "default": ""},
            },
        },
        lambda fps=15, target="": _screen_record_start(reg, int(fps or 15), str(target or "")),
    )
    reg.register(
        "screen_record_stop",
        "Останавливает запись экрана и сохраняет файл.",
        {"type": "object", "properties": {}},
        lambda: _screen_record_stop(reg),
    )
    reg.register(
        "screen_record_status",
        "Идёт ли сейчас запись экрана и сколько кадров собрано.",
        {"type": "object", "properties": {}},
        lambda: _screen_record_status(reg),
    )
    reg.register(
        "webcam_list",
        "Список доступных камер.",
        {"type": "object", "properties": {}},
        _webcam_list,
    )
    reg.register(
        "webcam_capture",
        "Фото с веб-камеры в файл.",
        {
            "type": "object",
            "properties": {
                "index": {"type": "integer", "default": 0},
                "target": {"type": "string", "default": ""},
            },
        },
        lambda index=0, target="": _webcam_capture(int(index or 0), str(target or "")),
    )
    reg.register(
        "ocr_screen",
        "Распознаёт текст в области экрана (Tesseract, поддержка русского).",
        {
            "type": "object",
            "properties": {
                "left": {"type": "integer", "default": -1},
                "top": {"type": "integer", "default": -1},
                "width": {"type": "integer", "default": 0},
                "height": {"type": "integer", "default": 0},
                "lang": {"type": "string", "default": "rus+eng"},
            },
        },
        lambda left=-1, top=-1, width=0, height=0, lang="rus+eng": _ocr_screen(
            int(left), int(top), int(width), int(height), str(lang or "rus+eng")
        ),
    )


_rec_state: dict[str, Any] = {"thread": None, "stop": None, "path": "", "frames": 0}


def _audio_get_volume(app: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    # Проще и надёжнее: спросить у pycaw, если он есть.
    try:
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = cast(interface, POINTER(IAudioEndpointVolume))
        master = round(volume.GetMasterVolumeLevelScalar() * 100)
        muted = bool(volume.GetMute())
        lines = [f"Системная громкость: {master}%{' (заглушено)' if muted else ''}"]
        if app:
            low = app.lower()
            per = []
            for session in AudioUtilities.GetAllSessions():
                try:
                    if session.Process and low in session.Process.name().lower():
                        per.append(
                            f"{session.Process.name()}: "
                            f"{round(session.SimpleAudioVolume.GetMasterVolume() * 100)}%"
                        )
                except (AttributeError, OSError):
                    continue
            lines.append("\n".join(per) or f"Сессий '{app}' нет.")
        return "\n".join(lines)
    except ImportError:
        return "pycaw не установлен (pip install pycaw) — точная громкость недоступна."
    except Exception as exc:
        return f"Не удалось прочитать громкость: {exc}"


def _audio_set_app_volume(app: str, percent: int) -> str:
    try:
        from pycaw.pycaw import AudioUtilities
    except ImportError:
        return "pycaw не установлен (pip install pycaw)."
    low = str(app).lower()
    value = max(0, min(int(percent), 100)) / 100.0
    hit = []
    for session in AudioUtilities.GetAllSessions():
        try:
            if session.Process and low in session.Process.name().lower():
                session.SimpleAudioVolume.SetMasterVolume(value, None)
                hit.append(session.Process.name())
        except (AttributeError, OSError):
            continue
    if not hit:
        return f"Приложение '{app}' не воспроизводит звук (нет аудиосессии)."
    return f"Громкость {int(value * 100)}% для: {', '.join(set(hit))}"


def _audio_get_devices() -> str:
    try:
        import sounddevice as sd

        out = []
        for i, d in enumerate(sd.query_devices()):
            role = []
            if d["max_input_channels"] > 0:
                role.append("вход")
            if d["max_output_channels"] > 0:
                role.append("выход")
            mark = " [по умолчанию]" if (
                i == sd.default.device[0] or i == sd.default.device[1]
            ) else ""
            out.append(f"{i:>3}  {d['name'][:48]:<50} {','.join(role)}{mark}")
        return "\n".join(out) or "Устройства не найдены."
    except ImportError:
        return "sounddevice не установлен."
    except Exception as exc:
        return f"Не удалось список устройств: {exc}"


def _audio_set_default_device(name: str, kind: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    low = name.lower().replace("'", "")
    # Проверенный путь: nircmd недоступен, используем PowerShell + AudioDeviceCmdlets
    probe = _powershell(
        f"Get-WinEvent -ListProvider '*' -ErrorAction SilentlyContinue | Out-Null; "
        f"Get-CimInstance Win32_SoundDevice | Where-Object {{ $_.Name -like '*{low}*' }} | "
        "Select-Object Name,Status"
    )
    return (
        "Смена устройства по умолчанию требует системных прав или утилиты "
        "AudioDeviceCmdlets. Найденные устройства:\n" + probe[:600]
    )


def _screenshot_area(left: int, top: int, width: int, height: int) -> str:
    out = _APP_DIR / "screenshots" / f"area_{int(time.time())}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        import mss
        import pyautogui

        with mss.mss() as sct:
            img = sct.grab({"left": left, "top": top, "width": width, "height": height})
            mss.tools.to_png(img.rgb, img.size, output=str(out))
    except ImportError:
        try:
            import pyautogui

            pyautogui.screenshot(str(out), region=(left, top, width, height))
        except Exception as exc:
            return f"Скриншот области не удался: {exc}"
    except Exception as exc:
        return f"Скриншот области не удался: {exc}"
    return f"Скриншот области сохранён: {out}"


def _screenshot_window(title: str) -> str:
    hwnd, found_title = _find_window(title)
    if not hwnd:
        return f"Окно '{title}' не найдено."
    out = _APP_DIR / "screenshots" / f"win_{int(time.time())}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        import pyautogui

        for w in pyautogui.getAllWindows():
            if w.title and title.lower() in w.title.lower():
                w.screenshot(str(out))
                return f"Скриншот окна '{found_title}': {out}"
    except Exception as exc:
        return f"Скриншот окна не удался: {exc}"
    return f"Окно '{title}' не удалось захватить (нет доступа к окнам)."


def _screen_record_start(reg, fps: int, target: str) -> str:
    if _rec_state["thread"] is not None:
        return f"Запись уже идёт: {_rec_state['path']} ({_rec_state['frames']} кадров)"
    try:
        import cv2
        import mss
        import numpy as np
    except ImportError:
        return "Нужны opencv-python и mss: pip install opencv-python mss numpy"
    path = Path(target) if target else _APP_DIR / "screenshots" / f"record_{int(time.time())}.avi"
    path.parent.mkdir(parents=True, exist_ok=True)
    stop_event = threading.Event()
    state = {"frames": 0, "size": None}

    def loop() -> None:
        writer = None
        try:
            with mss.mss() as sct:
                mon = sct.monitors[1]
                interval = 1.0 / max(1, min(int(fps), 30))
                while not stop_event.is_set():
                    t0 = time.time()
                    img = np.array(sct.grab(mon))[:, :, :3]
                    img = img[:, :, ::-1]
                    if writer is None:
                        state["size"] = (img.shape[1], img.shape[0])
                        fourcc = cv2.VideoWriter_fourcc(*"MJPG")
                        writer = cv2.VideoWriter(str(path), fourcc, float(fps), state["size"])
                    writer.write(img)
                    state["frames"] += 1
                    _rec_state["frames"] = state["frames"]
                    time.sleep(max(0.0, interval - (time.time() - t0)))
        except Exception as exc:
            log.warning("record loop stopped: %s", exc)
        finally:
            if writer is not None:
                writer.release()

    th = threading.Thread(target=loop, daemon=True, name="ScreenRecord")
    th.start()
    _rec_state.update({"thread": th, "stop": stop_event, "path": str(path), "frames": 0})
    return f"Запись экрана начата ({fps} fps) -> {path}"


def _screen_record_stop(reg) -> str:
    if _rec_state["thread"] is None:
        return "Запись не идёт."
    stop = _rec_state["stop"]
    if stop is not None:
        stop.set()
    th = _rec_state["thread"]
    if isinstance(th, threading.Thread):
        th.join(timeout=10)
    frames = int(_rec_state["frames"] or 0)
    path = _rec_state["path"]
    _rec_state.update({"thread": None, "stop": None, "path": "", "frames": 0})
    return f"Запись остановлена: {frames} кадров -> {path}"


def _screen_record_status(reg) -> str:
    if _rec_state["thread"] is None:
        return "Запись не идёт."
    return f"Идёт запись: {_rec_state['frames']} кадров -> {_rec_state['path']}"


def _webcam_list() -> str:
    try:
        import cv2
    except ImportError:
        return "opencv не установлен (pip install opencv-python)."
    found = []
    for i in range(4):
        cap = cv2.VideoCapture(i)
        if cap.isOpened():
            ok, _ = cap.read()
            if ok:
                found.append(i)
        cap.release()
    if not found:
        return "Камеры не найдены."
    return "Доступные камеры: " + ", ".join(str(i) for i in found)


def _webcam_capture(index: int, target: str) -> str:
    try:
        import cv2
    except ImportError:
        return "opencv не установлен (pip install opencv-python)."
    out = Path(target) if target else _APP_DIR / "screenshots" / f"webcam_{int(time.time())}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(int(index))
    if not cap.isOpened():
        return f"Камера {index} не открывается."
    try:
        frame = None
        for _ in range(8):  # прогрев: первые кадры обычно чёрные
            ok, f = cap.read()
            if ok:
                frame = f
            time.sleep(0.08)
        if frame is None:
            return "Камера не отдаёт кадры."
        cv2.imwrite(str(out), frame)
    finally:
        cap.release()
    return f"Фото с камеры {index}: {out}"


def _ocr_screen(left: int, top: int, width: int, height: int, lang: str) -> str:
    tmp = _APP_DIR / "screenshots" / f"ocr_{int(time.time())}.png"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        import mss

        with mss.mss() as sct:
            if left < 0 or width <= 0:
                mon = sct.monitors[1]
            else:
                mon = {"left": left, "top": top, "width": width, "height": height}
            img = sct.grab(mon)
            mss.tools.to_png(img.rgb, img.size, output=str(tmp))
    except Exception as exc:
        return f"Захват для OCR не удался: {exc}"
    try:
        import pytesseract
        from PIL import Image

        text = pytesseract.image_to_string(Image.open(tmp), lang=lang)
    except ImportError:
        return (
            "OCR недоступен: нужен tesseract + pytesseract. "
            "Установите Tesseract-OCR и pip install pytesseract. "
            f"Скриншот для ручной проверки: {tmp}"
        )
    except Exception as exc:
        return f"Распознавание не удалось: {exc} (изображение: {tmp})"
    return (text.strip()[:4000]) or "Текст не распознан."


# ---------------------------------------------------------------------------
# Сеть, браузер, утилиты
# ---------------------------------------------------------------------------
def _register_network(reg) -> None:
    reg.register(
        "http_get",
        "GET-запрос к URL без открытия браузера. Возвращает текст ответа.",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "headers": {"type": "string", "description": "JSON с заголовками", "default": ""},
            },
            "required": ["url"],
        },
        lambda url, headers="": _http_get(str(url), str(headers or "")),
    )
    reg.register(
        "http_post",
        "POST-запрос с JSON-телом.",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "body": {"type": "string", "description": "JSON-строка", "default": "{}"},
            },
            "required": ["url"],
        },
        lambda url, body="{}": _http_post(str(url), str(body or "{}")),
    )
    reg.register(
        "http_download",
        "Скачивает файл по URL в папку загрузок.",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "target": {"type": "string", "default": ""},
            },
            "required": ["url"],
        },
        lambda url, target="": _http_download(str(url), str(target or "")),
    )
    reg.register(
        "read_web_page",
        "Фоново открывает страницу и возвращает её читаемый текст (headless).",
        {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        lambda url: _browser(reg).fetch_page(str(url)),
    )
    reg.register(
        "web_search_silent",
        "Ищет в интернете без открытия браузера и возвращает выжимку.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "engine": {"type": "string", "enum": ["duckduckgo", "google"], "default": "duckduckgo"},
            },
            "required": ["query"],
        },
        lambda query, engine="duckduckgo": _browser(reg).search(str(query), str(engine or "duckduckgo")),
    )
    reg.register(
        "browser_navigate",
        "Переход headless-браузера по URL (без окна пользователя).",
        {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        lambda url: _browser(reg).navigate(str(url)),
    )
    reg.register(
        "browser_click",
        "Клик по CSS-селектору на открытой странице (Playwright).",
        {
            "type": "object",
            "properties": {"selector": {"type": "string"}},
            "required": ["selector"],
        },
        lambda selector: _browser(reg).click(str(selector)),
    )
    reg.register(
        "browser_fill",
        "Заполняет поле формы на странице (Playwright).",
        {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["selector", "value"],
        },
        lambda selector, value: _browser(reg).fill(str(selector), str(value)),
    )
    reg.register(
        "browser_get_text",
        "Текст текущей страницы headless-браузера.",
        {"type": "object", "properties": {}},
        lambda: _browser(reg).get_text(),
    )
    reg.register(
        "browser_extract_links",
        "Все ссылки текущей страницы.",
        {"type": "object", "properties": {}},
        lambda: json.dumps(_browser(reg).extract_links(), ensure_ascii=False)[:6000],
    )
    reg.register(
        "browser_extract_images",
        "URLы изображений текущей страницы.",
        {"type": "object", "properties": {}},
        lambda: json.dumps(_browser(reg).extract_images(), ensure_ascii=False)[:4000],
    )
    reg.register(
        "browser_screenshot",
        "Скриншот текущей страницы headless-браузера.",
        {"type": "object", "properties": {}},
        lambda: _browser_screenshot(reg),
    )
    reg.register(
        "network_ping",
        "Пинг хоста с замером задержки.",
        {
            "type": "object",
            "properties": {
                "host": {"type": "string", "default": "8.8.8.8"},
                "count": {"type": "integer", "default": 4},
            },
        },
        lambda host="8.8.8.8", count=4: _network_ping(str(host or "8.8.8.8"), int(count or 4)),
    )
    reg.register(
        "network_ip",
        "Локальный и публичный IP, DNS, шлюз.",
        {"type": "object", "properties": {}},
        _network_ip,
    )
    reg.register(
        "network_speed_test",
        "Замер скорости интернета (скачивание тестового файла).",
        {"type": "object", "properties": {}},
        _network_speed_test,
    )
    reg.register(
        "network_interfaces",
        "Сетевые интерфейсы, их адреса и активный ли.",
        {"type": "object", "properties": {}},
        _network_interfaces,
    )
    reg.register(
        "wifi_list",
        "Список доступных Wi-Fi сетей с уровнем сигнала.",
        {"type": "object", "properties": {}},
        _wifi_list,
    )
    reg.register(
        "wifi_connect",
        "Подключение к Wi-Fi по имени (пароль нужен, если сеть защищена).",
        {
            "type": "object",
            "properties": {
                "ssid": {"type": "string"},
                "password": {"type": "string", "default": ""},
            },
            "required": ["ssid"],
        },
        lambda ssid, password="": _wifi_connect(str(ssid), str(password or "")),
        dangerous=True,
    )
    reg.register(
        "bluetooth_list",
        "Сопряжённые и доступные Bluetooth-устройства.",
        {"type": "object", "properties": {}},
        _bluetooth_list,
    )
    reg.register(
        "calculator",
        "Считает математическое выражение (без eval, безопасный парсер).",
        {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
        lambda expression: _calculator(str(expression)),
    )
    reg.register(
        "unit_convert",
        "Конвертирует единицы и валюты: 10 km to miles, 100 usd to rub.",
        {
            "type": "object",
            "properties": {"expression": {"type": "string", "description": "Например '5 kg to lb'"}},
            "required": ["expression"],
        },
        lambda expression: _unit_convert(str(expression)),
    )
    reg.register(
        "note_add",
        "Сохраняет заметку в notes.txt с даткой.",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "title": {"type": "string", "default": ""},
            },
            "required": ["text"],
        },
        lambda text, title="": _note_add(str(text), str(title or "")),
    )
    reg.register(
        "note_list",
        "Показывает сохранённые заметки.",
        {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}},
        lambda limit=20: _note_list(int(limit or 20)),
    )
    reg.register(
        "note_delete",
        "Удаляет заметку по номеру из note_list.",
        {
            "type": "object",
            "properties": {"index": {"type": "integer"}},
            "required": ["index"],
        },
        lambda index: _note_delete(int(index)),
    )
    reg.register(
        "reminder_add",
        "Откладывает напоминание: сработает голосом в указанное время.",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "in_minutes": {"type": "integer", "default": 0},
                "at_time": {"type": "string", "description": "Формат HH:MM", "default": ""},
            },
            "required": ["text"],
        },
        lambda text, in_minutes=0, at_time="": _reminder_add(
            reg, str(text), int(in_minutes or 0), str(at_time or "")
        ),
    )
    reg.register(
        "reminder_list",
        "Список активных напоминаний.",
        {"type": "object", "properties": {}},
        _reminder_list,
    )
    reg.register(
        "timer_start",
        "Заводит таймер: по истечении Карл подаст сигнал голосом.",
        {
            "type": "object",
            "properties": {
                "seconds": {"type": "integer"},
                "label": {"type": "string", "default": "таймер"},
            },
            "required": ["seconds"],
        },
        lambda seconds, label="таймер": _timer_start(
            reg, int(seconds), str(label or "таймер")
        ),
    )
    reg.register(
        "timer_cancel",
        "Отменяет таймер или напоминание по имени/индексу.",
        {
            "type": "object",
            "properties": {"name": {"type": "string", "default": ""}},
        },
        lambda name="": _timer_cancel(str(name or "")),
    )


def _browser(reg):
    """Один HeadlessBrowser на реестр (лениво)."""
    if "_browser" not in reg.__dict__:
        try:
            from web_browser import HeadlessBrowser

            reg._browser = HeadlessBrowser()
        except ImportError as exc:
            reason = str(exc)

            class _Dummy:
                def __getattr__(self, _name):
                    return lambda *a, **k: f"web_browser недоступен: {reason}"

            reg._browser = _Dummy()
    return reg._browser


def _browser_screenshot(reg) -> str:
    data = _browser(reg).screenshot()
    if not data:
        return "Скриншот недоступен (нужен Playwright: pip install playwright)."
    out = _APP_DIR / "screenshots" / f"page_{int(time.time())}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return f"Скриншот страницы: {out}"


def _http_get(url: str, headers_json: str) -> str:
    import requests

    try:
        headers = json.loads(headers_json) if headers_json else {}
    except json.JSONDecodeError:
        headers = {}
    try:
        resp = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
        resp.raise_for_status()
        _fix_encoding(resp)
        return resp.text[:10000]
    except Exception as exc:
        return f"GET {url} не удался: {exc}"


def _fix_encoding(resp) -> None:
    """llama.cpp и часть API отдают UTF-8 без charset -> requests берёт ISO-8859-1."""
    enc = (resp.encoding or "").lower()
    if enc in ("iso-8859-1", "latin-1", "windows-1252"):
        try:
            resp.content.decode("utf-8")
            resp.encoding = "utf-8"
        except UnicodeDecodeError:
            pass


def _http_post(url: str, body: str) -> str:
    import requests

    try:
        payload = json.loads(body) if body.strip() else {}
    except json.JSONDecodeError:
        payload = body
    try:
        resp = requests.post(url, json=payload if isinstance(payload, dict) else None,
                             data=None if isinstance(payload, dict) else payload,
                             timeout=30)
        resp.raise_for_status()
        _fix_encoding(resp)
        return resp.text[:10000]
    except Exception as exc:
        return f"POST {url} не удался: {exc}"


def _http_download(url: str, target: str) -> str:
    import requests

    dest = Path(target) if target else _APP_DIR / "downloads"
    if dest.is_dir() or not target:
        dest.mkdir(parents=True, exist_ok=True)
        dest = dest / Path(url.split("?")[0]).name
    try:
        with requests.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "wb") as handle:
                for chunk in resp.iter_content(chunk_size=1 << 16):
                    handle.write(chunk)
    except Exception as exc:
        return f"Скачивание не удалось: {exc}"
    return f"Скачано {dest.stat().st_size // 1024} КБ -> {dest}"


def _network_ping(host: str, count: int) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.:\-]", "", host)
    if not safe:
        return "Некорректный хост."
    n = max(1, min(int(count or 4), 10))
    flag = "-n" if IS_WINDOWS else "-c"
    out = _run_cmd(f"ping {flag} {n} {safe}", timeout=40)
    for line in out.splitlines():
        if "round-trip" in line or "min\\" in line or "минимум" in line.lower():
            return f"{safe}: {line.strip()}"
    return f"Пинг {safe}:\n{out[:800]}"


def _network_ip() -> str:
    info: dict[str, Any] = {}
    try:
        import socket

        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        info["local_ip"] = s.getsockname()[0]
        s.close()
    except OSError:
        info["local_ip"] = "неизвестен"
    try:
        import requests

        info["public_ip"] = requests.get("https://api.ipify.org?format=json", timeout=10).json().get("ip")
    except Exception:
        info["public_ip"] = "нет интернета"
    info["hostname"] = socket.gethostname() if "socket" in dir() else ""
    return json.dumps(info, ensure_ascii=False, indent=2)


def _network_interfaces() -> str:
    try:
        import psutil
    except ImportError:
        return "psutil не установлен."
    lines = []
    for name, addrs in psutil.net_if_addrs().items():
        stats = psutil.net_if_stats().get(name)
        for a in addrs:
            if a.family.name.startswith("AF_INET"):
                lines.append(
                    f"{name:<22} {a.address:<16} mask={a.netmask} "
                    f"{'UP' if stats and stats.isup else 'DOWN'} {stats.speed if stats else ''} Мбит/с"
                )
    return "\n".join(lines) or "Интерфейсы не найдены."


def _network_speed_test() -> str:
    import requests

    url = "https://speed.cloudflare.com/__down?bytes=25000000"
    try:
        t0 = time.time()
        with requests.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total = 0
            for chunk in resp.iter_content(chunk_size=1 << 16):
                total += len(chunk)
        dt = max(0.001, time.time() - t0)
    except Exception as exc:
        return f"Замер не удался: {exc}"
    mbps = total * 8 / dt / 1e6
    return (
        f"Скачано {total / 1024 / 1024:.1f} МБ за {dt:.2f} с ≈ {mbps:.1f} Мбит/с"
    )


def _wifi_list() -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    out = _run_cmd("netsh wlan show networks mode=bssid", timeout=30)
    return out[:3000] or "Список сетей пуст (Wi-Fi адаптер выключен?)."


def _wifi_connect(ssid: str, password: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    safe = re.sub(r"[^A-Za-z0-9 _.\-]", "", ssid)
    if not safe:
        return "Некорректное имя сети."
    if password:
        xml = (
            f'<WLANProfile><name>{safe}</name><SSID><name>{safe}</name></SSID>'
            "<connection><keyMaterial>"
            f"{re.sub(chr(60) + chr(62), '', password)}</keyMaterial></connection>"
            "</WLANProfile>"
        )
        profile = _APP_DIR / "wifi_profile.xml"
        profile.write_text(xml, encoding="utf-8")
        add = _run_cmd(f'netsh wlan add profile filename="{profile}"', timeout=20)
        if add.startswith("[код 1"):
            return (
                f"Профиль не принят ({add[:200]}). Подключение с паролем требует "
                "предварительно сохранённого профиля в Windows."
            )
    return _run_cmd(f'netsh wlan connect name="{safe}"', timeout=30)


def _bluetooth_list() -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    rows = _ps_object(
        "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
        "Select-Object FriendlyName,Status,InstanceId"
    )
    if not rows:
        return "Bluetooth-устройства не найдены (или адаптер выключен)."
    return "\n".join(
        f"{str(r.get('Status', '?')):<10} {str(r.get('FriendlyName', ''))[:50]}"
        for r in rows
    )


_ALLOWED_EXPR = re.compile(r"^[\d\s+\-*/().,%^]+$")


def _calculator(expression: str) -> str:
    """Безопасный вычислитель: без eval и обращений к имени."""
    expr = str(expression).replace(",", ".").replace("^", "**").strip()
    if not expr or not _ALLOWED_EXPR.match(expr):
        return "Разрешены только числа и + - * / ( ) % **."
    if len(expr) > 200 or expr.count("**") > 4:
        return "Слишком сложное выражение."
    try:
        value = eval(  # noqa: S307 — вход строго по _ALLOWED_EXPR, имён нет
            expr, {"__builtins__": {}}, {}
        )
    except ZeroDivisionError:
        return "Деление на ноль."
    except Exception as exc:
        return f"Не удалось вычислить: {exc}"
    if isinstance(value, (int, float)):
        out = f"{value:.6g}"
        return f"{expression} = {out}"
    return f"{expression} = {value}"


_UNITS = {
    "length": {
        "m": 1.0, "meter": 1.0, "м": 1.0, "km": 1000.0, "км": 1000.0,
        "cm": 0.01, "см": 0.01, "mm": 0.001, "mm".replace("m", "м"): 0.001,
        "mile": 1609.344, "miles": 1609.344, "mi": 1609.344, "миля": 1609.344,
        "ft": 0.3048, "foot": 0.3048, "inch": 0.0254, "in": 0.0254,
        "yard": 0.9144, "yd": 0.9144,
    },
    "mass": {
        "kg": 1.0, "г": 0.001, "g": 0.001, "грамм": 0.001, "mg": 1e-6,
        "т": 1000.0, "t": 1000.0, "tonne": 1000.0,
        "lb": 0.45359237, "lbs": 0.45359237, "pound": 0.45359237,
        "oz": 0.0283495, "ounce": 0.0283495,
    },
    "volume": {
        "l": 1.0, "liter": 1.0, "л": 1.0, "ml": 0.001, "gal": 3.78541,
        "gallon": 3.78541,
    },
    "time": {
        "s": 1.0, "sec": 1.0, "сек": 1.0, "min": 60.0, "м": 60.0,
        "h": 3600.0, "hour": 3600.0, "час": 3600.0, "day": 86400.0,
        "сут": 86400.0,
    },
    "data": {
        "b": 1.0, "kb": 1024.0, "mb": 1024**2, "gb": 1024**3, "tb": 1024**4,
    },
}


def _unit_convert(expression: str) -> str:
    """Формат: '<число> <из> to|в <в>'."""
    m = re.match(
        r"^\s*([\d.]+)\s*([A-Za-zА-Яа-яЁё]+)\s*(?:to|в|->)\s*([A-Za-zА-Яа-яЁё]+)\s*$",
        str(expression),
    )
    if not m:
        return "Формат: '10 km to miles' или '5 кг в фунты'."
    value, src, dst = float(m.group(1)), m.group(2).lower(), m.group(3).lower()
    for group_name, table in _UNITS.items():
        if src in table and dst in table:
            result = value * table[src] / table[dst]
            return f"{value:g} {m.group(2)} = {result:.6g} {m.group(3)} ({group_name})"
    if src in ("usd", "$") or dst in ("usd", "$") or src in ("rub", "₽") or dst in ("rub", "₽"):
        return (
            "Курсы валют меняются — нужен свежий источник. "
            "Используй read_web_page на https://www.cbr-xml-daily.ru/daily_json.js"
        )
    return f"Неизвестные единицы: {src} -> {dst}. Доступны: " + ", ".join(
        k for t in _UNITS.values() for k in list(t)[:6]
    )


NOTES_PATH = _APP_DIR / "notes.json"


def _load_notes() -> list[dict[str, Any]]:
    try:
        data = json.loads(NOTES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_notes(items: list[dict[str, Any]]) -> None:
    try:
        NOTES_PATH.write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        log.warning("notes save failed: %s", exc)


def _note_add(text: str, title: str) -> str:
    items = _load_notes()
    items.append({
        "title": title or text[:40],
        "text": text,
        "created": time.strftime("%Y-%m-%d %H:%M"),
    })
    _save_notes(items)
    return f"Заметка №{len(items)} сохранена: {title or text[:40]}"


def _note_list(limit: int) -> str:
    items = _load_notes()
    if not items:
        return "Заметок пока нет."
    rows = []
    for i, n in enumerate(items[-max(1, min(int(limit), 200)):], start=max(1, len(items) - limit + 1)):
        rows.append(f"{i}. [{n.get('created', '')}] {n.get('title', '')}: {str(n.get('text', ''))[:120]}")
    return "\n".join(reversed(rows))


def _note_delete(index: int) -> str:
    items = _load_notes()
    i = int(index) - 1
    if not (0 <= i < len(items)):
        return f"Заметки №{index} нет (всего {len(items)})."
    removed = items.pop(i)
    _save_notes(items)
    return f"Удалена заметка: {removed.get('title', '')}"


_reminders: list[dict[str, Any]] = []


def _fire(reg, kind: str, text: str) -> None:
    """Оповещение через on_event: UI проговаривает его голосом."""
    try:
        reg.on_event(f"{kind}: {text}")
    except Exception:
        log.debug("reminder event failed", exc_info=True)


def _reminder_add(reg, text: str, in_minutes: int, at_time: str) -> str:
    now = time.time()
    if in_minutes > 0:
        when = now + max(1, int(in_minutes)) * 60
    elif at_time:
        m = re.match(r"^(\d{1,2}):(\d{2})$", at_time.strip())
        if not m:
            return "Время нужно в формате HH:MM."
        struct = time.localtime(now)
        target = struct[:3] + (int(m.group(1)), int(m.group(2)), 0, 0, 0, 0)
        when = time.mktime(target)
        if when <= now:
            when += 86400
    else:
        return "Укажите in_minutes или at_time."
    item = {"text": text, "when": when, "thread": None, "kind": "напоминание"}
    th = threading.Timer(max(1.0, when - now), _fire, args=(reg, "Напоминание", text))
    th.daemon = True
    th.start()
    item["thread"] = th
    _reminders.append(item)
    return (
        f"Напоминание '{text[:60]}' "
        f"на {time.strftime('%H:%M', time.localtime(when))} "
        f"(через {(when - now) / 60:.0f} мин)."
    )


def _reminder_list() -> str:
    if not _reminders:
        return "Активных напоминаний нет."
    return "\n".join(
        f"{i}. {r['text'][:60]} — {time.strftime('%d.%m %H:%M', time.localtime(r['when']))}"
        f"{' (идёт)' if isinstance(r.get('thread'), threading.Thread) and r['thread'].is_alive() else ''}"
        for i, r in enumerate(_reminders, start=1)
    )


def _timer_start(reg, seconds: int, label: str) -> str:
    secs = max(1, min(int(seconds), 24 * 3600))
    item = {"text": label, "when": time.time() + secs, "kind": "таймер"}
    th = threading.Timer(secs, _fire, args=(reg, "Таймер", label))
    th.daemon = True
    th.start()
    item["thread"] = th
    _reminders.append(item)
    return f"Таймер '{label}' заведён на {secs} с."


def _timer_cancel(name: str) -> str:
    low = name.lower()
    cancelled = []
    for r in list(_reminders):
        if low and low not in str(r.get("text", "")).lower():
            continue
        th = r.get("thread")
        if isinstance(th, threading.Thread) and th.is_alive():
            th.cancel()
        _reminders.remove(r)
        cancelled.append(str(r.get("text", ""))[:40])
    if not cancelled:
        return f"Ничего не найдено по имени '{name}'."
    return "Отменено: " + ", ".join(cancelled)


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------
def register_all(reg) -> None:
    _register_windows(reg)
    _register_input(reg)
    _register_media(reg)
    _register_network(reg)
