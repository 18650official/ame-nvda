# Ale AI Assistant (standalone desktop app + NVDA add-on)

**Version 2.0 (Preview)** · English · [中文](README.md) · [Contributing](docs/CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

> 2.0 is a **preview**: it installs and runs, but we are still collecting real-world feedback.
> If something goes wrong, use *Export diagnostics* in Settings to produce `AME_REPORT_*.zip` and attach it to an issue.

An AI assistant for **blind and low-vision users**: it reads the screen, looks at images, takes dictation, reads documents, and turns **PDF pages one by one into speakable text** in a two-pane reading window.

One codebase, two ways to run it:

1. **Standalone desktop app (recommended)** — `AleAI.exe` is the whole program: its own Windows SAPI speech, offline speech recognition, the PDF reader, its own windows and settings. **No NVDA required.**
2. **NVDA add-on** — drop `aleAI` into NVDA's `globalPlugins`; shortcuts become NVDA gestures and NVDA does the speaking. Both modes share the config directory and the same features; they run side by side without fighting.

Neither mode depends on seeing the screen: every answer is spoken (the app speaks with SAPI, the add-on speaks through NVDA).

## What's new in 2.0

- **Your screen reader can no longer mute the app**: it always speaks with its own SAPI voice, even when NVDA is running (the old build turned speech off).
- **Tasks end in front**: the window raises itself, silences the screen reader, and the result is spoken in the app's own voice.
- **Dictation gives feedback**: a beep plus “请说话” (please speak) before the microphone opens; recording ends by itself when you stop talking.
- **The speech sidecar self-heals**: it is started on demand, and a mis-set “off” recognition mode is switched back to local with a spoken note.
- **Speech rate and voice apply immediately**, with a *Preview* button in Settings.
- **PDF text repair**: reports whose fonts map Chinese to Kangxi-radical code points no longer show garbage glyphs or stray spaces; `O D:` → `OD:`, `m m H g` → `mmHg`.
- **More robust screen reading**: fixed the worker-thread `wx.CallLater` assertion crash; when a target app stalls UIA the call times out in 3 s and reports honestly instead of inventing content.

![Two-pane reading: original page on the left, text on the right](docs/images/pdf-single-page.png)

## Tech stack

| Layer | What it uses |
| --- | --- |
| Standalone shell | Python 3.12 embeddable + wxPython, `standalone/app`, launcher `AleAI.exe` |
| NVDA add-on | Python 3 (NVDA's own runtime), `globalPlugins/aleAI` |
| Local service | Python 3.12 embeddable, `stt/server.py`, 127.0.0.1:37660 |
| Speech recognition | sherpa-onnx + SenseVoice, fully offline, CPU only, no GPU |
| Speech output | Windows SAPI (standalone) / NVDA synthesizer (add-on) |
| OCR | RapidOCR + onnxruntime as the local fallback |
| PDF | pypdfium2 (pdfium): bookmarks, page labels, text layer, rendering |
| Page understanding | A vision model (default `deepseek-chat`) writing each page from three overlapping bands |
| Reader window | C# WinForms + WebView2, with Markdown-it, KaTeX and highlight.js vendored locally |
| Transport | Local HTTP plus in-page IPC; no third-party relay |

No PyTorch, no GPU. It runs on an 8 GB, i3-2310M machine.

## Install

### 1. Standalone offline bundle (recommended in China)

1. Download `AleAI-Offline-2.0.0.zip` and extract it to a local disk (not a network share).
2. Run **`AleAI-Setup-2.0.0.exe`**. It installs per-user to `%LOCALAPPDATA%\Programs\AleAI`, needs **no administrator rights** and never touches the network.
3. Launch it. NVDA is not needed.

Config and logs live in `%APPDATA%\AleAI` (the uninstaller asks whether to keep them).

### 2. NVDA add-on

NVDA menu → Tools → Add-on Store → Install from file, choose `aleAI-*.nvda-addon`. The add-on uses NVDA's own Python; the local speech/PDF dependencies still come from the standalone install directory (or must be provided separately).

### Known limitations in the 2.0 preview

- When the target app is a **busy Chromium/Electron** application, Windows UIA's `GetFocusedControl` can stall: the app reports “cannot read focus” after 3 seconds instead of guessing. Use `read_tree` in that case, or switch to Notepad, Word or Explorer (focus reads there take milliseconds).
- Small text that only exists inside images of a scanned PDF may be left untranscribed; the page footer states “本页有 N 处图内小字没有转写”.
- Windows only, Chinese UI; no localization yet.

## Keyboard shortcuts

### Standalone app (system-wide hotkeys, work in any program)

| Keys | Action |
| --- | --- |
| `Ctrl+Alt+P` | Settings |
| `Ctrl+Alt+C` | Chat window |
| `Ctrl+Shift+Space` | Voice input (press to start, press again to stop; ends by itself when you stop talking) |
| `Ctrl+Alt+R` | Read the current screen |
| `Ctrl+Alt+E` | Re-read the last answer |
| `Ctrl+Alt+X` | Stop what the AI is doing |
| `Ctrl+Shift+M` | Toggle the app's own speech |
| `Ctrl+Alt+Q` | Quit completely (including the speech sidecar) |

All of them are editable in Settings → Global hotkeys and must include Ctrl, Alt or Win.
When a task finishes the window raises itself, silences the screen reader and then speaks the result with its own voice.

### NVDA add-on

| Keys | Action |
| --- | --- |
| `NVDA+Ctrl+Space` | Settings (API key, models, speech, hotkeys) |
| `NVDA+Alt+V` | Chat window |
| `NVDA+Alt+Space` | Voice input |
| `NVDA+Alt+D` / `NVDA+Alt+R` | Read screen / re-read |
| `NVDA+Alt+S` / `NVDA+Alt+M` | Stop / toggle speech |

Every one of these can be re-bound to another NVDA gesture in Settings.

### Reader window (same in both modes)

### Reader window

| Keys | Action |
| --- | --- |
| `Ctrl+Up` / `Ctrl+Down` | previous / next page (500 ms debounce) |
| `Ctrl+Shift+Up` / `Ctrl+Shift+Down` | scroll the text pane only |
| `Ctrl+=` / `Ctrl+-` | text zoom |
| `Ctrl+F` | find; highlights on this page, otherwise searches pages already transcribed |
| `Ctrl+Shift+Left` / `Ctrl+Shift+Right` | resize the original-page pane |
| `Ctrl+Shift+=` / `Ctrl+Shift+-` | zoom the original page |
| `Ctrl+Shift+P` | show or hide the original page |
| `Ctrl+Shift+D` | invert the original page |
| `Tab` | switch between panes |
| `Ctrl+W` | close the window |

A fixed **previous / page N / next** bar sits under the reading area and is reachable with Tab.

## Usage

### Reading documents

Hand it Word, Excel, PowerPoint, PDF, images or a web page. Text documents become clean Markdown. Scanned PDFs are transcribed **page by page** by the vision model into a two-pane view: the original page image on the left, speakable and searchable text on the right. Formulas come out as **TeX** rendered by KaTeX, and figures that matter (curves, geometry, structure diagrams, charts) are cropped from the page and inserted in place; in inverted mode they switch to a white-background twin.

![Formula rendering](docs/images/pdf-math.png)

### Table of contents

Real bookmarks are used when they exist. When bookmarks are junk or missing, the assistant **looks for the actual contents pages** and remembers them for the session, so later questions like "which page is chapter 7 on" are answered instead of guessed.

### Looking at the screen

Ask "what is on screen" and the assistant takes a screenshot and describes the focus, the controls and any text in an image.

### Dictation

Hold `NVDA+Alt+Space` and speak; SenseVoice transcribes locally.

### Web and captchas

The Bilibili click captcha is understood from its prompt text and located on screen. That part is frozen.

![Captcha and web](docs/images/bilibili-captcha.png)

## Scenarios

- A blind student reading a 459-page scanned textbook, page by page, with formulas and figures.
- Reading papers: Word or PDF into Markdown with formulas and figures kept in place.
- Listening to a book.
- Low-vision magnification: the original on the left (invertible, zoomable), enlarged text on the right.
- Navigating web pages: describing structure, finding inputs, reading captcha prompts.

![Assistant and reader](docs/images/chat-and-pdf.png)

## Reporting a bug: one-click diagnostics

Press **NVDA+Ctrl+Space**, then use **Export diagnostics** at the very top of the settings dialog. It writes

```
AME_REPORT_20261208_013000_youruser.zip
```

to your Downloads folder, containing the timestamped event log (`logs/`), recent screenshots (`shots/`),
sessions, the PDF transcription sources and corrections, the configuration with the API key redacted,
and `manifest.json` with a SHA256 for every file so a specific transcription can be traced back.

Send that single file; you do not have to hunt for logs.
## Configuration and privacy

- Settings live in `%APPDATA%\nvda\ale-ai\config.json` and survive upgrades.
- The local service listens on 127.0.0.1 only.
- Transcription cache: `%APPDATA%\nvda\ale-ai\pdf\<book>-<hash>\`.
- What is sent to the model: the bands of the current page (plus the text layer as a symbol reference), never the whole book.

## Limitations

- A scanned page takes about 4–5 seconds the first time; later reads hit the cache.
- Formulas occasionally need a correction pass: `read_pdf(action="raw")`, then `apply`; edited pages always win.
- Vertical Chinese, mixed columns and complex tables can still go wrong; unclear characters are marked `⌷` instead of guessed.
- Windows only.

## Development

```powershell
.\build.ps1                        # add-on
.\viewer\build-viewer.ps1          # reader window
.\installer\build-installer.ps1    # online setup
.\.venv\Scripts\python.exe -m pytest tests -q
```

Architecture: [`docs/PDF-DUAL.md`](docs/PDF-DUAL.md). Handover notes: [`docs/HANDOVER-PDF.md`](docs/HANDOVER-PDF.md).

## License

- **The add-on itself (`addon/`)**: GPL-2.0-or-later, because it runs inside NVDA (GPLv2) and imports its modules — see [`LICENSE`](LICENSE).
- **The sidecar and the reader window (`stt/`, `viewer/`)**: MIT — see [`LICENSE-MIT`](LICENSE-MIT).
- Third-party components: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
- Why the split, and what extracting the core would cost: [`docs/EXTRACTION-ANALYSIS.md`](docs/EXTRACTION-ANALYSIS.md).

---

Chinese version: [README.md](README.md)
