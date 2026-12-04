"""Генерация фото и видео: облачные провайдеры + локальные модели.

Поддерживает:
- Фото: Pollinations (бесплатно, без ключа), OpenAI DALL-E, Flux (через OpenRouter), ComfyUI API
- Видео: fal.ai, Replicate
- Локально: diffusers (если torch установлен), ComfyUI (отдельный сервер)
"""

from __future__ import annotations

import json
import logging
import os
import base64
import io
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

log = logging.getLogger(__name__)


@dataclass
class GenerationResult:
    """Результат генерации медиа."""
    success: bool
    file_path: str | None
    url: str | None
    error: str = ""
    provider: str = ""
    model: str = ""
    seed: int = 0
    width: int = 0
    height: int = 0


@dataclass
class MediaSettings:
    """Настройки генерации медиа."""
    # Общие
    output_dir: str = str(Path("models"))
    # Фото
    photo_provider: str = "pollinations"  # "pollinations" | "openai" | "openrouter" | "comfyui" | "diffusers"
    photo_model: str = "flux"
    photo_width: int = 1024
    photo_height: int = 1024
    photo_steps: int = 25
    photo_cfg: float = 7.0
    photo_seed: int = -1  # -1 = random
    # Видео
    video_provider: str = "fal"  # "fal" | "replicate" | "comfyui"
    video_model: str = "wan-2.1"
    video_duration: int = 5
    video_width: int = 832
    video_height: int = 480
    video_fps: int = 8
    video_seed: int = -1
    # ComfyUI (локальный сервер)
    comfyui_url: str = "http://127.0.0.1:8188"
    comfyui_api_key: str = ""


class MediaGenerator:
    """Генератор фото и видео."""

    def __init__(self, settings: MediaSettings, api_keys: dict[str, str] | None = None) -> None:
        self.settings = settings
        self.api_keys = api_keys or {}
        self._output_dir = Path(settings.output_dir)
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._photos_dir = self._output_dir / "photos"
        self._photos_dir.mkdir(exist_ok=True)
        self._videos_dir = self._output_dir / "videos"
        self._videos_dir.mkdir(exist_ok=True)

    def generate_photo(
        self,
        prompt: str,
        negative_prompt: str = "",
        width: int | None = None,
        height: int | None = None,
        steps: int | None = None,
        cfg: float | None = None,
        seed: int | None = None,
        progress: Callable[[str, float, str], None] | None = None,
    ) -> GenerationResult:
        """Генерирует изображение через настроенного провайдера."""
        w = width or self.settings.photo_width
        h = height or self.settings.photo_height
        s = steps or self.settings.photo_steps
        c = cfg or self.settings.photo_cfg
        sd = seed if seed is not None else self.settings.photo_seed
        provider = self.settings.photo_provider

        if progress:
            progress("Генерация фото", 0.1, provider)

        if provider == "pollinations":
            return self._gen_pollinations_photo(prompt, w, h, sd)
        elif provider == "openai":
            return self._gen_openai_photo(prompt, w, h, sd, negative_prompt, progress)
        elif provider == "openrouter":
            return self._gen_openrouter_photo(prompt, w, h, sd, s, c, negative_prompt, progress)
        elif provider == "comfyui":
            return self._gen_comfyui_photo(prompt, w, h, sd, s, c, negative_prompt, progress)
        elif provider == "diffusers":
            return self._gen_diffusers_photo(prompt, w, h, sd, s, c, negative_prompt, progress)
        else:
            return GenerationResult(False, None, None, f"Неизвестный провайдер фото: {provider}", provider)

    def generate_video(
        self,
        prompt: str,
        width: int | None = None,
        height: int | None = None,
        duration: int | None = None,
        seed: int | None = None,
        progress: Callable[[str, float, str], None] | None = None,
    ) -> GenerationResult:
        """Генерирует видео через настроенного провайдера."""
        w = width or self.settings.video_width
        h = height or self.settings.video_height
        dur = duration or self.settings.video_duration
        sd = seed if seed is not None else self.settings.video_seed
        provider = self.settings.video_provider

        if progress:
            progress("Генерация видео", 0.1, provider)

        if provider == "fal":
            return self._gen_fal_video(prompt, w, h, dur, sd, progress)
        elif provider == "replicate":
            return self._gen_replicate_video(prompt, w, h, dur, sd, progress)
        elif provider == "comfyui":
            return self._gen_comfyui_video(prompt, w, h, dur, sd, progress)
        else:
            return GenerationResult(False, None, None, f"Неизвестный провайдер видео: {provider}", provider)

    def list_models(self) -> list[dict[str, str]]:
        """Возвращает список доступных моделей."""
        return [
            # Фото
            {"type": "photo", "provider": "pollinations", "model": "flux", "label": "Flux (бесплатно)", "requires_key": False},
            {"type": "photo", "provider": "pollinations", "model": "turbo", "label": "Turbo (бесплатно, быстро)", "requires_key": False},
            {"type": "photo", "provider": "openai", "model": "dall-e-3", "label": "DALL-E 3", "requires_key": True},
            {"type": "photo", "provider": "openrouter", "model": "black-forest-labs/flux-1.1-pro", "label": "Flux 1.1 Pro (OpenRouter)", "requires_key": True},
            {"type": "photo", "provider": "openrouter", "model": "black-forest-labs/flux-schnell", "label": "Flux Schnell (OpenRouter)", "requires_key": True},
            {"type": "photo", "provider": "comfyui", "model": "flux-schnell", "label": "Flux Schnell (ComfyUI локально)", "requires_key": False},
            {"type": "photo", "provider": "diffusers", "model": "stabilityai/stable-diffusion-xl-base-1.0", "label": "SDXL (diffusers, нужен torch)", "requires_key": False},
            {"type": "photo", "provider": "diffusers", "model": "runwayml/stable-diffusion-v1-5", "label": "SD 1.5 (diffusers, нужен torch)", "requires_key": False},
            # Видео
            {"type": "video", "provider": "fal", "model": "fal-ai/wan-2.1", "label": "Wan 2.1 (fal.ai)", "requires_key": True},
            {"type": "video", "provider": "fal", "model": "fal-ai/ltx-video-2", "label": "LTX-Video 2 (fal.ai)", "requires_key": True},
            {"type": "video", "provider": "replicate", "model": "lumaai/luma-dragon", "label": "Luma Dragon (Replicate)", "requires_key": True},
            {"type": "video", "provider": "comfyui", "model": "wan-2.1", "label": "Wan 2.1 (ComfyUI локально)", "requires_key": False},
        ]

    @staticmethod
    def _sniff_ext(data: bytes, default: str) -> str:
        """Расширение по сигнатуре байтов: Pollinations отдаёт JPEG под .png."""
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return ".png"
        if data[:3] == b"\xff\xd8\xff":
            return ".jpg"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp"
        if data[:4] == b"GIF8":
            return ".gif"
        return default

    def _unique_name(self, prefix: str, ext: str) -> str:
        """Имя без коллизий: два кадра за одну секунду — обычный случай."""
        base = f"{prefix}_{int(time.time())}"
        candidate = base + ext
        n = 1
        while (self._photos_dir / candidate).exists():
            candidate = f"{base}-{n}{ext}"
            n += 1
        return candidate

    def _save_result(self, image_bytes: bytes, prefix: str = "img") -> str:
        """Сохраняет байты в файл, возвращает путь."""
        ext = self._sniff_ext(image_bytes, ".png")
        path = self._photos_dir / self._unique_name(prefix, ext)
        path.write_bytes(image_bytes)
        return str(path)

    def _save_video(self, video_bytes: bytes) -> str:
        """Сохраняет видео в файл."""
        ext = ".webm" if video_bytes[:4] == b"\x1a\x45\xdf\xa3" else ".mp4"
        ts = int(time.time())
        fname = f"video_{ts}{ext}"
        path = self._videos_dir / fname
        n = 1
        while path.exists():
            path = self._videos_dir / f"video_{ts}-{n}{ext}"
            n += 1
        path.write_bytes(video_bytes)
        return str(path)

    # --- Pollinations (бесплатно, без ключа) ---
    def _gen_pollinations_photo(
        self, prompt: str, width: int, height: int, seed: int
    ) -> GenerationResult:
        """Pollinations — бесплатный API, без ключа."""
        url = "https://image.pollinations.ai/prompt/" + requests.utils.quote(prompt)
        params: dict[str, Any] = {"width": width, "height": height}
        if seed >= 0:
            params["seed"] = seed
        try:
            resp = requests.get(url, params=params, timeout=120)
            resp.raise_for_status()
            path = self._save_result(resp.content)
            return GenerationResult(True, path, resp.url, provider="pollinations", model="flux", seed=seed, width=width, height=height)
        except Exception as exc:
            return GenerationResult(False, None, None, str(exc), "pollinations")

    # --- OpenAI DALL-E ---
    def _gen_openai_photo(
        self, prompt: str, width: int, height: int, seed: int,
        negative_prompt: str, progress: Callable | None,
    ) -> GenerationResult:
        """OpenAI Images API (DALL-E 3)."""
        api_key = self.api_keys.get("openai", "")
        if not api_key:
            return GenerationResult(False, None, None, "Нет API-ключа OpenAI", "openai")
        if progress:
            progress("OpenAI DALL-E", 0.3, "генерация...")
        url = "https://api.openai.com/v1/images/generations"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        body: dict[str, Any] = {
            "model": "dall-e-3",
            "prompt": prompt,
            "size": f"{width}x{height}",
            "response_format": "b64_json",
            "n": 1,
        }
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=120)
            resp.raise_for_status()
            data = resp.json()["data"][0]["b64_json"]
            path = self._save_result(base64.b64decode(data))
            return GenerationResult(True, path, None, provider="openai", model="dall-e-3", width=width, height=height)
        except Exception as exc:
            return GenerationResult(False, None, None, str(exc), "openai")

    # --- OpenRouter (Flux) ---
    def _gen_openrouter_photo(
        self, prompt: str, width: int, height: int, seed: int,
        steps: int, cfg: float, negative_prompt: str, progress: Callable | None,
    ) -> GenerationResult:
        """Flux через OpenRouter (images API)."""
        api_key = self.api_keys.get("openrouter", "")
        if not api_key:
            return GenerationResult(False, None, None, "Нет API-ключа OpenRouter", "openrouter")
        if progress:
            progress("OpenRouter Flux", 0.2, "ожидание очереди...")
        url = "https://openrouter.ai/api/v1/images/generations"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/FridayPlay200/Jarvis",
            "X-Title": "JARVIS",
        }
        body: dict[str, Any] = {
            "model": "black-forest-labs/flux-schnell",
            "prompt": prompt,
            "width": width,
            "height": height,
            "steps": steps,
            "cfg": cfg,
        }
        if negative_prompt:
            body["negative_prompt"] = negative_prompt
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=180)
            resp.raise_for_status()
            data = resp.json()
            # OpenRouter images API возвращает b64 или url
            if "results" in data and data["results"][0].get("b64_json"):
                path = self._save_result(base64.b64decode(data["results"][0]["b64_json"]))
            elif "results" in data and data["results"][0].get("url"):
                img_resp = requests.get(data["results"][0]["url"], timeout=30)
                path = self._save_result(img_resp.content)
            else:
                return GenerationResult(False, None, None, "Неизвестный формат ответа OpenRouter", "openrouter")
            return GenerationResult(True, path, None, provider="openrouter", model="flux-schnell", width=width, height=height)
        except Exception as exc:
            return GenerationResult(False, None, None, str(exc), "openrouter")

    # --- ComfyUI (локальный сервер) ---
    def _gen_comfyui_photo(
        self, prompt: str, width: int, height: int, seed: int,
        steps: int, cfg: float, negative_prompt: str, progress: Callable | None,
    ) -> GenerationResult:
        """Flux/SD через ComfyUI API."""
        base = self.settings.comfyui_url.rstrip("/")
        if progress:
            progress("ComfyUI", 0.1, "отправка workflow...")
        # Простой Flux workflow через ComfyUI API
        prompt_data: dict[str, Any] = {"text": prompt, "width": width, "height": height, "steps": steps, "cfg": cfg}
        if negative_prompt:
            prompt_data["negative_prompt"] = negative_prompt
        if seed >= 0:
            prompt_data["seed"] = seed
        try:
            resp = requests.post(f"{base}/prompt", json={"prompt": prompt_data}, timeout=30)
            resp.raise_for_status()
            prompt_id = resp.json().get("prompt_id")
            if not prompt_id:
                return GenerationResult(False, None, None, "ComfyUI не вернул prompt_id", "comfyui")
            # Ждём завершения
            for _ in range(120):
                time.sleep(2)
                if progress:
                    progress("ComfyUI", 0.5, "генерация...")
                resp = requests.get(f"{base}/history/{prompt_id}", timeout=10)
                history = resp.json()
                if prompt_id in history:
                    outputs = history[prompt_id].get("outputs", {})
                    for node_id, node_output in outputs.items():
                        if "images" in node_output:
                            img_info = node_output["images"][0]
                            img_resp = requests.get(
                                f"{base}/view?filename={img_info['filename']}&subfolder={img_info.get('subfolder', '')}&type={img_info.get('type', 'output')}",
                                timeout=30,
                            )
                            path = self._save_result(img_resp.content)
                            return GenerationResult(True, path, None, provider="comfyui", model="flux-schnell", width=width, height=height)
                    break
            return GenerationResult(False, None, None, "ComfyUI не вернул изображение", "comfyui")
        except Exception as exc:
            return GenerationResult(False, None, None, f"ComfyUI error: {exc}", "comfyui")

    # --- Diffusers (локально, требует torch) ---
    def _gen_diffusers_photo(
        self, prompt: str, width: int, height: int, seed: int,
        steps: int, cfg: float, negative_prompt: str, progress: Callable | None,
    ) -> GenerationResult:
        """SD/Flux через diffusers (требует torch)."""
        try:
            import torch
            from diffusers import StableDiffusionPipeline
        except ImportError:
            return GenerationResult(False, None, None, "diffusers/torch не установлен. pip install torch diffusers", "diffusers")
        model_name = "runwayml/stable-diffusion-v1-5"
        if progress:
            progress("Diffusers", 0.1, f"загрузка {model_name}...")
        try:
            pipe = StableDiffusionPipeline.from_pretrained(model_name, torch_dtype=torch.float16)
            pipe = pipe.to("cuda" if torch.cuda.is_available() else "cpu")
        except Exception as exc:
            return GenerationResult(False, None, None, f"diffusers ошибка: {exc}", "diffusers")
        if progress:
            progress("Diffusers", 0.5, "генерация...")
        try:
            result = pipe(
                prompt=prompt,
                negative_prompt=negative_prompt if negative_prompt else None,
                width=width,
                height=height,
                num_inference_steps=steps,
                guidance_scale=cfg,
                generator=torch.Generator().manual_seed(seed) if seed >= 0 else None,
            )
            from PIL import Image  # noqa: F401
            img = result.images[0]
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            path = self._save_result(buf.getvalue())
            return GenerationResult(True, path, None, provider="diffusers", model=model_name, width=width, height=height)
        except Exception as exc:
            return GenerationResult(False, None, None, str(exc), "diffusers")

    # --- fal.ai (видео) ---
    def _gen_fal_video(
        self, prompt: str, width: int, height: int, duration: int,
        seed: int, progress: Callable | None,
    ) -> GenerationResult:
        """Wan 2.1 / LTX-Video через fal.ai API."""
        api_key = self.api_keys.get("fal", "")
        if not api_key:
            return GenerationResult(False, None, None, "Нет API-ключа fal.ai", "fal")
        model = "fal-ai/wan-2.1"
        if progress:
            progress("fal.ai", 0.1, "отправка запроса...")
        url = f"https://fal.run/{model}"
        headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}
        body: dict[str, Any] = {
            "prompt": prompt,
            "image_size": f"{width}x{height}",
            "seconds": duration,
        }
        if seed >= 0:
            body["seed"] = seed
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=300)
            resp.raise_for_status()
            data = resp.json()
            video_url = data.get("video_url") or data.get("images", [{}])[0].get("url")
            if video_url:
                vid_resp = requests.get(video_url, timeout=60)
                path = self._save_video(vid_resp.content)
                return GenerationResult(True, path, video_url, provider="fal", model=model, width=width, height=height)
            return GenerationResult(False, None, None, "fal.ai не вернул видео", "fal")
        except Exception as exc:
            return GenerationResult(False, None, None, str(exc), "fal")

    # --- Replicate (видео) ---
    def _gen_replicate_video(
        self, prompt: str, width: int, height: int, duration: int,
        seed: int, progress: Callable | None,
    ) -> GenerationResult:
        """Luma Dragon / другие видео-модели через Replicate API."""
        api_key = self.api_keys.get("replicate", "")
        if not api_key:
            return GenerationResult(False, None, None, "Нет API-ключа Replicate", "replicate")
        model_version = "lumaai/luma-dragon:abc123"  # placeholder — реальная версия берётся из UI
        if progress:
            progress("Replicate", 0.1, "отправка запроса...")
        url = "https://api.replicate.com/v1/predictions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        body: dict[str, Any] = {
            "version": model_version,
            "input": {
                "prompt": prompt,
                "video_length": "5_frames",
                "fps": 8,
            },
        }
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=30)
            resp.raise_for_status()
            prediction = resp.json()
            pred_id = prediction.get("id")
            if not pred_id:
                return GenerationResult(False, None, None, "Replicate не вернул prediction id", "replicate")
            # Polling
            for _ in range(120):
                time.sleep(5)
                if progress:
                    progress("Replicate", 0.5, "ожидание генерации...")
                poll = requests.get(f"{url}/{pred_id}", headers=headers, timeout=30)
                status_data = poll.json()
                status = status_data.get("status")
                if status == "succeeded":
                    video_url = status_data.get("output")
                    if isinstance(video_url, list):
                        video_url = video_url[0]
                    if video_url:
                        vid_resp = requests.get(video_url, timeout=60)
                        path = self._save_video(vid_resp.content)
                        return GenerationResult(True, path, video_url, provider="replicate", model=model_version.split(":")[0], width=width, height=height)
                    break
                elif status in ("failed", "canceled"):
                    return GenerationResult(False, None, None, f"Replicate: {status}", "replicate")
            return GenerationResult(False, None, None, "Replicate timeout", "replicate")
        except Exception as exc:
            return GenerationResult(False, None, None, str(exc), "replicate")

    # --- ComfyUI видео ---
    def _gen_comfyui_video(
        self, prompt: str, width: int, height: int, duration: int,
        seed: int, progress: Callable | None,
    ) -> GenerationResult:
        """Wan 2.1 через ComfyUI API."""
        base = self.settings.comfyui_url.rstrip("/")
        if progress:
            progress("ComfyUI Video", 0.1, "отправка workflow...")
        try:
            resp = requests.post(
                f"{base}/prompt",
                json={"prompt": {"prompt": prompt, "width": width, "height": height, "duration": duration}},
                timeout=30,
            )
            resp.raise_for_status()
            prompt_id = resp.json().get("prompt_id")
            if not prompt_id:
                return GenerationResult(False, None, None, "ComfyUI Video: нет prompt_id", "comfyui")
            for _ in range(300):
                time.sleep(3)
                if progress:
                    progress("ComfyUI Video", 0.3, "генерация видео...")
                resp = requests.get(f"{base}/history/{prompt_id}", timeout=10)
                history = resp.json()
                if prompt_id in history:
                    outputs = history[prompt_id].get("outputs", {})
                    for node_id, node_output in outputs.items():
                        if "gifs" in node_output or "videos" in node_output:
                            video_info = node_output.get("gifs", node_output.get("videos", [{}]))[0]
                            vid_resp = requests.get(
                                f"{base}/view?filename={video_info['filename']}&subfolder={video_info.get('subfolder', '')}&type={video_info.get('type', 'output')}",
                                timeout=60,
                            )
                            path = self._save_video(vid_resp.content)
                            return GenerationResult(True, path, None, provider="comfyui", model="wan-2.1", width=width, height=height)
                    break
            return GenerationResult(False, None, None, "ComfyUI Video timeout", "comfyui")
        except Exception as exc:
            return GenerationResult(False, None, None, f"ComfyUI Video error: {exc}", "comfyui")


def create_generator(settings: MediaSettings, api_keys: dict[str, str] | None = None) -> MediaGenerator:
    """Фабрика MediaGenerator."""
    return MediaGenerator(settings, api_keys)
