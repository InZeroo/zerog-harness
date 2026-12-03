import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

HOOK_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hooks"))
AGY_CMD = 'python /mock/.claude/skills/antigravity/agy_delegar.py "pregunta" f0.txt --cwd {cwd} --modelo hydrogen'


def run_hook(estados_dir, payload, monkey_time_shift=0, keep_temp_excl=False, cuota_cache=None):
    cuota_path = cuota_cache or os.path.join(estados_dir, "_no_cuota.json")
    code = f"""
import json, sys, time
sys.path.insert(0, {HOOK_DIR!r})
import lectura_grande as lg
lg.ESTADOS = {estados_dir!r}
lg.CUOTA_CACHE = {cuota_path!r}
if not {keep_temp_excl}:
    lg.EXCLUIR = tuple(x for x in lg.EXCLUIR if "temp" not in x)
if {monkey_time_shift}:
    _orig = time.time
    time.time = lambda: _orig() + {monkey_time_shift}
lg.main()
"""
    r = subprocess.run(
        [sys.executable, "-c", code],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, f"Hook error rc={r.returncode}: {r.stderr}"
    out = r.stdout.strip()
    return json.loads(out) if out else None


def append_jsonl(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def tool_entry(name, tool_input, tid="t1"):
    return {"message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": name, "input": tool_input}
    ]}}


def state_path(estados_dir, sid, agent_id=""):
    sujeto = f"{sid}|{agent_id}"
    return os.path.join(estados_dir, hashlib.sha1(sujeto.encode()).hexdigest()[:16] + ".json")


def read_state(estados_dir, sid, agent_id=""):
    with open(state_path(estados_dir, sid, agent_id), encoding="utf-8") as f:
        return json.load(f)


def make_files(proj, n, size=120):
    paths = []
    for i in range(n):
        p = os.path.join(proj, f"mod_{i}.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(("x = 1\n" * ((size // 6) + 1))[:size])
        paths.append(p)
    return paths


def main():
    with tempfile.TemporaryDirectory() as d:
        proj = os.path.join(d, "proj")
        estados = os.path.join(d, "estados")
        os.makedirs(proj)
        os.makedirs(estados)
        files = make_files(proj, 20, size=120)

        # (a) Bloqueo > 60 KB
        big = os.path.join(proj, "huge.py")
        with open(big, "w", encoding="utf-8") as f:
            f.write("a" * (70 * 1024))
        resp = run_hook(estados, {
            "session_id": "s_big", "transcript_path": os.path.join(d, "big.jsonl"), "cwd": proj,
            "tool_name": "Read", "tool_input": {"file_path": big},
        })
        assert resp and resp["hookSpecificOutput"]["permissionDecision"] == "deny"

        # (b) 4 reads -> lvl 1, 8 reads -> lvl 2, Edit reinicia ciclo
        sid = "s_cycle_edit"
        tr = os.path.join(d, "cycle_edit.jsonl")
        open(tr, "w", encoding="utf-8").close()
        for i in range(3):
            assert run_hook(estados, {"session_id": sid, "transcript_path": tr, "cwd": proj,
                                      "tool_name": "Read", "tool_input": {"file_path": files[i]}}) is None
            append_jsonl(tr, tool_entry("Read", {"file_path": files[i]}, f"r{i}"))
        r4 = run_hook(estados, {"session_id": sid, "transcript_path": tr, "cwd": proj,
                                "tool_name": "Read", "tool_input": {"file_path": files[3]}})
        assert r4 and "[delegar-lectura]" in r4["hookSpecificOutput"]["additionalContext"]
        append_jsonl(tr, tool_entry("Read", {"file_path": files[3]}, "r3"))
        for i in range(4, 7):
            assert run_hook(estados, {"session_id": sid, "transcript_path": tr, "cwd": proj,
                                      "tool_name": "Read", "tool_input": {"file_path": files[i]}}) is None
            append_jsonl(tr, tool_entry("Read", {"file_path": files[i]}, f"r{i}"))
        r8 = run_hook(estados, {"session_id": sid, "transcript_path": tr, "cwd": proj,
                                "tool_name": "Read", "tool_input": {"file_path": files[7]}})
        assert r8 and "SEGUNDO Y ÚLTIMO AVISO" in r8["hookSpecificOutput"]["additionalContext"]
        append_jsonl(tr, tool_entry("Read", {"file_path": files[7]}, "r7"))

        append_jsonl(tr, tool_entry("Edit", {"file_path": files[0], "old_string": "a", "new_string": "b"}, "e1"))
        for i in range(8, 11):
            assert run_hook(estados, {"session_id": sid, "transcript_path": tr, "cwd": proj,
                                      "tool_name": "Read", "tool_input": {"file_path": files[i]}}) is None
            append_jsonl(tr, tool_entry("Read", {"file_path": files[i]}, f"rp{i}"))
        r_pe = run_hook(estados, {"session_id": sid, "transcript_path": tr, "cwd": proj,
                                  "tool_name": "Read", "tool_input": {"file_path": files[11]}})
        assert r_pe and "[delegar-lectura]" in r_pe["hookSpecificOutput"]["additionalContext"]
        assert "SEGUNDO" not in r_pe["hookSpecificOutput"]["additionalContext"]

        # (c) agy_delegar.py y Skill("antigravity") reinician ciclo
        sid_del = "s_deleg"
        tr_del = os.path.join(d, "deleg.jsonl")
        open(tr_del, "w", encoding="utf-8").close()
        for i in range(4):
            append_jsonl(tr_del, tool_entry("Read", {"file_path": files[i]}, f"d{i}"))
        assert run_hook(estados, {"session_id": sid_del, "transcript_path": tr_del, "cwd": proj,
                                  "tool_name": "Bash", "tool_input": {"command": AGY_CMD.format(cwd=proj)}}) is None
        append_jsonl(tr_del, tool_entry("Bash", {"command": AGY_CMD.format(cwd=proj)}, "agy1"))
        for i in range(4, 7):
            assert run_hook(estados, {"session_id": sid_del, "transcript_path": tr_del, "cwd": proj,
                                      "tool_name": "Read", "tool_input": {"file_path": files[i]}}) is None
            append_jsonl(tr_del, tool_entry("Read", {"file_path": files[i]}, f"d{i}"))
        r_del4 = run_hook(estados, {"session_id": sid_del, "transcript_path": tr_del, "cwd": proj,
                                    "tool_name": "Read", "tool_input": {"file_path": files[7]}})
        assert r_del4 and "[delegar-lectura]" in r_del4["hookSpecificOutput"]["additionalContext"]

        # (d) Compactación real reinicia ciclo; tool_result con texto de continuación NO reinicia
        sid_cmp = "s_compact"
        tr_cmp2 = os.path.join(d, "compact2.jsonl")
        open(tr_cmp2, "w", encoding="utf-8").close()
        for i in range(8):
            append_jsonl(tr_cmp2, tool_entry("Read", {"file_path": files[i]}, f"x{i}"))
        append_jsonl(tr_cmp2, {"type": "system", "subtype": "compact_boundary"})
        for i in range(3):
            assert run_hook(estados, {"session_id": sid_cmp, "transcript_path": tr_cmp2, "cwd": proj,
                                      "tool_name": "Read", "tool_input": {"file_path": files[i]}}) is None
            append_jsonl(tr_cmp2, tool_entry("Read", {"file_path": files[i]}, f"pc{i}"))
        r_cb = run_hook(estados, {"session_id": sid_cmp, "transcript_path": tr_cmp2, "cwd": proj,
                                  "tool_name": "Read", "tool_input": {"file_path": files[3]}})
        assert r_cb and "[delegar-lectura]" in r_cb["hookSpecificOutput"]["additionalContext"]

        append_jsonl(tr_cmp2, {"message": {"role": "user", "content": "This session is being continued from a previous conversation..."}})
        for i in range(3):
            append_jsonl(tr_cmp2, tool_entry("Read", {"file_path": files[i]}, f"sc{i}"))
        append_jsonl(tr_cmp2, {"message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "sc2", "content": 't.startswith("This session is being continued from a previous conversation")'}
        ]}})
        r_cont = run_hook(estados, {"session_id": sid_cmp, "transcript_path": tr_cmp2, "cwd": proj,
                                    "tool_name": "Read", "tool_input": {"file_path": files[3]}})
        assert r_cont and "[delegar-lectura]" in r_cont["hookSpecificOutput"]["additionalContext"]

        # (e) Grep suma a racha y excluye wiki/
        sid_grep = "s_grep"
        tr_grep = os.path.join(d, "grep.jsonl")
        open(tr_grep, "w", encoding="utf-8").close()
        wiki_dir = os.path.join(proj, "wiki")
        os.makedirs(wiki_dir, exist_ok=True)
        for i in range(3):
            append_jsonl(tr_grep, tool_entry("Read", {"file_path": files[i]}, f"g{i}"))
        append_jsonl(tr_grep, tool_entry("Grep", {"pattern": "nota", "path": wiki_dir}, "gr_w"))
        for i in range(2):
            append_jsonl(tr_grep, tool_entry("Grep", {"pattern": f"foo_{i}", "path": proj}, f"gr{i}"))
        r_grep = run_hook(estados, {"session_id": sid_grep, "transcript_path": tr_grep, "cwd": proj,
                                    "tool_name": "Grep", "tool_input": {"pattern": "bar", "path": proj}})
        assert r_grep and "[delegar-lectura]" in r_grep["hookSpecificOutput"]["additionalContext"]
        assert "permissionDecision" not in r_grep["hookSpecificOutput"]

        # (f) [verificar-cambios] tras >=6 edits en >=2 archivos reales
        sid_ver = "s_verif"
        tr_ver = os.path.join(d, "verif.jsonl")
        open(tr_ver, "w", encoding="utf-8").close()
        for k in range(6):
            append_jsonl(tr_ver, tool_entry("Edit", {"file_path": files[0], "old_string": "a", "new_string": "b"}, f"ev1_{k}"))
        assert run_hook(estados, {"session_id": sid_ver, "transcript_path": tr_ver, "cwd": proj,
                                  "tool_name": "Bash", "tool_input": {"command": "git status"}}) is None
        append_jsonl(tr_ver, tool_entry("Edit", {"file_path": files[1], "old_string": "a", "new_string": "b"}, "ev2"))
        r_ver = run_hook(estados, {"session_id": sid_ver, "transcript_path": tr_ver, "cwd": proj,
                                   "tool_name": "Bash", "tool_input": {"command": "git status"}})
        assert r_ver and "[verificar-cambios]" in r_ver["hookSpecificOutput"]["additionalContext"]
        assert "--modo verificar-neon" in r_ver["hookSpecificOutput"]["additionalContext"]

        # (g) PowerShell [IO.File]::ReadAllLines + cuota [cuota-holgura] / [cuota-ahorro]
        sid_ps = "ses_ps_cuota"
        tr_ps = os.path.join(d, "tr_ps.jsonl")
        open(tr_ps, "w", encoding="utf-8").close()
        cuota_holgura = os.path.join(d, "cuota_holgura.json")
        with open(cuota_holgura, "w", encoding="utf-8") as fc:
            json.dump({"modo_cuota": "HOLGURA", "gemini_sem_pct": 85, "gemini_5h_pct": 70, "claude_sem_pct": 96, "ts": time.time()}, fc)
        for k in range(3):
            c_k = f'[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ls=[IO.File]::ReadAllLines("{files[k]}"); $ls[0..10]'
            append_jsonl(tr_ps, tool_entry("PowerShell", {"command": c_k}, f"ps_{k}"))
        c_3 = f'[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ls=[IO.File]::ReadAllLines("{files[3]}"); $ls[0..10]'
        r_ps = run_hook(estados, {"session_id": sid_ps, "transcript_path": tr_ps, "cwd": proj,
                                  "tool_name": "PowerShell", "tool_input": {"command": c_3}},
                        cuota_cache=cuota_holgura)
        assert r_ps and "[cuota-holgura]" in r_ps["hookSpecificOutput"]["additionalContext"]

        cuota_ahorro = os.path.join(d, "cuota_ahorro.json")
        with open(cuota_ahorro, "w", encoding="utf-8") as fc:
            json.dump({"modo_cuota": "AHORRO", "gemini_sem_pct": 14, "gemini_5h_pct": 45, "claude_sem_pct": 96, "ts": time.time()}, fc)
        append_jsonl(tr_ps, tool_entry("PowerShell", {"command": c_3}, "ps_3"))
        for k in range(7):
            c_k2 = f'[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ls=[IO.File]::ReadAllLines("{files[0]}"); $ls[{k}..{k+5}]'
            append_jsonl(tr_ps, tool_entry("PowerShell", {"command": c_k2}, f"ps2_{k}"))
        c_12 = f'[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ls=[IO.File]::ReadAllLines("{files[0]}"); $ls[99..105]'
        r_ps2 = run_hook(estados, {"session_id": sid_ps, "transcript_path": tr_ps, "cwd": proj,
                                   "tool_name": "PowerShell", "tool_input": {"command": c_12}},
                         cuota_cache=cuota_ahorro)
        assert r_ps2 and "[cuota-ahorro]" in r_ps2["hookSpecificOutput"]["additionalContext"]

        # (h) Reset 5h vencido + persistencia verif_edits en compactacion + ventana de gracia .output
        sid_k1 = "ses_k1_reset"
        tr_k1 = os.path.join(d, "tr_k1.jsonl")
        open(tr_k1, "w", encoding="utf-8").close()
        cuota_exp = os.path.join(d, "cuota_exp.json")
        with open(cuota_exp, "w", encoding="utf-8") as fc:
            json.dump({
                "modo_cuota": "AHORRO", "gemini_sem_pct": 72, "gemini_5h_pct": 16,
                "gemini_5h_reset": "2020-01-01T00:00:00Z", "claude_sem_pct": 96, "ts": time.time(),
            }, fc)
        for i in range(3):
            append_jsonl(tr_k1, tool_entry("Read", {"file_path": files[i]}, f"k1_{i}"))
        r_k1 = run_hook(estados, {"session_id": sid_k1, "transcript_path": tr_k1, "cwd": proj,
                                  "tool_name": "Read", "tool_input": {"file_path": files[3]}},
                        cuota_cache=cuota_exp)
        assert r_k1 and "[cuota-holgura]" in r_k1["hookSpecificOutput"]["additionalContext"]
        assert "[cuota-ahorro]" not in r_k1["hookSpecificOutput"]["additionalContext"]

        sid_k2 = "ses_k2_verif_compact"
        tr_k2 = os.path.join(d, "tr_k2.jsonl")
        open(tr_k2, "w", encoding="utf-8").close()
        for k in range(2):
            append_jsonl(tr_k2, tool_entry("Edit", {"file_path": files[0], "old_string": "a", "new_string": "b"}, f"k2e1_{k}"))
        append_jsonl(tr_k2, {"type": "system", "subtype": "compact_boundary"})
        for k in range(4):
            append_jsonl(tr_k2, tool_entry("Edit", {"file_path": files[1], "old_string": "a", "new_string": "b"}, f"k2e2_{k}"))
        r_k2 = run_hook(estados, {"session_id": sid_k2, "transcript_path": tr_k2, "cwd": proj,
                                  "tool_name": "Bash", "tool_input": {"command": "git status"}})
        assert r_k2 and "[verificar-cambios]" in r_k2["hookSpecificOutput"]["additionalContext"]

        sid_k3 = "ses_k3_grace"
        tr_k3 = os.path.join(d, "tr_k3.jsonl")
        open(tr_k3, "w", encoding="utf-8").close()
        task_out = os.path.join(d, "tasks", "b123.output")
        os.makedirs(os.path.dirname(task_out), exist_ok=True)
        with open(task_out, "w", encoding="utf-8") as fo:
            fo.write("ok\n")
        assert run_hook(estados, {"session_id": sid_k3, "transcript_path": tr_k3, "cwd": proj,
                                  "tool_name": "Read", "tool_input": {"file_path": task_out}}) is None
        append_jsonl(tr_k3, tool_entry("Read", {"file_path": task_out}, "k3_out"))
        for i in range(4):
            assert run_hook(estados, {"session_id": sid_k3, "transcript_path": tr_k3, "cwd": proj,
                                      "tool_name": "Read", "tool_input": {"file_path": files[i], "offset": 1, "limit": 20}}) is None
            append_jsonl(tr_k3, tool_entry("Read", {"file_path": files[i], "offset": 1, "limit": 20}, f"k3_r{i}"))
        st_k3 = read_state(estados, sid_k3)
        assert st_k3["racha"] == 0 and len(st_k3["leidos"]) == 0

    print("test_lectura_grande: ALL PASSED!")


if __name__ == "__main__":
    main()
