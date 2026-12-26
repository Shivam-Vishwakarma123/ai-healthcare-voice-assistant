from __future__ import annotations

import gzip
import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.carevoice_maintainer.config import MaintainerConfig, run_cmd
from agents.carevoice_maintainer.constitution import (
    get_current_branch,
    is_paused,
    is_working_tree_clean,
    read_memory_telemetry,
    redact_secrets,
)


def _check_http(url: str, *, accept: str = "application/json", parse_json: bool = True, timeout: float = 5.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.getcode()
            raw = resp.read().decode("utf-8", errors="ignore")
        data = None
        if parse_json:
            try:
                data = json.loads(raw)
            except Exception:
                data = None
        return {"reachable": status_code < 500, "status_code": status_code, "data": data}
    except urllib.error.HTTPError as exc:
        return {"reachable": exc.code < 500, "status_code": exc.code, "data": None}
    except Exception as exc:
        return {"reachable": False, "status_code": None, "error": type(exc).__name__, "data": None}


def _inspect_docker(cfg: MaintainerConfig) -> dict[str, Any]:
    if not cfg.docker_cmd:
        return {"available": False, "services": []}
    res = run_cmd([*cfg.docker_cmd, "compose", "ps", "--format", "json"], cwd=cfg.repo_root, timeout=15)
    if res.returncode != 0:
        return {"available": False, "services": [], "error": res.stderr.strip()[:200]}
    services: list[dict[str, str]] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            services.append({
                "name": str(obj.get("Name") or obj.get("Service") or ""),
                "service": str(obj.get("Service") or ""),
                "state": str(obj.get("State") or ""),
                "health": str(obj.get("Health") or ""),
            })
        except json.JSONDecodeError:
            continue
    return {"available": True, "context": " ".join(cfg.docker_cmd), "services": services}


def _inspect_alembic(cfg: MaintainerConfig) -> dict[str, Any]:
    if not cfg.docker_cmd:
        return {"checked": False, "reason": "docker_unavailable"}
    check_cmds = (
        [*cfg.docker_cmd, "compose", "exec", "-T", "backend", "alembic", "check"],
        [*cfg.docker_cmd, "exec", "healthcare-backend", "alembic", "check"],
    )
    res = None
    for cmd in check_cmds:
        res = run_cmd(cmd, cwd=cfg.repo_root, timeout=30)
        if res.returncode == 0 or "No new upgrade operations" in (res.stdout + res.stderr):
            break
    assert res is not None
    combined = redact_secrets((res.stdout + "\n" + res.stderr).strip())
    in_sync = res.returncode == 0 and "No new upgrade operations detected" in combined
    cur = run_cmd([*cfg.docker_cmd, "compose", "exec", "-T", "backend", "alembic", "current"], cwd=cfg.repo_root, timeout=20)
    if cur.returncode != 0:
        cur = run_cmd([*cfg.docker_cmd, "exec", "healthcare-backend", "alembic", "current"], cwd=cfg.repo_root, timeout=20)
    head_line = next((ln.strip() for ln in cur.stdout.splitlines() if ln.strip() and not ln.startswith("INFO")), "")
    return {
        "checked": True,
        "in_sync": in_sync,
        "current_revision": head_line or "unknown",
        "exit_code": res.returncode,
        "summary": "No drift detected" if in_sync else combined[-300:],
    }


def _inspect_frontend_bundle(cfg: MaintainerConfig) -> dict[str, Any]:
    assets_dir = cfg.repo_root / "frontend" / "dist" / "assets"
    if not assets_dir.exists():
        return {"built": False, "chunks": [], "oversized_chunks": []}
    chunks: list[dict[str, Any]] = []
    oversized: list[dict[str, Any]] = []
    for f in sorted(assets_dir.iterdir()):
        if f.suffix not in {".js", ".css"}:
            continue
        raw = f.read_bytes()
        gz_kb = round(len(gzip.compress(raw)) / 1024.0, 2)
        raw_kb = round(len(raw) / 1024.0, 2)
        item = {"file": f.name, "type": f.suffix.lstrip("."), "raw_kb": raw_kb, "gzip_kb": gz_kb}
        chunks.append(item)
        if f.suffix == ".js" and gz_kb > cfg.max_main_chunk_gzip_kb:
            oversized.append(item)
    return {
        "built": True,
        "total_chunks": len(chunks),
        "js_chunks": sum(1 for c in chunks if c["type"] == "js"),
        "css_chunks": sum(1 for c in chunks if c["type"] == "css"),
        "largest_js": max((c for c in chunks if c["type"] == "js"), key=lambda x: x["gzip_kb"], default=None),
        "oversized_chunks": oversized,
        "chunks": sorted(chunks, key=lambda x: x["gzip_kb"], reverse=True)[:12],
    }


def _inspect_static_hygiene(cfg: MaintainerConfig) -> dict[str, Any]:
    god_files: list[dict[str, Any]] = []
    hex_leaks: list[dict[str, Any]] = []
    route_mismatches: list[str] = []
    syntax_errors: list[str] = []

    hex_re = re.compile(r"#[0-9a-fA-F]{3,8}\b")
    token_files = {"healthcare.css", "App.css"}

    scan_dirs = [
        cfg.repo_root / "backend" / "app",
        cfg.repo_root / "frontend" / "src",
    ]
    for base in scan_dirs:
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() or f.suffix not in {".py", ".jsx", ".js", ".css"}:
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            lines = text.splitlines()
            rel = str(f.relative_to(cfg.repo_root))
            if len(lines) >= 1800 and f.suffix in {".py", ".jsx"}:
                god_files.append({"file": rel, "lines": len(lines)})
            if f.suffix == ".css" and f.name not in token_files:
                matches = hex_re.findall(text)
                if len(matches) >= 8:
                    hex_leaks.append({"file": rel, "count": len(matches)})
            if f.suffix in {".jsx", ".js"} and re.search(r"apiRequest\(\s*['\"`]/(?:clinical|provider)/", text):
                route_mismatches.append(rel)

    # Quick py_compile across ALL active backend Python files (no silent truncation)
    py_targets = sorted(str(p) for p in (cfg.repo_root / "backend" / "app").rglob("*.py"))
    for start in range(0, len(py_targets), 100):
        batch = py_targets[start : start + 100]
        res = run_cmd([cfg.python_bin, "-m", "py_compile", *batch], cwd=cfg.repo_root, timeout=30)
        if res.returncode != 0:
            syntax_errors.append(redact_secrets((res.stderr or res.stdout).strip())[:400])

    # EN/HI parity spot check on key nav definitions
    role_access = cfg.repo_root / "frontend" / "src" / "services" / "roleAccess.js"
    i18n_missing: list[str] = []
    if role_access.exists():
        txt = role_access.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'\{\s*id:\s*"([^"]+)"[^}]*\}', txt):
            entry = m.group(0)
            if "en:" not in entry or "hi:" not in entry:
                i18n_missing.append(m.group(1))

    return {
        "god_files": god_files,
        "hardcoded_hex_css": hex_leaks,
        "route_prefix_mismatches": route_mismatches,
        "python_files_checked": len(py_targets),
        "python_syntax_errors": syntax_errors,
        "nav_i18n_missing_keys": i18n_missing,
    }


def _inspect_safety_invariants(cfg: MaintainerConfig) -> dict[str, Any]:
    """Static verification of CareVoice's non-negotiable healthcare AI & billing safety invariants."""
    triage_path = cfg.repo_root / "backend" / "app" / "services" / "triage_service.py"
    clinical_path = cfg.repo_root / "backend" / "app" / "services" / "clinical_service.py"
    config_path = cfg.repo_root / "backend" / "app" / "core" / "config.py"
    pdf_path = cfg.repo_root / "backend" / "app" / "services" / "pdf_report_service.py"

    triage_txt = triage_path.read_text(encoding="utf-8", errors="ignore") if triage_path.exists() else ""
    clinical_txt = clinical_path.read_text(encoding="utf-8", errors="ignore") if clinical_path.exists() else ""
    config_txt = config_path.read_text(encoding="utf-8", errors="ignore") if config_path.exists() else ""
    pdf_txt = pdf_path.read_text(encoding="utf-8", errors="ignore") if pdf_path.exists() else ""

    create_all_hits: list[str] = []
    rzp_live_hits: list[str] = []
    anonymous_pdf_hits: list[str] = []
    for base in (cfg.repo_root / "backend" / "app", cfg.repo_root / "frontend" / "src"):
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() or f.suffix not in {".py", ".js", ".jsx"}:
                continue
            try:
                txt = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = str(f.relative_to(cfg.repo_root))
            if f.suffix == ".py" and "Base.metadata.create_all(" in txt:
                create_all_hits.append(rel)
            if re.search(r"rzp_live_[A-Za-z0-9]{10,}", txt):
                rzp_live_hits.append(rel)
            if f.suffix == ".py" and "(anonymous)" in txt:
                anonymous_pdf_hits.append(rel)

    checks = {
        "emergency_numbers_present": all(num in triage_txt for num in ("112", "108", "14416")),
        "clinician_primacy_draft_flag": ("is_ai_draft" in clinical_txt and "draft" in clinical_txt),
        "rag_approved_hosts_configured": "rag_approved_source_hosts" in config_txt,
        "pdf_author_carevoice_set": ("CareVoice Health" in pdf_txt and not anonymous_pdf_hits),
        "no_metadata_create_all": len(create_all_hits) == 0,
        "no_live_razorpay_keys": len(rzp_live_hits) == 0,
    }
    return {
        "all_ok": all(checks.values()),
        "checks": checks,
        "create_all_hits": create_all_hits,
        "rzp_live_hits": rzp_live_hits,
        "anonymous_pdf_hits": anonymous_pdf_hits,
    }


def _inspect_findings(result: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if not result["backend_ready"]["reachable"] or result["backend_ready"].get("status_code") != 200:
        findings.append({
            "id": "INS-BACKEND-DOWN",
            "priority": "P0",
            "category": "runtime",
            "title": "Backend readiness endpoint unhealthy",
            "evidence": redact_secrets(str(result["backend_ready"]))[:240],
            "files": ["docker-compose.yml", "backend/app/main.py"],
            "fix_hint": "Inspect healthcare-backend logs and restore GET /api/v1/health/ready to HTTP 200.",
        })
    if not result["frontend_reachable"]["reachable"] or result["frontend_reachable"].get("status_code") != 200:
        findings.append({
            "id": "INS-FRONTEND-DOWN",
            "priority": "P1",
            "category": "runtime",
            "title": "Frontend Vite server did not return HTTP 200",
            "evidence": redact_secrets(str(result["frontend_reachable"]))[:240],
            "files": ["docker-compose.yml", "frontend/vite.config.js"],
            "fix_hint": "Check healthcare-frontend container health and Vite port 3000->5173 forwarding.",
        })
    docker_info = result.get("docker") or {}
    if docker_info.get("available"):
        core_priority = {"db": "P0", "backend": "P0", "frontend": "P1", "ollama": "P1"}
        for svc in docker_info.get("services") or []:
            sname = svc.get("service", "")
            if sname in core_priority and (svc.get("state") != "running" or svc.get("health") not in {"", "healthy"}):
                findings.append({
                    "id": f"INS-DOCKER-{sname.upper()}",
                    "priority": core_priority[sname],
                    "category": "runtime",
                    "title": f"Docker service '{sname}' unhealthy ({svc.get('state')}/{svc.get('health') or 'unknown'})",
                    "evidence": str(svc),
                    "files": ["docker-compose.yml"],
                    "fix_hint": f"Inspect logs for service '{sname}' using '{docker_info.get('context', 'docker')} compose logs {sname}'.",
                })
    if result["alembic"].get("checked") and not result["alembic"].get("in_sync"):
        findings.append({
            "id": "INS-ALEMBIC-DRIFT",
            "priority": "P0",
            "category": "database",
            "title": "Alembic schema drift detected",
            "evidence": redact_secrets(result["alembic"].get("summary", "")),
            "files": ["backend/app/models/", "backend/migrations/"],
            "fix_hint": "Review ORM models vs current revision and generate a clean forward-only Alembic migration (never edit old migrations).",
        })
    invariants = result.get("safety_invariants") or {}
    for key, ok in (invariants.get("checks") or {}).items():
        if not ok:
            findings.append({
                "id": f"INS-SAFETY-{key.upper()}",
                "priority": "P0",
                "category": "clinical_safety",
                "title": f"Safety invariant failed: {key}",
                "evidence": json.dumps({
                    "create_all_hits": invariants.get("create_all_hits") or [],
                    "rzp_live_hits": invariants.get("rzp_live_hits") or [],
                    "anonymous_pdf_hits": invariants.get("anonymous_pdf_hits") or [],
                }),
                "files": ["backend/app/services/", "backend/app/core/config.py"],
                "fix_hint": f"Restore immutable CareVoice safety invariant '{key}' immediately.",
            })
    hygiene = result["static_hygiene"]
    if hygiene["python_syntax_errors"]:
        findings.append({
            "id": "INS-PY-SYNTAX",
            "priority": "P1",
            "category": "syntax",
            "title": "Python syntax error detected in backend/app",
            "evidence": "; ".join(hygiene["python_syntax_errors"]),
            "files": ["backend/app/"],
            "fix_hint": "Fix the syntax error reported by py_compile and re-run pytest.",
        })
    if hygiene["route_prefix_mismatches"]:
        findings.append({
            "id": "INS-ROUTE-MISMATCH",
            "priority": "P1",
            "category": "api_contract",
            "title": "Frontend references legacy/mismatched API prefixes",
            "evidence": ", ".join(hygiene["route_prefix_mismatches"]),
            "files": hygiene["route_prefix_mismatches"][:6],
            "fix_hint": "Align frontend apiRequest paths to active prefixes (/api/v1/records/*, /api/v1/providers/*).",
        })
    if hygiene["nav_i18n_missing_keys"]:
        findings.append({
            "id": "INS-NAV-I18N",
            "priority": "P2",
            "category": "i18n",
            "title": "Navigation items missing EN/HI labels",
            "evidence": ", ".join(hygiene["nav_i18n_missing_keys"]),
            "files": ["frontend/src/services/roleAccess.js"],
            "fix_hint": "Add missing en/hi labels to navigation definitions.",
        })
    total_hex = len(hygiene["hardcoded_hex_css"])
    for leak in hygiene["hardcoded_hex_css"][:2]:
        findings.append({
            "id": f"INS-HEX-{leak['file'].replace('/', '_')}",
            "priority": "P3",
            "category": "design_tokens",
            "title": f"Hardcoded hex colors in {leak['file']} ({leak['count']} hits)",
            "evidence": f"{leak['count']} hex color literals outside token files (total files flagged: {total_hex}).",
            "files": [leak["file"], "frontend/src/healthcare.css"],
            "fix_hint": "Migrate hardcoded hex literals to unified --cv-* Light/Dark design tokens while preserving WCAG AA contrast.",
        })
    total_god = len(hygiene["god_files"])
    for gf in hygiene["god_files"][:3]:
        findings.append({
            "id": f"INS-GODFILE-{Path(gf['file']).stem}",
            "priority": "P3",
            "category": "maintainability",
            "title": f"Oversized module {gf['file']} ({gf['lines']} lines)",
            "evidence": f"{gf['lines']} lines exceeds 1,800-line maintainability threshold (total oversized modules: {total_god}).",
            "files": [gf["file"]],
            "fix_hint": "Plan a bounded incremental extraction of self-contained sub-panels or helpers without changing behavior.",
        })
    bundle = result["frontend_bundle"]
    for ch in bundle.get("oversized_chunks", []):
        findings.append({
            "id": f"INS-BUNDLE-{ch['file']}",
            "priority": "P3",
            "category": "performance",
            "title": f"Oversized JS bundle chunk: {ch['file']} ({ch['gzip_kb']} KB gzip)",
            "evidence": f"Exceeds {cfg_max_kb_note(ch['gzip_kb'])}",
            "files": ["frontend/src/App.jsx", "frontend/vite.config.js"],
            "fix_hint": "Split heavy modules cleanly with React.lazy() + Suspense.",
        })
    ai_data = (result["assistant_health"].get("data") or {})
    if isinstance(ai_data, dict):
        ai_prov = ai_data.get("ai_provider") or {}
        if ai_prov and ai_prov.get("live_reachable") is False:
            findings.append({
                "id": "INS-LLM-UNREACHABLE",
                "priority": "P1",
                "category": "ai_runtime",
                "title": f"Configured LLM provider '{ai_prov.get('provider')}:{ai_prov.get('model')}' unreachable",
                "evidence": f"circuit_breaker_state={ai_prov.get('circuit_breaker_state')}, fallback_ready={ai_prov.get('fallback_ready')}.",
                "files": ["docker-compose.yml", "backend/app/services/llm_provider.py"],
                "fix_hint": "Check Ollama service reachability and configured model tag without modifying live secrets.",
            })
        if int(ai_data.get("rag_documents_count") or 0) == 0:
            findings.append({
                "id": "INS-RAG-EMPTY",
                "priority": "P2",
                "category": "rag",
                "title": "RAG knowledge corpus is empty (0 documents)",
                "evidence": "GET /api/v1/assistant/health reported rag_documents_count=0.",
                "files": ["backend/app/cli.py", "backend/data/knowledge/"],
                "fix_hint": "Run 'python -m app.cli ingest-knowledge' to ingest curated WHO/NIH/MoHFW docs.",
            })
        emb = ai_data.get("embedding_provider") or {}
        if emb.get("provider") == "hash":
            findings.append({
                "id": "INS-EMB-HASH",
                "priority": "P3",
                "category": "ai_rag_quality",
                "title": "RAG embeddings still using offline hash fallback instead of multilingual Ollama embeddings",
                "evidence": f"embedding_provider={emb.get('provider')}, chunks={emb.get('rag_chunks_count')}.",
                "files": [".env.example", "backend/app/services/embedding_provider.py", "backend/app/services/rag_service.py"],
                "fix_hint": "When RAM headroom allows, switch EMBEDDING_PROVIDER=ollama and EMBEDDING_MODEL=embeddinggemma:300m-qat-q4_0 (OLLAMA_MAX_LOADED_MODELS=1) and re-ingest knowledge manifest.",
            })
    return findings


def cfg_max_kb_note(gz_kb: float) -> str:
    return f"chunk gzip size {gz_kb} KB exceeds target budget."


def run_inspector(cfg: MaintainerConfig) -> dict[str, Any]:
    """Run all non-destructive system, schema, bundle, hygiene, safety, and telemetry inspections."""
    cfg.ensure_dirs()
    branches_raw = run_cmd(["git", "branch", "--list", "auto-agent/*"], cwd=cfg.repo_root, timeout=10).stdout
    auto_branches = [b.strip("* ") for b in branches_raw.splitlines() if b.strip()]
    result: dict[str, Any] = {
        "agent": "inspector",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "branch": get_current_branch(cfg.repo_root),
        "working_tree_clean": is_working_tree_clean(cfg.repo_root),
        "paused": is_paused(cfg),
        "auto_agent_branches": auto_branches,
        "memory": read_memory_telemetry(),
        "docker": _inspect_docker(cfg),
        "backend_ready": _check_http(f"{cfg.backend_url}/api/v1/health/ready", accept="application/json", parse_json=True),
        "assistant_health": _check_http(f"{cfg.backend_url}/api/v1/assistant/health", accept="application/json", parse_json=True),
        "frontend_reachable": _check_http(cfg.frontend_url, accept="text/html", parse_json=False),
        "alembic": _inspect_alembic(cfg),
        "frontend_bundle": _inspect_frontend_bundle(cfg),
        "static_hygiene": _inspect_static_hygiene(cfg),
        "safety_invariants": _inspect_safety_invariants(cfg),
    }
    result["findings"] = _inspect_findings(result)
    cfg.inspector_json_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
