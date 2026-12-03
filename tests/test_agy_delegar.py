import os
import sys
import tempfile

SKILL_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "skill"))
if SKILL_DIR not in sys.path:
    sys.path.insert(0, SKILL_DIR)

import agy_delegar as ad


def main():
    orig_correr = ad.correr
    orig_uso = ad.USO_CSV
    orig_aud = ad.AUDITORIA_CSV
    orig_cuota = ad.CUOTA_CACHE_JSON
    orig_argv = list(sys.argv)

    try:
        with tempfile.TemporaryDirectory() as d:
            uso_tmp = os.path.join(d, "uso.csv")
            llamadas = []

            def fake_correr_ok(cmd, cwd, timeout):
                modelo = cmd[cmd.index("--model") + 1]
                llamadas.append(modelo)
                return (
                    0,
                    '{"status":"SUCCESS","response":"OK archivo.py:1","usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":15},"duration_seconds":1.0,"conversation_id":"c1"}',
                    "",
                )

            ad.correr = fake_correr_ok
            ad.USO_CSV = uso_tmp
            ad.AUDITORIA_CSV = os.path.join(d, "auditoria.csv")
            ad.CUOTA_CACHE_JSON = os.path.join(d, "cuota_cache.json")

            # 1. Sin --modelo en exploracion normal -> gemini-4-hydrogen-high
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Describe estructura", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == ["gemini-4-hydrogen-high"], f"Test 1 fallo: {llamadas}"

            # 2. --esquema revision_plan.json -> auto-argon
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Revisa plan", "--esquema", "revision_plan.json", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == ["gemini-4-argon-medium"], f"Test 2 fallo: {llamadas}"

            # 3. --modelo rapido -> gemini-4-hydrogen-medium
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Lectura rapida", "--modelo", "rapido", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == ["gemini-4-hydrogen-medium"], f"Test 3 fallo: {llamadas}"

            # 4. --modelo hydrogen-xhigh
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Analisis dificil", "--modelo", "hydrogen-xhigh", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == ["gemini-4-hydrogen-xhigh"], f"Test 4 fallo: {llamadas}"

            # 5. Cascada Argon 429 -> Neon xhigh
            def fake_correr_argon_429(cmd, cwd, timeout):
                modelo = cmd[cmd.index("--model") + 1]
                llamadas.append(modelo)
                if "argon" in modelo:
                    return 3, "", '{"status":"RESOURCE_EXHAUSTED","error_code":429,"message":"increase your limits"}'
                return 0, '{"status":"SUCCESS","response":"Rescatado por Neon archivo.py:5","usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":2,"cache_read_tokens":0,"total_tokens":15},"duration_seconds":2.0,"conversation_id":"c2"}', ""

            ad.correr = fake_correr_argon_429
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Revisa plan", "--modelo", "argon", "--etiqueta", "revision-plan", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == ["gemini-4-argon-medium", "gemini-4-neon-xhigh"], f"Test 5 fallo: {llamadas}"

            # 6. Cascada triple Argon 429 -> Neon xhigh -> Hydrogen xhigh -> Flash high
            def fake_correr_triple_429(cmd, cwd, timeout):
                modelo = cmd[cmd.index("--model") + 1]
                llamadas.append(modelo)
                if "argon" in modelo or "neon" in modelo or "hydrogen" in modelo:
                    return 3, "", '{"status":"RESOURCE_EXHAUSTED","error_code":429,"message":"increase your limits"}'
                return 0, '{"status":"SUCCESS","response":"Rescatado por Flash archivo.py:9","usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":15},"duration_seconds":1.5,"conversation_id":"c3"}', ""

            ad.correr = fake_correr_triple_429
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Revisa plan", "--modelo", "argon", "--etiqueta", "revision-plan", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == [
                "gemini-4-argon-medium",
                "gemini-4-neon-xhigh",
                "gemini-4-hydrogen-xhigh",
                "gemini-3.8-flash-high",
            ], f"Test 6 fallo: {llamadas}"

            # 7. Todos los --modo (9 presets)
            cmds_capturados = []

            def fake_correr_captura(cmd, cwd, timeout):
                cmds_capturados.append(list(cmd))
                return 0, '{"status":"SUCCESS","response":"{\\"resumen\\":\\"ok\\",\\"veredicto\\":\\"limpio\\",\\"estado\\":\\"alineado\\",\\"puntos\\":[],\\"hallazgos\\":[],\\"archivos_clave\\":[],\\"tramos_para_leer\\":[],\\"simbolo\\":\\"x\\",\\"definicion\\":{\\"ruta\\":\\"a.py\\",\\"linea\\":1},\\"llamadores\\":[],\\"cobertura_actual\\":[],\\"huecos\\":[],\\"causa_raiz\\":\\"ok\\",\\"errores_clave\\":[],\\"hechos\\":[],\\"constantes_y_firmas\\":[],\\"no_confirmado\\":[]}","usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":15},"duration_seconds":1.0,"conversation_id":"cm"}', ""

            ad.correr = fake_correr_captura
            for modo, mod_esp, esq_esp in [
                ("mapa", "gemini-4-hydrogen-high", "mapa_edicion.json"),
                ("impacto", "gemini-4-hydrogen-high", "impacto.json"),
                ("verificar", "gemini-4-hydrogen-xhigh", "verificacion_h.json"),
                ("verificar-neon", "gemini-4-neon-high", "verificacion_h.json"),
                ("verificar-carbon", "gemini-4-carbon-high", "verificacion_h.json"),
                ("consistencia", "gemini-4-hydrogen-high", "consistencia.json"),
                ("pruebas", "gemini-4-neon-high", "pruebas.json"),
                ("logs", "gemini-4-hydrogen-xhigh", "diagnostico_log.json"),
                ("sintesis", "gemini-4-hydrogen-high", "sintesis.json"),
            ]:
                cmds_capturados.clear()
                sys.argv = ["agy_delegar.py", "Prueba modo", "--modo", modo, "--cwd", d]
                assert ad.main() == 0
                c = cmds_capturados[0]
                assert c[c.index("--model") + 1] == mod_esp, f"Modo {modo} modelo: {c}"
                esq_arg = c[c.index("--json-schema") + 1]
                assert os.path.isabs(esq_arg) and os.path.isfile(esq_arg) and esq_arg.endswith(esq_esp), f"Modo {modo} esquema: {esq_arg}"

            # 8. --git-diff filtra secretos (.env)
            orig_git = ad.correr_git
            try:
                diff_ejemplo = (
                    "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n+++ a/src/app.py\n@@ -1 +1 @@\n-x=1\n+x=2\n"
                    "diff --git a/.env b/.env\n--- a/.env\n+++ a/.env\n@@ -1 +1 @@\n-SECRET=1\n+SECRET=2\n"
                )
                ad.correr_git = lambda args, cwd: (0, diff_ejemplo, "")
                cmds_capturados.clear()
                sys.argv = ["agy_delegar.py", "Verifica cambios en entrada.txt", "--modo", "verificar", "--git-diff", "--cwd", d]
                assert ad.main() == 0
                limpio_diff = ad.filtrar_diff_secretos(diff_ejemplo)
                assert "src/app.py" in limpio_diff and "SECRET=" not in limpio_diff

                ad.correr_git = lambda args, cwd: (0, "", "")
                sys.argv = ["agy_delegar.py", "Sin cambios", "--modo", "verificar", "--git-diff", "--cwd", d]
                assert ad.main() == 3

                sys.argv = ["agy_delegar.py", "Bad ref", "--git-diff", "--diff-ref=-evil", "--cwd", d]
                assert ad.main() == 3
            finally:
                ad.correr_git = orig_git

            # 9. --lote paraleliza Hydrogen pero NO Argon/Neon/Carbon/Opus
            lote_dir = os.path.join(d, "mod")
            os.makedirs(lote_dir, exist_ok=True)
            for i in range(10):
                with open(os.path.join(lote_dir, f"f_{i}.py"), "w", encoding="utf-8") as f:
                    f.write(f"print({i})\n")

            cmds_capturados.clear()
            sys.argv = ["agy_delegar.py", "Mapea modulo", "mod", "--lote", "--tamano-lote", "4", "--modo", "mapa", "--cwd", d]
            assert ad.main() == 0
            assert len(cmds_capturados) == 3

            for m_no_par, etiq in [
                ("argon", "revision-diff"),
                ("neon", "revision-diff-menor"),
                ("carbon", "auditoria-carbon"),
                ("opus", "segunda-opinion"),
            ]:
                cmds_capturados.clear()
                sys.argv = ["agy_delegar.py", "Revisa", "mod", "--lote", "--tamano-lote", "4", "--modelo", m_no_par, "--etiqueta", etiq, "--cwd", d]
                assert ad.main() == 0
                assert len(cmds_capturados) == 1, f"{m_no_par} no debe paralelizarse con --lote"

            # 9b. Auto-Neon & orquestador-neon
            cmds_capturados.clear()
            sys.argv = ["agy_delegar.py", "Comprueba diff mediano", "--etiqueta", "revision-diff-menor", "--cwd", d]
            assert ad.main() == 0
            assert cmds_capturados[0][cmds_capturados[0].index("--model") + 1] == "gemini-4-neon-high"
            cmds_capturados.clear()
            sys.argv = ["agy_delegar.py", "Desempate", "--modelo", "orquestador-neon", "--etiqueta", "desempate", "--cwd", d]
            assert ad.main() == 0
            assert cmds_capturados[0][cmds_capturados[0].index("--model") + 1] == "gemini-pro-orchestrator-neon"

            # 9c. --modo verificar vs FRASES_ARGON + contrato read_file acotado
            assert ad.clasificar_tarea("verificacion", "verificacion_h.json", "Revisa este diff en app.py") == "hydrogen"
            assert ad.clasificar_tarea("verificacion-neon", "verificacion_h.json", "Revisa este diff en app.py") == "neon"
            assert ad.clasificar_tarea("auditoria-tests", "pruebas.json", "Revisa huecos de tests") == "neon"
            assert ad.clasificar_tarea("revision-diff", "", "Revisa este diff") == "argon"
            assert "SOLO sobre rutas dentro del workspace" in ad.DEFECTO["contrato"]
            assert "NUNCA abras rutas del sistema" in ad.cargar_config(avisar=False)["contrato"]
            cmds_capturados.clear()
            sys.argv = ["agy_delegar.py", "Revisa este diff de app.py", "--modo", "verificar", "--cwd", d]
            assert ad.main() == 0
            assert cmds_capturados[0][cmds_capturados[0].index("--model") + 1] == "gemini-4-hydrogen-xhigh"

            # 9d. Escalon Carbon + cascada 5 niveles
            assert ad.familia("gemini-4-carbon-high") == "carbon"
            assert ad.familia("gemini-pro-orchestrator") == "carbon"
            assert ad.familia("gemini-pro-orchestrator-argon") == "argon"
            assert ad.familia("gemini-pro-orchestrator-neon") == "neon"
            assert ad.veredicto("argon", "gemini-4-carbon-high", "explicito", "revision-plan") == "OK"
            assert ad.veredicto("hydrogen", "gemini-4-carbon-high", "explicito", "exploracion").startswith("REVISAR: Carbon")

            # 9e. Bolsa Claude/GPT + cascada 6 niveles + --cuota
            assert ad.familia("claude-opus-5-5-high") == "opus"
            assert ad.familia("claude-sonnet-5-5-high") == "sonnet"
            assert ad.familia("gpt-oss-120b-medium") == "gpt"
            assert ad.veredicto("argon", "claude-opus-5-5-high", "explicito", "segunda-opinion") == "OK"
            assert ad.veredicto("hydrogen", "claude-opus-5-5-high", "explicito", "exploracion").startswith("AVISO: Opus/Sonnet")
            c_holgura = ad.parsear_salida_cuota(
                "Model\tWindow\tRemaining\tResets\n"
                "Gemini Models\tWeekly\t85%\t2099-01-01T00:00:00Z\n"
                "Gemini Models\tFive-Hour\t70%\t2099-01-01T05:00:00Z\n"
                "Claude and GPT models\tWeekly\t96%\t2099-01-01T00:00:00Z\n"
                "Claude and GPT models\tFive-Hour\t92%\t2099-01-01T05:00:00Z\n"
            )
            assert c_holgura and c_holgura["modo_cuota"] == "HOLGURA" and c_holgura["claude_sem_pct"] == 96

            def fake_correr_6_429(cmd, cwd, timeout):
                if "/usage" in cmd:
                    return 0, "Gemini Models\tWeekly\t81%\t2099-01-01T00:00:00Z\nGemini Models\tFive-Hour\t49%\t2099-01-01T05:00:00Z\nClaude and GPT models\tWeekly\t96%\t2099-01-01T00:00:00Z\n", ""
                modelo = cmd[cmd.index("--model") + 1]
                llamadas.append(modelo)
                if any(k in modelo for k in ("carbon", "argon", "neon", "hydrogen", "flash")):
                    return 3, "", '{"status":"RESOURCE_EXHAUSTED","error_code":429,"message":"increase your limits"}'
                return 0, '{"status":"SUCCESS","response":"Rescatado por Sonnet archivo.py:11","usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":15},"duration_seconds":1.5,"conversation_id":"c6"}', ""

            ad.correr = fake_correr_6_429
            sys.argv = ["agy_delegar.py", "--cuota"]
            assert ad.main() == 0
            assert os.path.isfile(ad.CUOTA_CACHE_JSON)
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Audita cripto", "--modelo", "carbon", "--etiqueta", "auditoria-carbon", "--cwd", d]
            assert ad.main() == 0
            assert llamadas == [
                "gemini-4-carbon-high",
                "gemini-4-argon-high",
                "gemini-4-neon-xhigh",
                "gemini-4-hydrogen-xhigh",
                "gemini-3.8-flash-high",
                "claude-sonnet-5-5-high",
            ]

            # 9f. Auto-rescate exit 4 (denied_actions) + --ayuda
            def fake_correr_rechazo_ok(cmd, cwd, timeout):
                llamadas.append(list(cmd))
                if "--conversation" not in cmd:
                    return 0, '{"status":"SUCCESS","response":"","denied_actions":[{"action":"command"}],"usage":{"input_tokens":50,"output_tokens":10,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":60},"duration_seconds":4.0,"conversation_id":"c_rej"}', ""
                assert cmd[cmd.index("--conversation") + 1] == "c_rej"
                return 0, '{"status":"SUCCESS","response":"Rescatado solo read_file asr.cpp:12","usage":{"input_tokens":60,"output_tokens":15,"thinking_tokens":0,"cache_read_tokens":20,"total_tokens":75},"duration_seconds":5.0,"conversation_id":"c_rej"}', ""

            ad.correr = fake_correr_rechazo_ok
            llamadas.clear()
            sys.argv = ["agy_delegar.py", "Revisa helper", "--modelo", "sonnet", "--etiqueta", "verificacion", "--cwd", d]
            assert ad.main() == 0
            assert len(llamadas) == 2 and "--conversation" in llamadas[1]
            with open(uso_tmp, encoding="utf-8") as f:
                tail_uso = "\n".join(f.read().splitlines()[-2:])
            assert "RECHAZADA_REINTENTO" in tail_uso and "RESCATE_RECHAZADA" in tail_uso

            ad.correr = lambda cmd, cwd, timeout: (0, '{"status":"SUCCESS","response":"","denied_actions":[{"action":"command"}],"usage":{"total_tokens":10},"duration_seconds":2.0,"conversation_id":"c_rej2"}', "")
            sys.argv = ["agy_delegar.py", "Revisa helper 2", "--modelo", "sonnet", "--etiqueta", "verificacion", "--cwd", d]
            assert ad.main() == 4

            try:
                sys.argv = ["agy_delegar.py", "--ayuda"]
                ad.main()
                assert False
            except SystemExit as e:
                assert e.code == 0

            # 10. Rescate ERROR_RESCATADA
            ad.correr = lambda cmd, cwd, timeout: (
                0,
                '{"status":"ERROR","response":"Hallazgo valido archivo.py:42","usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":15},"duration_seconds":12.0,"conversation_id":"c_err_ok"}',
                "",
            )
            sys.argv = ["agy_delegar.py", "Revisa diff", "--modelo", "argon", "--etiqueta", "revision-diff", "--cwd", d]
            assert ad.main() == 0
            with open(uso_tmp, encoding="utf-8") as f:
                assert "ERROR_RESCATADA" in f.read().splitlines()[-1]

            ad.correr = lambda cmd, cwd, timeout: (0, '{"status":"ERROR","response":"","usage":{},"duration_seconds":2.0,"conversation_id":"c_empty"}', "fallo real")
            sys.argv = ["agy_delegar.py", "Fallo vacio", "--modelo", "argon", "--etiqueta", "revision-diff", "--cwd", d]
            assert ad.main() == 3

        print("test_agy_delegar: ALL PASSED!")
    finally:
        ad.correr = orig_correr
        ad.USO_CSV = orig_uso
        ad.AUDITORIA_CSV = orig_aud
        ad.CUOTA_CACHE_JSON = orig_cuota
        sys.argv = orig_argv


if __name__ == "__main__":
    main()
