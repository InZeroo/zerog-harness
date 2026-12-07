import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import install as inst


def main():
    with tempfile.TemporaryDirectory() as d:
        claude_home = Path(d) / ".claude-test"

        # 1. --dry-run does not create directory
        assert inst.main(["--claude-home", str(claude_home), "--dry-run"]) == 0
        assert not claude_home.exists()

        # 2. Pre-populate existing foreign hooks, permissions, and custom config.json
        claude_home.mkdir(parents=True)
        foreign_settings = {
            "permissions": {"allow": ["Bash(git status)"]},
            "hooks": {
                "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "other-hook.sh", "timeout": 5}]}],
                "Stop": [{"hooks": [{"type": "command", "command": "stop-hook.sh", "timeout": 5}]}],
            },
        }
        (claude_home / "settings.json").write_text(json.dumps(foreign_settings), encoding="utf-8")
        custom_cfg = {"modelo_defecto": "custom-test-model", "timeout": 900}
        skill_dir = claude_home / "skills" / "antigravity"
        skill_dir.mkdir(parents=True)
        (skill_dir / "config.json").write_text(json.dumps(custom_cfg), encoding="utf-8")
        (skill_dir / "uso.csv").write_text("fecha,modelo\n", encoding="utf-8")

        # 3. Real install preserves custom config.json & foreign hooks, renders SKILL.md
        assert inst.main(["--claude-home", str(claude_home), "--python", "/usr/bin/python3"]) == 0
        assert json.loads((skill_dir / "config.json").read_text(encoding="utf-8")) == custom_cfg
        rendered_skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        assert "{{AGY_SCRIPT}}" not in rendered_skill
        expected_agy = inst._norm(skill_dir / "agy_delegar.py")
        assert expected_agy in rendered_skill
        assert (claude_home / "hooks" / "lectura_grande.py").is_file()
        assert (claude_home / "hooks" / "subagentes_antigravity.py").is_file()
        assert (claude_home / "hooks" / "rescate_compactacion.py").is_file()
        assert (skill_dir / "agy_parche.py").is_file()
        assert len(list((skill_dir / "esquemas").glob("*.json"))) == 14

        s_after = json.loads((claude_home / "settings.json").read_text(encoding="utf-8"))
        assert "Bash(git status)" in s_after["permissions"]["allow"]
        assert f"Bash(python {expected_agy} *)" in s_after["permissions"]["allow"]
        assert len(s_after["hooks"]["PreToolUse"]) == 3
        assert len(s_after["hooks"]["SessionStart"]) == 1
        assert len(s_after["hooks"]["Stop"]) == 1

        # 4. Idempotency: second install does not duplicate hooks or permissions
        assert inst.main(["--claude-home", str(claude_home), "--python", "/usr/bin/python3"]) == 0
        s_twice = json.loads((claude_home / "settings.json").read_text(encoding="utf-8"))
        assert s_twice == s_after, "Second install should be completely idempotent"

        # 5. Clean uninstall leaves foreign settings and uso.csv intact
        assert inst.main(["--claude-home", str(claude_home), "--uninstall"]) == 0
        s_uninst = json.loads((claude_home / "settings.json").read_text(encoding="utf-8"))
        assert s_uninst["permissions"]["allow"] == ["Bash(git status)"]
        assert len(s_uninst["hooks"]["PreToolUse"]) == 1
        assert s_uninst["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "other-hook.sh"
        assert s_uninst["hooks"]["SessionStart"] == []
        assert not (claude_home / "hooks" / "lectura_grande.py").exists()
        assert not (claude_home / "hooks" / "subagentes_antigravity.py").exists()
        assert not (skill_dir / "agy_delegar.py").exists()
        assert (skill_dir / "uso.csv").exists(), "User telemetry must be preserved on uninstall"
        assert (skill_dir / "config.json").exists(), "User config.json preserved unless --force-config"

    print("test_install: ALL PASSED!")


if __name__ == "__main__":
    main()
