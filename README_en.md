# Ale AI Assistant (NVDA add-on)

Chinese (default): [README.md](README.md)

Associating and contributing Guide: [LINK](docs/CONTRIBUTING.md)

An AI assistant layer for the **NVDA screen reader**: it can read the screen, look at images, take dictation, read documents, and turn **PDF pages one by one into speakable text** in a two-pane reading window.

Everything is designed for blind and low-vision users: every answer is **spoken through NVDA**, nothing depends on seeing the screen.

![Two-pane reading: original page on the left, text on the right](docs/images/pdf-single-page.png)

## Tech stack

| Layer | What it uses |
| --- | --- |
| NVDA add-on | Python 3.13 (NVDA's own runtime), `globalPlugins/aleAI` |
| Local service | Python 3.12 embeddable, `stt/server.py`, 127.0.0.1:37660 |
| Speech | sherpa-onnx + SenseVoice, fully offline, CPU only, no GPU |
| OCR | RapidOCR + onnxruntime as the local fallback |
| PDF | pypdfium2 (pdfium): bookmarks, page labels, text layer, rendering |
| Page understanding | A vision model (default `deepseek-chat`) writing each page from three overlapping bands |
| Reader window | C# WinForms + WebView2, with Markdown-it, KaTeX and highlight.js vendored locally |
| Transport | Local HTTP plus in-page IPC; no third-party relay |

No PyTorch, no GPU. It runs on an 8 GB, i3-2310M machine.

## Install

### 1. Offline bundle (recommended in China)

1. Download `AleAI-Offline-*.zip` and extract it to a local disk (not a network share).
2. Double-click **`安装（图形界面）.cmd`** — a speakable setup wizard opens and nothing touches the network.
3. Restart NVDA.

The bundle carries Python, the speech dependencies, the speech model and the reader window, so a machine with nothing but NVDA can run it.

### 2. Online setup

Run `AleAI-Setup.exe`. The wizard measures the Chinese mirrors (Tsinghua, USTC, Aliyun, npmmirror) and downloads from the fastest one.

### 3. Add-on only

NVDA menu → Tools → Add-on Store → Install from file, choose `aleAI-*.nvda-addon`. This installs only the add-on; the local speech and PDF dependencies must be provided separately.

After installing, press **NVDA+Ctrl+Space** to open settings and enter your API key.

## Keyboard shortcuts

### Global

| Keys | Action |
| --- | --- |
| `NVDA+Ctrl+Space` | Settings (API key, models, speech, hotkeys) |
| `NVDA+Alt+V` | Chat window |
| `NVDA+Alt+Space` | Voice input (hold to talk, release to send) |
| read screen / re-read / stop / toggle speech | bind your own in settings |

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
