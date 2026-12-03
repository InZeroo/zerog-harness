import json
import os
import subprocess
import sys
import tempfile

HOOK_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hooks"))


def run_rescate(tr_path, carpeta_out, cuota_path, sid):
    code = f"""
import sys
sys.path.insert(0, {HOOK_DIR!r})
import rescate_compactacion as rc
rc.CARPETA = {carpeta_out!r}
rc.CUOTA_CACHE = {cuota_path!r}
rc.main()
"""
    inp = json.dumps({"source": "compact", "transcript_path": tr_path, "session_id": sid})
    r = subprocess.run([sys.executable, "-c", code], input=inp, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, f"rescate stderr: {r.stderr}"
    return r.stdout


def main():
    with tempfile.TemporaryDirectory() as d:
        tr = os.path.join(d, "test.jsonl")
        eventos = [
            {"message": {"role": "user", "content": "This session is being continued from a previous conversation that ran out of context. Summary..."}},
            {"message": {"role": "user", "content": "Arregla el bug en audio_mix.cpp y compila en release"}},
            {"message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "C:/proj/audio_mix.cpp", "offset": 10, "limit": 50}},
                {"type": "tool_use", "id": "t2", "name": "Edit", "input": {"file_path": "C:/proj/edit.cpp"}},
                {"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "cmake --build build"}},
            ]}},
            {"message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t3", "is_error": True, "content": "Exit code 2\nerror C2065: undeclared identifier"}
            ]}},
        ]
        with open(tr, "w", encoding="utf-8") as f:
            for e in eventos:
                f.write(json.dumps(e) + "\n")

        cuota_tmp = os.path.join(d, "cuota_cache.json")
        with open(cuota_tmp, "w", encoding="utf-8") as fc:
            json.dump({
                "gemini_sem_pct": 85, "gemini_5h_pct": 70, "claude_sem_pct": 96,
                "modo_cuota": "HOLGURA", "ts": 9999999999.0,
            }, fc)

        out = run_rescate(tr, d, cuota_tmp, "test123456")
        assert "C:/proj/edit.cpp (1 edición)" in out
        assert "C:/proj/audio_mix.cpp (L10..L60)" in out
        assert "Bash: Exit code 2 | error C2065: undeclared identifier" in out
        assert "Arregla el bug en audio_mix.cpp" in out
        assert "This session is being continued" not in out
        assert "## Delegación Antigravity (5 escalones + bolsa Claude/GPT, agy_delegar.py)" in out
        assert "modo `HOLGURA`" in out and "Gemini `85%` sem" in out
        assert "Carbon→Argon→Neon→Hydrogen→Flash→Sonnet" in out

        # Tareas background Antigravity (lookback previo + en curso) + invalidacion 5h vencida
        tr2 = os.path.join(d, "test_bg.jsonl")
        out_done = os.path.join(d, "b111done.output")
        with open(out_done, "w", encoding="utf-8") as fo:
            fo.write('{"veredicto":"limpio"}\n[antigravity] gemini-4-neon-high · 85000 tokens en Antigravity (entrada 80000, salida 5000, caché 0) · 200.0 s · conversación cbg\n[exited with code 0]\n')
        out_run = os.path.join(d, "b222run.output")
        open(out_run, "w", encoding="utf-8").close()

        ev2 = [
            {"message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "tu_prev", "name": "Bash", "input": {"command": 'python /mock/skills/antigravity/agy_delegar.py "Revisa asr.cpp" --modo verificar-neon', "run_in_background": True}},
            ]}},
            {"message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tu_prev", "content": f"Command running in background with ID: b111done. Output is being written to: {out_done}"},
            ]}},
            {"type": "system", "subtype": "compact_boundary"},
            {"message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "tu_cur", "name": "Bash", "input": {"command": 'python /mock/skills/antigravity/agy_delegar.py "Extrae firmas" main.cpp --modo sintesis', "run_in_background": True}},
            ]}},
            {"message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tu_cur", "content": f"Command running in background with ID: b222run. Output is being written to: {out_run}"},
            ]}},
            {"type": "system", "subtype": "compact_boundary"},
        ]
        with open(tr2, "w", encoding="utf-8") as f:
            for e in ev2:
                f.write(json.dumps(e) + "\n")

        with open(cuota_tmp, "w", encoding="utf-8") as fc:
            json.dump({
                "gemini_sem_pct": 85, "gemini_5h_pct": 16,
                "gemini_5h_reset": "2020-01-01T00:00:00Z",
                "claude_sem_pct": 73, "modo_cuota": "AHORRO", "ts": 9999999999.0,
            }, fc)

        out2 = run_rescate(tr2, d, cuota_tmp, "bg123456")
        assert "## Tareas Antigravity en segundo plano (literal)" in out2
        assert "[b111done]" in out2 and "LISTA SIN LEER" in out2 and out_done in out2
        assert "[b222run]" in out2 and "EN CURSO" in out2 and out_run in out2
        assert "modo `HOLGURA`" in out2 and "`reiniciada` 5h" in out2

    print("test_rescate_compactacion: ALL PASSED!")


if __name__ == "__main__":
    main()
