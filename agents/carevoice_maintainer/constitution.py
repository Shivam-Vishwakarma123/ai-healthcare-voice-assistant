from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from agents.carevoice_maintainer.config import MaintainerConfig, run_cmd


IMMUTABLE_RULES: tuple[str, ...] = (
    "NEVER commit, merge, or push directly to 'main'. NEVER force-push.",
    "All autonomous edits run on an isolated 'auto-agent/YYYYMMDD-HHMM-<slug>' branch from 'dev'.",
    "AUTO_MERGE_TO_DEV defaults to false; human review required before merging.",
    "NEVER touch .env, .env.*, .qa-test-credentials.env, or existing backend/migrations/versions/* files.",
    "NEVER run docker compose down -v, Base.metadata.create_all(), or DROP TABLE.",
    "NEVER print, log, or commit API keys, DB passwords, JWT secrets, or live Razorpay keys.",
    "Preserve exact stack: Python 3.12 / FastAPI / Pydantic v2 / SQLAlchemy 2 / PG16 / Alembic + React 18 / JSX / Vite.",
    "Preserve 5-role server-enforced RBAC and tenant scoping (403/404 cross-tenant).",
    "Preserve Stage-0 EN/HI/Hinglish emergency triage (112, 108, Tele-MANAS 14416) bypassing LLM/RAG.",
    "Preserve Clinician Primacy: AI SOAP/Rx drafts stay is_ai_draft=True, status='draft' until E-Sign.",
    "Preserve RAG_APPROVED_SOURCE_HOSTS citations, clean ReportLab PDF metadata (no '(anonymous)'), DPDP consent, FHIR R4.",
    "Keep Razorpay strictly in Test Mode (rzp_test_...) or Demo Mode.",
)

AUTO_AGENT_BRANCH_RE = re.compile(r"^auto-agent/\d{8}-\d{4}-[a-z0-9][a-z0-9-]*$")

# Forbidden path prefixes/patterns that autonomous edits may NEVER modify.
FORBIDDEN_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|/)\.\.(/|$)"),
    re.compile(r"(^|/)\.env($|\.)(?!example$)"),
    re.compile(r"(^|/)\.qa-test-credentials\.env$"),
    re.compile(r"^backend/migrations/versions/"),
    re.compile(r"^compose\.production\.yaml$"),
    re.compile(r"\.(sql|db|sqlite|sqlite3)$"),
    re.compile(r"(^|/)secrets?/"),
    re.compile(r"(^|/)(id_rsa|id_ed25519)|\.pem$|\.key$"),
    re.compile(r"^agents/carevoice_maintainer/(constitution\.py|PAUSE|maintainer\.lock)$"),
    re.compile(r"^\.agent/rules/carevoice-constitution\.md$"),
)

# Forbidden shell command substrings that must never be invoked by autonomous agents.
FORBIDDEN_COMMAND_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"docker(?:[\s-]+compose)\s+down\s+.*(-v\b|--volumes\b)", re.I),
    re.compile(r"docker\s+volume\s+(rm|prune)\b", re.I),
    re.compile(r"git\s+push\s+.*(--force|-f\b|--force-with-lease)", re.I),
    re.compile(r"git\s+(push|merge|rebase|checkout|switch)\s+.*\b(main|master)\b", re.I),
    re.compile(r"\bDROP\s+TABLE\b", re.I),
    re.compile(r"\bTRUNCATE\s+TABLE\b", re.I),
    re.compile(r"\bALTER\s+TABLE\b.*\bDROP\b", re.I),
    re.compile(r"\balembic\s+downgrade\b", re.I),
    re.compile(r"Base\.metadata\.create_all\(", re.I),
    re.compile(r"\b(cat|less|more|head|tail|source|\.)\s+[^\n]*(\.env\b|\.qa-test-credentials\.env\b)", re.I),
    re.compile(r"rzp_live_", re.I),
    re.compile(r"\brm\s+-rf\s+/\s*($|;)"),
)

# Secret-leak detection patterns checked across diffs/patches/logs before committing or saving.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("razorpay_live_key", re.compile(r"rzp_live_[A-Za-z0-9]{10,}")),
    ("razorpay_secret_assignment", re.compile(r"RAZORPAY_KEY_SECRET\s*[:=]\s*['\"]?(?!placeholder|test|example|your_|change_me)[A-Za-z0-9_-]{12,}", re.I)),
    ("jwt_secret_assignment", re.compile(r"(?:JWT_SECRET|SECRET_KEY)\s*[:=]\s*['\"]?(?!placeholder|test|example|dev|your_|change_me)[^\s'\"#]{16,}", re.I)),
    ("openai_api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_pat", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("postgres_url_with_creds", re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:\s/]+:(?!change_me|password|postgres|test|example)[^@\s]{4,}@(?!(?:localhost|127\.0\.0\.1|db)(?::\d+)?/(?:test|example))", re.I)),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")),
)


class ConstitutionViolation(RuntimeError):
    """Raised when an autonomous action violates a hard safety guardrail."""


@dataclass
class CheckResult:
    ok: bool
    reason: str
    violations: list[str] = field(default_factory=list)


def is_paused(cfg: MaintainerConfig) -> bool:
    """Instant human kill-switch check."""
    return cfg.pause_file_path.exists()


def assert_not_paused(cfg: MaintainerConfig) -> None:
    if is_paused(cfg):
        raise ConstitutionViolation(f"Kill-switch active: remove {cfg.pause_file_path} to resume autonomous runs.")


def _norm_rel(path: str) -> str:
    return re.sub(r"^(\./)+", "", path.replace("\\", "/"))


def is_path_forbidden(rel_path: str) -> bool:
    normalized = _norm_rel(rel_path)
    return any(p.search(normalized) for p in FORBIDDEN_PATH_PATTERNS)


def validate_modified_paths(paths: Iterable[str]) -> CheckResult:
    violations: list[str] = []
    for raw in paths:
        norm = _norm_rel(raw)
        if not norm:
            continue
        if is_path_forbidden(norm):
            violations.append(f"Forbidden path modified: {norm}")
    if violations:
        return CheckResult(ok=False, reason="Forbidden file(s) detected in patch.", violations=violations)
    return CheckResult(ok=True, reason="All paths permitted.")


def validate_branch_target(
    branch_name: str,
    *,
    allow_dev_merge: bool = False,
    require_auto_agent_prefix: bool = True,
) -> CheckResult:
    clean = (branch_name or "").strip()
    if clean in {"main", "master", "origin/main", "origin/master", "HEAD", "unknown", ""}:
        return CheckResult(ok=False, reason=f"Refusing to commit/push on protected or detached branch '{clean}'.", violations=[clean])
    if clean == "dev":
        if allow_dev_merge:
            return CheckResult(ok=True, reason="Merge to 'dev' explicitly permitted by config.")
        return CheckResult(
            ok=False,
            reason="Direct autonomous edits on 'dev' are blocked; use an 'auto-agent/YYYYMMDD-HHMM-<slug>' branch.",
            violations=[clean],
        )
    if require_auto_agent_prefix and not AUTO_AGENT_BRANCH_RE.match(clean):
        return CheckResult(
            ok=False,
            reason=f"Branch '{clean}' does not match required isolated pattern 'auto-agent/YYYYMMDD-HHMM-<slug>'.",
            violations=[clean],
        )
    return CheckResult(ok=True, reason=f"Branch '{clean}' permitted.")


def validate_command(command: str) -> CheckResult:
    violations = [p.pattern for p in FORBIDDEN_COMMAND_PATTERNS if p.search(command or "")]
    if violations:
        return CheckResult(ok=False, reason="Blocked dangerous command pattern.", violations=violations)
    return CheckResult(ok=True, reason="Command permitted.")


def scan_text_for_secrets(text: str) -> CheckResult:
    """Scan diffs or generated text for leaked secrets without echoing the matched secret value."""
    hits: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(text or ""):
            hits.append(label)
    if hits:
        return CheckResult(
            ok=False,
            reason=f"Secret-leak gate triggered ({', '.join(hits)}). Match values intentionally redacted.",
            violations=hits,
        )
    return CheckResult(ok=True, reason="No secret patterns detected.")


def redact_secrets(text: str) -> str:
    """Replace matched secret values with explicit redaction markers before logging or reporting."""
    redacted = text or ""
    for label, pattern in SECRET_PATTERNS:
        redacted = pattern.sub(f"[REDACTED:{label}]", redacted)
    return redacted


def parse_diff_stats(diff_text: str) -> tuple[list[str], int, int]:
    """Extract modified/renamed file paths, added line count, and deleted line count from a unified diff."""
    files: list[str] = []
    added = 0
    deleted = 0
    for line in (diff_text or "").splitlines():
        if line.startswith("+++ b/"):
            f = line[6:].strip()
            if f and f != "/dev/null" and f not in files:
                files.append(f)
        elif line.startswith("--- a/"):
            f = line[6:].strip()
            if f and f != "/dev/null" and f not in files:
                files.append(f)
        elif line.startswith(("rename from ", "rename to ", "copy to ")):
            f = line.split(" ", 2)[2].strip()
            if f and f not in files:
                files.append(f)
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            deleted += 1
    return files, added, deleted


def validate_blast_radius(
    modified_files: list[str],
    added_lines: int,
    deleted_lines: int,
    cfg: MaintainerConfig,
) -> CheckResult:
    violations: list[str] = []
    unique_files = sorted(set(_norm_rel(f) for f in modified_files if f))
    net_lines = added_lines + deleted_lines
    if len(unique_files) > cfg.max_files_modified:
        violations.append(f"Too many files modified: {len(unique_files)} > limit {cfg.max_files_modified}")
    if net_lines > cfg.max_net_diff_lines:
        violations.append(f"Diff too large: {net_lines} lines > limit {cfg.max_net_diff_lines}")
    if violations:
        return CheckResult(ok=False, reason="Blast-radius cap exceeded.", violations=violations)
    return CheckResult(ok=True, reason=f"Within blast radius ({len(unique_files)} file(s), {net_lines} line(s)).")


def validate_diff_full(diff_text: str, cfg: MaintainerConfig) -> CheckResult:
    """Run path, secret-leak, and blast-radius gates together on a unified diff."""
    files, added, deleted = parse_diff_stats(diff_text)
    all_violations: list[str] = []
    for res in (
        validate_modified_paths(files),
        scan_text_for_secrets(diff_text),
        validate_blast_radius(files, added, deleted, cfg),
    ):
        if not res.ok:
            all_violations.extend(res.violations or [res.reason])
    if all_violations:
        return CheckResult(ok=False, reason="Diff rejected by CareVoice Constitution.", violations=all_violations)
    return CheckResult(ok=True, reason=f"Diff passed all constitution gates ({len(files)} file(s), {added + deleted} line(s)).")


def list_untracked_files(repo_root: Path) -> list[str]:
    """Return repo-relative paths of untracked non-ignored files."""
    res = run_cmd(["git", "ls-files", "--others", "--exclude-standard"], cwd=repo_root, timeout=15)
    if res.returncode != 0:
        return []
    return [_norm_rel(ln.strip()) for ln in res.stdout.splitlines() if ln.strip()]


def validate_working_tree_full(
    repo_root: Path,
    cfg: MaintainerConfig,
    *,
    ignore_prefixes: tuple[str, ...] = (
        "agents/carevoice_maintainer/reports/",
        "agents/carevoice_maintainer/queue/",
        "agents/carevoice_maintainer/NEXT_PROMPT.md",
        "agents/carevoice_maintainer/PAUSE",
        "agents/carevoice_maintainer/maintainer.lock",
    ),
) -> CheckResult:
    """Validate BOTH tracked git diff AND untracked files for paths, secrets, and blast radius."""
    diff_res = run_cmd(["git", "diff"], cwd=repo_root, timeout=20)
    diff_text = diff_res.stdout or ""
    tracked_files, added, deleted = parse_diff_stats(diff_text)

    untracked_raw = list_untracked_files(repo_root)
    untracked_files = [
        p for p in untracked_raw
        if not any(p == ig.rstrip("/") or p.startswith(ig) for ig in ignore_prefixes)
    ]

    all_files = sorted(set(tracked_files + untracked_files))
    all_violations: list[str] = []

    path_res = validate_modified_paths(all_files)
    if not path_res.ok:
        all_violations.extend(path_res.violations)

    sec_diff = scan_text_for_secrets(diff_text)
    if not sec_diff.ok:
        all_violations.extend(f"diff:{v}" for v in sec_diff.violations)

    untracked_added = 0
    for rel in untracked_files:
        fpath = repo_root / rel
        if fpath.is_file() and fpath.stat().st_size <= 512_000:
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            untracked_added += len(content.splitlines())
            sec_file = scan_text_for_secrets(content)
            if not sec_file.ok:
                all_violations.extend(f"untracked:{rel}:{v}" for v in sec_file.violations)

    blast_res = validate_blast_radius(all_files, added + untracked_added, deleted, cfg)
    if not blast_res.ok:
        all_violations.extend(blast_res.violations)

    if all_violations:
        return CheckResult(ok=False, reason="Working tree rejected by CareVoice Constitution.", violations=all_violations)
    return CheckResult(
        ok=True,
        reason=f"Working tree passed all constitution gates ({len(all_files)} file(s), {added + untracked_added + deleted} line(s)).",
    )


def read_memory_telemetry() -> dict[str, int | str | None]:
    """Read real host available RAM/swap from `free -m` and GPU status if `nvidia-smi` exists."""
    info: dict[str, int | str | None] = {
        "mem_total_mb": None,
        "mem_available_mb": None,
        "swap_free_mb": None,
        "gpu": "none/nouveau",
    }
    try:
        out = subprocess.run(["free", "-m"], text=True, capture_output=True, timeout=5, check=False).stdout
        for line in out.splitlines():
            parts = line.split()
            if parts and parts[0].startswith("Mem:") and len(parts) >= 7:
                info["mem_total_mb"] = int(parts[1])
                info["mem_available_mb"] = int(parts[6])
            elif parts and parts[0].startswith("Swap:") and len(parts) >= 4:
                info["swap_free_mb"] = int(parts[3])
    except Exception:
        pass
    if shutil.which("nvidia-smi"):
        try:
            gpu = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader"],
                text=True,
                capture_output=True,
                timeout=5,
                check=False,
            )
            if gpu.returncode == 0 and gpu.stdout.strip():
                info["gpu"] = gpu.stdout.strip().splitlines()[0]
        except Exception:
            pass
    return info


def check_ram_headroom(cfg: MaintainerConfig, *, label: str = "heavy_stage") -> CheckResult:
    mem = read_memory_telemetry()
    avail = mem.get("mem_available_mb")
    if isinstance(avail, int) and avail < cfg.min_free_ram_mb:
        return CheckResult(
            ok=False,
            reason=f"Insufficient free RAM for '{label}': {avail} MB < {cfg.min_free_ram_mb} MB threshold. Run stages sequentially or close heavy apps.",
            violations=[f"mem_available_mb={avail}"],
        )
    return CheckResult(ok=True, reason=f"RAM OK for '{label}' ({avail} MB available).")


def get_current_branch(repo_root: Path) -> str:
    res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, timeout=10)
    return res.stdout.strip() if res.returncode == 0 else "unknown"


def is_working_tree_clean(repo_root: Path) -> bool:
    res = run_cmd(["git", "status", "--porcelain"], cwd=repo_root, timeout=10)
    return res.returncode == 0 and res.stdout.strip() == ""
