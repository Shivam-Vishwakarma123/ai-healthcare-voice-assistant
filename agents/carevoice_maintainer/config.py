from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
AGENT_ROOT = Path(__file__).resolve().parent
REPORTS_DIR = AGENT_ROOT / "reports"
QUEUE_DIR = AGENT_ROOT / "queue"
RAW_LOGS_DIR = REPORTS_DIR / "raw_logs"
NEXT_PROMPT_PATH = AGENT_ROOT / "NEXT_PROMPT.md"
LATEST_REPORT_PATH = REPORTS_DIR / "LATEST_REPORT.md"
INSPECTOR_JSON_PATH = REPORTS_DIR / "inspector_latest.json"
QA_JSON_PATH = REPORTS_DIR / "qa_latest.json"
RUN_HISTORY_PATH = REPORTS_DIR / "run_history.jsonl"
PAUSE_FILE_PATH = AGENT_ROOT / "PAUSE"
LOCK_FILE_PATH = AGENT_ROOT / "maintainer.lock"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 10_000) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def detect_python_executable(repo_root: Path = REPO_ROOT) -> str:
    """Prefer the project's existing virtualenv if present so pytest/httpx match."""
    candidates = [
        repo_root.parent / ".venv" / "bin" / "python",
        repo_root / ".venv" / "bin" / "python",
        Path(sys.executable),
    ]
    for cand in candidates:
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return sys.executable


def detect_docker_cmd() -> list[str]:
    """Detect active Docker context (desktop-linux vs default) without assuming root."""
    if os.getenv("DOCKER_CONTEXT"):
        return ["docker", "--context", os.environ["DOCKER_CONTEXT"].strip()]
    if not shutil.which("docker"):
        return []
    # Prefer desktop-linux if its socket exists and responds cleanly.
    desktop_sock = Path.home() / ".docker" / "desktop" / "docker.sock"
    if desktop_sock.exists():
        return ["docker", "--context", "desktop-linux"]
    return ["docker"]


@dataclass
class MaintainerConfig:
    repo_root: Path = REPO_ROOT
    agent_root: Path = AGENT_ROOT
    reports_dir: Path = REPORTS_DIR
    queue_dir: Path = QUEUE_DIR
    raw_logs_dir: Path = RAW_LOGS_DIR
    next_prompt_path: Path = NEXT_PROMPT_PATH
    latest_report_path: Path = LATEST_REPORT_PATH
    inspector_json_path: Path = INSPECTOR_JSON_PATH
    qa_json_path: Path = QA_JSON_PATH
    run_history_path: Path = RUN_HISTORY_PATH
    pause_file_path: Path = PAUSE_FILE_PATH
    lock_file_path: Path = LOCK_FILE_PATH

    # Hard bounded autonomy limits
    base_branch: str = field(default_factory=lambda: os.getenv("AGENT_BASE_BRANCH", "dev").strip() or "dev")
    auto_merge_to_dev: bool = field(default_factory=lambda: _env_bool("AUTO_MERGE_TO_DEV", False))
    max_files_modified: int = field(default_factory=lambda: _env_int("AGENT_MAX_FILES", 8, minimum=1, maximum=25))
    max_net_diff_lines: int = field(default_factory=lambda: _env_int("AGENT_MAX_DIFF_LINES", 400, minimum=10, maximum=2000))
    max_retries: int = field(default_factory=lambda: _env_int("AGENT_MAX_RETRIES", 2, minimum=0, maximum=5))
    max_cycles: int = field(default_factory=lambda: _env_int("AGENT_MAX_CYCLES", 3, minimum=1, maximum=10))
    min_free_ram_mb: int = field(default_factory=lambda: _env_int("AGENT_MIN_FREE_RAM_MB", 1200, minimum=256, maximum=16384))
    include_p3: bool = field(default_factory=lambda: _env_bool("AGENT_INCLUDE_P3", False))
    max_main_chunk_gzip_kb: float = 350.0

    # Runtime endpoints (non-secret)
    backend_url: str = field(default_factory=lambda: os.getenv("CAREVOICE_BACKEND_URL", "http://127.0.0.1:8000").rstrip("/"))
    frontend_url: str = field(default_factory=lambda: os.getenv("CAREVOICE_FRONTEND_URL", "http://127.0.0.1:3000").rstrip("/"))

    # LLM config mirroring CareVoice's provider pattern (never reads/prints secrets)
    ai_provider: str = field(default_factory=lambda: os.getenv("AI_PROVIDER", "ollama").strip().lower())
    ai_model: str = field(default_factory=lambda: os.getenv("AI_MODEL", "qwen2.5:1.5b").strip())
    ai_base_url: str = field(default_factory=lambda: os.getenv("AGENT_AI_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/"))
    executor_cmd: str = field(default_factory=lambda: os.getenv("AGENT_EXECUTOR_CMD", "").strip())

    # Optional external Playwright audit script path (reuses existing audit suite when present)
    playwright_audit_script: Path = field(
        default_factory=lambda: Path(os.getenv("AGENT_PLAYWRIGHT_AUDIT_SCRIPT", "/tmp/carevoice-ui-audit/audit.mjs"))
    )

    python_bin: str = field(default_factory=detect_python_executable)
    docker_cmd: list[str] = field(default_factory=detect_docker_cmd)

    def ensure_dirs(self) -> None:
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        self.raw_logs_dir.mkdir(parents=True, exist_ok=True)


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    env: dict[str, str] | None = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
