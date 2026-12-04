<p align="center">
  <img src="logo.jpg" alt="J.A.R.V.I.S." width="220">
</p>

<h1 align="center">J.A.R.V.I.S. — a voice AI assistant for Windows</h1>

<p align="center">
  <b>Karl</b> listens, speaks and acts: he controls your PC, searches the web,
  writes code, draws images and generates video — locally or in the cloud.
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white">
  <img alt="PySide6" src="https://img.shields.io/badge/PySide6-Qt6-41CD52?logo=qt&logoColor=white">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-10%2F11-0078D4?logo=windows&logoColor=white">
  <img alt="Tools" src="https://img.shields.io/badge/tools-151-6f42c1">
  <img alt="Offline" src="https://img.shields.io/badge/offline-no%20internet-2ea44f">
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#local-models-and-gpu">Local models</a> ·
  <a href="#image-and-video-generation">Media</a> ·
  <a href="#building-the-exe">Build</a> ·
  <a href="#support">Support</a>
</p>

<p align="center">
  <a href="README.md">Русская версия →</a>
</p>

---

## What it is

A full desktop assistant in the spirit of J.A.R.V.I.S.: a living holographic
sphere, neural voice, speech recognition, an agent loop with tool calling and
**151 computer-control tools**. It works with cloud models (OpenRouter, Gemini,
Mistral, DeepSeek) and **fully offline** on a local GGUF model through llama.cpp
with NVIDIA GPU acceleration.

It does not just answer — it **acts**: launches apps, clicks through interfaces,
edits files, runs tests, searches the web, draws images and assembles video.
Results appear right in the chat: markdown, file diffs, image previews and a
video player.

---

## Features

### Agent and tools
- **151 tools** across 11 categories: files and code, terminal, windows, input,
  screen, audio, network, web, media, system, utilities.
- **Semantic Router** — only the top 8 relevant schemas go into the request
  instead of all 151. Local models stay focused, every tool remains reachable.
- **`search_tools`** — a meta-tool: the model finds the right function by
  description.
- **Step cards** in the chat feed: tool call, arguments, result.
- **File diffs** like Claude Code: added, removed, line counts.
- **Git from chat**: status, diff, log, add, commit, push, pull, branches, stash.
- **Headless browser** (Playwright): navigation, clicks, forms, link extraction,
  screenshots, DuckDuckGo search — no windows opened.

### Voice
- **Recognition**: Vosk (offline), Faster-Whisper (local, CUDA), Google Speech.
- **Neural voice**: Edge TTS, Piper (offline ONNX), ElevenLabs, Silero, SAPI5.
- **Sentence-streamed speech** — the first sentence plays while the next one is
  being synthesized. No waiting for the whole answer.
- **Voice cache** and prewarming of common phrases at startup.
- **Barge-in**: interrupt the assistant by voice.
- **Offline commands** without internet or a model: time, volume, apps,
  screenshots, windows, clipboard, power.
- **SendInput scan codes** — hotkeys such as `Ctrl+T` work even on a Russian
  keyboard layout.

### Local models
- GGUF catalog matched **to your hardware** (VRAM/RAM) with quality badges.
- Multi-threaded Hugging Face downloads that resume after interruption.
- One-click llama.cpp server, optional autostart with the app.
- **CUDA backend is fetched automatically**: DLLs are unpacked into
  `runtime/llama.cpp` and `--list-devices` reports `CUDA0`.
  On an RTX 5060 Ti: ~3600 tok/s prefill, 50–80 tok/s generation, cold answer
  under a second.
- **Multi-model pool**: several local servers at once, RAM/VRAM tracking,
  load and unload on demand.
- Configurable models folder and GPU layer count (`n_gpu_layers`, `-1` = auto).

### Media
- **Images**: Pollinations (free, no key), OpenAI, OpenRouter, ComfyUI,
  Diffusers. Provider, model, size, steps, CFG — in settings and next to the
  input field.
- **Video**: fal.ai, Replicate, ComfyUI. Duration, fps, resolution.
- **Input modes**: Chat / Photo / Video — generation without a round trip
  through the LLM.
- Image preview and video card right in the chat feed.
- **Live Vision**: background screen capture, so "what's on screen" is answered
  from a fresh frame.

### Interface
- Dark sci-fi UI, animated sphere with emotions and orbiting objects.
- Three panels with draggable splitters, chat can expand to the whole window.
- **Attachments**: `Ctrl+V` (image or file from clipboard), paperclip,
  drag & drop. Images are sent to the model as images, other files as paths.
- **Markdown** in answers: code, lists, headings, links, bold.
- **Model badge** under each answer: which model and which mode replied.
- **Icons drawn in code** — no font or emoji dependency.
- **Companion avatar**: transparent always-on-top window that walks around,
  "presses" instead of the cursor and shows subtitles.
- Chat history with search, loading and deletion.

### Thinking modes
- **fast** — short command, instant reaction.
- **image** — go straight to image generation with a detailed prompt.
- **deep** — hard task; uses a dedicated coding model when configured.
- Auto-detected from the request or forced in settings.

---

## Quick start

### Requirements
- Windows 10/11 x64
- Python 3.11+
- Microphone and speakers (for voice mode)
- NVIDIA GPU — optional, but a big speedup for local models

### Install

```powershell
git clone https://github.com/FridayPlay200/Jarvis.git
cd Jarvis
python -m pip install -r requirements.txt
```

Download Chromium once for the headless browser:

```powershell
python -m playwright install chromium
```

OCR needs [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) installed
(`pytesseract` is only a wrapper).

### Run

```powershell
python main.py
```

Debug without audio (text chat):

```powershell
python main.py --no-audio
```

### First setup

1. **Settings → AI model** — pick a provider and paste an API key.
   For fully offline work: **Settings → Local models** → download a model →
   "Start and connect" → provider `localgguf`.
2. **Settings → Voice** — TTS engine and voice. Edge TTS needs no key.
3. **Settings → Recognition** — microphone and STT model.
4. **Settings → Media generation** — image provider (Pollinations by default,
   no key), folders, Live Vision.
5. Say: **"Karl, what time is it"** — or type into the input field.

---

## Local models and GPU

1. **Settings → Local models** → the catalog is matched to your hardware.
2. "Download model" — Hugging Face download that resumes after interruption.
3. "Start and connect" — the llama.cpp server comes up.
4. On **AI model** select the `localgguf` provider.

### CUDA

With an NVIDIA card the app downloads the CUDA build of llama.cpp
(~430 MB) and unpacks `cudart`, `cublas`, `ggml-cuda.dll` into
`runtime/llama.cpp`. The log shows `Model ready (GPU)` and
`--list-devices` reports `CUDA0: <your card>`.

GPU layer count lives on the "Local models" tab:
`-1` — auto, `0` — CPU only.

### Ollama and LM Studio

**Ollama**
1. Download from [ollama.com](https://ollama.com) and install.
2. `ollama pull qwen2.5:3b`
3. In J.A.R.V.I.S.: provider Ollama, model `qwen2.5:3b`.

**LM Studio**
1. Download from [lmstudio.ai](https://lmstudio.ai) and install.
2. Start the Local Server (port 1234).
3. In J.A.R.V.I.S.: OpenAI-compatible provider, URL `http://localhost:1234/v1`.

---

## Image and video generation

### Images
**Pollinations** is used by default — free and keyless. Switch the input field
to **Photo**, type "a cat in a spacesuit" and press Send. The image appears in
the feed.

Other providers: OpenAI (DALL·E), OpenRouter, local ComfyUI, Diffusers on your
own GPU. Settings: model, size, steps, CFG.

### Video
Enable a provider in **Settings → Media generation**: fal.ai, Replicate or local
ComfyUI. Use the **Video** input mode; duration and fps are right there.

---

## Offline voice commands

These work without internet and without a model:

| Command | Action |
|---|---|
| "what time is it", "what's the date" | time and date |
| "louder", "quieter", "mute" | system volume |
| "screenshot" | screen capture |
| "open browser / notepad / calculator / explorer" | launch apps |
| "new tab", "close tab", "reload page" | hotkeys |
| "copy", "paste", "select all", "save" | clipboard and documents |
| "minimize all windows", "close window" | window control |
| "switch window", "fullscreen" | desktops and windows |
| "search …", "open …" | web search and sites |
| "shut down", "restart" | power (with confirmation) |

---

## Building the exe

```powershell
build.bat
```

Or manually:

```powershell
python -m PyInstaller --clean --noconfirm --name=JARVIS ^
  --onedir --windowed --uac-admin ^
  --icon=logo.ico ^
  --add-data "config.json;." ^
  --add-data "logo.jpg;." ^
  --add-data "assets;assets" ^
  --hidden-import=pythoncom ^
  --hidden-import=comtypes ^
  --hidden-import=uiautomation ^
  --exclude-module=PyQt5 --exclude-module=PyQt6 --exclude-module=PySide2 ^
  --exclude-module=matplotlib --exclude-module=scipy ^
  --exclude-module=torch --exclude-module=torchaudio ^
  --exclude-module=pandas --exclude-module=IPython ^
  --exclude-module=notebook --exclude-module=pytest ^
  main.py
```

Result: `dist\JARVIS\JARVIS.exe`, with `config.json`, `logo.jpg` and `logo.ico`
copied next to it. The app requests administrator rights — needed for window,
service and power management.

> The CUDA llama.cpp build and downloaded models are **not** bundled: they live
> in `runtime/` and `models/` next to the executable and are fetched on first
> run.

---

## Project layout

```
main.py              # entry point, logging, crash handling
ui.py                # PySide6: window, chat feed, settings
ai_manager.py        # providers, agent loop, modes, schema router
tool_router.py       # semantic tool selection per request
os_control.py        # ToolRegistry: registration and execution
tools_files.py       # files, code, Git, pip, tests, linters
tools_windows.py     # windows, desktops, services, disks, GPU
tools_system.py      # input, clipboard, audio, screen, network, OCR
web_browser.py       # headless browser on Playwright
media_gen.py         # image and video generation (cloud + local)
live_vision.py       # background screen capture
local_models.py      # GGUF catalog, downloads, llama.cpp, CUDA, server pool
speech.py            # TTS (Edge/Piper/ElevenLabs/Silero/SAPI), STT, listener
commands.py          # offline commands
avatar.py            # companion avatar and preview
chat_history.py      # chat history (JSON)
config.py            # paths, constants, Settings
assets/              # icons, offline audio, Piper voices, Whisper models
runtime/             # llama.cpp (created on first run)
models/              # downloaded GGUF and media models
```

Logs: `logs/jarvis.log`, crash dumps: `logs/crash.log`.
Settings: `config.json` next to the executable.
Chat history: `chats/`.

---

## FAQ

**Does it need internet?**
No. With a local GGUF model, Piper and Vosk it runs fully offline. Internet is
only needed for cloud models, Edge TTS and Pollinations.

**Do I need a GPU?**
Not required, but an NVIDIA GPU makes local models much faster. Everything also
runs on CPU.

**Where do I get an API key?**
From the provider: OpenRouter, Google AI Studio (Gemini), Mistral, DeepSeek.
Pollinations, Edge TTS, Ollama and llama.cpp need no keys.

**Why does the exe ask for administrator rights?**
Window, service, autostart and power management require elevated rights.

**The model answers slowly.**
Check that the log contains `Model ready (GPU)`. On CPU reduce the context or
pick a smaller model. The router already trims tool schemas to 8.

---

## Support

The project is built on enthusiasm. If J.A.R.V.I.S. has been useful, you can
support development:

<p align="center">
  <a href="https://www.donationalerts.com/r/YOUR_NICK">
    <img alt="DonationAlerts" src="https://img.shields.io/badge/DonationAlerts-support%20the%20project-ff5f5f?logo=buymeacoffee&logoColor=white">
  </a>
</p>

> Replace `YOUR_NICK` in the link with your own DonationAlerts profile.

Ideas, bugs and suggestions — in the repository issues.

---

<p align="center">
  <sub>J.A.R.V.I.S. · built with love for the Iron Man</sub>
</p>
