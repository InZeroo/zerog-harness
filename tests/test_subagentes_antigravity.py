#!/usr/bin/env python3
"""Tests for hooks/subagentes_antigravity.py (PreToolUse Agent|Task hook)."""
import io
import json
import os
import sys
import tempfile

HOOKS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hooks"))
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import subagentes_antigravity as sa


def _run_hook(payload, tmp_dir):
    orig_reg = sa.REGISTRO
    orig_off = sa.APAGADO
    orig_stdin = sys.stdin
    orig_stdout = sys.stdout

    class _Stdin:
        def __init__(self, b):
            self.buffer = io.BytesIO(b)

    buf_out = io.StringIO()
    try:
        from pathlib import Path
        sa.REGISTRO = Path(tmp_dir) / "subagentes_antigravity.log"
        sa.APAGADO = Path(tmp_dir) / "subagentes_antigravity.off"
        sys.stdin = _Stdin(json.dumps(payload).encode("utf-8"))
        sys.stdout = buf_out
        sa.main()
        raw = buf_out.getvalue().strip()
        return json.loads(raw) if raw else None, sa.REGISTRO.read_text(encoding="utf-8") if sa.REGISTRO.exists() else ""
    finally:
        sa.REGISTRO = orig_reg
        sa.APAGADO = orig_off
        sys.stdin = orig_stdin
        sys.stdout = orig_stdout


def main():
    with tempfile.TemporaryDirectory() as d:
        # 1. Explore -> denied with --modo mapa guidance
        out, log = _run_hook({
            "tool_name": "Agent",
            "session_id": "s1",
            "cwd": d,
            "tool_input": {"subagent_type": "Explore", "description": "Map auth flow", "prompt": "Find auth"},
        }, d)
        assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert "--modo mapa" in reason and "agy_delegar.py" in reason
        assert '"decision": "bloqueado"' in log

        # 2. Plan -> denied with --modo plan + revision-plan
        out_p, _ = _run_hook({
            "tool_name": "Task",
            "session_id": "s1",
            "cwd": d,
            "tool_input": {"subagent_type": "Plan", "description": "Design module", "run_in_background": True},
        }, d)
        assert out_p and "--modo plan" in out_p["hookSpecificOutput"]["permissionDecisionReason"]
        assert "run_in_background: true" in out_p["hookSpecificOutput"]["permissionDecisionReason"]

        # 3. web-fetch -> allowed silently
        out_w, log_w = _run_hook({
            "tool_name": "Agent",
            "session_id": "s1",
            "cwd": d,
            "tool_input": {"subagent_type": "web-fetch", "description": "Fetch docs"},
        }, d)
        assert out_w is None and '"decision": "permitido"' in log_w

        # 4. .off switch disables hook cleanly
        from pathlib import Path
        off_file = Path(d) / "subagentes_antigravity.off"
        off_file.write_text("off", encoding="utf-8")
        out_off, _ = _run_hook({
            "tool_name": "Agent",
            "session_id": "s1",
            "cwd": d,
            "tool_input": {"subagent_type": "Explore", "description": "Skip"},
        }, d)
        assert out_off is None

    print("test_subagentes_antigravity: ALL PASSED!")


if __name__ == "__main__":
    main()
