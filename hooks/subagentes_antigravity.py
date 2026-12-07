#!/usr/bin/env python3
"""PreToolUse (Agent|Task): los subagentes van a Antigravity, no a Anthropic.

Regla del arnés: "los subagentes que esta enviando claude son de
anthropic, deben ser siempre de antigravity para consumir menos tokens en claude".

- Deniega toda llamada a la herramienta Agent (antes "Task") salvo los tipos de
  EXENTOS y le dice a Claude qué modo de agy_delegar.py usar en su lugar.
- Falla abierta: ante cualquier error interno sale con 0 y sin salida (no bloquea).
- Interruptor: si existe subagentes_antigravity.off junto a este script, no hace nada.
- Registro: una línea JSONL por llamada en subagentes_antigravity.log (mismo sitio).
"""
import json
import os
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
APAGADO = AQUI / "subagentes_antigravity.off"
REGISTRO = AQUI / "subagentes_antigravity.log"
CLAUDE_HOME = os.environ.get("CLAUDE_HOME") or os.path.join(os.path.expanduser("~"), ".claude")
_AGY_SCRIPT = (os.environ.get("ZEROG_AGY_SCRIPT") or os.path.join(CLAUDE_HOME, "skills", "antigravity", "agy_delegar.py")).replace("\\", "/")
AGY = f"python {_AGY_SCRIPT}"

# web-fetch sustituye a la herramienta WebFetch, que esta sesión no tiene
# (no hay otra forma de leer una URL); statusline-setup solo edita la
# configuración de Claude Code, que no se delega en Antigravity.
EXENTOS = {"web-fetch", "statusline-setup"}

GENERICO = (
    "Elige el modo por lo que pedía el subagente:\n"
    "  - localizar o explorar código: --modo mapa (con >6 archivos añade --lote)\n"
    "  - preguntas sobre el código: --modo responder (déjalo en Neon, no lo bajes a Hydrogen)\n"
    "  - cambiar código (2+ archivos o >15 líneas): --modo implementar; después "
    "--modo verificar-argon --git-diff (autor != revisor)\n"
    "  - bug con traza o salida de error: --modo arreglo\n"
    "  - revisar un diff: --modo verificar-neon --git-diff (crítico: verificar-argon; "
    "seguridad/auth/pagos: verificar-carbon; 2.ª opinión: --modelo sonnet)\n"
    "  - logs o salidas largas: --modo logs\n"
    "  - huecos de pruebas: --modo pruebas\n"
    "  - extraer datos para docs/specs: --modo sintesis"
)


def ruta(tipo):
    t = tipo.lower()
    if t == "explore":
        return ("Explore -> --modo mapa (Hydrogen): devuelve archivos_clave y "
                "tramos_para_leer. Con >6 archivos añade --lote.")
    if t == "plan":
        return ("Plan -> --modo plan (Neon): borrador con citas ruta:línea. Si toca "
                "arquitectura o varios módulos, después --modelo argon "
                "--esquema revision_plan.json --etiqueta revision-plan.")
    if t == "claude-code-guide":
        return ("claude-code-guide -> usa el agente web-fetch (exento) con la URL de "
                "https://code.claude.com/docs/... y la pregunta concreta, o --modo responder.")
    return GENERICO


def registrar(datos):
    try:
        with open(REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(datos, ensure_ascii=False) + "\n")
    except Exception:
        pass


def main():
    if APAGADO.exists():
        return
    crudo = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    evento = json.loads(crudo)
    if not isinstance(evento, dict) or evento.get("tool_name") not in ("Agent", "Task"):
        return
    entrada = evento.get("tool_input") or {}
    if not isinstance(entrada, dict):
        entrada = {}
    tipo = str(entrada.get("subagent_type") or "general-purpose").strip() or "general-purpose"
    desc = str(entrada.get("description") or "")[:200]
    cwd = str(evento.get("cwd") or "<raíz del proyecto>")
    fondo = bool(entrada.get("run_in_background"))
    exento = tipo.lower() in EXENTOS

    registrar({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sesion": evento.get("session_id"),
        "tipo": tipo,
        "decision": "permitido" if exento else "bloqueado",
        "descripcion": desc,
        "prompt_chars": len(str(entrada.get("prompt") or "")),
        "cwd": cwd,
    })
    if exento:
        return

    lineas = [
        f"[subagentes-antigravity] Bloqueado: el subagente '{tipo}' es de Anthropic y "
        "gasta tokens de Claude. Regla del arnés: los subagentes son SIEMPRE de Antigravity.",
        f"Tarea original: {desc}" if desc else "",
        "Haz lo mismo con agy_delegar.py (herramienta Bash o PowerShell; el comando empieza "
        "así, sin cd, $env: ni pipes):",
        f'  {AGY} "<tarea concreta, con lo que pedía el prompt>" [rutas] --cwd "{cwd}" --modo <modo>',
        ruta(tipo),
        ("- Iba en segundo plano: lanza agy con run_in_background: true."
         if fondo else
         "- Varias tareas independientes: lanza varias llamadas agy con run_in_background: true."),
        "- Después lee en Claude solo los tramos que agy cite (offset/limit) y verifícalos.",
        "- No reintentes Agent con otro subagent_type para esquivar esto. Si agy falla tras su "
        "cascada (exit != 0), hazlo tú con Read/Grep de tramos exactos.",
        "- Exentos: web-fetch (leer URLs) y statusline-setup.",
    ]
    salida = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "\n".join(l for l in lineas if l),
        }
    }
    sys.stdout.write(json.dumps(salida, ensure_ascii=True))
    sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
