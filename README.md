# ALFRED

### Adaptive Language Framework for Reasoning, Execution & Dialogue

> **Understand. Reason. Act.**

<p align="center">
  <img src="docs/assets/alfred-dashboard.png" alt="ALFRED voice assistant dashboard in its idle state" width="100%" />
</p>

<p align="center"><em>ALFRED desktop interface — voice workspace, proactive tasks, notifications, and memory status.</em></p>

ALFRED is a modular, voice-enabled agentic AI assistant built to do more than generate conversational responses. It can reason over a request, choose and execute tools, observe results, continue through multi-step workflows, retain context, process images, interact with a controlled browser, and run scheduled or condition-based tasks.

The project is developed in phases, with a replaceable LLM-provider layer and a Python/FastAPI backend connected to a React and TypeScript interface.

[Repository](https://github.com/Atharva-sarode19/ALFRED) · [API documentation](http://127.0.0.1:8000/docs) (when running locally)

---

## Contents

- [What ALFRED can do](#what-alfred-can-do)
- [Development phases](#development-phases)
- [How it works](#how-it-works)
- [Technology stack](#technology-stack)
- [Requirements](#requirements)
- [Installation](#installation)
  - [1. Clone the repository](#1-clone-the-repository)
  - [2. Set up the backend](#2-set-up-the-backend)
  - [3. Configure environment variables](#3-configure-environment-variables)
  - [4. Configure PostgreSQL (optional, required for Phases 4 and 8)](#4-configure-postgresql-optional-required-for-phases-4-and-8)
  - [5. Start the backend](#5-start-the-backend)
  - [6. Set up and start the frontend](#6-set-up-and-start-the-frontend)
- [Optional: enable computer interaction](#optional-enable-computer-interaction-phase-7)
- [Testing](#testing)
- [Configuration reference](#configuration-reference)
- [Security notes](#security-notes)
- [Troubleshooting](#troubleshooting)
- [Project status](#project-status)

---

## What ALFRED can do

### Agent orchestration

- Conversational interface powered by Google Gemini.
- LLM-provider abstraction that keeps model integration separate from agent logic.
- Tool selection, permission-aware execution, result observation, and bounded multi-step agent turns.
- Activity and execution feedback through the interface.

### Voice interaction

- Microphone-based speech input.
- Speech-to-text using `faster-whisper`.
- Text-to-speech using the configured speech provider (Edge TTS is included; ElevenLabs dependencies and configuration are also provided).
- Visible interaction states such as listening, thinking, executing, and speaking.

### Tools, files, and workflows

- Built-in tools include calculator, date/time, web search, weather, notes, reminders, file search, and document analysis.
- Local SQLite-backed storage for application data, notes, reminders, and document indexing.
- Multi-step workflow execution with task limits, retry controls, and approval handling.

### Memory and multimodal capabilities

- Short-term conversation context and PostgreSQL-backed persistent memory.
- Image upload and multimodal image questions through Gemini.
- Uploaded images are validated and held temporarily in server memory according to the configured retention period.

### Computer interaction

- Optional controlled browser interaction through Playwright.
- Optional desktop interaction through the desktop provider.
- Computer interaction is disabled by default and can be restricted to an explicit website allow-list.

### Proactive intelligence

- Scheduled tasks and condition-based monitoring.
- Task execution history, notifications, and task enable/disable controls.
- Background scheduler with configurable concurrency, intervals, timeouts, and failure limits.
- PostgreSQL is required so schedules and execution records persist across restarts.

> Feature availability depends on configuration. Optional integrations must be installed and enabled before use.

---

## Development phases

The current repository contains implementation code for Phases 1–8. Phase 9 is a future development direction.

| Phase | Capability | What it introduces |
|---|---|---|
| 1 | Core AI Agent | Agent orchestration, Gemini integration, provider abstraction, tool registry, and bounded tool execution. |
| 2 | Voice Interaction | Microphone input, speech recognition, speech output, and voice interaction states. |
| 3 | Real-World Tools | Extensible tools, file handling, local application data, notes, reminders, and document utilities. |
| 4 | Persistent Memory | PostgreSQL-backed memory and conversation context across interactions. |
| 5 | Agentic Workflow Engine | Multi-step task planning and execution, workflow state, retries, and approval-aware actions. |
| 6 | Vision & Multimodal Intelligence | Image upload, validation, temporary image storage, and image-aware model requests. |
| 7 | Computer Interaction & Automation | Optional controlled browser or desktop interaction, with configurable restrictions and confirmations. |
| 8 | Proactive Intelligence | Scheduled tasks, monitors, background execution, execution history, and notifications. Requires PostgreSQL. |
| 9 | Advanced Integrations | Future expansion of ALFRED's integrations and automation capabilities. |

---

## How it works

```mermaid
flowchart TD
    A[User input: text, voice, or image] --> B[Input processing]
    B --> C[Agent orchestrator]
    C --> D[Context and memory]
    D --> E[LLM provider: Gemini]
    E --> F{Tool or workflow needed?}
    F -- No --> J[Compose final response]
    F -- Yes --> G[Permission and safety checks]
    G --> H[Tool, workflow, or computer action]
    H --> I[Observe result]
    I --> K{More steps required?}
    K -- Yes --> E
    K -- No --> J
    J --> L[Text response or voice output]
```

The orchestrator coordinates the model, memory, tools, and workflow engine. It can answer directly or carry out additional steps when a request requires action. Actions that need approval are surfaced for the user rather than being silently approved.

---

## Technology stack

| Area | Technologies |
|---|---|
| Backend | Python, FastAPI, Pydantic, Uvicorn, asynchronous services |
| Frontend | React, TypeScript, Vite |
| LLM | Google Gemini API (`google-genai`) behind an LLM-provider abstraction |
| Speech | `faster-whisper`, Edge TTS, optional ElevenLabs integration |
| Data | SQLite for local application data; PostgreSQL for persistent memory and proactive tasks |
| Tools and files | HTTPX, DuckDuckGo Search, PyPDF |
| Vision | Pillow and Gemini multimodal input |
| Computer interaction | Playwright (browser) and PyAutoGUI (desktop), optional |
| Testing | Pytest, pytest-asyncio, frontend Node test runner |

---

## Requirements

Install the following before setting up the project:

- **Python 3.12 recommended** (Python 3.11 or newer is required by the backend runtime check).
- **Node.js and npm** for the frontend.
- **Git** to clone the repository.
- **Google Gemini API key** and a Gemini model identifier supported by your API access.
- **PostgreSQL** only if you want persistent memory (Phase 4) and proactive tasks (Phase 8).

A microphone and a browser with microphone permission are needed for voice input. The first speech-recognition run may need to download the selected Whisper model.

---

## Installation

The commands below use **Windows PowerShell**. Keep the backend and frontend running in two separate terminals.

### 1. Clone the repository

```powershell
git clone https://github.com/Atharva-sarode19/ALFRED.git
cd ALFRED
```

### 2. Set up the backend

Create a virtual environment using Python 3.12:

```powershell
cd backend
py -3.12 -m venv .venv
```

Activate it:

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks script activation for this terminal, you can run the environment's Python directly instead of changing the system execution policy:

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Otherwise, with the environment activated, install the dependencies:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The base requirements include the backend, Gemini client, speech packages, core tools, PostgreSQL driver, image processing, and test dependencies. The computer-interaction dependencies are installed separately (see [Phase 7](#optional-enable-computer-interaction-phase-7)).

### 3. Configure environment variables

The template is stored at the repository root. From the `backend` directory, copy it into the backend as `.env`:

```powershell
Copy-Item ..\.env.example .env
```

Open the new file:

```powershell
notepad .env
```

At minimum, configure these two values:

```dotenv
GEMINI_API_KEY=YOUR_GEMINI_API_KEY
GEMINI_MODEL=YOUR_SUPPORTED_GEMINI_MODEL_ID
```

Replace both placeholders with values valid for your Google AI/Gemini API access. The model name is intentionally configuration-driven; ALFRED does not hard-code it.

**Important:** The backend reads its configuration from environment variables and can load them from `backend/.env` when `python-dotenv` is installed. The base requirements install `python-dotenv`. Start the backend from the `backend` directory and use the Python interpreter inside that directory's `.venv` to avoid installing packages into a different environment.

Optional voice configuration is available in `.env`:

- `WHISPER_MODEL_SIZE` and `WHISPER_COMPUTE_TYPE` control speech recognition. The supplied defaults are `base` and `int8`.
- `TTS_VOICE` selects the Edge TTS voice; the default is `en-US-GuyNeural`.
- `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID` are for an ElevenLabs configuration, if you use that provider.

Do not place API keys in frontend environment variables. Keep secrets only in the backend `.env` file.

### 4. Configure PostgreSQL (optional, required for Phases 4 and 8)

You can run the core assistant without PostgreSQL. However, PostgreSQL-backed persistent memory and Phase 8 proactive tasks will be unavailable until a working database is configured.

**To run without PostgreSQL**, edit `backend/.env` and set:

```dotenv
DATABASE_URL=
MEMORY_ENABLED=false
PROACTIVE_ENABLED=false
```

This avoids attempting to connect to the example database URL in `.env.example`.

**To enable persistent memory and proactive tasks**, install and start PostgreSQL, create a database and user, then set a valid connection URL. For example, after creating a database named `alfred` and a user named `alfred`:

```dotenv
DATABASE_URL=postgresql://alfred:YOUR_DATABASE_PASSWORD@localhost:5432/alfred
MEMORY_ENABLED=true
PROACTIVE_ENABLED=true
DB_AUTO_MIGRATE=true
```

Replace the password placeholder with your PostgreSQL password. If the password contains URL-reserved characters, URL-encode it in the connection string. Keep the database local or otherwise properly secured. With `DB_AUTO_MIGRATE=true`, pending migrations are applied during startup.

Phase 8's `/api/proactive` endpoints require PostgreSQL. Without it, the proactive service is unavailable even if the frontend displays its panel.

### 5. Start the backend

From the `backend` directory, with the virtual environment activated:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Or use the environment interpreter explicitly:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify that the API is running:

- Health check: [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health)
- Interactive API documentation: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

Keep this terminal open while using ALFRED.

### 6. Set up and start the frontend

Open a **second PowerShell terminal** at the repository root:

```powershell
cd frontend
npm install
```

The frontend template is `frontend/.env.example`. Copy it only if you need to override the default API URL:

```powershell
Copy-Item .env.example .env.local
```

The supplied value is:

```dotenv
VITE_API_BASE_URL=http://localhost:8000
```

Start the Vite development server:

```powershell
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser. The Vite configuration uses port `3000`, which is also included in the backend's local CORS allow-list.

---

## Optional: enable computer interaction (Phase 7)

Computer interaction is disabled by default. To use the controlled browser provider, install the optional dependencies from the `backend` directory:

```powershell
python -m pip install -r requirements.txt -r requirements-computer.txt
python -m playwright install chromium
```

Then configure `backend/.env`:

```dotenv
COMPUTER_ENABLED=true
COMPUTER_PROVIDER=browser
COMPUTER_ALLOWED_DOMAINS=example.com
COMPUTER_BROWSER_HEADLESS=false
```

Replace `example.com` with the websites ALFRED is permitted to access. The allow-list is empty by default, meaning no websites are permitted. Avoid using `*` unless you understand and accept the broader access it enables. Restart the backend after changing the configuration.

The desktop provider is also optional and uses PyAutoGUI. Browser mode is the recommended starting point because it runs in an isolated Playwright browser.

---

## Testing

Run backend tests from `backend`:

```powershell
python -m pytest
```

Run frontend checks from `frontend`:

```powershell
npm test
npm run build
```

PostgreSQL integration tests may require `TEST_DATABASE_URL` pointing to a **disposable test database**. Do not point test configuration at a database containing personal or production data.

---

## Configuration reference

| Variable | Purpose | Notes |
|---|---|---|
| `GEMINI_API_KEY` | Authenticates requests to Gemini | Required for model calls; backend only. |
| `GEMINI_MODEL` | Selects the Gemini model | Required; use a model identifier supported by your API access. |
| `MAX_AGENT_ITERATIONS` | Caps tool-call iterations per agent turn | Defaults to `8`. |
| `ALFRED_DATA_DIR` | Location for SQLite data and uploaded files | Defaults to `./data` relative to the backend working directory. |
| `WHISPER_MODEL_SIZE` | Speech recognition model size | Defaults to `base`. |
| `WHISPER_COMPUTE_TYPE` | Whisper compute mode | Defaults to `int8`, a CPU-friendly option. |
| `TTS_VOICE` | Edge TTS voice | Defaults to `en-US-GuyNeural`. |
| `DATABASE_URL` | PostgreSQL connection string | Needed for persistent memory and Phase 8. Blank disables the database-backed features. |
| `MEMORY_ENABLED` | Enables persistent memory | Requires a working PostgreSQL connection. |
| `PROACTIVE_ENABLED` | Enables proactive scheduling | Requires PostgreSQL and persistent storage. |
| `DEFAULT_TIMEZONE` | Timezone for schedule interpretation and display | Set this to your local IANA timezone, for example `Asia/Kolkata`. |
| `COMPUTER_ENABLED` | Enables computer interaction | Defaults to `false`; optional dependencies are required. |
| `COMPUTER_PROVIDER` | Selects browser or desktop provider | Browser is the recommended option. |
| `COMPUTER_ALLOWED_DOMAINS` | Browser website allow-list | Empty means no websites are allowed. |

The root `.env.example` documents additional tuning parameters for workflows, image handling, database pooling, memory retrieval, and proactive task limits.

---

## Security notes

- Never commit `.env`, API keys, passwords, tokens, or private credentials.
- The repository `.gitignore` excludes `.env` files and Python virtual environments while allowing `.env.example` to be tracked.
- Never place Gemini or other private API keys in `frontend/.env*`; Vite variables prefixed with `VITE_` are exposed to browser code.
- Keep `COMPUTER_ALLOWED_DOMAINS` restrictive. Do not grant ALFRED access to sensitive websites or private network services unnecessarily.
- Review permission prompts before approving actions. Computer actions and higher-risk operations should remain under user control.
- Use a dedicated PostgreSQL user and a strong password. Do not expose the database publicly for local development.

---

## Troubleshooting

### `GEMINI_API_KEY is not set`

1. Confirm the file is named exactly `.env`, not `.env.txt`.
2. Confirm it is located at `backend/.env`.
3. Confirm the line is `GEMINI_API_KEY=...` and contains your actual key.
4. Confirm `GEMINI_MODEL` is also set.
5. Start Uvicorn from `backend` using that project's `.venv` Python interpreter.
6. Restart the backend after editing `.env`.

To verify the environment without printing the secret, run this from `backend`:

```powershell
.\.venv\Scripts\python.exe -c "from dotenv import load_dotenv; import os; from pathlib import Path; p=Path('.env').resolve(); load_dotenv(p); print('ENV exists:', p.is_file()); print('GEMINI_API_KEY loaded:', bool(os.getenv('GEMINI_API_KEY'))); print('GEMINI_MODEL loaded:', bool(os.getenv('GEMINI_MODEL')))"
```

### `ModuleNotFoundError` for a backend package

Use the backend virtual environment's interpreter explicitly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Then run the server with the same interpreter:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

This helps prevent packages being installed into a different Python environment.

### Persistent memory is disabled or Phase 8 returns `503`

- Confirm PostgreSQL is running and reachable.
- Confirm `DATABASE_URL` points to the correct database and credentials.
- Set `MEMORY_ENABLED=true` and `PROACTIVE_ENABLED=true`.
- Restart ALFRED and check the backend startup logs.

### Frontend cannot reach the backend

- Confirm the backend is running on port `8000`.
- Confirm `VITE_API_BASE_URL` is `http://localhost:8000`.
- Open the frontend at `http://localhost:3000` or `http://127.0.0.1:3000`, which are the configured local CORS origins.

---

## Project status

ALFRED is an actively evolving engineering project. Phases 1–8 have corresponding backend and/or frontend implementation in the current repository. Phase 9 is a future direction. Individual capabilities may be unavailable until their dependencies, API credentials, database, and environment settings are configured.

Contributions, bug reports, and suggestions are welcome. Before submitting a change, run the relevant backend or frontend checks and avoid committing local secrets or generated runtime data.

---

## License

This project is distributed under the [MIT License](LICENSE).

---

<p align="center">
  <strong>ALFRED</strong><br />
  Adaptive Language Framework for Reasoning, Execution & Dialogue<br />
  <em>Understand. Reason. Act.</em>
</p>
