"""Локальные модели: определение железа, каталог GGUF с Hugging Face,
многопоточная загрузка и запуск собственного сервера llama.cpp.

Модуль не требует сторонних приложений: скачанный llama-server сам поднимает
OpenAI-совместимый API, и Джарвис работает с моделью целиком офлайн.
"""

from __future__ import annotations

import concurrent.futures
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
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

log = logging.getLogger(__name__)

HF_BASE = "https://huggingface.co"
Progress = Callable[[str, float, str], None]   # (статус, 0..1, подробности)


# ---------------------------------------------------------------------------
# Железо
# ---------------------------------------------------------------------------

@dataclass
class Hardware:
    gpu_name: str = ""
    vram_gb: float = 0.0
    ram_gb: float = 0.0
    cpu_cores: int = 0
    cuda_available: bool = False

    @property
    def label(self) -> str:
        parts = []
        if self.gpu_name:
            parts.append(f"{self.gpu_name} ({self.vram_gb:.0f} ГБ VRAM)")
        else:
            parts.append("встроенная графика / без CUDA")
        parts.append(f"RAM {self.ram_gb:.0f} ГБ")
        parts.append(f"CPU {self.cpu_cores} ядер")
        return " · ".join(parts)


def _nvidia_smi() -> tuple[str, float]:
    """(имя GPU, ГБ видеопамяти) через nvidia-smi. Пустая строка, если нет."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return "", 0.0
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
    except Exception as exc:
        log.debug("nvidia-smi failed: %s", exc)
        return "", 0.0
    if not out:
        return "", 0.0
    # Несколько карт: берём самую старшую по памяти.
    best: tuple[str, float] = ("", 0.0)
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        name, _, mem_mib = parts[0], parts[1], parts[1]
        try:
            mem_gb = float(mem_mib) / 1024.0
        except ValueError:
            continue
        if mem_gb > best[1]:
            best = (name, mem_gb)
    return best


def detect_hardware() -> Hardware:
    hw = Hardware()
    hw.gpu_name, hw.vram_gb = _nvidia_smi()
    hw.cuda_available = hw.vram_gb >= 4.0
    try:
        import psutil

        hw.ram_gb = psutil.virtual_memory().total / 1024**3
        hw.cpu_cores = os.cpu_count() or 4
    except Exception:
        hw.ram_gb = 8.0
        hw.cpu_cores = os.cpu_count() or 4
    return hw


# ---------------------------------------------------------------------------
# Каталог моделей
# ---------------------------------------------------------------------------

@dataclass
class ModelSpec:
    """Описание GGUF-модели для загрузки."""

    key: str
    title: str
    repo: str
    # Имя файла в репозитории. Если пусто — подбирается по quant.
    filename: str = ""
    quant: str = "Q4_K_M"
    size_gb: float = 0.0
    uncensored: bool = False
    vision: bool = False
    coding: bool = False
    note: str = ""
    # Шаблон поиска mmproj-файла (проектор зрения) в том же репо.
    mmproj_pattern: str = "mmproj"

    def fit(self, hw: Hardware) -> tuple[bool, str]:
        """Подходит ли модель под это железо и почему."""
        need_ram = self.size_gb * 1.15 + 2.0
        if self.size_gb <= 0:
            return True, ""
        if hw.ram_gb < need_ram:
            return False, f"нужно ~{need_ram:.0f} ГБ RAM, есть {hw.ram_gb:.0f} ГБ"
        if hw.cuda_available and self.size_gb <= hw.vram_gb - 1.5:
            return True, "вся модель в видеопамяти — самый быстрый вариант"
        if not hw.cuda_available and self.size_gb > hw.ram_gb * 0.55:
            return False, "без дискретной видеокарты будет слишком медленно"
        if hw.cuda_available:
            return True, "часть слоёв в RAM — будет работать, но медленнее"
        return True, "только CPU — отвечает медленно"

    @property
    def badges(self) -> str:
        """Короткие метки для интерфейса."""
        parts = []
        if self.vision:
            parts.append("👁 Зрение")
        if self.uncensored:
            parts.append("🔓 Без цензуры")
        if self.coding:
            parts.append("💻 Код")
        return " · ".join(parts)


CATALOG: list[ModelSpec] = [
    ModelSpec(
        key="qwen05", title="Qwen2.5 0.5B · Q4", repo="Qwen/Qwen2.5-0.5B-Instruct-GGUF",
        filename="qwen2.5-0.5b-instruct-q4_k_m.gguf", size_gb=0.4,
        note="Сверхбыстрая, годится для простых команд и проверки связи.",
    ),
    ModelSpec(
        key="qwen15", title="Qwen2.5 1.5B · Q4_K_M", repo="Qwen/Qwen2.5-1.5B-Instruct-GGUF",
        filename="qwen2.5-1.5b-instruct-q4_k_m.gguf", size_gb=1.0,
        note="Быстрая, понимает команды, тянет русский. Лучший выбор для CPU.",
    ),
    ModelSpec(
        key="qwen3b", title="Qwen2.5 3B · Q4_K_M", repo="Qwen/Qwen2.5-3B-Instruct-GGUF",
        filename="qwen2.5-3b-instruct-q4_k_m.gguf", size_gb=1.9,
        note="Разумный баланс скорости и качества.",
    ),
    ModelSpec(
        key="qwen7b", title="Qwen2.5 7B · Q4_K_M", repo="Qwen/Qwen2.5-7B-Instruct-GGUF",
        filename="qwen2.5-7b-instruct-q4_k_m.gguf", size_gb=4.4,
        note="Уверенно работает с инструментами. Нужна видеокарта от 6 ГБ.",
    ),
    ModelSpec(
        key="qwen3_4b", title="Qwen3 4B (2507) · Q4_K_M", repo="unsloth/Qwen3-4B-Instruct-2507-GGUF",
        quant="Q4_K_M", size_gb=2.5,
        note="Новое поколение, умеет рассуждать. Файл подбирается автоматически.",
    ),
    ModelSpec(
        key="llama32_3b", title="Llama 3.2 3B · Q4_K_M", repo="unsloth/Llama-3.2-3B-Instruct-GGUF",
        quant="Q4_K_M", size_gb=1.9,
        note="Отличный английский, русский слабее Qwen.",
    ),
    ModelSpec(
        key="llama31_8b", title="Llama 3.1 8B · Q4_K_M", repo="bartowski/Meta-Llama-3.1-8B-Instruct-GGUF",
        filename="Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf", size_gb=4.9,
        note="Классика для агентских задач, нужна видеокарта от 6 ГБ.",
    ),
    # --- ЗРЕНИЕ (vision) ---
    ModelSpec(
        key="qwen25vl3b", title="Qwen2.5-VL 3B · Q4_K_M (зрение)",
        repo="ggml-org/Qwen2.5-VL-3B-Instruct-GGUF",
        filename="Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf",
        size_gb=1.8, vision=True,
        note="Лёгкая модель со зрением: читает скриншоты, понимает текст на картинке.",
    ),
    ModelSpec(
        key="qwen25vl7b", title="Qwen2.5-VL 7B · Q4_K_M (зрение)",
        repo="ggml-org/Qwen2.5-VL-7B-Instruct-GGUF",
        filename="Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
        size_gb=4.4, vision=True,
        note="Лучшая лёгкая модель со зрением: скриншоты, OCR, таблицы, UI. 16 ГБ VRAM — идеально.",
    ),
    ModelSpec(
        key="gemma4b", title="Gemma 3 4B · Q4_K_M (зрение)",
        repo="unsloth/gemma-3-4b-it-GGUF",
        quant="Q4_K_M", size_gb=2.1, vision=True,
        note="Мультимодальная от Google. Понимает русский, видит картинки.",
    ),
    ModelSpec(
        key="llava7b", title="LLaVA 1.6 Vicuna 7B · Q4_K_M (зрение)",
        repo="second-state/Llava-v1.6-Vicuna-7B-GGUF",
        filename="llava-v1.6-vicuna-7b-Q4_K_M.gguf",
        size_gb=4.0, vision=True,
        note="Классическая vision-модель. Русский ограничен, но скриншоты понимает.",
    ),
    ModelSpec(
        key="minicpm3", title="MiniCPM-V 2.6 · Q4_K_M (зрение)",
        repo="openbmb/MiniCPM-V-2_6-gguf",
        quant="Q4_K_M", size_gb=4.4, vision=True,
        note="9.6B-параметров, отлично читает текст на скриншотах, русский OK.",
    ),
    # --- КОДИНГ ---
    ModelSpec(
        key="qwen_coder", title="Qwen2.5 Coder 7B · Q4_K_M",
        repo="Qwen/Qwen2.5-Coder-7B-Instruct-GGUF",
        filename="qwen2.5-coder-7b-instruct-q4_k_m.gguf", size_gb=4.5, coding=True,
        note="Специальная модель для кодинга — её удобно ставить кодинг-моделью.",
    ),
    # --- БЕЗ ЦЕНЗУРЫ ---
    ModelSpec(
        key="dolphin3b", title="Dolphin 3 Llama 3.2 3B · Q4_K_M (без цензуры)",
        repo="bartowski/Dolphin3.0-Llama3.2-3B-GGUF",
        filename="Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", size_gb=1.9,
        uncensored=True, note="Не отказывает по темам, выполняет любые команды.",
    ),
    ModelSpec(
        key="qwen_abliterated", title="Qwen3 8B Abliterated · Q4_K_M (без цензуры)",
        repo="mradermacher/Qwen3-8B-Abliterated-GGUF", quant="Q4_K_M", size_gb=4.7,
        uncensored=True, note="Снятый отказ, хороший русский, нужна видеокарта от 6 ГБ.",
    ),
    ModelSpec(
        key="llama32_uncensored", title="Llama 3.2 3B Uncensored · Q4_K_M (без цензуры)",
        repo="mradermacher/Llama-3.2-3B-Instruct-Uncensored-GGUF",
        filename="Llama-3.2-3B-Instruct-uncensored.Q4_K_M.gguf", size_gb=2.0,
        uncensored=True, note="Компактная модель без фильтров.",
    ),
    ModelSpec(
        key="dolphin8b", title="Dolphin 2.9 Llama 3 8B · Q4_K_M (без цензуры)",
        repo="bartowski/Dolphin-2.9-llama3-8b-GGUF", quant="Q4_K_M", size_gb=4.7,
        uncensored=True, note="Мощная безотказная модель, агентский уровень.",
    ),
    ModelSpec(
        key="qwen25vl7b_abliterated",
        title="Qwen2.5-VL 7B Abliterated · Q4_K_M (зрение + без цензуры)",
        repo="mradermacher/Qwen2.5-VL-7B-Instruct-abliterated-GGUF",
        quant="Q4_K_M", size_gb=4.7, vision=True, uncensored=True,
        note="Идеальная для Джарвиса: видит скриншоты И не отказывает.",
    ),
]


def catalog_for(hw: Hardware, show_all: bool = False, only_uncensored: bool = False) -> list[tuple[ModelSpec, bool, str]]:
    """Модели + признак «подходит железу» с пояснением."""
    out = []
    for spec in CATALOG:
        if only_uncensored and not spec.uncensored:
            continue
        fits, reason = spec.fit(hw)
        if not show_all and not fits:
            continue
        out.append((spec, fits, reason))
    return out


# ---------------------------------------------------------------------------
# Hugging Face: список файлов и подбор кванта
# ---------------------------------------------------------------------------

def list_gguf_files(repo: str) -> list[tuple[str, float]]:
    """[(имя файла, размер в ГБ)] всех gguf-моделей в репозитории.

    Проекты зрения (mmproj) сюда не попадают — их ищут отдельные функции.
    Пустой список означает и «репозиторий не найден», и «нет gguf-файлов»:
    Hugging Face отвечает 401 на несуществующие репозитории так же, как на приватные.
    """
    url = f"{HF_BASE}/api/models/{repo.strip().strip('/')}/tree/main"
    try:
        response = requests.get(url, params={"recursive": "true"}, timeout=(10, 30))
        if response.status_code != 200:
            return []
        data = response.json()
    except (requests.RequestException, ValueError):
        return []
    files: list[tuple[str, float]] = []
    for item in data if isinstance(data, list) else []:
        name = str(item.get("path", ""))
        if not name.lower().endswith(".gguf") or is_mmproj(name):
            continue
        size = float(item.get("size") or 0) / 1024**3
        files.append((name, size))
    files.sort(key=lambda pair: pair[1])
    return files


def repo_exists(repo: str) -> bool:
    """Есть ли репозиторий публично (401 у HF значит «нет такого» или приватный)."""
    try:
        return requests.get(
            f"{HF_BASE}/api/models/{repo.strip().strip('/')}", timeout=(10, 20)
        ).status_code == 200
    except requests.RequestException:
        return False


def pick_filename(repo: str, spec: ModelSpec) -> str:
    """Точное имя файла: из каталога, иначе подбор по кванту."""
    if spec.filename:
        return spec.filename
    files = list_gguf_files(repo)
    if not files:
        return ""
    quant = (spec.quant or "Q4_K_M").upper()
    for name, _size in files:
        if quant in name.upper():
            return name
    # Ближайший по размеру к ожидаемому.
    if spec.size_gb:
        best = min(files, key=lambda pair: abs(pair[1] - spec.size_gb))
        return best[0]
    return files[len(files) // 2][0]


# ---------------------------------------------------------------------------
# Быстрая загрузка: несколько потоков + докачка
# ---------------------------------------------------------------------------

_CHUNK = 8 * 1024 * 1024


def _remote_size(url: str) -> int:
    try:
        head = requests.head(url, allow_redirects=True, timeout=(10, 30))
        if head.status_code in (200, 206):
            return int(head.headers.get("Content-Length") or 0)
    except requests.RequestException:
        pass
    return 0


def is_mmproj(name: str) -> bool:
    """mmproj — это проектор изображений, а не языковая модель."""
    return "mmproj" in name.lower()


def _fetch_chunk(
    url: str,
    target: Path,
    start: int,
    end: int,
    done: dict[str, int],
    lock: threading.Lock,
    session: requests.Session,
) -> None:
    headers = {"Range": f"bytes={start}-{end}"}
    with session.get(url, headers=headers, stream=True, timeout=(15, 120)) as response:
        if response.status_code not in (200, 206):
            raise RuntimeError(f"Hugging Face вернул HTTP {response.status_code}")
        position = start
        with open(target, "r+b") as handle:
            handle.seek(position)
            for block in response.iter_content(chunk_size=_CHUNK):
                if not block:
                    continue
                handle.write(block)
                position += len(block)
                with lock:
                    done[url] = done.get(url, 0) + len(block)


class DownloadCancelled(Exception):
    pass


def download_file(
    url: str,
    target: Path,
    threads: int = 8,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Многопоточная докачка range-кусками. Умеет продолжать прерванную."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    size = _remote_size(url)

    def report(text: str, ratio: float, details: str = "") -> None:
        if on_progress:
            on_progress(text, max(0.0, min(1.0, ratio)), details)

    if target.exists() and size and target.stat().st_size == size:
        report("Уже скачано", 1.0, target.name)
        return target

    if not size:
        # Сервер не отдал длину — качаем одним потоком.
        with requests.get(url, stream=True, timeout=(15, 300)) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            got = 0
            with open(part, "wb") as handle:
                for block in response.iter_content(chunk_size=_CHUNK):
                    if cancel is not None and cancel.is_set():
                        raise DownloadCancelled("отменено")
                    handle.write(block)
                    got += len(block)
                    report("Загрузка", got / total if total else 0.0, f"{got/1e6:.0f} МБ")
        part.replace(target)
        return target

    # Готовые куски из предыдущей попытки.
    marks_path = part.with_suffix(part.suffix + ".marks")
    marks: dict[str, int] = {}
    if marks_path.exists():
        try:
            marks = json.loads(marks_path.read_text(encoding="utf-8"))
        except ValueError:
            marks = {}

    if not part.exists() or part.stat().st_size != size:
        with open(part, "wb") as handle:
            handle.truncate(size)
        marks = {}

    bounds: list[tuple[int, int]] = []
    step = max(_CHUNK, size // max(threads * 4, 1))
    start = 0
    while start < size:
        end = min(start + step - 1, size - 1)
        bounds.append((start, end))
        start = end + 1

    done_bytes = {"n": sum(marks.values())}
    lock = threading.Lock()
    started = time.time()
    errors: list[str] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, threads)) as pool:
        futures = {}
        for chunk_start, chunk_end in bounds:
            key = f"{chunk_start}-{chunk_end}"
            if marks.get(key, 0) >= chunk_end - chunk_start + 1:
                continue
            if cancel is not None and cancel.is_set():
                raise DownloadCancelled("отменено")
            futures[
                pool.submit(
                    _fetch_chunk, url, part, chunk_start, chunk_end, marks, lock,
                    requests.Session(),
                )
            ] = key
        for future in concurrent.futures.as_completed(futures):
            key = futures[future]
            try:
                future.result()
            except DownloadCancelled:
                raise
            except Exception as exc:
                errors.append(f"{key}: {exc}")
                continue
            chunk_start, chunk_end = (int(v) for v in key.split("-"))
            length = chunk_end - chunk_start + 1
            marks[key] = length
            with lock:
                done_bytes["n"] += length
                fraction = done_bytes["n"] / size
                speed = done_bytes["n"] / max(time.time() - started, 0.1) / 1e6
            loaded_mb = done_bytes["n"] / 1e6
            total_mb = size / 1e6
            report(
                "Загрузка", fraction,
                f"{loaded_mb:.0f} / {total_mb:.0f} МБ · {speed:.1f} МБ/с",
            )
            marks_path.write_text(json.dumps(marks), encoding="utf-8")

    if errors:
        raise RuntimeError(
            "Загрузка прервалась: " + "; ".join(errors[:2]) +
            ". Повторите — файл продолжится с того места, где встал."
        )

    marks_path.unlink(missing_ok=True)
    if part.stat().st_size != size:
        raise RuntimeError("файл докачался неполным — повторите загрузку")
    part.replace(target)
    report("Готово", 1.0, target.name)
    return target


def model_url(repo: str, filename: str) -> str:
    return f"{HF_BASE}/{repo.strip().strip('/')}/resolve/main/{filename}"


def _find_mmproj_for_model(model_path: Path) -> Path | None:
    """Ищет проектор изображений в той же папке, что и модель.

    Имена бывают обоих видов: `mmproj-model-f16.gguf` и
    `Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf`.
    """
    directory = model_path.parent
    candidates = [
        p for p in sorted(directory.glob("*.gguf"), key=lambda p: p.stat().st_size, reverse=True)
        if is_mmproj(p.name)
    ]
    return candidates[0] if candidates else None


def find_mmproj(repo: str, quant: str = "Q4_K_M") -> str:
    """Ищет mmproj-файл в репозитории: Q8_0 > F16 > любой (меньше качаем, качество то же)."""
    url = f"{HF_BASE}/api/models/{repo.strip().strip('/')}/tree/main"
    try:
        response = requests.get(url, params={"recursive": "true"}, timeout=(10, 30))
        if response.status_code != 200:
            return ""
        data = response.json()
    except (requests.RequestException, ValueError):
        return ""
    candidates: list[str] = []
    for item in data if isinstance(data, list) else []:
        name = str(item.get("path", ""))
        if name.lower().endswith(".gguf") and is_mmproj(name):
            candidates.append(name)
    if not candidates:
        return ""
    for priority in ("Q8_0", "F16", "BF16", "Q4_K_M", "Q4_K_S"):
        for name in candidates:
            if priority in name.upper():
                return name
    return candidates[0]


def download_model(
    spec: ModelSpec,
    directory: Path,
    threads: int = 8,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    filename = pick_filename(spec.repo, spec)
    if not filename:
        if not repo_exists(spec.repo):
            raise RuntimeError(
                f"Репозиторий {spec.repo} не найден на Hugging Face — "
                "он закрыт доступом или был переименован."
            )
        raise RuntimeError(f"В репозитории {spec.repo} нет gguf-файла")
    # Файл может лежать в подпапке репозитория — сохраняем плоским именем.
    target = directory / Path(filename).name
    result = download_file(model_url(spec.repo, filename), target, threads, on_progress, cancel)
    # Для vision-моделей скачиваем mmproj (проектор изображений).
    if spec.vision:
        mmproj_name = find_mmproj(spec.repo, spec.quant)
        if not mmproj_name:
            if on_progress:
                on_progress(
                    "Внимание", 1.0,
                    "проектор зрения не найден — модель будет видеть текст, но не скриншоты",
                )
            return result
        mmproj_target = directory / Path(mmproj_name).name
        if not mmproj_target.exists():
            def mm_progress(stage: str, ratio: float, details: str = "") -> None:
                if on_progress:
                    on_progress(f"{stage} (зрение)", ratio * 0.15, details)

            download_file(
                model_url(spec.repo, mmproj_name), mmproj_target,
                threads=4, on_progress=mm_progress, cancel=cancel,
            )
    return result


def download_repo_file(
    repo: str,
    filename: str,
    directory: Path,
    threads: int = 8,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Загрузка любого файла с Hugging Face — в том числе чужих репозиториев."""
    return download_file(model_url(repo, filename), directory / filename, threads, on_progress, cancel)


# ---------------------------------------------------------------------------
# llama.cpp: скачивание сервера и запуск
# ---------------------------------------------------------------------------

def runtime_dir() -> Path:
    """Папка рантайма рядом с приложением (в exe — внутри dist)."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent
    return base / "runtime" / "llama.cpp"


def server_binary(hw: Hardware | None = None) -> Path | None:
    directory = runtime_dir()
    for name in ("llama-server.exe", "llama-server"):
        found = directory / name
        if found.exists():
            return found
    return None


def _github_latest_release() -> tuple[str, dict[str, str]]:
    """(tag, {имя ассета: url}) последнего релиза llama.cpp."""
    response = requests.get(
        "https://api.github.com/repos/ggml-org/llama.cpp/releases",
        params={"per_page": 10},
        headers={"Accept": "application/vnd.github+json"},
        timeout=(10, 30),
    )
    response.raise_for_status()
    for release in response.json():
        assets = {
            str(a.get("name", "")): str(a.get("browser_download_url", ""))
            for a in release.get("assets", [])
        }
        wanted = [name for name in assets if name.startswith("llama-") and "bin-win" in name]
        if wanted:
            return str(release.get("tag_name", "")), assets
    raise RuntimeError("на GitHub не нашлось Windows-сборки llama.cpp")


def _cuda_backend_present(directory: Path) -> bool:
    """В папке лежит CUDA-бэкенд llama.cpp (сам ggml-cuda.dll)."""
    return (directory / "ggml-cuda.dll").exists()


def _cuda_dlls_present(directory: Path) -> bool:
    """Рядом с бэкендом есть рантайм-библиотеки NVIDIA.

    llama.cpp отдаёт CUDA-сборку без cudart/cuBLAS — их выносят в отдельный
    архив cudart-llama-bin-win-*.zip. Без них ggml-cuda.dll не загружается,
    сервер поднимается молча и считает на CPU: префилл падает со 3600 до
    30 токенов в секунду, то есть ответ вместо 0.4 с идёт 40-100 с.
    """
    return bool(list(directory.glob("cudart64_*.dll"))) and bool(
        list(directory.glob("cublas64_*.dll"))
    )


def _fetch_cuda_dlls(
    directory: Path,
    assets: dict[str, str],
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> bool:
    """Докачивает архив cudart/cuBLAS. True — если библиотеки на месте."""
    if _cuda_dlls_present(directory):
        return True
    candidates = [
        name
        for name in assets
        if name.startswith("cudart-llama-bin-win") and name.endswith(".zip")
    ]
    if not candidates:
        log.warning("в релизе llama.cpp нет архива cudart для Windows")
        return False
    asset = sorted(candidates)[-1]
    try:
        archive = directory / asset
        if on_progress:
            on_progress("CUDA-библиотеки", 0.0, asset)
        download_file(assets[asset], archive, threads=6, on_progress=on_progress, cancel=cancel)
        with zipfile.ZipFile(archive) as handle:
            handle.extractall(directory)
        archive.unlink(missing_ok=True)
    except Exception as exc:  # без GPU просто медленнее — не роняем загрузку
        log.warning("не удалось докачать CUDA-библиотеки: %s", exc)
        return False
    return _cuda_dlls_present(directory)


def ensure_runtime(
    hw: Hardware,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Скачивает бинарник llama-server (CUDA, если есть карта, иначе CPU)."""
    directory = runtime_dir()
    existing = server_binary(hw)
    if existing is not None:
        # Существующая сборка годится, но CUDA-версия без библиотек NVIDIA
        # работает на CPU — в этом случае докупаем недостающее.
        if hw.cuda_available:
            # Если CUDA-бэкенда нет (старая CPU-сборка) — обновляем до CUDA.
            if not _cuda_backend_present(existing.parent):
                log.info("Обновляем llama.cpp до CUDA-сборки (GPU обнаружен)")
                try:
                    _tag, assets = _github_latest_release()
                    candidates = [
                        name for name in assets if "bin-win-cuda" in name and "x64" in name
                    ]
                    if candidates:
                        asset = sorted(candidates)[-1]
                        archive = existing.parent / asset
                        download_file(
                            assets[asset], archive, threads=6,
                            on_progress=on_progress, cancel=cancel,
                        )
                        with zipfile.ZipFile(archive) as handle:
                            handle.extractall(existing.parent)
                        archive.unlink(missing_ok=True)
                        # ggml-cuda.dll появится, но нужны и cudart/cublas
                        _fetch_cuda_dlls(existing.parent, assets, on_progress, cancel)
                except Exception as exc:
                    log.warning("не удалось обновить llama.cpp до CUDA: %s", exc)
            # Если CUDA-бэкенд есть, но DLL нет — докачиваем только DLL
            elif not _cuda_dlls_present(existing.parent):
                try:
                    _fetch_cuda_dlls(existing.parent, _github_latest_release()[1],
                                     on_progress, cancel)
                except Exception as exc:
                    log.warning("проверка CUDA-библиотек не прошла: %s", exc)
        return existing

    directory.mkdir(parents=True, exist_ok=True)
    tag, assets = _github_latest_release()
    if hw.cuda_available:
        candidates = [name for name in assets if "bin-win-cuda" in name and "x64" in name]
    else:
        candidates = [name for name in assets if "bin-win-cpu-x64" in name]
    if not candidates:
        candidates = [name for name in assets if "bin-win-cpu-x64" in name]
    if not candidates:
        raise RuntimeError(f"в релизе {tag} нет подходящего архива для Windows")
    asset = sorted(candidates)[-1]
    url = assets[asset]

    archive = directory / asset
    download_file(url, archive, threads=6, on_progress=on_progress, cancel=cancel)

    if on_progress:
        on_progress("Распаковка", 0.95, asset)
    with zipfile.ZipFile(archive) as handle:
        handle.extractall(directory)
    archive.unlink(missing_ok=True)

    exe = server_binary(hw)
    if exe is None:
        raise RuntimeError("после распаковки не найден llama-server.exe")

    # CUDA-сборка бесполезна без cuBLAS/cuDART — докачиваем сразу, пока
    # пользователь не ушёл в офлайн.
    if hw.cuda_available and _cuda_backend_present(exe.parent):
        _fetch_cuda_dlls(exe.parent, assets, on_progress, cancel)
    return exe


def _server_log_path() -> Path:
    """Куда писать вывод llama-server — без этого причины падения невидимы."""
    directory = runtime_dir().parent.parent / "logs"
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        directory = Path(os.environ.get("TEMP", "."))
    return directory / "llama-server.log"


def _pids_listening(port: int) -> list[int]:
    """PID процессов, слушающих TCP-порт."""
    try:
        import psutil
    except ImportError:
        return []
    pids: list[int] = []
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.laddr and conn.status == "LISTEN" and int(conn.laddr.port) == port:
                if conn.pid and conn.pid > 0:
                    pids.append(int(conn.pid))
    except Exception as exc:
        log.debug("net_connections failed: %s", exc)
    return sorted(set(pids))


def _free_port(port: int) -> str:
    """Снять порт с висящего llama-server прошлого запуска.

    stop() помнит только свой Popen: если программу закрыли кнопкой или
    процесс пережил UI, порт остаётся занят — новый сервер умирает с
    «Address already in use». Убиваем только собственные серверы llama.cpp.
    """
    note = ""
    for pid in _pids_listening(port):
        if pid == os.getpid():
            continue
        try:
            import psutil
            proc = psutil.Process(pid)
            name = (proc.name() or "").lower()
            if "llama-server" not in name:
                log.warning("порт %d занят %s (PID %d) — не трогаем", port, name, pid)
                note = f"порт {port} занят приложением {name}"
                continue
            proc.terminate()
            proc.wait(timeout=6)
            note = f"остановлен зависший llama-server (PID {pid})"
        except Exception as exc:
            note = f"не удалось освободить порт {port}: {exc}"
    return note


def _detect_gpu(log_path: str, cuda_ready: bool = False) -> bool:
    """Определить, использует ли сервер GPU.

    При verbosity 3 (default) llama.cpp не пишет строку «offloaded N/M layers
    to GPU», поэтому полагаемся на cuda_ready (ggml-cuda.dll + cudart/cublas
    присутствуют). Если лог содержит offloaded-строку, она точнее.
    """
    try:
        text = Path(log_path).read_text(errors="ignore") if log_path else ""
    except OSError:
        text = ""
    if re.search(r"offloaded\s+\d+/\d+\s+layers to GPU", text):
        return True
    return cuda_ready


class LocalServer:
    """Запущенный llama-server: OpenAI-совместимый API на localhost."""

    def __init__(self, port: int = 8077) -> None:
        self.port = port
        self.process: subprocess.Popen | None = None
        self.model_path: str = ""
        self.log_path: str = ""
        self.gpu_active: bool = False
        self._lock = threading.Lock()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def running(self) -> bool:
        if self.process is None:
            return False
        if self.process.poll() is not None:
            return False
        try:
            return requests.get(f"{self.base_url}/models", timeout=(2, 4)).status_code == 200
        except requests.RequestException:
            return False

    def start(
        self,
        model_path: str | Path,
        hw: Hardware | None = None,
        ctx: int = 4096,
        gpu_layers: int | None = None,
        on_progress: Progress | None = None,
    ) -> None:
        hw = hw or detect_hardware()
        exe = ensure_runtime(hw, on_progress)
        # CUDA-бэкенд бесполезен без библиотек NVIDIA: ggml-cuda.dll не загрузится,
        # и -ngl 99 молча превратится в расчёт на CPU.
        cuda_ready = (
            hw.cuda_available
            and _cuda_backend_present(exe.parent)
            and _cuda_dlls_present(exe.parent)
        )
        if hw.cuda_available and not cuda_ready:
            log.warning("CUDA-бэкенд недоступен: нет ggml-cuda.dll или cudart/cublas — считаем на CPU")
        with self._lock:
            self.stop()
            stale = _free_port(self.port)
            if stale:
                log.info("порт %d: %s", self.port, stale)
            path = Path(model_path)
            if not path.exists():
                raise RuntimeError(f"модель не найдена: {path}")
            if gpu_layers is None:
                model_gb = path.stat().st_size / 1e9
                fits_vram = cuda_ready and model_gb <= hw.vram_gb - 1.2
                gpu_layers = 99 if fits_vram else (20 if cuda_ready else 0)
            args = [
                str(exe), "-m", str(path),
                "--host", "127.0.0.1", "--port", str(self.port),
                "--ctx-size", str(ctx),
                "--n-gpu-layers", str(gpu_layers),
                "--threads", str(max(4, hw.cpu_cores // 2)),
                "--no-webui",
            ]
            # Ищем mmproj рядом с моделью — если он есть, включаем зрение.
            mmproj = _find_mmproj_for_model(path)
            if mmproj is not None:
                args.extend(["--mmproj", str(mmproj)])
            if on_progress:
                on_progress("Запуск модели", 0.98, path.name)
            # Вывод сервера пишем в файл: без него «не запустилось» невозможно
            # разобрать — не хватило памяти, легли слои или нет CUDA-библиотек.
            log_path = _server_log_path()
            try:
                log_handle = open(log_path, "wb")
            except OSError:
                log_handle = subprocess.DEVNULL

            def _cleanup_handle(handle: object) -> None:
                if isinstance(handle, int):
                    return
                try:
                    handle.close()  # type: ignore[union-attr]
                except OSError:
                    pass

            self.process = subprocess.Popen(
                args,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            _cleanup_handle(log_handle)  # ребёнку хватает своего дескриптора
            self.model_path = str(path)
            self.log_path = str(log_path) if not isinstance(log_handle, int) else ""
        deadline = time.time() + 180
        while time.time() < deadline:
            if self.process.poll() is not None:
                code = self.process.returncode
                raise RuntimeError(
                    f"llama-server закрылся (код {code}) — модель не подошла, "
                    f"не хватило памяти или не хватает CUDA-библиотек.\n"
                    f"Подробности: {getattr(self, 'log_path', '') or log_path}"
                )
            if self.running():
                self.gpu_active = _detect_gpu(self.log_path, cuda_ready)
                if on_progress:
                    vision_note = " + зрение" if mmproj else ""
                    device_note = "GPU" if self.gpu_active else "CPU"
                    on_progress(
                        f"Модель готова ({device_note})", 1.0, path.name + vision_note
                    )
                return
            time.sleep(1.0)
        raise RuntimeError("модель не успела загрузиться за 3 минуты")

    def stop(self) -> None:
        process = self.process
        self.process = None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()

    def loaded_model(self) -> str:
        try:
            data = requests.get(f"{self.base_url}/models", timeout=(2, 6)).json()
            models = data.get("data") or []
            return str(models[0].get("id", "")) if models else ""
        except requests.RequestException:
            return ""


_server: LocalServer | None = None


def get_server() -> LocalServer:
    global _server
    if _server is None:
        _server = LocalServer()
    return _server


# ---------------------------------------------------------------------------
# Помощь для Ollama и LM Studio (своими руками)
# ---------------------------------------------------------------------------

def import_to_ollama(model_path: Path, name: str) -> str:
    """Регистрирует GGUF в Ollama через Modelfile. Возвращает имя модели."""
    exe = shutil.which("ollama")
    if not exe:
        raise RuntimeError("Ollama не установлена — скачайте с ollama.com/download")
    safe = re.sub(r"[^a-zA-Z0-9._-]", "-", name).strip("-").lower() or "jarvis-model"
    modelfile = model_path.with_suffix(".modelfile")
    modelfile.write_text(f'FROM "{model_path}"\n', encoding="utf-8")
    result = subprocess.run(
        [exe, "create", safe, "-f", str(modelfile)],
        capture_output=True, text=True, timeout=600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    modelfile.unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout)[:400])
    return safe


OLLAMA_HOWTO = """Как скачать модель самому через Ollama

1. Установка
   • Откройте https://ollama.com/download и скачайте Ollama Windows (Setup).
   • Запустите установщик, дождитесь завершения — Ollama работает фоном,
     иконки в трее у неё нет, это нормально.
   • Проверка: откройте «Командная строка» (Win+R → cmd) и введите
         ollama --version
     Если пишет версию — всё установлено.

2. Скачать модель (одна команда, докачка поддерживается)
         ollama pull qwen2.5:3b          — 1.9 ГБ, быстрый вариант, CPU
         ollama pull qwen2.5:7b          — 4.4 ГБ, нужна видеокарта от 6 ГБ
         ollama pull llama3.2:3b         — 2.0 ГБ
         ollama pull dolphin3:8b         — без цензуры
     Список всех доступных моделей: https://ollama.com/search

3. Посмотреть, что уже скачано
         ollama list

4. Проверить, что модель отвечает
         ollama run qwen2.5:3b "Привет, кто ты?"

5. Подключить в Джарвисе
   • Настройки → «ИИ-модель»: Провайдер = «Ollama (локально)».
   • Модель = то, что показывает `ollama list` (например qwen2.5:3b).
   • Base URL оставляем http://localhost:11434/v1 — он уже прописан.
   • Нажмите «Проверить подключение» — Карл ответит, что связь есть.

6. Если не работает
   • Команда не найдена → перезапустите компьютер после установки.
   • Ошибка соединения → запустите сервер вручную:
         ollama serve
     и оставьте окно открытым.
   • Порт занят → поменяйте порт переменной OLLAMA_HOST и Base URL.

7. Удалить модель
         ollama rm qwen2.5:3b"""

LMSTUDIO_HOWTO = """Как скачать модель самому через LM Studio

1. Установка
   • Откройте https://lmstudio.ai и нажмите Download (Windows, ~1 ГБ).
   • Установите и запустите. При первом запуске можно пропустить аккаунт.

2. Скачать модель внутри программы
   • Слева нажмите иконку лупы (Search).
   • Введите имя, например:
         qwen 2.5 3b instruct        — быстрый, CPU
         qwen 2.5 7b instruct        — нужен GPU от 6 ГБ
         dolphin 3                   — без цензуры
   • В правой колонке выберите квант:
         Q4_K_M — разумный баланс (рекомендую),
         Q5_K_M / Q6_K — точнее, но тяжелее,
         IQ2 / Q2 — только если памяти мало.
   • Нажмите Download у нужного файла. Прогресс — внизу.

   Как понять, какой квант потянет ваша машина:
     • модель целиком помещается в видеопамять → ответ мгновенный;
     • если файл больше видеопамяти, но меньше RAM → slower but works;
     • правило: файл ≤ (видеопамять − 1.5 ГБ) для полной скорости.

3. Включить сервер, чтобы Джарвис увидел модель
   • Слева нажмите иконку «Developer / Server» (молния или надписью Server).
   • Вверху выберите скачанную модель.
   • Preset «LLM» (или «VLM» для gemma 3 — она видит картинки).
   • Context length: 4096 и выше. GPU offload: максимум (ползунок вправо).
   • Нажмите «Start Server» — адрес будет http://localhost:1234.

4. Подключить в Джарвисе
   • Настройки → «ИИ-модель»: Провайдер = «LM Studio (локально)».
   • Модель = имя, выбранное в LM Studio (можно «local-model»).
   • Base URL: http://localhost:1234/v1 (уже прописан).
   • «Проверить подключение» → «Подключение к LM Studio успешно».

5. Частые проблемы
   • «Failed to connect» → сервер не запущен (шаг 3) или занят порт 1234.
   • Модель грузится вечно → квант больше памяти, берите Q3/IQ2 или 3B.
   • Медленные ответы → убавьте контекст до 4096 и включите GPU offload.

6. Где лежат файлы моделей
   C:\\Users\\<вы>\\.cache\\lm-studio\\models — можно копировать вручную."""


def check_catalog() -> list[str]:
    """Сверяет каталог с Hugging Face. Возвращает список проблем (пусто = всё живое).

    Каталог хранит имена репозиториев вручную, а HF на несуществующий репо
    отвечает 401 — так же, как на приватный. Без этой проверки битая позиция
    выглядит для пользователя как «модель не скачивается».
    """
    problems: list[str] = []
    for spec in CATALOG:
        filename = pick_filename(spec.repo, spec)
        if not filename:
            why = "репозиторий не найден" if not repo_exists(spec.repo) else "нет gguf-файлов"
            problems.append(f"{spec.key}: {spec.repo} — {why}")
            continue
        if spec.vision and not find_mmproj(spec.repo, spec.quant):
            problems.append(
                f"{spec.key}: {spec.repo} — не найден mmproj, скриншоты работать не будут"
            )
    return problems


# ---------------------------------------------------------------------------
# Каталог локальных моделей генерации фото/видео
# ---------------------------------------------------------------------------


@dataclass
class MediaModelSpec:
    """Описание модели генерации (фото/видео) для скачивания и запуска."""

    key: str
    title: str
    kind: str  # "photo" | "video"
    repo: str
    engine: str  # "diffusers" | "comfyui"
    size_gb: float
    vram_gb: float  # минимальная VRAM для комфортной работы
    note: str = ""
    default_steps: int = 25
    default_cfg: float = 7.0
    default_width: int = 1024
    default_height: int = 1024
    default_fps: int = 0  # 0 = не применимо (фото)
    default_duration: int = 0  # 0 = не применимо (фото)

    def fit(self, hw: Hardware) -> tuple[bool, str]:
        """Подходит ли модель под это железо и почему."""
        if hw.cuda_available:
            if self.vram_gb <= hw.vram_gb:
                return True, "вся модель в видеопамяти — оптимальная скорость"
            elif self.size_gb <= hw.ram_gb * 0.6:
                return True, "часть в RAM — будет медленнее, но работать будет"
            else:
                return False, f"нужно ~{self.vram_gb:.0f} ГБ VRAM, есть {hw.vram_gb:.0f} ГБ"
        else:
            if self.size_gb <= hw.ram_gb * 0.5:
                return True, "только CPU — очень медленно (часы на видео)"
            else:
                return False, f"нужно ~{self.size_gb:.0f} ГБ RAM, есть {hw.ram_gb:.0f} ГБ"

    @property
    def badges(self) -> str:
        parts = [f"{'📷 Фото' if self.kind == 'photo' else '🎬 Видео'}"]
        if self.vram_gb <= 8:
            parts.append("🟢 до 8 ГБ")
        elif self.vram_gb <= 16:
            parts.append("🟡 до 16 ГБ")
        else:
            parts.append("🔴 24+ ГБ")
        return " · ".join(parts)


CATALOG_MEDIA: list[MediaModelSpec] = [
    # --- ГЕНЕРАЦИЯ ФОТО ---
    MediaModelSpec(
        key="flux_schnell",
        title="Flux.1 Schnell · быстрый",
        kind="photo",
        repo="black-forest-labs/FLUX.1-schnell",
        engine="diffusers",
        size_gb=24.0,
        vram_gb=12.0,
        note="4 шага генерации, лучшее качество среди открытых.",
        default_steps=4,
        default_cfg=1.0,
    ),
    MediaModelSpec(
        key="flux_dev",
        title="Flux.1 Dev · качество",
        kind="photo",
        repo="black-forest-labs/FLUX.1-dev",
        engine="diffusers",
        size_gb=24.0,
        vram_gb=16.0,
        note="Медленнее Schnell, но детальнее. Нужен запрос доступа на HF.",
        default_steps=28,
        default_cfg=3.5,
    ),
    MediaModelSpec(
        key="sdxl_base",
        title="Stable Diffusion XL 1.0",
        kind="photo",
        repo="stabilityai/stable-diffusion-xl-base-1.0",
        engine="diffusers",
        size_gb=7.0,
        vram_gb=8.0,
        note="Золотой стандарт: много LoRA, плагинов, примеров.",
    ),
    MediaModelSpec(
        key="sd15",
        title="Stable Diffusion 1.5",
        kind="photo",
        repo="runwayml/stable-diffusion-v1-5",
        engine="diffusers",
        size_gb=4.0,
        vram_gb=4.0,
        note="Лёгкая, быстрая, работает даже на CPU. Много стилей.",
        default_steps=20,
    ),
    MediaModelSpec(
        key="sd35_medium",
        title="Stable Diffusion 3.5 Medium",
        kind="photo",
        repo="stabilityai/stable-diffusion-3.5-medium",
        engine="diffusers",
        size_gb=12.0,
        vram_gb=10.0,
        note="Новая архитектура MMDiT: лучше текст на картинках.",
    ),
    # --- ГЕНЕРАЦИЯ ВИДЕО ---
    MediaModelSpec(
        key="wan_21_1_3b",
        title="Wan 2.1 · 1.3B текст→видео",
        kind="video",
        repo="Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        engine="diffusers",
        size_gb=17.0,
        vram_gb=12.0,
        note="5 сек @ 24 fps. Лучшее открытое видео.",
        default_fps=24,
        default_duration=5,
    ),
    MediaModelSpec(
        key="cogvideox_2b",
        title="CogVideoX-2B · текст→видео",
        kind="video",
        repo="THUDM/CogVideoX-2b",
        engine="diffusers",
        size_gb=14.0,
        vram_gb=16.0,
        note="6 сек @ 8 fps. Хорошая физика движения.",
        default_fps=8,
        default_duration=6,
    ),
    MediaModelSpec(
        key="ltx_video",
        title="LTX-Video 0.9.1 · быстрый",
        kind="video",
        repo="Lightricks/LTX-Video",
        engine="diffusers",
        size_gb=6.0,
        vram_gb=8.0,
        note="Генерирует быстрее, чем смотрят. Реалтайм-качество.",
        default_fps=25,
        default_duration=4,
    ),
]


# ---------------------------------------------------------------------------
# Мульти-запуск: несколько моделей одновременно (ServerPool)
# ---------------------------------------------------------------------------


class ServerPool:
    """Пул локальных llama-server + генераторов: мультимодельность как в LM Studio.

    Позволяет держать в памяти несколько моделей одновременно (текстовую, vision,
    кодинг-модель, генератор фото) и быстро переключаться между ними без
    перезагрузки.
    """

    def __init__(self) -> None:
        self._text: dict[str, LocalServer] = {}  # {model_path: LocalServer}
        self._media: dict[str, Any] = {}  # {model_key: MediaGenerator | None}
        self._lock = threading.Lock()

    # --- Текстовые серверы ---
    def add_text(self, model_path: str | Path, server: LocalServer) -> None:
        path = str(Path(model_path).resolve())
        with self._lock:
            self._text[path] = server

    def remove_text(self, model_path: str | Path, stop: bool = True) -> bool:
        path = str(Path(model_path).resolve())
        with self._lock:
            srv = self._text.pop(path, None)
        if srv is not None and stop:
            try:
                srv.stop()
            except Exception:
                pass
        return srv is not None

    def get_text(self, model_path: str | Path) -> LocalServer | None:
        path = str(Path(model_path).resolve())
        with self._lock:
            return self._text.get(path)

    def running_text(self) -> list[dict[str, Any]]:
        """Список запущенных текстовых серверов для UI."""
        out: list[dict[str, Any]] = []
        with self._lock:
            for path, srv in self._text.items():
                alive = srv.running()
                pid = srv.process.pid if alive and srv.process else 0
                out.append({
                    "type": "text",
                    "path": path,
                    "name": Path(path).name,
                    "alive": alive,
                    "pid": pid,
                    "url": srv.base_url if alive else "",
                    "gpu": srv.gpu_active,
                })
        return out

    # --- Медиа-генераторы ---
    def add_media(self, key: str, generator: Any) -> None:
        with self._lock:
            self._media[key] = generator

    def remove_media(self, key: str) -> bool:
        with self._lock:
            return self._media.pop(key, None) is not None

    def get_media(self, key: str) -> Any:
        with self._lock:
            return self._media.get(key)

    def running_media(self) -> list[dict[str, Any]]:
        """Список загруженных генераторов для UI."""
        out: list[dict[str, Any]] = []
        with self._lock:
            for key, gen in self._media.items():
                out.append({
                    "type": "media",
                    "key": key,
                    "alive": gen is not None,
                    "loaded": getattr(gen, "_loaded", False),
                })
        return out

    # --- Память ---
    def memory_stats(self) -> dict[str, float]:
        """Суммарное потребление RAM и VRAM всеми запущенными серверами."""
        ram_gb = 0.0
        vram_gb = 0.0
        try:
            import psutil
        except ImportError:
            return {"ram_gb": 0.0, "vram_gb": 0.0}
        with self._lock:
            for srv in self._text.values():
                if srv.process is None:
                    continue
                try:
                    if srv.process.poll() is not None:
                        continue
                    proc = psutil.Process(srv.process.pid)
                    mem = proc.memory_info()
                    ram_gb += mem.rss / 1024**3
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        # VRAM: суммируем по всем процессам с llama-server
        try:
            import subprocess

            exe = shutil.which("nvidia-smi")
            if exe:
                out = subprocess.run(
                    [exe, "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=8,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout.strip()
                for line in out.splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 2:
                        try:
                            vram_gb += float(parts[1]) / 1024.0
                        except ValueError:
                            pass
        except Exception:
            pass
        return {"ram_gb": round(ram_gb, 2), "vram_gb": round(vram_gb, 2)}

    def list_all(self) -> list[dict[str, Any]]:
        """Все запущенные модели (текст + медиа) для панели UI."""
        return self.running_text() + self.running_media()

    def stop_all(self) -> None:
        with self._lock:
            for srv in self._text.values():
                try:
                    srv.stop()
                except Exception:
                    pass
            self._text.clear()
            self._media.clear()


_pool: ServerPool | None = None


def get_pool() -> ServerPool:
    """Один пул на приложение."""
    global _pool
    if _pool is None:
        _pool = ServerPool()
    return _pool


def download_media_model(
    spec: MediaModelSpec,
    cache_dir: str | Path | None = None,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> str:
    """Скачивает модель генерации через huggingface_hub.

    Возвращает путь к локальной папке модели.
    """
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        raise RuntimeError(
            "Нужен пакет huggingface_hub: pip install huggingface_hub"
        )
    dest = Path(cache_dir) if cache_dir else runtime_dir().parent.parent / "models" / "media"
    dest.mkdir(parents=True, exist_ok=True)
    if on_progress:
        on_progress("Скачивание модели", 0.1, spec.repo)
    try:
        path = snapshot_download(
            repo_id=spec.repo,
            cache_dir=str(dest),
            local_dir_use_symlinks=False,
            resume_download=True,
        )
    except Exception as exc:
        if "401" in str(exc) or "gated" in str(exc).lower():
            raise RuntimeError(
                f"Модель {spec.repo} требует доступа. "
                f"Зайдите на https://huggingface.co/{spec.repo} и запросите доступ "
                f"(Flux Dev и некоторые другие — gated-модели). "
                f"Затем hf auth login."
            ) from exc
        raise
    if on_progress:
        on_progress("Готово", 1.0, str(path))
    return str(path)


if __name__ == "__main__":
    issues = check_catalog()
    for line in issues:
        print("ПРОБЛЕМА:", line)
    print("Каталог в порядке." if not issues else f"Позиций с проблемами: {len(issues)}")

