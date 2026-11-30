# ALFRED
### Adaptive Language Framework for Reasoning, Execution & Dialogue

> Understand. Reason. Act.

ALFRED is an agentic AI assistant that I'm building to go beyond a traditional chatbot. Instead of only generating responses, ALFRED is designed to understand requests, decide when tools are needed, execute actions, remember relevant information and handle tasks that involve multiple steps.

The project started with the goal of building an AI assistant that could do more than answer questions. Over time, I have been adding different capabilities such as voice interaction, real-world tools, persistent memory, workflow execution and vision, while trying to keep everything connected through a single agent architecture.

ALFRED is an ongoing project, and I'm continuously working on improving its capabilities, reliability and overall experience.

---

## What ALFRED Can Do

- **Agentic Reasoning** — Understand user requests and decide how to approach them.
- **Tool Calling** — Use registered tools when a task requires more than a direct response.
- **Voice Interaction** — Interact through speech-to-text and text-to-speech.
- **Persistent Memory** — Retain relevant information across conversations.
- **Workflow Planning** — Break complex tasks into smaller steps and execute them.
- **Workflow Management** — Track task dependencies, progress, failures and approvals.
- **Vision & Multimodal Intelligence** — Work with images, screenshots and visual information.
- **Activity Tracking** — View agent activities, tool execution and workflow progress.
- **Permission Handling** — Include approval checkpoints for actions that require user confirmation.

---

## How ALFRED Works

ALFRED follows an agentic execution process rather than treating every request as a simple question-answer interaction.

```mermaid
flowchart TD
    A[User Request] --> B[Input Processing]
    B --> C[Agent Orchestrator]
    C --> D[Context and Memory]
    D --> E[LLM Reasoning]
    E --> F{Tool or Workflow Required?}
    F -->|No| G[Generate Response]
    F -->|Yes| H[Tool Selection or Workflow Planning]
    H --> I[Permission and Safety Checks]
    I --> J[Tool Execution]
    J --> K[Observe Results]
    K --> L{More Steps Required?}
    L -->|Yes| E
    L -->|No| G
    G --> M[Response or Voice Output]
```

The agent can use the results of its actions to decide what to do next. For more complex tasks, the workflow engine handles task decomposition, dependencies and execution progress.

---

## Architecture

ALFRED is built using a modular architecture so different components can be developed and improved without having to completely rewrite the system.

| Component | Purpose |
|---|---|
| Agent Orchestrator | Coordinates the agent's reasoning, decisions and execution |
| LLM Provider Layer | Connects ALFRED to the language model |
| Tool Registry | Manages the tools available to the agent |
| Permission Layer | Handles approval and execution permissions |
| Memory System | Stores and retrieves relevant information |
| Workflow Engine | Plans and manages multi-step tasks |
| Vision System | Processes and analyses visual input |
| Voice System | Handles speech input and output |
| Activity Trace | Tracks agent actions and execution |
| Frontend | Provides the interface for interacting with ALFRED |

---

## Tech Stack

### Backend
- Python
- FastAPI
- Pydantic
- AsyncIO

### Frontend
- React
- TypeScript

### AI & Machine Learning
- Google Gemini API
- LLM-based reasoning and tool calling
- Faster-Whisper for speech recognition
- Edge TTS for speech output
- OCR and image analysis

### Database & Storage
- PostgreSQL
- SQLite (used in specific components and development contexts)

### Other Technologies
- REST APIs
- WebSockets
- Git & GitHub

---

## Development Journey

ALFRED is being developed in phases, with each release adding another layer of functionality to the system.

### Phase 1 — Core Agent

Built the foundation of ALFRED, including the FastAPI backend, LLM integration, tool registry, basic tools and the initial agent execution loop.

### Phase 2 — Voice Interaction

Added voice input and output, speech recognition, text-to-speech, microphone interaction and a frontend for interacting with ALFRED through voice.

### Phase 3 — Real-World Tools

Expanded ALFRED's tool capabilities so it could interact with tools and perform tasks beyond generating text responses.

### Phase 4 — Persistent Memory

Introduced persistent memory to allow ALFRED to retain relevant information and retrieve context across conversations.

### Phase 5 — Agentic Workflow Engine

Added multi-step task planning, task decomposition, dependency-based execution, workflow validation, progress tracking, retries, approval checkpoints and workflow persistence.

### Phase 6 — Vision & Multimodal Intelligence

Introduced visual input capabilities, including image analysis, OCR, screenshot understanding and the integration of visual information into the existing agent system.

---

## Project Releases

| Version | Release | Description |
|---|---|---|
| v0.1.0 | Core AI Agent | Initial agent architecture and tool execution |
| v0.2.0 | Voice Interaction | Speech recognition and voice output |
| v0.3.0 | Real-World Tools | Expanded tool integration |
| v0.4.0 | Persistent Memory | Memory across conversations |
| v0.5.0 | Agentic Workflow | Multi-step planning and workflow execution |
| v0.6.0 | Vision & Multimodal Intelligence | Image analysis and visual understanding |

---

## Getting Started

### 1. Clone the repository

```bash
git clone https://github.com/Atharva-sarode19/ALFRED.git
cd ALFRED
```

### 2. Set up the backend

Navigate to the backend directory:

```bash
cd backend
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.venv\Scripts\Activate.ps1
```

Install the dependencies:

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Create a `.env` file using the project's environment configuration or `.env.example` as a reference.

Add the required API keys and configuration values for the services you want to use.

**Never commit your API keys or secrets to GitHub.**

### 4. Run the backend

Use the backend's configured entry point to start the FastAPI application.

If the entry point is `main.py`:

```bash
uvicorn main:app --reload
```

### 5. Run the frontend

Navigate to the frontend directory, install dependencies and start the development server using the scripts configured in `package.json`.

```bash
npm install
npm run dev
```

> Setup commands and configuration may change as the project continues to evolve. Refer to the latest project files if a command differs from your current version.

---

## Current Limitations

ALFRED is still actively under development. While it currently supports several agentic capabilities, there are areas that need further improvement.

- Workflow execution is not always reliable for complex tasks.
- Tool execution depends on the availability and limitations of the tools and APIs being used.
- Memory retrieval and relevance can be improved.
- Visual interpretation and OCR may not always be accurate.
- Some actions require user approval and are not fully autonomous.
- Computer interaction and advanced automation are not yet fully implemented.

The goal isn't to claim that ALFRED can do everything, but to keep improving it as I work on more advanced agentic systems.

---

## Roadmap

- [x] Core Agent
- [x] Voice Interaction
- [x] Real-World Tools
- [x] Persistent Memory
- [x] Agentic Workflow Engine
- [x] Vision & Multimodal Intelligence
- [ ] Computer Interaction & Automation
- [ ] Proactive Intelligence
- [ ] Advanced Integrations
- [ ] Further improvements to reasoning, memory and workflow reliability

---

## Why I Built ALFRED

I wanted to understand how an AI agent actually works beyond simply sending a prompt to an LLM and receiving a response.

Building ALFRED has been an ongoing learning experience involving APIs, backend development, frontend development, databases, tool calling, memory systems, workflow orchestration, voice processing and multimodal AI.

Each phase has introduced new problems to solve, and the project is still evolving as I explore more areas of agentic AI.

---

## Contributing

ALFRED is currently a personal development project. Suggestions, feedback and ideas are welcome.

---

## License

See the repository for licensing information.

---

**ALFRED**

*Adaptive Language Framework for Reasoning, Execution & Dialogue*

> Understand. Reason. Act.
