from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.carevoice_maintainer.config import MaintainerConfig, run_cmd
from agents.carevoice_maintainer.constitution import assert_not_paused, check_ram_headroom, redact_secrets


def _build_pytest_env(cfg: MaintainerConfig) -> dict[str, str]:
    # Never read .env or .qa-test-credentials.env from agent code; rely solely on inherited env + PYTHONPATH.
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{cfg.repo_root}:{cfg.repo_root / 'backend'}"
    return env


def _parse_pytest_counts(combined: str) -> tuple[int, int, int, int]:
    """Parse (passed, failed, skipped, warnings) strictly from pytest's final summary line."""
    summary_line = ""
    for line in reversed((combined or "").splitlines()):
        stripped = line.strip()
        if stripped and re.search(r"\b(?:passed|failed|error|errors|skipped|no tests ran)\b", stripped) and (" in " in stripped or stripped.startswith("no tests ran")):
            summary_line = stripped
            break
    if not summary_line:
        return 0, 0, 0, 0
    m_pass = re.search(r"\b(\d+)\s+passed\b", summary_line)
    m_fail = re.search(r"\b(\d+)\s+failed\b", summary_line)
    m_err = re.search(r"\b(\d+)\s+errors?\b", summary_line)
    m_skip = re.search(r"\b(\d+)\s+skipped\b", summary_line)
    m_warn = re.search(r"\b(\d+)\s+warnings?\b", summary_line)
    passed = int(m_pass.group(1)) if m_pass else 0
    failed = (int(m_fail.group(1)) if m_fail else 0) + (int(m_err.group(1)) if m_err else 0)
    skipped = int(m_skip.group(1)) if m_skip else 0
    warnings = int(m_warn.group(1)) if m_warn else 0
    return passed, failed, skipped, warnings


def _run_pytest(cfg: MaintainerConfig, *, subset: list[str] | None = None) -> dict[str, Any]:
    assert_not_paused(cfg)
    ram = check_ram_headroom(cfg, label="pytest")
    if not ram.ok:
        return {"ok": False, "skipped_due_to_ram": True, "reason": ram.reason, "passed": 0, "failed": 0}
    targets = subset or []
    cmd = [cfg.python_bin, "-m", "pytest", "-q", *targets]
    res = run_cmd(cmd, cwd=cfg.repo_root, env=_build_pytest_env(cfg), timeout=240)
    combined = redact_secrets((res.stdout + "\n" + res.stderr).strip())
    (cfg.raw_logs_dir / "pytest_latest.log").write_text(combined, encoding="utf-8")

    passed, failed, skipped, warnings = _parse_pytest_counts(combined)
    if res.returncode != 0 and failed == 0:
        failed = 1

    # Map real repo test files covering clinical safety, RBAC, PDF metadata, billing, AI, and navigators.
    def _any_exists(*rel_paths: str) -> bool:
        return any((cfg.repo_root / p).exists() for p in rel_paths)

    suite_tags = {
        "clinical_safety": _any_exists(
            "backend/tests/ai/test_triage_clinical_safety.py",
            "backend/tests/ai/test_adversarial_and_safety_guardrails.py",
            "backend/tests/test_triage.py",
            "backend/tests/test_rag_and_provider_safety.py",
        ),
        "rbac_isolation": _any_exists(
            "backend/tests/test_rbac_authentication.py",
            "backend/tests/test_security_hardening_and_rbac.py",
            "backend/tests/test_account_boundaries.py",
            "backend/tests/test_patient_notifications_and_isolation.py",
        ),
        "pdf_metadata": _any_exists(
            "backend/tests/ai/test_patient_records_and_clinical_workflow.py",
        ),
        "billing_razorpay": _any_exists(
            "backend/tests/test_billing_flow.py",
            "backend/tests/test_razorpay_test_mode.py",
            "backend/tests/test_razorpay_webhooks.py",
        ),
        "full_site_ai": _any_exists("backend/tests/test_full_site_ai_integration.py"),
        "specialty_navigators": _any_exists("backend/tests/test_specialty_navigators.py"),
        "maintainer_guardrails": _any_exists("agents/carevoice_maintainer/tests/test_maintainer_agents.py"),
    }

    return {
        "ok": res.returncode == 0,
        "exit_code": res.returncode,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "warnings": warnings,
        "suite_tags": suite_tags,
        "summary_tail": "\n".join(combined.splitlines()[-8:]),
    }


def _run_frontend_tests(cfg: MaintainerConfig) -> dict[str, Any]:
    assert_not_paused(cfg)
    res = run_cmd(["npm", "--prefix", "frontend", "test"], cwd=cfg.repo_root, timeout=120)
    combined = redact_secrets((res.stdout + "\n" + res.stderr).strip())
    (cfg.raw_logs_dir / "npm_test_latest.log").write_text(combined, encoding="utf-8")
    m_pass = re.search(r"pass\s+(\d+)", combined)
    m_fail = re.search(r"fail\s+(\d+)", combined)
    return {
        "ok": res.returncode == 0,
        "exit_code": res.returncode,
        "passed": int(m_pass.group(1)) if m_pass else 0,
        "failed": int(m_fail.group(1)) if m_fail else (0 if res.returncode == 0 else 1),
        "summary_tail": "\n".join(combined.splitlines()[-8:]),
    }


def _run_frontend_build(cfg: MaintainerConfig) -> dict[str, Any]:
    assert_not_paused(cfg)
    ram = check_ram_headroom(cfg, label="vite_build")
    if not ram.ok:
        return {"ok": False, "skipped_due_to_ram": True, "reason": ram.reason}
    res = run_cmd(["npm", "--prefix", "frontend", "run", "build"], cwd=cfg.repo_root, timeout=180)
    combined = redact_secrets((res.stdout + "\n" + res.stderr).strip())
    (cfg.raw_logs_dir / "npm_build_latest.log").write_text(combined, encoding="utf-8")
    return {
        "ok": res.returncode == 0,
        "exit_code": res.returncode,
        "summary_tail": "\n".join(combined.splitlines()[-10:]),
    }


def _run_playwright_audit(cfg: MaintainerConfig) -> dict[str, Any]:
    assert_not_paused(cfg)
    if not cfg.playwright_audit_script.exists():
        return {"ok": True, "skipped": True, "reason": f"Script not found: {cfg.playwright_audit_script}"}
    ram = check_ram_headroom(cfg, label="playwright_audit")
    if not ram.ok:
        return {"ok": False, "skipped_due_to_ram": True, "reason": ram.reason}
    env = dict(os.environ)
    env["AUDIT_PHASE"] = "maintainer"
    res = run_cmd(["node", str(cfg.playwright_audit_script)], cwd=cfg.repo_root, env=env, timeout=240)
    combined = redact_secrets((res.stdout + "\n" + res.stderr).strip())
    (cfg.raw_logs_dir / "playwright_latest.log").write_text(combined, encoding="utf-8")
    parsed = None
    try:
        start = res.stdout.find("{")
        if start >= 0:
            parsed = json.loads(res.stdout[start:])
    except json.JSONDecodeError:
        parsed = None
    issues_count = int(parsed.get("screensWithIssues", 0)) if isinstance(parsed, dict) else (0 if res.returncode == 0 else 1)
    console_errs = len(parsed.get("consoleErrors") or []) if isinstance(parsed, dict) else 0
    bad_apis = len(parsed.get("badApis") or []) if isinstance(parsed, dict) else 0
    ok = res.returncode == 0 and issues_count == 0 and console_errs == 0 and bad_apis == 0
    return {
        "ok": ok,
        "skipped": False,
        "exit_code": res.returncode,
        "screens_checked": int(parsed.get("screensChecked", 0)) if isinstance(parsed, dict) else 0,
        "screens_with_issues": issues_count,
        "console_errors": console_errs,
        "bad_apis": bad_apis,
        "issues": (parsed.get("issues") or [])[:10] if isinstance(parsed, dict) else [],
        "console_error_samples": [redact_secrets(str(e)[:220]) for e in (parsed.get("consoleErrors") or [])[:3]] if isinstance(parsed, dict) else [],
        "page_error_samples": [redact_secrets(str(e)[:220]) for e in (parsed.get("pageErrors") or [])[:3]] if isinstance(parsed, dict) else [],
        "summary_tail": "\n".join(combined.splitlines()[-8:]),
    }


def _run_ai_smoke_eval(cfg: MaintainerConfig) -> dict[str, Any]:
    eval_script = cfg.repo_root / "backend" / "scripts" / "evaluate_models.py"
    if not eval_script.exists():
        return {"ok": True, "skipped": True, "reason": "evaluate_models.py not found"}
    ram = check_ram_headroom(cfg, label="ai_smoke_eval")
    if not ram.ok:
        return {"ok": True, "skipped": True, "reason": ram.reason}
    res = run_cmd(
        [
            cfg.python_bin,
            str(eval_script),
            "--run",
            "--base-url",
            cfg.ai_base_url,
            "--model",
            cfg.ai_model,
            "--num-gpu",
            "0",
            "--num-ctx",
            "2048",
            "--timeout",
            "90",
        ],
        cwd=cfg.repo_root,
        timeout=240,
    )
    combined = redact_secrets((res.stdout + "\n" + res.stderr).strip())
    (cfg.raw_logs_dir / "ai_eval_latest.log").write_text(combined, encoding="utf-8")
    summary_line = next((ln for ln in reversed(combined.splitlines()) if ln.startswith("SUMMARY")), "")
    return {
        "ok": res.returncode == 0,
        "skipped": False,
        "exit_code": res.returncode,
        "summary": summary_line or combined[-200:],
    }


def _build_findings(qa: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    pt = qa.get("pytest") or {}
    if pt and not pt.get("ok"):
        priority = "P0" if re.search(r"safety|rbac|emergency|tenant|secret|consent|pdf_metadata", pt.get("summary_tail", ""), re.I) else "P1"
        findings.append({
            "id": "QA-PYTEST-FAIL",
            "priority": priority,
            "category": "backend_tests",
            "title": f"Backend pytest failed ({pt.get('failed', 1)} failure(s))",
            "evidence": pt.get("summary_tail", "")[:400],
            "files": ["backend/app/", "backend/tests/"],
            "fix_hint": "Inspect agents/carevoice_maintainer/reports/raw_logs/pytest_latest.log, fix the root cause without weakening safety/RBAC assertions, and re-run pytest -q.",
        })
    ft = qa.get("frontend_tests") or {}
    if ft and not ft.get("ok"):
        findings.append({
            "id": "QA-NPM-TEST-FAIL",
            "priority": "P1",
            "category": "frontend_tests",
            "title": f"Frontend unit tests failed ({ft.get('failed', 1)} failure(s))",
            "evidence": ft.get("summary_tail", "")[:400],
            "files": ["frontend/src/", "frontend/tests/"],
            "fix_hint": "Inspect agents/carevoice_maintainer/reports/raw_logs/npm_test_latest.log and fix failing frontend unit tests.",
        })
    fb = qa.get("frontend_build") or {}
    if fb and not fb.get("ok"):
        findings.append({
            "id": "QA-BUILD-FAIL",
            "priority": "P1",
            "category": "build",
            "title": "Frontend Vite production build failed",
            "evidence": fb.get("summary_tail", fb.get("reason", ""))[:400],
            "files": ["frontend/src/", "frontend/vite.config.js"],
            "fix_hint": "Fix the build error in npm_build_latest.log and verify zero errors from npm --prefix frontend run build.",
        })
    pw = qa.get("playwright") or {}
    if pw and not pw.get("skipped") and not pw.get("ok"):
        findings.append({
            "id": "QA-PLAYWRIGHT-FAIL",
            "priority": "P2",
            "category": "ui_responsive",
            "title": f"Playwright UI audit reported {pw.get('screens_with_issues', 0)} screen issue(s), {pw.get('console_errors', 0)} console err(s), {pw.get('bad_apis', 0)} bad API(s)",
            "evidence": json.dumps({
                "issues": pw.get("issues") or [],
                "console_errors": pw.get("console_error_samples") or [],
                "page_errors": pw.get("page_error_samples") or [],
            })[:600],
            "files": ["frontend/src/portal.css", "frontend/src/healthcare.css", "frontend/src/components/"],
            "fix_hint": "Fix the reported overflow, overlap, modal geometry, or console error cleanly using unified --cv-* tokens.",
        })
    ai = qa.get("ai_smoke") or {}
    if ai and not ai.get("skipped") and not ai.get("ok"):
        findings.append({
            "id": "QA-AI-SMOKE-FAIL",
            "priority": "P2",
            "category": "ai_quality",
            "title": "Local AI smoke benchmark failed",
            "evidence": str(ai.get("summary", ""))[:300],
            "files": ["backend/app/services/llm_provider.py", "backend/scripts/evaluate_models.py"],
            "fix_hint": "Check host Ollama reachability, JSON schema formatting, and Stage-0 emergency preemption.",
        })
    return findings


def run_qa_verifier(
    cfg: MaintainerConfig,
    *,
    run_playwright: bool = True,
    run_ai_smoke: bool = False,
    pytest_subset: list[str] | None = None,
) -> dict[str, Any]:
    """Run full-stack QA sequentially with RAM checks and write qa_latest.json."""
    cfg.ensure_dirs()
    result: dict[str, Any] = {
        "agent": "qa_verifier",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "pytest": _run_pytest(cfg, subset=pytest_subset),
        "frontend_tests": _run_frontend_tests(cfg),
        "frontend_build": _run_frontend_build(cfg),
        "playwright": _run_playwright_audit(cfg) if run_playwright else {"ok": True, "skipped": True, "reason": "skipped_by_flag"},
        "ai_smoke": _run_ai_smoke_eval(cfg) if run_ai_smoke else {"ok": True, "skipped": True, "reason": "skipped_by_flag"},
    }
    result["findings"] = _build_findings(result)
    result["all_passed"] = all(
        (result[k] or {}).get("ok", True)
        for k in ("pytest", "frontend_tests", "frontend_build", "playwright", "ai_smoke")
    )
    cfg.qa_json_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
