"""CareVoice Health Autonomous Maintainer & Optimizer Agent Suite.

Bounded, safety-first, stdlib-first multi-agent system:
  1. InspectorAgent       - Runtime, DB, bundle, static hygiene, i18n, RAM/GPU telemetry
  2. QAVerifierAgent      - pytest, npm test, Vite build, Playwright audit, AI smoke check
  3. PromptArchitectAgent - Deduplicates & ranks P0>P1>P2>P3, writes queue/ & NEXT_PROMPT.md
  4. BuilderAgent         - Isolated auto-agent/... branch, bounded verified patches
  5. GatekeeperAgent      - Secret/blast-radius/regression gate, commit or auto-rollback
"""

__version__ = "1.0.0"
