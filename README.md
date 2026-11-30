# ALFRED

### Adaptive Language Framework for Reasoning, Execution & Dialogue

> **Understand. Reason. Act.**

ALFRED is an AI agent that I started building to explore how an AI assistant can do more than just answer questions. Instead of being limited to a conversation, ALFRED is designed to understand requests, decide when tools are needed, execute tasks, remember information and work through multi-step processes.

I started developing ALFRED by building its core agent functionality and gradually adding new capabilities such as voice interaction, tools, persistent memory, workflows, vision and computer interaction. Each phase builds on the previous one, with the goal of making ALFRED more capable of handling real-world tasks.

This is an ongoing project, and I'm continuously working on improving its capabilities, reliability and overall experience.

---

## What is ALFRED?

Most AI assistants are mainly used for answering questions. I wanted to experiment with something that could also take actions based on what the user asks.

ALFRED uses an agent-based architecture where the AI can decide whether it needs a tool, interact with the available tools, observe the results and continue working if the task requires multiple steps.

For example, instead of simply generating a response, ALFRED can work through a task using its agent orchestration system, tools, memory and workflow capabilities.

The idea behind ALFRED is to gradually build an assistant that can understand, reason, interact and perform tasks through a single interface.

---

## Features

### AI Agent

- AI-powered conversational interface
- Agent orchestration and reasoning loop
- Tool selection and execution
- Multi-step tool interactions
- Agent observation and response generation
- LLM provider abstraction

### Voice Interaction

- Speech-to-Text
- Text-to-Speech
- Microphone input
- Voice response playback
- Voice interaction states
- Voice-based interaction with the agent

### Real-World Tools

- Tool registry
- Modular tool architecture
- Tool execution through the agent
- Integration of tools into agent workflows
- Extensible system for adding new tools

### Persistent Memory

- Persistent conversation and memory capabilities
- Information storage across interactions
- Memory integration with the agent
- Context-aware responses using stored information

### Agentic Workflow Engine

- Multi-step workflow execution
- Task decomposition and execution
- Workflow management
- Integration with the agent's tool system
- Execution of tasks through multiple steps

### Vision & Multimodal Intelligence

- Image upload and processing
- AI-powered image analysis
- OCR and text extraction
- Screenshot understanding
- Diagram and chart analysis
- Image-based queries
- Multimodal context integration

### Computer Interaction & Automation

- Computer interaction capabilities
- Browser-based interaction
- UI interaction
- Screen-based interaction
- Automated actions through supported environments
- Visual context for interaction
- Controlled computer action execution

---

## How ALFRED Works

ALFRED follows an agentic execution flow where the request is processed, evaluated and handled using the available capabilities.

<escape>
User Request
    ↓
Input Processing
    ↓
Agent Orchestrator
    ↓
Context & Memory
    ↓
LLM
    ↓
Tool / Workflow / Computer Interaction
    ↓
Execution & Observation
    ↓
Further Actions (if required)
    ↓
Final Response
    ↓
Voice Output (when enabled)
</escape>

The orchestrator is responsible for managing the interaction between the user, the LLM and the available tools. Depending on the request, ALFRED can respond directly or use tools and workflows to perform additional actions.

The system is designed to support multi-step execution rather than treating every interaction as a single response.

---

## Architecture

ALFRED is built using a modular architecture so that different components can be extended without having to rebuild the entire system.

| Component | Purpose |
|---|---|
| Agent Orchestrator | Manages the agent's execution flow |
| LLM Provider Layer | Connects ALFRED to the AI model |
| Tool Registry | Manages available tools |
| Tool Execution | Executes selected tools |
| Memory System | Stores and retrieves relevant information |
| Workflow Engine | Handles multi-step tasks |
| Voice System | Handles speech input and output |
| Vision System | Processes and analyses visual input |
| Computer Interaction | Interacts with supported computer environments |
| Frontend | Provides the user interface |

---

## Tech Stack

| Technology | Usage |
|---|---|
| Python | Backend and agent logic |
| FastAPI | Backend API |
| React | Frontend |
| TypeScript | Frontend development |
| Gemini API | Primary LLM integration |
| PostgreSQL | Persistent data storage |
| SQLite | Supported storage in selected components/configurations |
| Whisper | Speech recognition |
| Edge TTS | Voice output |
| Playwright | Browser interaction where configured |

<caption>Technologies and integrations may vary depending on the phase and configuration.</caption>

---

## Project Development

ALFRED has been developed in phases. Each phase introduces new functionality while building on the existing system.

| Phase | Development |
|---|---|
| Phase 1 | Core AI Agent |
| Phase 2 | Voice Interaction |
| Phase 3 | Real-World Tools |
| Phase 4 | Persistent Memory |
| Phase 5 | Agentic Workflow Engine |
| Phase 6 | Vision & Multimodal Intelligence |
| Phase 7 | Computer Interaction & Automation |
| Phase 8 | Proactive Intelligence — Planned |
| Phase 9 | Advanced Integrations — Planned |

---

## Getting Started

### Prerequisites

Before running ALFRED, make sure you have:

- Python 3.12
- Node.js and npm
- Git
- A Gemini API key

Additional dependencies may be required for optional capabilities.

### 1. Clone the Repository

```bash
git clone https://github.com/Atharva-sarode19/ALFRED.git
cd ALFRED
```

### 2. Set Up the Backend

```bash
cd backend
```

Create a virtual environment:

```bash
py -3.12 -m venv .venv
```

Activate it on Windows:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install the dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy the environment template:

```powershell
Copy-Item ..\.env.example .env
```

Configure the required API keys and settings inside the `.env` file.

<caption>Make sure your API keys and secrets are not committed to GitHub.</caption>

### 4. Start the Backend

```bash
uvicorn app.main:app --reload --port 8000
```

### 5. Set Up the Frontend

Open another terminal:

```bash
cd frontend
```

Install dependencies:

```bash
npm install
```

Configure the frontend environment variables using the provided template, if required.

### 6. Start the Frontend

```bash
npm run dev
```

Open the local URL displayed by Vite in your terminal.

<caption>Installation requirements and optional dependencies may differ depending on the release you are running.</caption>

---

## Development Roadmap

### Phase 8 — Proactive Intelligence

The next phase is focused on making ALFRED capable of handling tasks proactively rather than relying entirely on user input.

Planned features:

- Scheduled tasks
- Recurring task execution
- Condition-based triggers
- Background task execution
- Proactive notifications
- Automated reminders
- Scheduled summaries
- Task monitoring
- Workflow integration

### Phase 9 — Advanced Integrations

The long-term goal is to expand ALFRED's capabilities through additional integrations, improved automation and more ways to interact with digital environments.

---

## Challenges & Learning

Building ALFRED has been a learning experience because every phase introduces problems that are different from simply building a normal application.

Some of the things I've worked on and learned while developing this project include:

- Designing a modular agent architecture
- Implementing tool calling and execution
- Managing multi-step agent workflows
- Integrating voice input and output
- Working with persistent memory
- Integrating vision and OCR
- Connecting AI reasoning with computer interaction
- Managing backend and frontend integration
- Handling API errors and execution failures
- Improving the reliability and structure of an AI agent

ALFRED is still a work in progress, and there are many things I want to improve as I continue developing it.

---

## Current Status

<escape>ALFRED is an ongoing project. Its capabilities are being developed and improved through different phases. Some features may have limitations depending on their implementation, configuration and supported environment.</escape>

---

## Repository

**GitHub:** https://github.com/Atharva-sarode19/ALFRED

---

*Built as a personal engineering project to explore AI agents, tool execution, multimodal intelligence and automation.*

**ALFRED**

*Adaptive Language Framework for Reasoning, Execution & Dialogue*

> Understand. Reason. Act.
