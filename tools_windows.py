"""Оконные инструменты Windows: поиск, фокус, сворачивание, перемещение, размеры.

Вынесено в отдельный модуль для восстановления после сбоя правок tools_system.
Все функции — обычные коллбэки, вызываются через reg.register().
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

IS_WINDOWS = platform.system() == "Windows"
_APP_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Вспомогательные
# ---------------------------------------------------------------------------
def _find_window(title: str, pid: int = 0) -> tuple[int, str]:
    """Возвращает (hwnd, заголовок) первого подходящего видимого окна."""
    if not IS_WINDOWS:
        return 0, ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        found: list[tuple[int, str]] = []

        EnumWindowsProc = ctypes.WINFUNCTYPE(  # noqa: N806
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p
        )

        def cb(hwnd, _lparam) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if title and title.lower() not in buf.value.lower():
                return True
            if pid:
                wpid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
                if wpid.value != pid:
                    return True
            found.append((int(hwnd), buf.value))
            return True

        user32.EnumWindows(EnumWindowsProc(cb), 0)
        if found:
            return found[0]
    except Exception as exc:
        log.debug("EnumWindows failed: %s", exc)
    return 0, ""


def _run_cmd(command: str, timeout: int = 60) -> str:
    try:
        proc = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            errors="replace", timeout=max(1, min(int(timeout or 60), 600)),
            cwd=str(_APP_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return f"Прервано по таймауту ({timeout} с)."
    except OSError as exc:
        return f"Не удалось выполнить: {exc}"
    out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    head = f"[код {proc.returncode}]"
    return f"{head}\n{out[:8000]}" if out else head


def _powershell(script: str, timeout: int = 60) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    safe = script.replace("'", "'")
    return _run_cmd(
        f'powershell -NoProfile -ExecutionPolicy Bypass -Command '
        f'"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {safe}"',
        timeout=timeout,
    )


def _ps_object(script: str, timeout: int = 60) -> list[dict[str, Any]]:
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


# ---------------------------------------------------------------------------
# Регистрация инструментов
# ---------------------------------------------------------------------------
def _register_windows(reg) -> None:
    no = {"type": "object", "properties": {}, "additionalProperties": False}

    reg.register(
        "window_list",
        "Список открытых окон с заголовками, PID и размерами.",
        {"type": "object", "properties": {"filter": {"type": "string", "default": ""}}},
        lambda filter="": _window_list(str(filter or "")),
    )
    reg.register(
        "window_focus",
        "Активирует окно по части заголовка или PID.",
        {"type": "object", "properties": {"title": {"type": "string"}, "pid": {"type": "integer", "default": 0}}},
        lambda title, pid=0: _window_focus(str(title or ""), int(pid or 0)),
    )
    reg.register(
        "window_minimize",
        "Сворачивает окно в трей.",
        {"type": "object", "properties": {"title": {"type": "string"}}},
        lambda title: _window_state(title, "minimize"),
    )
    reg.register(
        "window_maximize",
        "Разворачивает окно на весь экран.",
        {"type": "object", "properties": {"title": {"type": "string"}}},
        lambda title: _window_state(title, "maximize"),
    )
    reg.register(
        "window_restore",
        "Восстанавливает окно из свёрнутого/развёрнутого состояния.",
        {"type": "object", "properties": {"title": {"type": "string"}}},
        lambda title: _window_state(title, "restore"),
    )
    reg.register(
        "window_close",
        "Закрывает окно (как крестик).",
        {"type": "object", "properties": {"title": {"type": "string"}}},
        lambda title: _window_state(title, "close"),
        dangerous=True,
    )
    reg.register(
        "window_move",
        "Перемещает окно в заданные координаты.",
        {"type": "object", "properties": {"title": {"type": "string"}, "x": {"type": "integer"}, "y": {"type": "integer"}}},
        lambda title, x, y: _window_move(title, int(x), int(y)),
    )
    reg.register(
        "window_resize",
        "Меняет размер окна в пикселях.",
        {"type": "object", "properties": {"title": {"type": "string"}, "width": {"type": "integer"}, "height": {"type": "integer"}}},
        lambda title, width, height: _window_resize(title, int(width), int(height)),
    )
    reg.register(
        "window_get_info",
        "Координаты, размер, активный ли процесс, класс окна.",
        {"type": "object", "properties": {"title": {"type": "string", "default": ""}}},
        lambda title="": _window_get_info(str(title or "")),
    )
    reg.register(
        "window_list_by_pid",
        "Все окна указанного процесса.",
        {"type": "object", "properties": {"pid": {"type": "integer"}}},
        lambda pid: _window_list_by_pid(int(pid)),
    )
    reg.register(
        "desktop_list",
        "Список виртуальных рабочих столов Windows.",
        no,
        _desktop_list,
    )
    reg.register(
        "desktop_switch",
        "Переключает на виртуальный рабочий стол по индексу.",
        {"type": "object", "properties": {"index": {"type": "integer"}}},
        lambda index: _desktop_switch(int(index)),
    )
    reg.register(
        "screen_list",
        "Все мониторы: разрешение, положение, основной ли.",
        no,
        _screen_list,
    )
    reg.register(
        "screen_set_resolution",
        "Меняет разрешение экрана (Windows).",
        {"type": "object", "properties": {"width": {"type": "integer"}, "height": {"type": "integer"}}},
        lambda width, height: _screen_set_resolution(int(width), int(height)),
        dangerous=True,
    )
    reg.register(
        "disk_usage",
        "Заполненность всех дисков.",
        no,
        _disk_usage,
    )
    reg.register(
        "disk_free_space",
        "Свободное место на указанном диске.",
        {"type": "object", "properties": {"drive": {"type": "string", "default": "C:"}}},
        lambda drive="C:": _disk_free(str(drive or "C:")),
    )
    reg.register(
        "service_list",
        "Службы Windows: running/stopped.",
        {
            "type": "object",
            "properties": {
                "filter": {"type": "string", "default": ""},
                "state": {"type": "string", "default": ""},
            },
        },
        lambda filter="", state="": _service_list(str(filter or ""), str(state or "")),
    )
    reg.register(
        "service_control",
        "Запуск/остановка/перезапуск службы Windows.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "action": {"type": "string", "enum": ["start", "stop", "restart", "status"], "default": "status"},
            },
            "required": ["name"],
        },
        lambda name, action="status": _service_control(str(name), str(action or "status")),
        dangerous=True,
    )
    reg.register(
        "startup_list",
        "Программы в автозагрузке.",
        no,
        _startup_list,
    )
    reg.register(
        "startup_add",
        "Добавляет программу в автозагрузку.",
        {"type": "object", "properties": {"name": {"type": "string"}, "command": {"type": "string"}}},
        lambda name, command: _startup_add(str(name), str(command)),
        dangerous=True,
    )
    reg.register(
        "startup_remove",
        "Убирает программу из автозагрузки.",
        {"type": "object", "properties": {"name": {"type": "string"}}},
        lambda name: _startup_remove(str(name)),
        dangerous=True,
    )
    reg.register(
        "process_spawn",
        "Запускает программу без ожидания.",
        {"type": "object", "properties": {"command": {"type": "string"}, "args": {"type": "string", "default": ""}, "working_dir": {"type": "string", "default": ""}}},
        lambda command, args="", working_dir="": _process_spawn(str(command), str(args or ""), str(working_dir or "")),
    )
    reg.register(
        "process_restart",
        "Перезапускает процесс по имени.",
        {"type": "object", "properties": {"name": {"type": "string"}}},
        lambda name: _process_restart(str(name)),
        dangerous=True,
    )
    reg.register(
        "monitor_stats",
        "Мгновенные метрики: CPU, RAM, GPU, диски.",
        no,
        _monitor_stats,
    )
    reg.register(
        "gpu_status",
        "Состояние видеокарты: загрузка, память, температуры.",
        no,
        _gpu_status,
    )


# ---------------------------------------------------------------------------
# Реализации
# ---------------------------------------------------------------------------
def _window_list(filter_text: str) -> str:
    rows = _ps_object(
        "Get-Process | Where-Object {$_.MainWindowTitle -ne ''} | "
        "Select-Object Id,ProcessName,MainWindowTitle"
    )
    if not rows:
        return "Окон с заголовком не найдено."
    low = filter_text.lower()
    lines: list[str] = []
    for r in rows:
        title = str(r.get("MainWindowTitle", ""))
        name = str(r.get("ProcessName", ""))
        if low and low not in title.lower() and low not in name.lower():
            continue
        lines.append(f"{r.get('Id', '?'):>7}  {name:<22} {title[:70]}")
    if not lines:
        return f"Окон по фильтру '{filter_text}' нет."
    return f"Окон: {len(lines)}\n" + "\n".join(lines[:60])


def _window_focus(title: str, pid: int = 0) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    hwnd, found_title = _find_window(title, pid)
    if not hwnd:
        return f"Окно '{title or pid}' не найдено."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        SW_RESTORE = 9  # noqa: N806
        user32.ShowWindow(hwnd, SW_RESTORE)
        ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
        ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
    except Exception as exc:
        return f"Не удалось активировать окно: {exc}"
    return f"Окно активно: {found_title}"


def _window_state(title: str, state: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    hwnd, found_title = _find_window(title)
    if not hwnd:
        return f"Окно '{title}' не найдено."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        codes = {"minimize": 6, "maximize": 3, "restore": 9, "close": None}
        if state == "close":
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
            return f"Окно закрывается: {found_title}"
        user32.ShowWindow(hwnd, codes[state])
    except Exception as exc:
        return f"Действие с окном не удалось: {exc}"
    return f"Окно '{found_title}': {state}"


def _window_move(title: str, x: int, y: int) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    hwnd, found_title = _find_window(title)
    if not hwnd:
        return f"Окно '{title}' не найдено."
    try:
        import ctypes

        user32 = ctypes.windll.user32

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        user32.SetWindowPos(hwnd, 0, int(x), int(y), w, h, 0x0040)
    except Exception as exc:
        return f"Перемещение не удалось: {exc}"
    return f"Окно '{found_title}' перемещено в ({x}, {y})."


def _window_resize(title: str, width: int, height: int) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    hwnd, found_title = _find_window(title)
    if not hwnd:
        return f"Окно '{title}' не найдено."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.SetWindowPos(hwnd, 0, 0, 0, int(width), int(height), 0x0001)
    except Exception as exc:
        return f"Размер не удалось: {exc}"
    return f"Окно '{found_title}': {width}x{height}."


def _window_get_info(title: str) -> str:
    if not IS_WINDOWS:
        return json.dumps({"error": "Только Windows."}, indent=2)
    hwnd, found_title = _find_window(title)
    if not hwnd:
        return f"Окно '{title}' не найдено."
    try:
        import ctypes

        user32 = ctypes.windll.user32

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        info = {
            "hwnd": hwnd, "title": found_title, "pid": pid.value,
            "left": rect.left, "top": rect.top,
            "width": rect.right - rect.left, "height": rect.bottom - rect.top,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "foreground": int(user32.GetForegroundWindow()) == hwnd,
        }
    except Exception as exc:
        return f"Не удалось: {exc}"
    return json.dumps(info, ensure_ascii=False, indent=2)


def _window_list_by_pid(pid: int) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        found: list[str] = []
        Proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)  # noqa: N806

        def cb(hwnd, _l) -> bool:
            wpid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value == pid and user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    found.append(f"hwnd={int(hwnd)}: {buf.value}")
            return True

        user32.EnumWindows(Proc(cb), 0)
    except Exception as exc:
        return f"Ошибка: {exc}"
    if not found:
        return f"У процесса {pid} нет видимых окон."
    return f"Окон процесса {pid}: {len(found)}\n" + "\n".join(found)


def _desktop_list() -> str:
    return (
        "Переключение рабочих столов: Win+Ctrl+Стрелка влево/вправо. "
        "Список через публичный API Windows недоступен."
    )


def _desktop_switch(index: int) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    return (
        "Прямой смены стола по индексу нет — используется Win+Ctrl+Стрелка. "
        f"Нажмите её {abs(int(index))} раз."
    )


def _screen_list() -> str:
    try:
        import mss

        with mss.mss() as sct:
            mons = sct.monitors
    except ImportError:
        return "mss не установлен (pip install mss)."
    except Exception as exc:
        return f"Ошибка: {exc}"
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
    out = _powershell(
        f"Set-DisplayResolution -Width {int(width)} -Height {int(height)} -Force"
    )
    if "не распознано" in out or "not recognized" in out.lower():
        return "Нужны права администратора. Параметры → Дисплей."
    return f"Разрешение {width}x{height}: {out[:200]}"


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
        return "Службы не найдены (нужен администратор)."
    return "\n".join(
        f"{str(r.get('Status', '?')):<10} {str(r.get('Name', '')):<32} {str(r.get('DisplayName', ''))[:50]}"
        for r in rows
    )


def _service_control(name: str, action: str) -> str:
    import re as _re

    safe = _re.sub(r"[^A-Za-z0-9_.\-]", "", name)
    if not safe:
        return "Некорректное имя службы."
    mapping = {"start": "Start-Service", "stop": "Stop-Service",
               "restart": "Restart-Service", "status": "Get-Service"}
    cmd = mapping.get(action, "Get-Service")
    out = _powershell(f"{cmd} -Name '{safe}' | Format-List Name,DisplayName,Status")
    if action in ("stop", "restart") and "Не найден" in out:
        return f"Нужен администратор для '{safe}'."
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
        except OSError:
            pass
    startup = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if startup.is_dir():
        for f in startup.iterdir():
            lines.append(f"[папка] {f.name}")
    return "\n".join(lines[:60]) or "Автозагрузка пуста."


def _startup_add(name: str, command: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    import winreg

    safe = re.sub(r"[^A-Za-z0-9_.\- ]", "", name)[:40] or "jarvis_item"
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE,
        )
        winreg.SetValueEx(key, safe, 0, winreg.REG_SZ, str(command))
        winreg.CloseKey(key)
    except OSError as exc:
        return f"Не удалось добавить: {exc}"
    return f"Автозагрузка: {safe} -> {command}"


def _startup_remove(name: str) -> str:
    if not IS_WINDOWS:
        return "Только Windows."
    import winreg
    import re as _re

    safe = _re.sub(r"[^A-Za-z0-9_.\- ]", "", name)[:40]
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE,
        )
        winreg.DeleteValue(key, safe)
        winreg.CloseKey(key)
    except FileNotFoundError:
        return f"'{safe}' не найдена в автозагрузке."
    except OSError as exc:
        return f"Не удалось удалить: {exc}"
    return f"Убрано из автозагрузки: {safe}"


def _process_spawn(command: str, args: str, working_dir: str) -> str:
    exe = shutil.which(command) or command
    parts = [exe] + ([a for a in args.split() if a] if args else [])
    try:
        subprocess.Popen(  # noqa: S603
            parts, cwd=working_dir or str(_APP_DIR),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except OSError as exc:
        return f"Не удалось: '{command}': {exc}"
    return f"Запущено: {command}"


def _process_restart(name: str) -> str:
    import psutil

    target = Path(name).stem.lower()
    restarted: list[str] = []
    for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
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
    import psutil

    vm = psutil.virtual_memory()
    info: dict[str, Any] = {
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "cpu_count": psutil.cpu_count(logical=True),
        "ram_used_gb": round(vm.used / 1024**3, 2),
        "ram_percent": vm.percent,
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
        "name": parts[0], "util_percent": parts[1],
        "vram_used_mib": parts[2], "vram_total_mib": parts[3],
        "temperature": parts[4],
    }


def _gpu_status() -> str:
    gpu = _gpu_raw()
    if not gpu:
        return "nvidia-smi не найден — NVIDIA отсутствует."
    exe = shutil.which("nvidia-smi")
    lines = [
        f"{gpu['name']}: загрузка {gpu['util_percent']}%, "
        f"VRAM {gpu['vram_used_mib']}/{gpu['vram_total_mib']} МиБ, "
        f"температура {gpu['temperature']}°C"
    ]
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
def register_all(reg) -> None:
    """Точка входа: навешивает оконные инструменты на ToolRegistry."""
    _register_windows(reg)
