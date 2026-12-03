import csv
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

SKILL_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "skill"))
if SKILL_DIR not in sys.path:
    sys.path.insert(0, SKILL_DIR)

import agy_delegar as ad
import auditar_modelos as am

MOCK_BRIDGE = "/mock/.claude/skills/antigravity/agy_delegar.py"


def leer_aud(ruta):
    with open(ruta, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    orig_correr = ad.correr
    orig_uso = ad.USO_CSV
    orig_aud = ad.AUDITORIA_CSV
    orig_cuota = ad.CUOTA_CACHE_JSON
    orig_argv = list(sys.argv)

    try:
        with tempfile.TemporaryDirectory() as d:
            uso_tmp = os.path.join(d, "uso.csv")
            aud_tmp = os.path.join(d, "auditoria.csv")
            claude_tmp = os.path.join(d, "claude_projects", "proj-a")
            os.makedirs(claude_tmp, exist_ok=True)

            ad.USO_CSV = uso_tmp
            ad.AUDITORIA_CSV = aud_tmp
            ad.CUOTA_CACHE_JSON = os.path.join(d, "cuota_cache.json")

            def ok_mock(cmd, cwd, timeout):
                return 0, json.dumps({
                    "status": "SUCCESS",
                    "response": "OK archivo.py:10",
                    "usage": {"input_tokens": 10, "output_tokens": 5, "thinking_tokens": 0,
                              "cache_read_tokens": 0, "total_tokens": 15},
                    "duration_seconds": 1.0,
                    "conversation_id": "conv-1",
                }), ""

            ad.correr = ok_mock
            sys.argv = ["agy_delegar.py", "Explora estructura", "--modelo", "hydrogen", "--etiqueta", "exploracion", "--cwd", d]
            assert ad.main() == 0
            sys.argv = ["agy_delegar.py", "Lee autenticacion", "--etiqueta", "lectura", "--cwd", d]
            assert ad.main() == 0
            sys.argv = ["agy_delegar.py", "Revisa este plan", "--esquema", "revision_plan.json", "--etiqueta", "revision-plan", "--cwd", d]
            assert ad.main() == 0
            sys.argv = ["agy_delegar.py", "Explora archivos", "--modelo", "argon", "--etiqueta", "exploracion", "--cwd", d]
            assert ad.main() == 0

            def fallback_quintuple(cmd, cwd, timeout):
                m = cmd[cmd.index("--model") + 1]
                if any(k in m for k in ("carbon", "argon", "neon", "hydrogen")):
                    return 3, "", '{"status":"RESOURCE_EXHAUSTED","error_code":429,"message":"increase your limits"}'
                return ok_mock(cmd, cwd, timeout)

            ad.correr = fallback_quintuple
            sys.argv = ["agy_delegar.py", "Auditoria maxima", "--modelo", "carbon", "--etiqueta", "auditoria-carbon", "--cwd", d]
            assert ad.main() == 0
            ad.correr = ok_mock

            def timeout_mock(cmd, cwd, timeout):
                raise subprocess.TimeoutExpired(cmd, timeout)

            ad.correr = timeout_mock
            sys.argv = ["agy_delegar.py", "Tarea lenta", "--etiqueta", "exploracion", "--cwd", d]
            assert ad.main() == 5

            ad.correr = lambda cmd, cwd, timeout: (3, "", "fatal unexpected error")
            sys.argv = ["agy_delegar.py", "Tarea rota", "--etiqueta", "exploracion", "--cwd", d]
            assert ad.main() == 3

            filas = leer_aud(aud_tmp)
            assert len(filas) == 7
            assert filas[3]["veredicto"].startswith("REVISAR:")
            assert filas[4]["veredicto"] == "OK (fallback por cuota 429)"
            assert filas[5]["exit"] == "5" and filas[6]["exit"] == "3"

            jsonl_path = os.path.join(claude_tmp, "sess1234.jsonl")
            entries = [
                {
                    "timestamp": "2026-11-13T13:10:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_1", "name": "Bash",
                        "input": {"command": 'python agy_delegar.py "Explora" src --etiqueta exploracion'},
                    }]},
                },
                {
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_1", "name": "Bash",
                        "input": {"command": 'python agy_delegar.py "Explora" src --etiqueta exploracion'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:15:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_2", "name": "Bash",
                        "input": {"command": 'agy -p "hola" --model gemini-4-argon-high'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:16:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_3", "name": "Bash",
                        "input": {"command": f'grep -n \'"command":"python {MOCK_BRIDGE}\' log.jsonl'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:17:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_4", "name": "PowerShell",
                        "input": {"command": f'python {MOCK_BRIDGE} "Revisa diff" a.diff --modelo hydrogen-xhigh --etiqueta revision-diff'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:18:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_5", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Lee rapido" a.py --modelo rapido --etiqueta exploracion'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:20:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_7", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Comprueba cambios" --modo verificar --git-diff --cwd .'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:22:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_9", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Revisa este diff de app.py" --modo verificar --git-diff --cwd .'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:24:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_11", "name": "PowerShell",
                        "input": {"command": f'[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; python {MOCK_BRIDGE} "Explora" a.py --etiqueta exploracion'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:25:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_12", "name": "Bash",
                        "input": {"command": 'git diff | python agy_delegar.py "Revisa diff" - --modelo argon --etiqueta revision-diff'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:26:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_13", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Audita auth y pagos" --modo verificar-carbon --git-diff --cwd .'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:28:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_15", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} --cuota'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:29:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_16", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Detecta huecos de cobertura" src/app.py --modo pruebas'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:30:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_17", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Segunda opinion" plan.md --modelo opus --etiqueta segunda-opinion'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:31:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_18", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} --ayuda 2>&1 | grep -i sintesis'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:32:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_19", "name": "Bash",
                        "input": {"command": f'python -I -W error -m py_compile {MOCK_BRIDGE} skill/agy_parche.py'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:33:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_20", "name": "Bash",
                        "input": {"command": f'grep -n "es_secreto" {MOCK_BRIDGE}'},
                    }]},
                },
                {
                    "timestamp": "2026-11-13T13:34:00Z",
                    "message": {"content": [{
                        "type": "tool_use", "id": "toolu_21", "name": "Bash",
                        "input": {"command": f'python {MOCK_BRIDGE} "Revisa ronda" a.diff --modo verificar-argon --etiqueta revision-cruzada-ronda-neon --cwd .'},
                    }]},
                },
            ]
            with open(jsonl_path, "w", encoding="utf-8") as f:
                for e in entries:
                    f.write(json.dumps(e) + "\n")

            sys.argv = [
                "auditar_modelos.py", "--uso", uso_tmp, "--auditoria", aud_tmp,
                "--claude-dir", os.path.dirname(claude_tmp), "--desde", "2026-11-13", "--estricto",
            ]
            assert am.main() == 1

            eventos, n_files = am.escanear_transcripciones(os.path.dirname(claude_tmp), 3, "2026-11-13")
            assert n_files == 1
            assert len(eventos) == 12, f"Conteo inesperado ({len(eventos)}): {eventos}"
            assert not any(e.get("model") == "py_compile" for e in eventos), "py_compile -m no debe marcar modelo"
            assert any(e["etiqueta"] == "revision-cruzada-ronda-neon" and e["nota"] == "OK" for e in eventos)
            # Simula uso.csv emparejado con auditoria.csv para etiqueta personalizada de parche.json
            with open(uso_tmp, "a", newline="", encoding="utf-8") as f_u:
                csv.writer(f_u).writerow([
                    "2026-11-13T14:00:00", d, "gemini-4-neon-high", 0, "SUCCESS", 5.0,
                    10, 5, 0, 0, 15, "", "conv-p", "w4-eventos",
                ])
            with open(aud_tmp, "a", newline="", encoding="utf-8") as f_a:
                csv.writer(f_a).writerow([
                    "2026-11-13T14:00:01", d, "modo:parche", "modo-parche", "gemini-4-neon-high",
                    "neon", "OK", 0, "w4-eventos", "parche.json", "no", "Aplica w4",
                ])
            uso_eval = am.evaluar_uso_reciente(am.leer_csv(uso_tmp), "2026-11-13", aud_filas=am.leer_csv(aud_tmp))
            assert uso_eval[-1]["etiqueta"] == "w4-eventos" and uso_eval[-1]["veredicto"] == "OK", uso_eval[-1]
            assert any("BYPASS" in e["nota"] for e in eventos)
            assert any(e["model"] == "hydrogen-xhigh" and e["nota"].startswith("REVISAR:") for e in eventos)
            assert any(e["model"] == "rapido" and e["nota"] == "OK" for e in eventos)
            assert any(e["fecha"] == am.fecha_local("2026-11-13T13:22:00Z") and e["nota"] == "OK" for e in eventos)
            assert any(e["fecha"] == am.fecha_local("2026-11-13T13:24:00Z") and "prefijo/pipe" in e["nota"] for e in eventos)
            assert any(e["fecha"] == am.fecha_local("2026-11-13T13:25:00Z") and e["nota"] == "OK" for e in eventos)
            assert any(e["etiqueta"] == "auditoria-tests" and e["model"] == "neon" and e["nota"] == "OK" for e in eventos)
            assert any(e["model"] == "opus" and e["etiqueta"] == "segunda-opinion" and e["nota"] == "OK" for e in eventos)

            # GUI smoke test (solo si tkinter + display disponibles)
            try:
                import tkinter as tk
                spec = importlib.util.spec_from_file_location("configurador", os.path.join(SKILL_DIR, "configurador.pyw"))
                cfg_mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(cfg_mod)
                cfg_mod.SETTINGS = os.path.join(d, "settings.json")
                app_cls = next(v for v in vars(cfg_mod).values()
                               if isinstance(v, type) and issubclass(v, tk.Tk) and v is not tk.Tk)
                app = app_cls()
                app.withdraw()
                assert int(app.arbol_modelos.cget("height")) == 7
                app.cargar_uso()
                app.cargar_auditoria()
                app.destroy()
            except Exception as exc:
                if "tkinter" in str(exc).lower() or "display" in str(exc).lower():
                    print("GUI smoke skipped:", exc)
                else:
                    raise

        print("test_auditar_modelos: ALL PASSED!")
    finally:
        ad.correr = orig_correr
        ad.USO_CSV = orig_uso
        ad.AUDITORIA_CSV = orig_aud
        ad.CUOTA_CACHE_JSON = orig_cuota
        sys.argv = orig_argv


if __name__ == "__main__":
    main()
