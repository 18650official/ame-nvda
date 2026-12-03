# ame-nvda

An NVDA add-on that adds an AI assistant layer to the screen reader: chat, local speech recognition, control-tree navigation, screenshots, shell and file search.

The add-on runs inside NVDA. A small local service (Python 3.12, sherpa-onnx SenseVoice) provides speech recognition and is started automatically with NVDA.

## Features

- Chat window docked to the screen; can be sent to the background with Alt+Tab, AI keeps working.
- Local speech recognition (Chinese, English, numbers) with no cloud dependency.
- Control-tree tools: read tree, find node, move focus, invoke default action.
- Vision tools: screenshots before/after actions, on-demand capture, image questions.
- Browser keyboard shortcuts for Chrome, Edge and Firefox (tabs, address bar, history, menu).
- PowerShell tool with a confirmation gate for destructive commands.
- File search: Everything when enabled, system search as fallback.
- Windows accessibility shortcuts (color inversion, color filters, magnifier) on explicit request only.
- NVDA user guide search (bundled index) for shortcut and feature questions.
- Quantified screenshot policy: before/after mutating actions, on errors, configurable limits.
- Context management: compress at 80% to 20%, archive older turns, 30-day retention.
- Explicit context reset: say "clear context" (清空上下文/缓存/历史记录) to drop messages, summary and history; toggle in settings; long-term archive is kept.
- Upgrades keep `config.json` keys, the API key and chat history; new settings fall back to defaults. Python and wheel versions are recorded and reinstalled when they differ.
- `uninstall.bat` is written to the install directory; it removes the add-on (including old `globalPlugins` copies) and optionally the config, history and models.
- Text-captcha reader: four fresh-context vision passes (original plus red/green/blue colorblind filters), majority vote with agreement and conflict flags; retry only the differing characters, refresh on total disagreement.

## Requirements

- NVDA 2026.3 or newer (64-bit).
- Windows 10 or 11.
- Python 3.12 with the local service dependencies installed under `stt/`.
- An OpenAI-compatible model endpoint (default: DeepSeek).

## Installation

1. Install the add-on: run `install-dev.ps1 -Restart`, or build `aleAI-*.nvda-addon` with `build.ps1` and open it.
2. Prepare the local speech service:

```powershell
cd stt
python install.py --model
python install_sd.py
```

3. Put the API key in `%USERPROFILE%\.ale-ai\key.txt`, or fill it in the settings dialog.
4. Start NVDA. The service starts automatically and listens on `127.0.0.1:37660`.

## Hotkeys

| Hotkey | Action |
| --- | --- |
| NVDA+Ctrl+Space | Open settings |
| NVDA+Alt+V | Open chat and type |
| NVDA+Alt+Space | Voice input (press again to stop) |
| NVDA+Alt+D | Read the current screen |
| NVDA+Alt+R | Repeat the last answer |
| NVDA+Alt+S | Stop the AI |
| NVDA+Alt+M | Toggle AI speech |
| Esc | Stop the current task; press twice when idle to hide the window |

All hotkeys are configurable in settings.

## Settings

- Model: endpoint, key, model name, timeout, proxy.
- Context: token budget, compression thresholds, archive directory, retention.
- Voice: input source (PC or phone placeholder), input device, recognition backend, silence timing.
- Screenshot: enable, thresholds, minimum interval, maximum per turn.
- Tools: Everything search switch and `es.exe` path.
- Hotkeys and behavior switches.

## Architecture

```
addon/globalPlugins/aleAI/   NVDA add-on (Python 3.13, inside NVDA)
  __init__.py                plugin, state machine, tool loop
  tools.py                   tool schemas and execution
  tree.py                    accessibility tree serialization
  screen.py                  screen capture
  actions.py                 mouse and keyboard simulation
  voice.py                   recorder and speech service client
  chat_window.py             message list and detail pane
  settings_dialog.py         settings UI
  policy.py                  screenshot decision policy
  knowledge.py, skills.py    shortcut and skill knowledge
  nvda_docs.py, data/        NVDA guide search index
stt/                         local speech service (Python 3.12, outside NVDA)
  server.py                  recording (PyAudio) and recognition (sherpa-onnx)
  voice_debug.py             standalone microphone diagnostic
  install.py, install_sd.py  dependency and model download helpers
```

The add-on never opens the microphone or takes screenshots without a user action or an explicit tool call.

## Privacy

- API keys are stored in the NVDA config directory or `%USERPROFILE%\.ale-ai\key.txt`; they are not committed to this repository.
- Screenshots are sent to the configured model endpoint only as part of a request; they are not stored by the add-on.
- Conversation archives stay on the local machine under the NVDA config directory.

## License

GPLv2 or later, because the add-on is a derivative work of NVDA. Third-party components keep their own licenses: sherpa-onnx (Apache-2.0), PyAudio (MIT), NVDA user guide text (GPLv2).

## Limitations

- Adversarial CAPTCHAs (noise, distortion, color interference) are beyond the current vision model. The assistant should hand control back to the user instead of retrying indefinitely.
- The speech service requires Python 3.12 on the same machine. The add-on itself only needs NVDA's bundled Python.
- Browser behavior varies by version; keyboard shortcuts are preferred over coordinate clicks.
