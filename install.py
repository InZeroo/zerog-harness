#!/usr/bin/env python3
"""Installer / uninstaller for zerog-harness.

Installs the read-only Antigravity delegation skill (`agy_delegar.py`, schemas, auditor,
configurator GUI), Claude Code PreToolUse/SessionStart hooks, and idempotent `settings.json`
allow/hook entries into `--claude-home` (default `~/.claude`). Standard library only.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL_SRC = ROOT / "skill"
HOOKS_SRC = ROOT / "hooks"
TEMPLATES_DIR = ROOT / "templates"

STATIC_SKILL_FILES = ("agy_delegar.py", "agy_parche.py", "auditar_modelos.py", "configurador.pyw", "icono.ico")
HOOK_FILES = ("lectura_grande.py", "rescate_compactacion.py", "subagentes_antigravity.py")
USER_DATA_FILES = ("uso.csv", "auditoria.csv", "cuota_cache.json")


def _norm(path: Path | str) -> str:
    return os.path.abspath(str(path)).replace("\\", "/")


def _python_cmd(py_arg: str) -> str:
    if ("/" not in py_arg and "\\" not in py_arg) or (os.name == "nt" and py_arg.startswith("/")):
        return py_arg
    return _norm(py_arg)


def _render_template(text: str, agy_script: str) -> str:
    return text.replace("{{AGY_SCRIPT}}", agy_script)


def _load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _merge_permissions(settings: dict, rules: list[str]) -> bool:
    perms = settings.setdefault("permissions", {})
    allow = perms.setdefault("allow", [])
    changed = False
    for rule in rules:
        if rule not in allow:
            allow.append(rule)
            changed = True
    return changed


def _upsert_hook(settings: dict, event: str, matcher: str, command: str,
                 marker: str, timeout: int, status_msg: str = "") -> bool:
    hooks = settings.setdefault("hooks", {})
    groups = hooks.setdefault(event, [])
    target_hook = {"type": "command", "command": command, "timeout": timeout}
    if status_msg:
        target_hook["statusMessage"] = status_msg

    for grp in groups:
        if not isinstance(grp, dict):
            continue
        inner = grp.get("hooks") or []
        for idx, hk in enumerate(inner):
            if isinstance(hk, dict) and marker in (hk.get("command") or ""):
                changed = (grp.get("matcher") != matcher) or (hk != target_hook)
                grp["matcher"] = matcher
                inner[idx] = target_hook
                return changed

    groups.append({"matcher": matcher, "hooks": [target_hook]})
    return True


def _remove_permissions(settings: dict, agy_script: str) -> bool:
    perms = settings.get("permissions")
    if not isinstance(perms, dict) or not isinstance(perms.get("allow"), list):
        return False
    orig = perms["allow"]
    kept = [r for r in orig if agy_script not in r and "agy_delegar.py *" not in r]
    if len(kept) == len(orig):
        return False
    perms["allow"] = kept
    return True


def _remove_hook_marker(settings: dict, event: str, marker: str) -> bool:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict) or not isinstance(hooks.get(event), list):
        return False
    changed = False
    new_groups = []
    for grp in hooks[event]:
        if not isinstance(grp, dict) or not isinstance(grp.get("hooks"), list):
            new_groups.append(grp)
            continue
        kept = [hk for hk in grp["hooks"]
                if not (isinstance(hk, dict) and marker in (hk.get("command") or ""))]
        if len(kept) != len(grp["hooks"]):
            changed = True
        if kept:
            grp_copy = dict(grp)
            grp_copy["hooks"] = kept
            new_groups.append(grp_copy)
    if changed:
        hooks[event] = new_groups
    return changed


def _ensure_agents_link(skill_dest: Path, agents_skill: Path, dry_run: bool) -> str:
    if agents_skill.exists() or agents_skill.is_symlink():
        try:
            if os.path.realpath(agents_skill) == os.path.realpath(skill_dest):
                return f"unchanged link: {agents_skill} -> {skill_dest}"
        except OSError:
            pass
        return f"skipped (already exists and differs): {agents_skill}"
    if dry_run:
        return f"[dry-run] link {agents_skill} -> {skill_dest}"
    agents_skill.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(agents_skill), str(skill_dest)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return f"warning: failed to create junction ({r.stderr.strip() or r.stdout.strip()})"
    else:
        os.symlink(str(skill_dest), str(agents_skill), target_is_directory=True)
    return f"linked: {agents_skill} -> {skill_dest}"


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def install(args: argparse.Namespace) -> int:
    claude_home = Path(os.path.expanduser(args.claude_home))
    skill_dest = claude_home / "skills" / "antigravity"
    esquemas_dest = skill_dest / "esquemas"
    hooks_dest = claude_home / "hooks"
    settings_path = claude_home / "settings.json"

    agy_script = _norm(skill_dest / "agy_delegar.py")
    py_cmd = _python_cmd(args.python)
    lectura_path = _norm(hooks_dest / "lectura_grande.py")
    subagentes_path = _norm(hooks_dest / "subagentes_antigravity.py")
    rescate_path = _norm(hooks_dest / "rescate_compactacion.py")

    if not args.dry_run:
        skill_dest.mkdir(parents=True, exist_ok=True)
        esquemas_dest.mkdir(parents=True, exist_ok=True)
        for fn in STATIC_SKILL_FILES:
            shutil.copy2(SKILL_SRC / fn, skill_dest / fn)
        cfg_dest = skill_dest / "config.json"
        if args.force_config or not cfg_dest.exists():
            shutil.copy2(SKILL_SRC / "config.json", cfg_dest)
            cfg_msg = "copied config.json"
        else:
            cfg_msg = "preserved existing config.json"
        for esq in sorted((SKILL_SRC / "esquemas").glob("*.json")):
            shutil.copy2(esq, esquemas_dest / esq.name)
        skill_md = _render_template((SKILL_SRC / "SKILL.md").read_text(encoding="utf-8"), agy_script)
        (skill_dest / "SKILL.md").write_text(skill_md, encoding="utf-8")

        if not args.no_hooks:
            hooks_dest.mkdir(parents=True, exist_ok=True)
            for fn in HOOK_FILES:
                shutil.copy2(HOOKS_SRC / fn, hooks_dest / fn)
    else:
        cfg_msg = "would write/preserve config.json"

    print(f"[zerog-harness] skill -> {skill_dest} ({cfg_msg})")
    if not args.no_hooks:
        print(f"[zerog-harness] hooks -> {hooks_dest}")

    if not (args.no_hooks and args.no_permissions):
        settings = _load_settings(settings_path)
        changed = False
        if not args.no_permissions:
            rules = [f"Bash(python {agy_script} *)"]
            if os.name == "nt":
                rules.append(f"PowerShell(python {agy_script} *)")
            if _merge_permissions(settings, rules):
                changed = True
        if not args.no_hooks:
            c1 = _upsert_hook(settings, "PreToolUse", "Read|Grep|Bash|PowerShell",
                              f"{py_cmd} {lectura_path}", "lectura_grande.py", 10)
            c2 = _upsert_hook(settings, "PreToolUse", "Agent|Task",
                              f"{py_cmd} {subagentes_path}", "subagentes_antigravity.py", 10)
            c3 = _upsert_hook(settings, "SessionStart", "compact",
                              f"{py_cmd} {rescate_path}", "rescate_compactacion.py", 30,
                              "Restoring literal context and background Antigravity tasks...")
            changed = changed or c1 or c2 or c3

        if changed:
            if args.dry_run:
                print(f"[dry-run] would update {settings_path}")
            else:
                claude_home.mkdir(parents=True, exist_ok=True)
                if settings_path.exists():
                    shutil.copy2(settings_path, settings_path.with_name("settings.json.bak-zerog"))
                _write_json_atomic(settings_path, settings)
                print(f"[zerog-harness] updated {settings_path}")
        else:
            print(f"[zerog-harness] {settings_path} already up to date")

    if args.link_agents:
        agents_skill = Path(os.path.expanduser("~/.agents")) / "skills" / "antigravity"
        print(f"[zerog-harness] { _ensure_agents_link(skill_dest, agents_skill, args.dry_run) }")

    print("\nNext steps:")
    print(f"  1. Append `templates/CLAUDE.snippet.md` (or `.es.md`) to {claude_home / 'CLAUDE.md'}")
    print(f"     Hint: python {Path(__file__).name} --print-snippet en")
    print(f"  2. Verify agy & session: {py_cmd} {agy_script} --estado")
    return 0


def uninstall(args: argparse.Namespace) -> int:
    claude_home = Path(os.path.expanduser(args.claude_home))
    skill_dest = claude_home / "skills" / "antigravity"
    hooks_dest = claude_home / "hooks"
    settings_path = claude_home / "settings.json"
    agy_script = _norm(skill_dest / "agy_delegar.py")

    if settings_path.exists():
        settings = _load_settings(settings_path)
        changed = False
        if not args.no_permissions:
            changed = _remove_permissions(settings, agy_script) or changed
        if not args.no_hooks:
            changed = _remove_hook_marker(settings, "PreToolUse", "lectura_grande.py") or changed
            changed = _remove_hook_marker(settings, "PreToolUse", "subagentes_antigravity.py") or changed
            changed = _remove_hook_marker(settings, "SessionStart", "rescate_compactacion.py") or changed
        if changed:
            if args.dry_run:
                print(f"[dry-run] would clean {settings_path}")
            else:
                shutil.copy2(settings_path, settings_path.with_name("settings.json.bak-zerog"))
                _write_json_atomic(settings_path, settings)
                print(f"[zerog-harness] cleaned {settings_path}")

    removed = []
    targets = [skill_dest / fn for fn in (*STATIC_SKILL_FILES, "SKILL.md")]
    if args.force_config:
        targets.append(skill_dest / "config.json")
    for esq in (skill_dest / "esquemas").glob("*.json") if (skill_dest / "esquemas").is_dir() else []:
        targets.append(esq)
    if not args.no_hooks:
        targets.extend(hooks_dest / fn for fn in HOOK_FILES)

    for fp in targets:
        if fp.exists():
            if not args.dry_run:
                fp.unlink()
            removed.append(str(fp))

    if not args.dry_run:
        for d in (skill_dest / "esquemas", skill_dest):
            if d.is_dir():
                try:
                    d.rmdir()
                except OSError:
                    pass

    print(f"[zerog-harness] removed {len(removed)} installed files")
    kept = [str(skill_dest / fn) for fn in USER_DATA_FILES if (skill_dest / fn).exists()]
    if kept:
        print("[zerog-harness] preserved user telemetry/history:", ", ".join(kept))
    return 0


def print_snippet(lang: str, claude_home: str) -> int:
    name = "CLAUDE.snippet.es.md" if lang == "es" else "CLAUDE.snippet.md"
    agy_script = _norm(Path(os.path.expanduser(claude_home)) / "skills" / "antigravity" / "agy_delegar.py")
    text = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(_render_template(text, agy_script))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install or uninstall zerog-harness.")
    ap.add_argument("--claude-home", default=os.path.join("~", ".claude"),
                    help="Target Claude Code config directory (default: ~/.claude)")
    ap.add_argument("--python", default=sys.executable,
                    help="Python executable written into settings.json hooks (default: current interpreter)")
    ap.add_argument("--no-hooks", action="store_true", help="Skip installing/unregistering hooks")
    ap.add_argument("--no-permissions", action="store_true", help="Skip editing permissions.allow in settings.json")
    ap.add_argument("--link-agents", action="store_true",
                    help="Link ~/.agents/skills/antigravity -> <claude-home>/skills/antigravity for Gemini CLI/Codex")
    ap.add_argument("--force-config", action="store_true",
                    help="Overwrite existing config.json on install, or delete it on --uninstall")
    ap.add_argument("--dry-run", action="store_true", help="Show planned actions without writing files")
    ap.add_argument("--uninstall", action="store_true", help="Remove zerog-harness files and settings entries")
    ap.add_argument("--print-snippet", nargs="?", const="en", choices=["en", "es"], default=None,
                    help="Print ready-to-paste CLAUDE.md snippet (en or es) and exit")
    args = ap.parse_args(argv)

    if args.print_snippet:
        return print_snippet(args.print_snippet, args.claude_home)
    if args.uninstall:
        return uninstall(args)
    return install(args)


if __name__ == "__main__":
    sys.exit(main())
