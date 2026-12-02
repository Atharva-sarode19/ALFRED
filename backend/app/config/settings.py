"""
Central application configuration.

All configuration is sourced from environment variables (optionally loaded
from a `.env` file). Nothing in this module ever hard-codes a secret or a
model name -- callers must set the corresponding environment variable.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

try:
    # Optional: only used if python-dotenv is installed. Phase 1 does not
    # hard-require it -- if it's missing we just rely on real env vars.
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - exercised when dotenv isn't installed
    pass


class ConfigurationError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


# Browser origins allowed to call the API.
ALLOWED_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigurationError(f"{name} must be >= {minimum}")
    return value


def _env_list(name: str) -> list[str]:
    """Comma-separated values; blank entries are dropped."""
    return [item.strip() for item in (os.getenv(name) or "").split(",") if item.strip()]


class Settings:
    """
    Typed accessor over environment configuration.

    Values are read lazily via properties so that tests can monkeypatch
    `os.environ` and get fresh values without re-importing the module.
    """

    # ---- Gemini / LLM -----------------------------------------------
    @property
    def gemini_api_key(self) -> str | None:
        return os.getenv("GEMINI_API_KEY") or None

    @property
    def gemini_model(self) -> str:
        model = os.getenv("GEMINI_MODEL")
        if not model:
            raise ConfigurationError(
                "GEMINI_MODEL is not set. Configure it in your .env file "
                "(see .env.example) -- ALFRED never hard-codes a model name."
            )
        return model

    # ---- Agent behaviour ----------------------------------------------
    @property
    def max_agent_iterations(self) -> int:
        raw = os.getenv("MAX_AGENT_ITERATIONS", "8")
        try:
            value = int(raw)
        except ValueError as exc:
            raise ConfigurationError(
                f"MAX_AGENT_ITERATIONS must be an integer, got {raw!r}"
            ) from exc
        if value < 1:
            raise ConfigurationError("MAX_AGENT_ITERATIONS must be >= 1")
        return value

    @property
    def require_medium_confirmation(self) -> bool:
        """MEDIUM-permission actions (e.g. create a note) ask first. HIGH always asks."""
        return _env_bool("REQUIRE_MEDIUM_CONFIRMATION", True)

    @property
    def default_timezone(self) -> str:
        return os.getenv("DEFAULT_TIMEZONE", "UTC")

    # ---- Storage and files (SQLite: notes, reminders, documents) ----
    @property
    def data_dir(self) -> Path:
        return Path(os.getenv("ALFRED_DATA_DIR", "./data"))

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "alfred.db"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def max_upload_bytes(self) -> int:
        return _env_int("MAX_UPLOAD_MB", 20) * 1024 * 1024

    # ---- Web search -------------------------------------------------------
    @property
    def search_max_results(self) -> int:
        return _env_int("SEARCH_MAX_RESULTS", 5)

    # ---- Speech-to-text -------------------------------------------------
    @property
    def whisper_model_size(self) -> str:
        return os.getenv("WHISPER_MODEL_SIZE", "base")

    @property
    def whisper_compute_type(self) -> str:
        # "int8" is a good CPU-friendly default; use "float16" on GPU.
        return os.getenv("WHISPER_COMPUTE_TYPE", "int8")

    @property
    def whisper_language(self) -> str | None:
        # ISO-639-1 code (e.g. "en", "ja"). Empty/unset = auto-detect.
        value = os.getenv("WHISPER_LANGUAGE", "en")
        return value or None

    @property
    def whisper_initial_prompt(self) -> str | None:
        value = os.getenv(
            "WHISPER_INITIAL_PROMPT",
            "The user's name is Atharva. This is a conversation with an AI assistant called ALFRED.",
        )
        return value or None

    # ---- Text-to-speech ---------------------------------------------------
    @property
    def tts_voice(self) -> str:
        return os.getenv("TTS_VOICE", "en-US-GuyNeural")

    @property
    def elevenlabs_api_key(self) -> str:
        return os.getenv("ELEVENLABS_API_KEY", "")

    @property
    def elevenlabs_voice_id(self) -> str:
        return os.getenv("ELEVENLABS_VOICE_ID", "")

    # ---- Database (PostgreSQL: persistent memory) ----------------------
    @property
    def database_url(self) -> str | None:
        """DATABASE_URL, or one assembled from POSTGRES_* variables; None = memory disabled."""
        url = (os.getenv("DATABASE_URL") or "").strip()
        if url:
            return url
        name, user = os.getenv("POSTGRES_DB"), os.getenv("POSTGRES_USER")
        if not (name and user):
            return None
        from urllib.parse import quote

        password = quote(os.getenv("POSTGRES_PASSWORD", ""), safe="")
        host, port = os.getenv("POSTGRES_HOST", "localhost"), os.getenv("POSTGRES_PORT", "5432")
        auth = f"{quote(user, safe='')}:{password}" if password else quote(user, safe="")
        return f"postgresql://{auth}@{host}:{port}/{name}"

    @property
    def db_pool_min(self) -> int:
        return _env_int("DB_POOL_MIN", 1)

    @property
    def db_pool_max(self) -> int:
        return max(self.db_pool_min, _env_int("DB_POOL_MAX", 5))

    @property
    def db_connect_timeout(self) -> int:
        return _env_int("DB_CONNECT_TIMEOUT", 5)

    @property
    def db_auto_migrate(self) -> bool:
        return _env_bool("DB_AUTO_MIGRATE", True)

    # ---- Memory (Phase 4) -----------------------------------------------
    @property
    def memory_enabled(self) -> bool:
        return _env_bool("MEMORY_ENABLED", True) and self.database_url is not None

    @property
    def max_context_messages(self) -> int:
        """Most recent messages sent to the model each turn (short-term memory window)."""
        return _env_int("MAX_CONTEXT_MESSAGES", 20)

    @property
    def max_context_chars(self) -> int:
        return _env_int("MAX_CONTEXT_CHARS", 12000, minimum=500)

    @property
    def memory_max_retrieved(self) -> int:
        return _env_int("MEMORY_MAX_RETRIEVED", 5)

    @property
    def memory_min_score(self) -> float:
        raw = os.getenv("MEMORY_MIN_SCORE", "0.15")
        try:
            return float(raw)
        except ValueError as exc:
            raise ConfigurationError(f"MEMORY_MIN_SCORE must be a number, got {raw!r}") from exc

    @property
    def memory_archive_after_days(self) -> int:
        """Unused, low-importance memories older than this are archived at startup."""
        return _env_int("MEMORY_ARCHIVE_AFTER_DAYS", 180)

    @property
    def memory_llm_extraction(self) -> bool:
        """Also ask the LLM to extract memories after each turn (costs one extra call)."""
        return _env_bool("MEMORY_LLM_EXTRACTION", False)

    # ---- Workflows (Phase 5) ------------------------------------------------
    @property
    def max_workflow_tasks(self) -> int:
        return _env_int("MAX_WORKFLOW_TASKS", 15)

    @property
    def max_task_retries(self) -> int:
        """Extra attempts after a transient task failure (0 disables retrying)."""
        return _env_int("MAX_TASK_RETRIES", 2, minimum=0)

    @property
    def workflow_execution_timeout(self) -> int:
        """Seconds one workflow run may take before it stops starting work; 0 = no limit."""
        return _env_int("WORKFLOW_EXECUTION_TIMEOUT", 0, minimum=0)

    @property
    def workflow_concurrency(self) -> int:
        """Independent read-only tasks that may run at once. 1 = strictly sequential (default)."""
        return _env_int("WORKFLOW_CONCURRENCY", 1)

    @property
    def workflow_retry_delay(self) -> float:
        raw = os.getenv("WORKFLOW_RETRY_DELAY_SECONDS", "1.0")
        try:
            return max(0.0, float(raw))
        except ValueError as exc:
            raise ConfigurationError(f"WORKFLOW_RETRY_DELAY_SECONDS must be a number, got {raw!r}") from exc

    @property
    def workflow_tool_wait(self) -> int:
        """When chat starts a workflow, how long (seconds) the reply waits for it before carrying on in the background."""
        return _env_int("WORKFLOW_TOOL_WAIT_SECONDS", 45, minimum=0)

    # ---- Vision (Phase 6) ----------------------------------------------------
    @property
    def max_image_upload_bytes(self) -> int:
        return _env_int("MAX_IMAGE_UPLOAD_MB", 10) * 1024 * 1024

    @property
    def max_images_per_message(self) -> int:
        """Images one message may carry (1 to 10)."""
        return min(_env_int("MAX_IMAGES_PER_MESSAGE", 4), 10)

    @property
    def image_max_dimension(self) -> int:
        """Longest side, in pixels, an uploaded image is scaled down to before the model sees it."""
        return _env_int("IMAGE_MAX_DIMENSION", 3072, minimum=256)

    @property
    def image_retention_seconds(self) -> int:
        """How long an uploaded image stays in server memory (for follow-up questions) before it is discarded."""
        return _env_int("IMAGE_RETENTION_MINUTES", 30) * 60

    # ---- Computer interaction (Phase 7) ---------------------------------------
    @property
    def computer_enabled(self) -> bool:
        """Off by default: ALFRED never operates a browser or the desktop unless this is set."""
        return _env_bool("COMPUTER_ENABLED", False)

    @property
    def computer_provider(self) -> str:
        value = (os.getenv("COMPUTER_PROVIDER") or "browser").strip().lower()
        if value not in ("browser", "desktop"):
            raise ConfigurationError(f"COMPUTER_PROVIDER must be 'browser' or 'desktop', got {value!r}")
        return value

    @property
    def computer_allowed_domains(self) -> list[str]:
        """Websites the controlled browser may open; empty = none. '*' = any public site (never local addresses)."""
        return _env_list("COMPUTER_ALLOWED_DOMAINS")

    @property
    def computer_allowed_apps(self) -> list[str]:
        """Desktop applications `open_app` may open or switch to; empty = none."""
        return _env_list("COMPUTER_ALLOWED_APPS")

    @property
    def computer_start_url(self) -> str | None:
        return (os.getenv("COMPUTER_START_URL") or "").strip() or None

    @property
    def computer_browser_headless(self) -> bool:
        """False (default) shows the controlled browser window so the user can watch every action."""
        return _env_bool("COMPUTER_BROWSER_HEADLESS", False)

    @property
    def computer_browser_channel(self) -> str | None:
        """Use an installed browser instead of Playwright's Chromium, e.g. 'chrome' or 'msedge'."""
        return (os.getenv("COMPUTER_BROWSER_CHANNEL") or "").strip() or None

    @property
    def computer_viewport(self) -> tuple[int, int]:
        raw = (os.getenv("COMPUTER_VIEWPORT") or "1280x800").strip().lower()
        try:
            width, height = (int(part) for part in raw.split("x", 1))
        except ValueError as exc:
            raise ConfigurationError(f"COMPUTER_VIEWPORT must look like 1280x800, got {raw!r}") from exc
        if not (320 <= width <= 3840 and 240 <= height <= 2160):
            raise ConfigurationError("COMPUTER_VIEWPORT must be between 320x240 and 3840x2160")
        return width, height

    @property
    def computer_max_actions_per_turn(self) -> int:
        """Actions one request (a chat turn, or one workflow task) may perform."""
        return _env_int("COMPUTER_MAX_ACTIONS_PER_TURN", 20)

    @property
    def computer_action_timeout(self) -> int:
        return _env_int("COMPUTER_ACTION_TIMEOUT_SECONDS", 15)

    @property
    def computer_max_retries(self) -> int:
        """Retries of an action that certainly did not happen (0 disables). Uncertain actions are never retried."""
        return _env_int("COMPUTER_MAX_RETRIES", 1, minimum=0)

    @property
    def computer_settle_ms(self) -> int:
        """Pause after an action before observing the result."""
        return _env_int("COMPUTER_SETTLE_MS", 600, minimum=0)

    @property
    def computer_observation_vision(self) -> str:
        value = (os.getenv("COMPUTER_OBSERVATION_VISION") or "auto").strip().lower()
        if value not in ("auto", "always", "never"):
            raise ConfigurationError(f"COMPUTER_OBSERVATION_VISION must be auto, always or never, got {value!r}")
        return value

    @property
    def computer_max_elements(self) -> int:
        return min(_env_int("COMPUTER_MAX_ELEMENTS", 60, minimum=5), 150)

    @property
    def computer_confirm_all_actions(self) -> bool:
        """Every computer action (except observing) asks first, whatever its risk."""
        return _env_bool("COMPUTER_CONFIRM_ALL_ACTIONS", False)

<<<<<<< HEAD
    # ---- Proactive tasks (Phase 8) ---------------------------------------------
    @property
    def proactive_enabled(self) -> bool:
        """Scheduled and monitoring tasks. They need PostgreSQL (schedules must survive restarts)."""
        return _env_bool("PROACTIVE_ENABLED", True) and self.memory_enabled

    @property
    def proactive_tick_seconds(self) -> int:
        """How often the scheduler looks for due tasks (one cheap indexed query)."""
        return _env_int("PROACTIVE_TICK_SECONDS", 30, minimum=5)

    @property
    def proactive_max_concurrent_runs(self) -> int:
        """Proactive executions that may run at the same time."""
        return _env_int("PROACTIVE_MAX_CONCURRENT_RUNS", 2)

    @property
    def proactive_execution_timeout(self) -> int:
        """Seconds one proactive execution may run before it is cancelled (approval waits excluded)."""
        return _env_int("PROACTIVE_EXECUTION_TIMEOUT_SECONDS", 900, minimum=30)

    @property
    def proactive_min_interval_minutes(self) -> int:
        """Shortest interval for recurring 'every N minutes' schedules and for monitors that call external services."""
        return _env_int("PROACTIVE_MIN_INTERVAL_MINUTES", 5)

    @property
    def proactive_misfire_grace_minutes(self) -> int:
        """A run missed by more than this (ALFRED was not running) is skipped and reported instead of run late."""
        return _env_int("PROACTIVE_MISFIRE_GRACE_MINUTES", 60)

    @property
    def proactive_approval_timeout_hours(self) -> int:
        """An execution waiting this long for an approval is cancelled (nothing is ever approved automatically)."""
        return _env_int("PROACTIVE_APPROVAL_TIMEOUT_HOURS", 24)

    @property
    def proactive_max_failures(self) -> int:
        """Default consecutive failures after which a task is disabled."""
        return _env_int("PROACTIVE_MAX_FAILURES", 3)

    @property
    def proactive_max_tasks(self) -> int:
        return _env_int("PROACTIVE_MAX_TASKS", 50)

=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    # ---- Logging ----------------------------------------------------
    @property
    def log_level(self) -> str:
        return os.getenv("LOG_LEVEL", "INFO").upper()

    # ---- App metadata -------------------------------------------------
    @property
    def app_name(self) -> str:
        return "ALFRED"

    @property
    def environment(self) -> str:
        return os.getenv("ENVIRONMENT", "development")

    def require_gemini_api_key(self) -> str:
        """Raise a clear, actionable error if no Gemini key is configured."""
        if not self.gemini_api_key:
            raise ConfigurationError(
                "GEMINI_API_KEY is not set. Add it to your .env file "
                "(see .env.example). ALFRED never accepts credentials from "
                "the frontend or hard-coded source."
            )
        return self.gemini_api_key


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (safe to call frequently)."""
    return Settings()
