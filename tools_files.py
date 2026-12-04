"""Расширенный арсенал: файлы, код, терминал, Git.

Модуль регистрирует инструменты прямо в ToolRegistry, поэтому os_control.py
остаётся читаемым. Все функции здесь — обычные коллбэки, получают только
аргументы из JSON-схемы.

Причина выноса: 127 инструментов в одном файле = 5000 строк, в них невозможно
навигировать, а правка одного цепляет остальные.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

IS_WINDOWS = platform.system() == "Windows"

# Коробка, за пределы которой не ходят файловые инструменты без явного пути.
_APP_DIR = Path(__file__).resolve().parent


def _resolve(raw: str) -> Path:
    """Разворачивает относительный путь от папки приложения."""
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = _APP_DIR / path
    return path


def _run_cmd(command: str, timeout: int = 60) -> str:
    """Запуск команды с захватом вывода (для git и прочих CLI)."""
    try:
        proc = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            errors="replace", timeout=max(1, min(int(timeout or 60), 300)),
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


def _glob_files(root: Path, pattern: str, limit: int = 500) -> list[Path]:
    """Рекурсивный поиск по маске с проходом мимо мусорных папок."""
    skip = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist",
            "build", ".cache", "site-packages", ".pytest_cache", "runtime"}
    found: list[Path] = []
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
            for fn in filenames:
                if Path(fn).match(pattern):
                    found.append(Path(dirpath) / fn)
                    if len(found) >= limit:
                        return found
    except OSError:
        pass
    return found


# ---------------------------------------------------------------------------
# Файлы и код
# ---------------------------------------------------------------------------
def _register_files(reg) -> None:
    reg.register(
        "file_search",
        "Ищет текст в файлах по содержимому (как grep). Возвращает файл, строку и совпадение.",
        {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Искомый текст или регулярка"},
                "path": {"type": "string", "description": "Папка поиска", "default": "."},
                "glob": {"type": "string", "description": "Маска файлов", "default": "*.py"},
                "regex": {"type": "boolean", "description": "Считать pattern регуляркой", "default": False},
            },
            "required": ["pattern"],
        },
        lambda pattern, path=".", glob="*.py", regex=False: _file_search(
            pattern, path, glob, bool(regex)
        ),
    )
    reg.register(
        "file_glob",
        "Ищет файлы по имени/маске, обходит node_modules и .git.",
        {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Маска, например *.json"},
                "path": {"type": "string", "default": "."},
            },
            "required": ["pattern"],
        },
        lambda pattern, path=".": _file_glob(pattern, path),
    )
    reg.register(
        "file_tree",
        "Дерево директории с размерами файлов и глубиной.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "depth": {"type": "integer", "default": 2},
            },
        },
        lambda path=".", depth=2: _file_tree(path, int(depth or 2)),
    )
    reg.register(
        "file_diff",
        "Сравнивает два файла и возвращает unified diff.",
        {
            "type": "object",
            "properties": {
                "left": {"type": "string", "description": "Первый файл"},
                "right": {"type": "string", "description": "Второй файл"},
            },
            "required": ["left", "right"],
        },
        lambda left, right: _file_diff(left, right),
    )
    reg.register(
        "file_compress",
        "Упаковывает файл или папку в zip-архив.",
        {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Файл или папка"},
                "target": {"type": "string", "description": "Имя архива .zip"},
            },
            "required": ["source"],
        },
        lambda source, target="": _file_compress(source, target),
    )
    reg.register(
        "file_extract",
        "Распаковывает zip-архив в папку.",
        {
            "type": "object",
            "properties": {
                "archive": {"type": "string"},
                "target": {"type": "string", "default": "."},
            },
            "required": ["archive"],
        },
        lambda archive, target=".": _file_extract(archive, target),
    )
    reg.register(
        "file_copy",
        "Копирует файл или папку в новое место.",
        {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "target": {"type": "string"},
            },
            "required": ["source", "target"],
        },
        lambda source, target: _file_copy(source, target),
        dangerous=True,
    )
    reg.register(
        "file_move",
        "Перемещает или переименовывает файл/папку.",
        {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "target": {"type": "string"},
            },
            "required": ["source", "target"],
        },
        lambda source, target: _file_move(source, target),
        dangerous=True,
    )
    reg.register(
        "file_delete",
        "Удаляет файл или папку (папку со содержимым).",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        lambda path: _file_delete(path),
        dangerous=True,
    )
    reg.register(
        "file_create_dir",
        "Создаёт папку вместе со всеми промежуточными.",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        lambda path: _file_create_dir(path),
    )
    reg.register(
        "file_remove_dir",
        "Удаляет пустую папку.",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        lambda path: _file_remove_dir(path),
        dangerous=True,
    )
    reg.register(
        "file_append",
        "Дописывает текст в конец файла, создавая файл при необходимости.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["path", "text"],
        },
        lambda path, text: _file_append(path, text),
    )
    reg.register(
        "file_get_metadata",
        "Метаданные файла: размер, даты, права, md5, тип.",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        lambda path: _file_get_metadata(path),
    )
    reg.register(
        "file_set_permissions",
        "Меняет права доступа к файлу (chmod на Unix, read-only на Windows).",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "mode": {"type": "string", "description": "Восьмеричный режим, например 644", "default": "644"},
                "read_only": {"type": "boolean", "default": False},
            },
            "required": ["path"],
        },
        lambda path, mode="644", read_only=False: _file_set_permissions(
            path, str(mode), bool(read_only)
        ),
        dangerous=True,
    )
    reg.register(
        "file_read_logs",
        "Читает хвост лог-файла приложения (jarvis/llama-server/crash).",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Имя лога", "default": "jarvis.log"},
                "lines": {"type": "integer", "default": 50},
            },
        },
        lambda name="jarvis.log", lines=50: _file_read_logs(str(name), int(lines or 50)),
    )


def _file_search(pattern: str, path: str, glob: str, regex: bool) -> str:
    import re as _re

    root = _resolve(path)
    if not root.exists():
        return f"Папка не найдена: {root}"
    if root.is_file():
        root = root.parent
    try:
        matcher = _re.compile(pattern if regex else _re.escape(pattern))
    except _re.error as exc:
        return f"Некорректная регулярка: {exc}"
    hits: list[str] = []
    scanned = 0
    for f in _glob_files(root, glob, limit=2000):
        scanned += 1
        try:
            if f.stat().st_size > 3_000_000:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), start=1):
            if matcher.search(line):
                try:
                    rel = str(f.relative_to(root))
                except ValueError:
                    rel = str(f)
                hits.append(f"{rel}:{n}: {line.strip()[:160]}")
                break
        if len(hits) >= 120:
            break
    if not hits:
        return f"Совпадений нет ({pattern}) — просмотрено файлов: {scanned}."
    return f"Найдено {len(hits)} файлов с совпадением '{pattern}':\n" + "\n".join(hits)


def _file_glob(pattern: str, path: str) -> str:
    root = _resolve(path)
    if not root.exists():
        return f"Папка не найдена: {root}"
    found = _glob_files(root, pattern, limit=300)
    if not found:
        return f"Файлы по маске '{pattern}' не найдены."
    return "\n".join(str(f) for f in found)


def _file_tree(path: str, depth: int) -> str:
    root = _resolve(path)
    if not root.is_dir():
        return f"Не папка: {root}"
    depth = max(1, min(int(depth or 2), 6))
    skip = {"node_modules", ".git", "__pycache__", ".venv", "venv", "runtime", "build"}
    lines: list[str] = [root.name + "/"]

    def walk(directory: Path, prefix: str, level: int) -> None:
        if level > depth:
            return
        try:
            entries = sorted(
                directory.iterdir(), key=lambda p: (p.is_file(), p.name.lower())
            )
        except OSError:
            return
        entries = [e for e in entries if e.name not in skip]
        for i, e in enumerate(entries[:40]):
            last = i == len(entries) - 1
            connector = "└── " if last else "├── "
            if e.is_dir():
                lines.append(f"{prefix}{connector}{e.name}/")
                walk(e, prefix + ("    " if last else "│   "), level + 1)
            else:
                try:
                    size = f" ({e.stat().st_size // 1024} КБ)"
                except OSError:
                    size = ""
                lines.append(f"{prefix}{connector}{e.name}{size}")

    walk(root, "", 1)
    return "\n".join(lines[:400])


def _file_diff(left: str, right: str) -> str:
    l, r = _resolve(left), _resolve(right)
    if not l.exists() or not r.exists():
        return "Один из файлов не найден."
    a = l.read_text(encoding="utf-8", errors="ignore").splitlines()
    b = r.read_text(encoding="utf-8", errors="ignore").splitlines()
    out = list(difflib.unified_diff(a, b, fromfile=str(l), tofile=str(r), lineterm=""))
    if not out:
        return "Файлы идентичны."
    return "\n".join(out[:300])


def _file_compress(source: str, target: str) -> str:
    src = _resolve(source)
    if not src.exists():
        return f"Источник не найден: {src}"
    dst = _resolve(target) if target else src.with_suffix(".zip")
    if dst.suffix.lower() != ".zip":
        dst = dst.with_suffix(".zip")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
        if src.is_file():
            zf.write(src, src.name)
        else:
            for f in src.rglob("*"):
                if f.is_file():
                    zf.write(f, f.relative_to(src))
    return f"Архив создан: {dst} ({dst.stat().st_size // 1024} КБ)."


def _file_extract(archive: str, target: str) -> str:
    src = _resolve(archive)
    if not src.exists():
        return f"Архив не найден: {src}"
    dst = _resolve(target)
    dst.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(src) as zf:
            names = zf.namelist()
            # Защита от Zip Slip: ничего не пишем за пределы целевой папки.
            base = dst.resolve()
            for n in names:
                out = (dst / n).resolve()
                if not str(out).startswith(str(base)):
                    return f"Архив содержит опасный путь: {n}"
            zf.extractall(dst)
    except zipfile.BadZipFile:
        return "Файл не является корректным zip-архивом."
    return f"Распаковано {len(names)} файлов в {dst}."


def _file_copy(source: str, target: str) -> str:
    src, dst = _resolve(source), _resolve(target)
    if not src.exists():
        return f"Источник не найден: {src}"
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_dir():
            dst = dst / src.name
        shutil.copy2(src, dst)
    return f"Скопировано: {src} -> {dst}"


def _file_move(source: str, target: str) -> str:
    src, dst = _resolve(source), _resolve(target)
    if not src.exists():
        return f"Источник не найден: {src}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"Перемещено: {src} -> {dst}"


def _file_delete(path: str) -> str:
    p = _resolve(path)
    if not p.exists():
        return f"Объект не найден: {p}"
    system_root = str(Path(os.environ.get("SystemRoot", "C:\\Windows")).resolve()).lower()
    if str(p.resolve()).lower().rstrip("\\") in (
        p.resolve().drive.lower(),
        system_root,
        str(Path(os.environ.get("ProgramFiles", "C:\\Program Files")).resolve()).lower(),
    ):
        return "Удаление системной папки запрещено."
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return f"Удалено: {p}"


def _file_create_dir(path: str) -> str:
    p = _resolve(path)
    p.mkdir(parents=True, exist_ok=True)
    return f"Папка создана: {p}"


def _file_remove_dir(path: str) -> str:
    p = _resolve(path)
    if not p.is_dir():
        return f"Это не папка: {p}"
    try:
        p.rmdir()
    except OSError as exc:
        return f"Папка не пуста или занята: {exc}"
    return f"Пустая папка удалена: {p}"


def _file_append(path: str, text: str) -> str:
    p = _resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as handle:
        handle.write(str(text))
    return f"Дописано в {p} (+{len(str(text))} символов)."


def _file_get_metadata(path: str) -> str:
    p = _resolve(path)
    if not p.exists():
        return f"Не найдено: {p}"
    st = p.stat()
    md5 = ""
    if p.is_file() and st.st_size < 50_000_000:
        md5 = hashlib.md5(p.read_bytes()).hexdigest()
    info: dict[str, Any] = {
        "path": str(p),
        "is_dir": p.is_dir(),
        "size_bytes": st.st_size,
        "size_kb": round(st.st_size / 1024, 1),
        "created": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_ctime)),
        "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
        "mode": oct(st.st_mode),
        "suffix": p.suffix.lower(),
    }
    if md5:
        info["md5"] = md5
    return json.dumps(info, ensure_ascii=False, indent=2)


def _file_set_permissions(path: str, mode: str, read_only: bool) -> str:
    p = _resolve(path)
    if not p.exists():
        return f"Не найдено: {p}"
    if IS_WINDOWS:
        try:
            import ctypes

            attrs = 0x01 if read_only else 0x80
            ctypes.windll.kernel32.SetFileAttributesW(str(p), attrs)
            p.chmod(0o444 if read_only else 0o666)
        except (OSError, AttributeError) as exc:
            return f"Не удалось изменить атрибуты: {exc}"
        return f"Windows-атрибуты обновлены: {p} (read_only={read_only})"
    try:
        p.chmod(int(mode, 8))
    except (OSError, ValueError) as exc:
        return f"chmod не удался: {exc}"
    return f"Права установлены {mode}: {p}"


def _file_read_logs(name: str, lines: int) -> str:
    logs_dir = _APP_DIR / "logs"
    candidate = logs_dir / str(name)
    if not candidate.exists():
        available = [p.name for p in logs_dir.glob("*.log")] if logs_dir.is_dir() else []
        return f"Лог {name} не найден. Доступны: {', '.join(available) or 'нет'}"
    text = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
    count = max(1, min(int(lines or 50), 500))
    return "\n".join(text[-count:]) or "(файл пуст)"


# ---------------------------------------------------------------------------
# Терминал, Python, тесты, Git
# ---------------------------------------------------------------------------
def _register_dev(reg) -> None:
    reg.register(
        "git_status",
        "Состояние git-репозитория: ветка, изменённые и неотслеживаемые файлы.",
        {"type": "object", "properties": {"path": {"type": "string", "default": "."}}},
        lambda path=".": _git(path, "status --short --branch"),
    )
    reg.register(
        "git_diff",
        "Изменения в коде. staged=True — то, что попадёт в коммит.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "staged": {"type": "boolean", "default": False},
                "file": {"type": "string", "description": "Ограничить одним файлом"},
            },
        },
        lambda path=".", staged=False, file="": _git_diff(path, bool(staged), str(file or "")),
    )
    reg.register(
        "git_log",
        "История коммитов (одна строка на коммит).",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "count": {"type": "integer", "default": 15},
            },
        },
        lambda path=".", count=15: _git(
            path, f"log --oneline -n {max(1, min(int(count or 15), 100))}"
        ),
    )
    reg.register(
        "git_add",
        "Добавляет файлы в индекс. all=True — все изменения.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "files": {"type": "string", "description": "Файлы через пробел", "default": ""},
                "all": {"type": "boolean", "default": False},
            },
        },
        lambda path=".", files="", all=False: _git_add(path, str(files or ""), bool(all)),
    )
    reg.register(
        "git_commit",
        "Создаёт коммит с сообщением. Перед этим нужен git_add.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "message": {"type": "string"},
            },
            "required": ["message"],
        },
        lambda message, path=".": _git_commit(path, message),
        dangerous=True,
    )
    reg.register(
        "git_push",
        "Отправляет коммиты в удалённый репозиторий.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "remote": {"type": "string", "default": "origin"},
                "branch": {"type": "string", "description": "Пусто = текущая ветка", "default": ""},
                "set_upstream": {"type": "boolean", "default": False},
            },
        },
        lambda path=".", remote="origin", branch="", set_upstream=False: _git_push(
            path, str(remote), str(branch or ""), bool(set_upstream)
        ),
        dangerous=True,
    )
    reg.register(
        "git_pull",
        "Забирает изменения из удалённого репозитория.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "remote": {"type": "string", "default": "origin"},
                "branch": {"type": "string", "default": ""},
            },
        },
        lambda path=".", remote="origin", branch="": _git(
            path, f"pull {remote} {branch}".strip()
        ),
        dangerous=True,
    )
    reg.register(
        "git_branch_list",
        "Список веток, текущая помечена звёздочкой.",
        {"type": "object", "properties": {"path": {"type": "string", "default": "."}}},
        lambda path=".": _git(path, "branch --list"),
    )
    reg.register(
        "git_branch_create",
        "Создаёт ветку и переключается на неё.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "path": {"type": "string", "default": "."},
                "checkout": {"type": "boolean", "default": True},
            },
            "required": ["name"],
        },
        lambda name, path=".", checkout=True: _git(
            path, f"checkout -b {name}" if checkout else f"branch {name}"
        ),
    )
    reg.register(
        "git_branch_delete",
        "Удаляет ветку.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "path": {"type": "string", "default": "."},
                "force": {"type": "boolean", "default": False},
            },
            "required": ["name"],
        },
        lambda name, path=".", force=False: _git(
            path, f"branch -{'D' if force else 'd'} {name}"
        ),
        dangerous=True,
    )
    reg.register(
        "git_checkout",
        "Переключает ветку или возвращает файл к состоянию коммита.",
        {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Ветка или путь файла"},
                "path": {"type": "string", "default": "."},
            },
            "required": ["target"],
        },
        lambda target, path=".": _git(path, f"checkout {target}"),
        dangerous=True,
    )
    reg.register(
        "git_stash",
        "Прячет незакоммиченные изменения. action: save/pop/list/apply/drop.",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["save", "pop", "list", "apply", "drop"],
                    "default": "save",
                },
                "message": {"type": "string", "default": ""},
                "path": {"type": "string", "default": "."},
            },
        },
        lambda action="save", message="", path=".": _git_stash(
            path, str(action or "save"), str(message or "")
        ),
    )
    reg.register(
        "git_remote_list",
        "Список удалённых репозиториев с URL.",
        {"type": "object", "properties": {"path": {"type": "string", "default": "."}}},
        lambda path=".": _git(path, "remote -v"),
    )
    reg.register(
        "pip_install",
        "Устанавливает Python-пакет через pip в текущее окружение.",
        {
            "type": "object",
            "properties": {
                "packages": {"type": "string", "description": "Пакеты через пробел"},
                "upgrade": {"type": "boolean", "default": False},
            },
            "required": ["packages"],
        },
        lambda packages, upgrade=False: _pip_install(str(packages), bool(upgrade)),
        dangerous=True,
    )
    reg.register(
        "pip_uninstall",
        "Удаляет Python-пакет.",
        {
            "type": "object",
            "properties": {"packages": {"type": "string"}},
            "required": ["packages"],
        },
        lambda packages: _pip_uninstall(str(packages)),
        dangerous=True,
    )
    reg.register(
        "pip_list",
        "Список установленных пакетов с версиями.",
        {
            "type": "object",
            "properties": {
                "filter": {"type": "string", "description": "Подстрока имени", "default": ""},
            },
        },
        lambda filter="": _pip_list(str(filter or "")),
    )
    reg.register(
        "run_tests",
        "Запускает pytest в папке проекта и возвращает результат.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "target": {"type": "string", "description": "Файл или класс тестов", "default": ""},
            },
        },
        lambda path=".", target="": _run_tests(path, str(target or "")),
    )
    reg.register(
        "run_linter",
        "Проверяет код через pyflakes/ruff: неиспользуемые импорты и ошибки.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Файл или папка", "default": "."},
                "tool": {"type": "string", "enum": ["pyflakes", "ruff"], "default": "pyflakes"},
            },
        },
        lambda path=".", tool="pyflakes": _run_linter(path, str(tool or "pyflakes")),
    )
    reg.register(
        "check_syntax",
        "Компилирует Python-файл и возвращает ошибку синтаксиса с номером строки.",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        lambda path: _check_syntax(path),
    )
    reg.register(
        "list_python_envs",
        "Окружение: версия Python, пути, venv, доступность библиотек.",
        {"type": "object", "properties": {}},
        _python_env,
    )


def _git(path: str, args: str) -> str:
    root = _resolve(path)
    if not shutil.which("git"):
        return "Git не установлен (не найден в PATH)."
    return _run_cmd(f'git -C "{root}" {args}', timeout=120)


def _git_diff(path: str, staged: bool, file: str) -> str:
    args = "diff --staged" if staged else "diff"
    if file:
        args += f' -- "{file}"'
    out = _git(path, args)
    if out.strip() == "[код 0]":
        return "Изменений нет."
    return out


def _git_stash(path: str, action: str, message: str) -> str:
    if action == "list":
        return _git(path, "stash list")
    if action == "save":
        return _git(path, f"stash push -m \"{message or 'jarvis'}\"" if message else "stash push")
    return _git(path, f"stash {action}")


def _git_add(path: str, files: str, all_flag: bool) -> str:
    if all_flag or not files:
        return _git(path, "add -A")
    return _git(path, "add " + " ".join(f'"{f}"' for f in files.split()))


def _git_commit(path: str, message: str) -> str:
    if not message.strip():
        return "Пустое сообщение коммита."
    safe = message.replace('"', "'").replace("`", "").replace("$", "")[:200]
    out = _git(path, f'commit -m "{safe}"')
    if "nothing to commit" in out or "no changes added" in out:
        return "Нечего коммитить — индекс пуст. Сначала git_add."
    return out


def _git_push(path: str, remote: str, branch: str, set_upstream: bool) -> str:
    if not branch:
        got = _git(path, "rev-parse --abbrev-ref HEAD")
        lines = [l for l in got.splitlines() if l.strip()]
        branch = lines[-1].strip() if lines else "main"
    args = f"push -u {remote} {branch}" if set_upstream else f"push {remote} {branch}"
    return _git(path, args)


def _pip_install(packages: str, upgrade: bool) -> str:
    pkgs = packages.replace("&", " ").replace(";", " ").strip()
    if not pkgs:
        return "Укажите пакеты."
    extra = " --upgrade" if upgrade else ""
    return _run_cmd(
        f'"{sys.executable}" -m pip install --disable-pip-version-check{extra} {pkgs}',
        timeout=900,
    )


def _pip_uninstall(packages: str) -> str:
    pkgs = packages.replace("&", " ").replace(";", " ").strip()
    if not pkgs:
        return "Укажите пакеты."
    return _run_cmd(f'"{sys.executable}" -m pip uninstall -y {pkgs}', timeout=300)


def _pip_list(filter_text: str) -> str:
    out = _run_cmd(f'"{sys.executable}" -m pip list --format=freeze', timeout=180)
    if filter_text:
        low = filter_text.lower()
        out = "\n".join(l for l in out.splitlines() if low in l.lower())
    return out[:6000]


def _run_tests(path: str, target: str) -> str:
    root = _resolve(path)
    arg = f' "{target}"' if target else ""
    return _run_cmd(
        f'"{sys.executable}" -m pytest{arg} -q --no-header', timeout=300
    )


def _run_linter(path: str, tool: str) -> str:
    root = _resolve(path)
    exe = "pyflakes" if tool == "pyflakes" else "ruff"
    cmd = (
        f'"{sys.executable}" -m pyflakes "{root}"'
        if exe == "pyflakes"
        else f'"{sys.executable}" -m ruff check "{root}"'
    )
    out = _run_cmd(cmd, timeout=180)
    if "No module named" in out:
        return f"{exe} не установлен. Установите: pip install {exe}"
    return out


def _check_syntax(path: str) -> str:
    import py_compile

    p = _resolve(path)
    if not p.exists():
        return f"Файл не найден: {p}"
    try:
        py_compile.compile(str(p), doraise=True)
    except py_compile.PyCompileError as exc:
        return f"Ошибка синтаксиса:\n{exc}"
    except Exception as exc:
        return f"Не удалось проверить: {exc}"
    return f"Синтаксис корректен: {p.name}"


def _python_env() -> str:
    probe: dict[str, Any] = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "in_venv": sys.prefix != sys.base_prefix,
        "platform": platform.platform(),
        "frozen": bool(getattr(sys, "frozen", False)),
    }
    libs = {}
    for name in ("psutil", "requests", "PySide6", "numpy", "mss", "playwright", "torch"):
        try:
            mod = __import__(name)
            libs[name] = str(getattr(mod, "__version__", "ok"))
        except ImportError:
            libs[name] = "нет"
    probe["libraries"] = libs
    return json.dumps(probe, ensure_ascii=False, indent=2)


def register_all(reg) -> None:
    """Точка входа: навешивает файлы/Git-инструменты на ToolRegistry."""
    _register_files(reg)
    _register_dev(reg)
