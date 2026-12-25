<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:0e0e10,50:232327,100:0e0e10&height=220&section=header&text=S.P.I.D.Y.%20AI&fontSize=70&fontColor=f2f2f5&animation=fadeIn&fontAlignY=38&desc=Your%20autonomous%20desktop%20voice%20assistant%20%E2%80%A2%20Dark-glass%20floating%20capsule%20HUD&descAlignY=60&descSize=18" alt="S.P.I.D.Y. AI banner" width="100%"/>

<a href="https://github.com/Abhayp56/SPIDY-AI">
  <img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=600&size=22&duration=3000&pause=900&color=F2F2F5&center=true&vCenter=true&width=700&lines=Hear+%E2%80%A2+See+%E2%80%A2+Speak+%E2%80%A2+Act;Talk+to+your+PC+like+it+talks+back.;Real-time+voice+powered+by+Gemini+Live;Say+%22Hey+Spidy%22+to+wake+it+up" alt="Typing animation"/>
</a>

<br/>

![Python](https://img.shields.io/badge/Python-3.10%20|%203.11%20|%203.12-c9c9d2?style=for-the-badge&logo=python&logoColor=f2f2f5&labelColor=0e0e10)
![Gemini](https://img.shields.io/badge/Gemini-Multimodal%20Live-9a9aa6?style=for-the-badge&logo=googlegemini&logoColor=f2f2f5&labelColor=0e0e10)
![Platform](https://img.shields.io/badge/Windows%20|%20macOS%20|%20Linux-c9c9d2?style=for-the-badge&logo=windows11&logoColor=f2f2f5&labelColor=0e0e10)
![License](https://img.shields.io/badge/License-MIT-3e3e45?style=for-the-badge&labelColor=0e0e10)

[![Stars](https://img.shields.io/github/stars/Abhayp56/SPIDY-AI?style=flat-square&color=c9c9d2&labelColor=0e0e10)](https://github.com/Abhayp56/SPIDY-AI/stargazers)
[![Forks](https://img.shields.io/github/forks/Abhayp56/SPIDY-AI?style=flat-square&color=9a9aa6&labelColor=0e0e10)](https://github.com/Abhayp56/SPIDY-AI/network/members)
[![Issues](https://img.shields.io/github/issues/Abhayp56/SPIDY-AI?style=flat-square&color=c9c9d2&labelColor=0e0e10)](https://github.com/Abhayp56/SPIDY-AI/issues)
[![Last commit](https://img.shields.io/github/last-commit/Abhayp56/SPIDY-AI?style=flat-square&color=3e3e45&labelColor=0e0e10)](https://github.com/Abhayp56/SPIDY-AI/commits)

**[What's New](#-whats-new-in-this-update)** •
**[Quick Start](#-quick-start)** •
**[Features](#-features)** •
**[Voice Commands](#-voice-commands)** •
**[How It Works](#-how-it-works)** •
**[Roadmap](#-roadmap)**

</div>

---

## 🆕 What's New in This Update

### ✨ Added
- **Floating Dark-Glass Capsule HUD (`ui_island.py`):** Redesigned top-bezel capsule (`#0E0E10` obsidian glass, `#F2F2F5` / `#C9C9D2` / `#9A9AA6` / `#3E3E45` 4-level LED matrix orb, reactive waveform, `Consolas` typography) with a matching dark-glass right-click menu and quick command bar.
- **Visual Explanation Cards (`ui_cards.py`, `actions/visual_explain.py`):** Synchronized on-screen visual cards (cards, lists, notes, tables, flowcharts, diagrams, and math formatting) while S.P.I.D.Y. explains concepts aloud.
- **Learned Skills (`actions/save_skill.py`, `actions/use_skill.py`, `actions/forget_skill.py`):** Save, reuse, and forget multi-step workflows as reusable local skills (`memory/skills/`).
- **Desktop Hands & Windows UIA (`actions/desktop_hands.py`, `core/opensky_hands/`):** Multi-step desktop goal execution with Windows UI Automation, OS-first actions, numbered screen overlays (`ui_numbers.py`), and a **FreeAI Second Brain** (`core/opensky_hands/freeai_client.py`) to offload planning/reasoning and avoid Gemini quota limits.
- **Screen-Only Silent Response Mode (`main.py`, `memory/config_manager.py`, `ui_island.py`):** Restricts speaker voice playback by default (`voice_output_enabled: false`) while still receiving Gemini Live audio to animate the HUD, with a right-click menu toggle (`Play Voice Output`).
- **Instant Live-Streaming Response Cards (`ui_cards.py`, `core/visual_explain_companion.py`, `main.py`):** Streams spoken text onto an on-screen dark-glass card in real time as chunks arrive, with zero typewriter lag.

### 🔑 FreeAI Second-Brain API Key Setup
1. Visit **[freeai.com](https://www.freeai.com)** ([API Docs](https://www.freeai.com/docs)) and create/copy your API token.
2. Open `config/api_keys.json` (copied from `config/api_keys.json.example`) and add your key:
   ```json
   "freeai_api_key": "YOUR_FREEAI_API_KEY_HERE",
   "freeai_model": "auto/reasoning:free"
   ```
   *(Alternatively, set the `FREEAI_API_KEY` and optional `FREEAI_MODEL` environment variables.)*

### 🔄 Changed
- **Strict & Proportional Persona (`core/prompt.txt`):** Crisp, direct operator responses scaled to the question — zero filler and no unnecessary follow-up questions.
- **HUD-Matched Menus:** Right-click context menu and Quick Text Command bar now share the floating capsule's `#0E0E10` surface, subtle silver rim, and `Consolas` font.
- **Left-Edge Big Pixel Ball HUD (`ui_island.py`):** Replaced the top floating capsule bar with a standalone `104×104` 4-level monochrome LED pixel ball (`ORB_RADIUS = 36.0`) anchored on the left of the screen (left-click to wake/mute, drag to move, right-click for menu).
- **Name-Gated Execution (`core/prompt.txt`):** S.P.I.D.Y. now responds and executes tasks only when explicitly addressed by name (`"Spidy"` / `{assistant_name}`).

### 🛠️ Fixed & Cleaned Up
- Fixed `ui_cards.py` text-wrapping flag (`Qt.TextFlag.TextWordWrap`) and aligned non-scrollable card layouts.
- Removed deprecated WhatsApp bridge/headless code, MCP app connectors, and experimental subagent modules to keep the codebase lean and focused.
- Fixed live-streaming card auto-hide timer in `ui_cards.py` (`_spec.duration_sec`) and verified offscreen PyQt6 rendering.

### 🧪 Try the New Features
- **Visual Explanation Cards:** *"Explain how DNS works using visual cards."* / *"Explain black hole theory for 10 marks with a flowchart and table."* / *"Explain quadratic equations with steps and formulas."*
- **Learned Skills:** *"Save a skill called morning setup: open Chrome to GitHub and open VS Code."* → *"Run my morning setup skill."* → *"Forget the morning setup skill."*
- **Desktop Hands & Windows UIA:** *"Show numbers on screen and click the search bar."* / *"Open Notepad, type hello world, and save it."* / *"Open YouTube in Chrome and search for lo-fi music."*
- **Floating Capsule HUD & Strict Persona:** Right-click the top capsule → click **Quick Text Command** to type silently, or ask *"What time is it?"* (1 direct sentence, zero filler).
- **Big Pixel Ball, Live Text & Name-Gated Mode:** Say *"Spidy, what time is it?"* — the pixel ball on the left animates and the reply streams onto the screen card immediately with speaker audio muted (right-click the pixel ball → **Play Voice Output** to toggle).

---

## 🕸️ What is S.P.I.D.Y.?

**S.P.I.D.Y. AI** is a real-time, low-latency, multimodal desktop companion built on Google's **Gemini Multimodal Live API**.

It **hears** your voice, **sees** your screen or webcam, **understands** natural instructions, **executes** multi-step computer tasks, and **talks back**, all from a sleek holographic bar floating at the top of your desktop.

> 🎙️ *"Spidy, look at my screen and tell me why this build is failing."*
> 🕷️ *"On it. The error is a missing import on line 42. Want me to fix it?"*

No subscriptions. No middleman. Just you, your PC, and your own Gemini API key.

<!-- 📸 Add a demo GIF here for maximum impact:
<div align="center"><img src="assets/demo.gif" width="80%" alt="S.P.I.D.Y. demo"/></div>
-->

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🕷️ Floating Capsule HUD
A sleek 48px dark-glass floating capsule (`#0E0E10`) with a 4-level silver-white LED matrix orb (`#F2F2F5` / `#C9C9D2` / `#9A9AA6` / `#3E3E45`), reactive waveform, and matching dark-glass right-click menu.

- **Auto-hide** collapses to a 6px top-edge sliver when silent
- **Voice-reactive** drops down smoothly the moment you speak
- **Consolas** monochrome HUD typography and subtle glass rim

</td>
<td width="50%" valign="top">

### 🔮 Ambient Desktop Orb
Prefer something minimal? Switch to a pulsing energy orb that sits anywhere on your screen and **remembers its position**.

- Toggle between Island and Orb at any time
- Same brain, different vibe

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🎙️ Real-Time Voice Streaming
Ultra-low-latency, bidirectional audio over WebSockets using the Gemini Multimodal Live API. Talk naturally, interrupt it, and it keeps up.

</td>
<td width="50%" valign="top">

### 👁️ Visual Intelligence
Live screen capture and webcam inspection. Ask it to analyze error dialogs, IDE code, websites, or images.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🧩 Visual Cards & Learned Skills
Displays synchronized **visual explanation cards** (diagrams, tables, flowcharts, and math) on screen, and lets you teach S.P.I.D.Y. reusable multi-step skills.

</td>
<td width="50%" valign="top">

### 🌐 Live Web Automation
Built-in **Playwright** browser control to navigate sites, click elements, fill forms, and search the web.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🛡️ Autonomous Problem Solving
The integrated **Hermes** execution engine handles multi-step terminal commands, script execution, and workspace automation.

</td>
<td width="50%" valign="top">

### 📂 Smart App & File Launcher
Open files, folders, or whole workspaces in your preferred app: *"Open my project in AntiGravity"*, *"Open notes in VS Code."*

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🌤️ Voice Weather & News
Spoken weather and news summaries, delivered aloud without forcing open browser tabs.

</td>
<td width="50%" valign="top">

### 🧠 Persistent Long-Term Memory
Remembers facts about you, your preferences, and your projects across reboots.

</td>
</tr>
</table>

<div align="center">

### ⌨️ Global Hotkeys
Press **`Ctrl` + `Space`** or **`Ctrl` + `A`** anywhere in Windows to wake, command, or expand instantly.

</div>

---

## ⚙️ How It Works

```mermaid
flowchart LR
    A[🎙️ Mic] --> C
    B[🖥️ Screen / 📷 Webcam] --> C
    C{{🕷️ S.P.I.D.Y. Core}} <-->|WebSocket · TLS| D[☁️ Gemini Multimodal Live API]
    C --> E[🛠️ Tool Router]
    E --> F[🌐 Playwright]
    E --> G[🧩 Visual Cards & Skills]
    E --> H[🛡️ Hermes & Desktop Hands]
    E --> I[📂 App & File Launcher]
    E --> J[🖥️ System Controls]
    C --> K[🧠 Long-Term Memory]
    C --> L[🕷️ HUD Island / 🔮 Orb]
    C --> M[🔊 Voice Output]
```

---

## 🚀 Quick Start

### Prerequisites

| Requirement | Details |
| :--- | :--- |
| 🖥️ **OS** | Windows 10/11 (full support: global hotkeys and `pywin32`), macOS, or Linux |
| 🐍 **Python** | `3.10`, `3.11`, or `3.12`. [Download](https://www.python.org/downloads/) |
| 🔑 **Gemini API Key** | Free from [Google AI Studio](https://aistudio.google.com/app/apikey) |

### 1️⃣ Clone

```bash
git clone https://github.com/Abhayp56/SPIDY-AI.git
cd SPIDY-AI
```

### 2️⃣ Create a virtual environment *(recommended)*

```bash
# Windows
python -m venv venv
venv\Scripts\activate

# macOS / Linux
python3 -m venv venv
source venv/bin/activate
```

### 3️⃣ Install dependencies

```bash
python setup.py
```

<details>
<summary><b>Prefer manual install?</b></summary>

```bash
pip install -r requirements.txt
playwright install chromium firefox
```

</details>

### 4️⃣ Configure

```bash
cp config/api_keys.json.example config/api_keys.json
```

Open `config/api_keys.json` and add your key:

```json
{
  "gemini_api_key": "YOUR_GEMINI_API_KEY_HERE",
  "freeai_api_key": "YOUR_FREEAI_API_KEY_HERE",
  "freeai_model": "auto/reasoning:free",
  "ui_mode": "island",
  "assistant_name": "S.P.I.D.Y.",
  "voice_name": "Alnilam"
}
```

<details>
<summary><b>Optional settings</b></summary>

| Key | What it does |
| :--- | :--- |
| `ui_mode` | `"island"` for the HUD bar, or the orb mode for the ambient desktop orb |
| `assistant_name` | The name it responds to |
| `voice_name` | The Gemini voice it speaks with |
| Search provider keys | Serpstack, Zenserp, or GCrawl keys can also be added here |

</details>

### 5️⃣ Launch 🕷️

```bash
python main.py
```

The **Floating Capsule HUD** will glide into place at the top of your screen. Then:

- 🗣️ Say **"Hey Spidy"**, or
- ⌨️ Press **`Ctrl+Space`** / **`Ctrl+A`**
- 🖱️ **Right-click** the capsule to open the matching dark-glass menu (Quick Text Command, Mute, Auto-Hide, Switch Mode, Settings)

---

## 🎮 Voice Commands

<details open>
<summary><b>📂 Apps & Files</b></summary>

- *"Spidy, open my Mark-LV folder in AntiGravity."*
- *"Open project in VS Code."*

</details>

<details open>
<summary><b>🧩 Visual Cards & Skills</b></summary>

- *"Explain how DNS works with visual cards."*
- *"Save this workflow as a skill called morning setup."*

</details>

<details open>
<summary><b>⚙️ Computer Controls</b></summary>

- *"Set volume to 50 percent."*
- *"Turn on dark mode."*
- *"Check my battery and CPU usage."*

</details>

<details open>
<summary><b>👁️ Vision & Screen</b></summary>

- *"Look at my screen and tell me what error this terminal is showing."*
- *"Inspect what website is open."*

</details>

<details open>
<summary><b>🛡️ Information & Autonomous Tasks</b></summary>

- *"What is the weather today?"*
- *"Create a Python script that organizes my downloads folder."*

</details>

---

## 🔒 Privacy & Local Security

- 🔐 **Zero cloud middleman**: your computer connects directly to Google's Gemini Live API over encrypted TLS.
- 🗝️ **Local credentials**: `config/api_keys.json`, `data/`, and personal memory databases are excluded by `.gitignore`, so your tokens and local data never leak.

> ⚠️ Never commit your `api_keys.json`. If you accidentally expose a key, rotate it in Google AI Studio right away.

---

## 🗺️ Roadmap

- [x] Dynamic Capsule HUD and Ambient Orb
- [x] Real-time voice with Gemini Live
- [x] Screen and webcam vision
- [x] Desktop Hands, Visual Cards, and Learned Skills
- [x] Persistent long-term memory
- [ ] Demo GIF and screenshots
- [ ] More HUD themes
- [ ] Plugin system for custom tools
- [ ] One-click Windows installer

*Got an idea? [Open an issue](https://github.com/Abhayp56/SPIDY-AI/issues) and let's build it.*

---

## 🧪 Running Tests

SPIDY-AI includes an automated unit test suite.

```bash
# 1. Install development dependencies
pip install -r requirements-dev.txt

# 2. Run the test suite
pytest
```

---

## 🤝 Contributing

Contributions, bug reports, and feature ideas are welcome.

1. 🍴 Fork the repo
2. 🌿 Create a branch: `git checkout -b feature/web-slinger`
3. 💾 Commit your changes
4. 🧪 Verify tests pass: `pytest`
5. 🚀 Push and open a Pull Request

---

## 📜 License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for details.

---

<div align="center">

### 👤 Created by [Abhay Patil](https://github.com/Abhayp56)

*Upstream autonomous tools powered by open-source tool execution frameworks.*

⭐ **If S.P.I.D.Y. made your desktop cooler, smash that star button!** ⭐

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:0e0e10,50:232327,100:0e0e10&height=120&section=footer" alt="footer" width="100%"/>

</div>
