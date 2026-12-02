# ALFRED
### Adaptive Language Framework for Reasoning, Execution & Dialogue

> “Sometimes, you need more than an answer. You need someone who can help you get things done.”

Inspired by the idea of having a personal assistant like JARVIS from *Iron Man*, I started building **ALFRED** to explore what an AI assistant could do beyond answering questions.

ALFRED is an agentic AI assistant that I’m developing to understand requests, use tools, remember useful information, and work through tasks that may need more than one step. The goal is to bring these capabilities together in one place, with both text and voice interaction.

This is a personal engineering project that I’m building phase by phase while learning more about AI agents, backend development, multimodal systems, and automation.

## What is ALFRED?

Most AI assistants I’ve used are mainly focused on answering questions. I wanted to try building something that could also take actions based on what the user asks.

ALFRED uses an agent-based approach. It can decide whether a request needs a tool, use the available tools, check the result, and continue with another step when required.

The idea is to make ALFRED more than a chatbot. It should be able to work through tasks using its available tools and workflows, while keeping the user informed about what it is doing.

## Features

### AI Agent
- Conversational interface powered by an LLM
- Agent orchestration and reasoning loop
- Tool selection and execution
- Support for multi-step tool interactions
- Observation of tool results before responding
- LLM provider abstraction to make it easier to support other providers

### Voice Interaction
- Speech-to-Text
- Text-to-Speech
- Microphone input and voice response playback
- Voice interaction states
- Voice-based interaction with the agent

### Tools
- Tool registry and modular tool structure
- Tool execution through the agent
- Tools that can be added and integrated into workflows
- Support for extending ALFRED with more tools

### Persistent Memory
- Persistent conversation and memory capabilities
- Storage of useful information across interactions
- Memory integrated with the agent
- Context-aware responses using stored information

### Agentic Workflow Engine
- Multi-step workflow execution
- Task decomposition and execution
- Workflow progress management
- Integration with the agent’s tool system

### Vision and Multimodal Intelligence
- Image upload and processing
- AI-based image analysis
- OCR and text extraction
- Screenshot understanding
- Diagram and chart analysis
- Image-based questions
- Multimodal context

### Computer Interaction and Automation
- Browser interaction where configured
- UI and screen-based interaction
- Automated actions in supported environments
- Visual context for computer interaction
- Controlled execution of computer actions

### Proactive Intelligence
- Scheduled and recurring tasks
- Condition-based triggers
- Background task execution
- Proactive notifications
- Automated reminders
- Scheduled summaries
- Task monitoring
- Workflow integration

Some capabilities depend on the phase, configuration, and supported environment. The project is still being improved, so not every feature should be considered production-ready.

## How ALFRED Works

At a high level, ALFRED follows this flow:

1. The user sends a request through the interface.
2. The request is processed by the agent orchestrator.
3. The agent checks the available context and memory.
4. The LLM decides whether it can answer directly or needs to use a tool.
5. If a tool or workflow is needed, ALFRED executes it.
6. The agent observes the result and decides whether another step is required.
7. ALFRED generates the final response.
8. If voice output is enabled, the response can be spoken aloud.

```text
User Request
    ↓
Input Processing
    ↓
Agent Orchestrator
    ↓
Context and Memory
    ↓
LLM
    ↓
Tool / Workflow / Computer Interaction
    ↓
Execution and Observation
    ↓
Further Actions, if required
    ↓
Final Response
    ↓
Voice Output, when enabled
```

The main idea is that ALFRED should not treat every request as a single prompt and response. It should be able to work through a task when multiple steps are needed.

## Architecture

ALFRED is being built with a modular architecture so that individual parts can be improved or replaced without rewriting the whole system.

| Component | Purpose |
|---|---|
| Agent Orchestrator | Manages the agent’s execution flow |
| LLM Provider Layer | Connects ALFRED to the AI model |
| Tool Registry | Keeps track of available tools |
| Tool Execution | Runs tools selected by the agent |
| Memory System | Stores and retrieves useful information |
| Workflow Engine | Handles tasks that require multiple steps |
| Voice System | Handles speech input and output |
| Vision System | Processes and analyses visual input |
| Computer Interaction | Interacts with supported computer environments |
| Proactive Task System | Handles scheduled tasks and proactive actions |
| Frontend | Provides the user interface |

## Tech Stack

| Technology | Use |
|---|---|
| Python | Backend and agent logic |
| FastAPI | Backend API |
| React | Frontend |
| TypeScript | Frontend development |
| Gemini API | Primary LLM integration |
| PostgreSQL | Persistent data storage |
| SQLite | Storage supported by selected components or configurations |
| Whisper | Speech recognition |
| Edge TTS | Voice output |
| Playwright | Browser interaction where configured |

The exact dependencies and integrations may vary depending on the release and optional features being used.

## Development Phases

ALFRED is being developed in phases. Each phase adds new capabilities while building on the earlier work.

| Phase | Focus | Status |
|---|---|---|
| Phase 1 | Core AI Agent | Completed |
| Phase 2 | Voice Interaction | Completed |
| Phase 3 | Real-World Tools | Completed |
| Phase 4 | Persistent Memory | Completed |
| Phase 5 | Agentic Workflow Engine | Completed |
| Phase 6 | Vision and Multimodal Intelligence | Completed |
| Phase 7 | Computer Interaction and Automation | Completed |
| Phase 8 | Proactive Intelligence | Completed |

### Phase 1 — Core AI Agent

The first phase focused on building the basic agent functionality, including the agent loop, LLM integration, and the structure needed to handle requests.

### Phase 2 — Voice Interaction

This phase added voice-based interaction, including speech input and spoken responses.

### Phase 3 — Real-World Tools

This phase focused on giving ALFRED tools it can use while handling requests, instead of relying only on generated text.

### Phase 4 — Persistent Memory

This phase introduced memory capabilities so useful information can be stored and used across interactions.

### Phase 5 — Agentic Workflow Engine

This phase focused on tasks that need multiple steps. ALFRED can manage workflow progress and work through a task using its available capabilities.

### Phase 6 — Vision and Multimodal Intelligence

This phase added support for working with visual inputs such as images, screenshots, and documents containing visual information.

### Phase 7 — Computer Interaction and Automation

This phase focused on interacting with supported computer environments, including browser and UI-based actions.

### Phase 8 — Proactive Intelligence

This phase focused on making ALFRED useful for tasks that do not always need to be started manually.

It includes capabilities for scheduled and recurring tasks, reminders, background execution, proactive notifications, task monitoring, and integration with workflows.

With this phase, ALFRED can support both user-initiated requests and configured tasks that run at a later time or when a condition is met.

## Getting Started

### Prerequisites

Before running ALFRED, make sure you have:

- Python 3.12
- Node.js and npm
- Git
- A Gemini API key

Some optional features may need additional dependencies or configuration.

### 1. Clone the Repository

```bash
git clone https://github.com/Atharva-sarode19/ALFRED.git
cd ALFRED
```

### 2. Set Up the Backend

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment Variables

From the backend directory, copy the example environment file:

```powershell
Copy-Item ..\.env.example .env
```

Add the required API keys and settings to the `.env` file.

**Do not commit API keys or other secrets to GitHub.**

### 4. Start the Backend

```bash
uvicorn app.main:app --reload --port 8000
```

### 5. Set Up the Frontend

Open another terminal in the project directory:

```bash
cd frontend
npm install
```

Configure any required frontend environment variables using the provided template, if applicable.

### 6. Start the Frontend

```bash
npm run dev
```

Open the local URL shown in the terminal.

The setup may differ slightly depending on the release or optional features being used.

## Challenges and What I’m Learning

Building ALFRED has been a learning experience because an AI agent involves more than connecting an LLM to a user interface.

Some of the areas I’ve worked on while developing it include:

- Designing a modular agent architecture
- Implementing tool calling and execution
- Managing multi-step workflows
- Integrating voice input and output
- Working with persistent memory
- Adding vision and OCR capabilities
- Connecting AI reasoning with computer interaction
- Building scheduled and proactive task functionality
- Integrating the frontend and backend
- Handling API errors and execution failures
- Improving the structure and reliability of the system

I’m still learning a lot through this project, and there are many things I want to improve as I continue working on it.

## Current Status

ALFRED has completed its first eight development phases and is an ongoing project. I plan to keep improving its capabilities, reliability, and user experience as I work on it further.

The project is mainly being built as a way to learn more about agentic AI, backend development, multimodal systems, and automation by working on a larger project from the ground up.

## Repository

GitHub: [Atharva-sarode19/ALFRED](https://github.com/Atharva-sarode19/ALFRED)

## License

This project is licensed under the MIT License.

---

Built as a personal engineering project to explore AI agents, tool execution, multimodal intelligence, and automation.

**ALFRED — Adaptive Language Framework for Reasoning, Execution & Dialogue**

> Understand. Reason. Act.
