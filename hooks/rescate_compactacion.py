#!/usr/bin/env python3
"""Hook SessionStart (matcher "compact"): rescata lo que el resumen de compactación suele perder.

Se ejecuta justo después de que Claude Code compacta una sesión. Toma de la transcripción el tramo
que se acaba de resumir y añade al contexto nuevo únicamente la CAPA LITERAL determinista (sin IA,
100 % exacta, <0.2 s):
  - Archivos modificados (con número de ediciones).
  - Tareas de Antigravity en segundo plano (`agy_delegar.py` + `tasks/*.output`) activas o listas.
  - Archivos leídos recientemente (con sus rangos offset..offset+limit).
  - Últimos errores exactos de herramientas.
  - Últimas 6 instrucciones reales del usuario (filtrando los resúmenes inyectados de compactaciones
    previas).
  - Estado resumido de cuota (`/usage` en caché) y plantilla de los 5 escalones + bolsa Claude/GPT.
  - Ruta y rango de eventos de la transcripción para buscar cualquier detalle exacto con grep.
Guarda copia auditable de cada rescate en `ZEROG_RESCUE_DIR` (por defecto `~/.claude/zerog-rescues/`).
"""
import json, os, re, sys, time
from datetime import datetime, timezone

CLAUDE_HOME = os.environ.get("CLAUDE_HOME") or os.path.join(os.path.expanduser("~"), ".claude")
CARPETA = os.environ.get("ZEROG_RESCUE_DIR") or os.path.join(CLAUDE_HOME, "zerog-rescues")
CUOTA_CACHE = os.environ.get("ZEROG_CUOTA_CACHE") or os.path.join(
    CLAUDE_HOME, "skills", "antigravity", "cuota_cache.json"
)
MAX_SALIDA = 4800          # compacto para minimizar cache_read en las ~35 vueltas siguientes

QUITAR = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
LS_LARGO = re.compile(r"([-dlcbps][-rwxsStT]{9})\s+\d+\s+\S+\s+\S+\s+(\d+)\s")
AGY_CMD_RE = re.compile(r"\bagy_delegar\.py\b", re.IGNORECASE)
BG_AGY_RES = re.compile(
    r"Command running in background with ID:\s*([^\s.]+)\.\s*Output is being written to:\s*(\S+)",
    re.IGNORECASE,
)


def _reset_pasado(iso_str):
    """True si iso_str es UTC ISO válido (no epoch 1970) y ya venció."""
    s = (iso_str or "").strip()
    if not s or s.startswith("1970-"):
        return False
    try:
        return datetime.now(timezone.utc) >= datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return False


def _resumen_cmd_agy(cmd):
    """Resume flags (--modo/--modelo/--etiqueta) y prompt corto de una llamada agy_delegar.py."""
    flags = []
    for k in ("--modo", "--modelo", "--etiqueta"):
        m = re.search(rf"{k}(?:=|\s+)([^\s\"']+)", cmd)
        if m:
            flags.append(f"{k} {m.group(1)}")
    m_p = re.search(r'agy_delegar\.py\s+["\']([^"\']{4,90})', cmd)
    prompt = m_p.group(1).replace("\n", " ").strip() if m_p else ""
    pref = " ".join(flags)
    if pref and prompt:
        return f'{pref} · "{prompt}"'
    return pref or (f'"{prompt}"' if prompt else "agy_delegar.py")


def _estado_salida_agy(ruta_out, leida):
    """Inspecciona el archivo .output en disco para saber si la tarea ya terminó o sigue corriendo."""
    if not ruta_out or not os.path.isfile(ruta_out):
        return "EN CURSO (archivo aún no creado; espera aviso)"
    try:
        tam = os.path.getsize(ruta_out)
        with open(ruta_out, "rb") as f:
            if tam > 16384:
                f.seek(tam - 16384)
            cola = f.read().decode("utf-8", errors="replace")
    except OSError:
        return "EN CURSO (no legible aún)"
    lineas_agy = [l.strip() for l in cola.splitlines() if l.strip().startswith("[antigravity]")]
    termino = bool(
        re.search(r"\[exited with code \d+\]", cola)
        or any(("tokens en Antigravity" in l or "falló (exit" in l or "respuesta vacía" in l or "PRINT_TIMEOUT" in l)
               for l in lineas_agy)
    )
    if termino:
        etq = "LISTA (ya leída)" if leida else "LISTA SIN LEER — usa Read sobre este .output"
        resumen = lineas_agy[-1][:130] if lineas_agy else f"{tam / 1024:.1f} KB"
        return f"{etq} · {resumen}"
    return f"EN CURSO ({tam / 1024:.1f} KB — espera aviso, no hagas ls/cat en bucle)"


def texto_de(contenido):
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        return " ".join(b.get("text", "") for b in contenido if isinstance(b, dict) and b.get("type") == "text")
    return ""


def tramo_compactado(eventos):
    """Índices [ini, fin) del tramo que se acaba de resumir."""
    limites = [i for i, e in enumerate(eventos) if e.get("subtype") == "compact_boundary"]
    if limites:
        ultimo = limites[-1]
        hay_trabajo_despues = any(e.get("message", {}).get("role") == "assistant" for e in eventos[ultimo + 1:])
        if not hay_trabajo_despues:          # la marca ya se escribió: el tramo está antes de ella
            previo = limites[-2] if len(limites) > 1 else -1
            return previo + 1, ultimo
        return ultimo + 1, len(eventos)      # la marca aún no está: el tramo es todo lo posterior
    return 0, len(eventos)


def es_resumen_previo(texto):
    """Filtra el mensaje sintético de continuación de sesión para quedarnos solo con órdenes reales."""
    t = texto.lstrip()
    return (t.startswith("This session is being continued from a previous conversation")
            or t.startswith("[rescate-compactación]"))


def analizar(eventos, ini, fin):
    editados, leidos, errores, usuario = {}, {}, [], []
    usos = {}
    agy_por_id, tareas_agy, ids_leidos = {}, [], set()

    def _registrar_lectura_task(texto):
        for t in tareas_agy:
            tid_bg = t.get("task_id")
            if tid_bg and tid_bg in texto:
                ids_leidos.add(tid_bg)

    # Inspeccionar hasta 60 eventos previos para rescatar tareas bg lanzadas antes de compactar
    inicio_scan = max(0, ini - 60)
    for idx in range(inicio_scan, fin):
        e = eventos[idx]
        en_tramo = idx >= ini
        if e.get("isCompactSummary") or e.get("isMeta"):
            continue
        m = e.get("message") or {}
        rol, c = m.get("role"), m.get("content")
        if en_tramo and rol == "user" and not (isinstance(c, list) and any(b.get("type") == "tool_result" for b in c if isinstance(b, dict))):
            t = QUITAR.sub("", texto_de(c)).strip()
            if t and not t.startswith("<") and not es_resumen_previo(t):
                usuario.append(t)
        if not isinstance(c, list):
            continue
        for b in c:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                ent = b.get("input") or {}
                nombre = b.get("name") or ""
                tu_id = b.get("id")
                usos[tu_id] = nombre
                if nombre in ("Bash", "PowerShell"):
                    cmd = ent.get("command") or ""
                    if AGY_CMD_RE.search(cmd) and not re.search(r"--(?:estado|cuota|help|ayuda)\b", cmd):
                        rec = {"tu_id": tu_id, "resumen": _resumen_cmd_agy(cmd), "bg": bool(ent.get("run_in_background")),
                               "task_id": "", "output": "", "en_tramo": en_tramo}
                        agy_por_id[tu_id] = rec
                        tareas_agy.append(rec)
                    elif ".output" in cmd or "tasks" in cmd:
                        _registrar_lectura_task(cmd)
                fp = ent.get("file_path") or ent.get("notebook_path")
                if nombre == "Read" and fp:
                    if fp.lower().endswith(".output"):
                        _registrar_lectura_task(fp)
                    if en_tramo:
                        off = ent.get("offset")
                        lim = ent.get("limit")
                        rango = f"L{off}..L{int(off)+int(lim)}" if (off and lim) else (f"L{off}+" if off else "completo")
                        leidos.setdefault(fp, [])
                        if rango not in leidos[fp]:
                            leidos[fp].append(rango)
                elif en_tramo and nombre in ("Edit", "Write", "NotebookEdit") and fp:
                    editados[fp] = editados.get(fp, 0) + 1
            elif b.get("type") == "tool_result":
                t_raw = texto_de(b.get("content")) if not isinstance(b.get("content"), str) else (b.get("content") or "")
                tu_ref = b.get("tool_use_id")
                if tu_ref in agy_por_id:
                    m_bg = BG_AGY_RES.search(t_raw)
                    if m_bg:
                        agy_por_id[tu_ref]["task_id"] = m_bg.group(1)
                        agy_por_id[tu_ref]["output"] = m_bg.group(2).rstrip(".,;\"'")
                        agy_por_id[tu_ref]["bg"] = True
                if en_tramo and b.get("is_error"):
                    t = LS_LARGO.sub(r"\1 \2B ", t_raw.strip())
                    filas = [x.strip() for x in t.splitlines() if x.strip()]
                    primera = filas[0][:220] if filas else "(sin texto)"
                    if re.fullmatch(r"Exit code \d+", primera) and len(filas) > 1:
                        primera += " | " + filas[1][:160]
                    errores.append(f"{usos.get(tu_ref, '?')}: {primera}")
    tareas_relevantes = []
    for t in tareas_agy:
        if not t["task_id"] and not t["en_tramo"]:
            continue
        leida = bool(t["task_id"] and t["task_id"] in ids_leidos)
        if not t["en_tramo"] and leida:
            continue
        if t["task_id"] or t["bg"]:
            t["leida"] = leida
            tareas_relevantes.append(t)
    return editados, leidos, errores, usuario, tareas_relevantes


def capa_literal(editados, leidos, errores, usuario, ruta, ini, fin, tareas_agy=None):
    partes = ["## Archivos modificados en el tramo (literal)"]
    partes += [f"- {p} ({n} {'ediciones' if n > 1 else 'edición'})" for p, n in
               sorted(editados.items(), key=lambda x: -x[1])[:15]] or ["- (ninguno)"]
    if tareas_agy:
        partes.append("## Tareas Antigravity en segundo plano (literal)")
        for t in tareas_agy[-6:]:
            tid_bg = t["task_id"] or "bg"
            est_txt = _estado_salida_agy(t["output"], t.get("leida", False))
            ruta_txt = f" | {t['output']}" if t["output"] else ""
            partes.append(f"- [{tid_bg}] {t['resumen']} -> {est_txt}{ruta_txt}")
    solo_leidos = [(p, r) for p, r in leidos.items() if p not in editados]
    if solo_leidos:
        partes.append("## Últimos archivos leídos (sin editar en este tramo)")
        partes += [f"- {p} ({', '.join(r[:3])})" for p, r in solo_leidos[-10:]]
    distintos = list(dict.fromkeys(reversed(errores)))[:8]
    partes.append("## Últimos errores (texto literal, el más reciente primero)")
    partes += [f"- {x}" for x in distintos] or ["- (ninguno)"]
    partes.append("## Últimas instrucciones del usuario (literal, la más reciente al final)")
    partes += [f"- {u[:350].replace(chr(10), ' ')}" for u in usuario[-6:]] or ["- (ninguna en este tramo; ver resumen previo)"]
    linea_cuota = ""
    try:
        with open(CUOTA_CACHE, encoding="utf-8") as fc:
            dc = json.load(fc)
        if (time.time() - float(dc.get("ts") or 0)) <= 6 * 3600 and "gemini_sem_pct" in dc:
            modo_c = dc.get("modo_cuota", "NORMAL")
            g5_txt = f"{dc.get('gemini_5h_pct', '?')}%"
            gs_val = dc.get("gemini_sem_pct", "?")
            if _reset_pasado(dc.get("gemini_5h_reset")):
                g5_txt = "reiniciada"
                if modo_c == "AHORRO" and (not isinstance(gs_val, int) or gs_val >= 20):
                    modo_c = "HOLGURA" if (isinstance(gs_val, int) and gs_val >= 65) else "NORMAL"
            linea_cuota = (f"- Cuota real (`/usage`, modo `{modo_c}`): "
                           f"Gemini `{gs_val}%` sem / `{g5_txt}` 5h · "
                           f"Bolsa separada Claude/GPT (`--modelo sonnet|opus|gpt`) `{dc.get('claude_sem_pct', '?')}%` sem.\n")
    except Exception:
        pass
    partes.append("## Delegación Antigravity (5 escalones + bolsa Claude/GPT, agy_delegar.py)\n"
                  + linea_cuota
                  + "- `--modelo hydrogen` (default): `--modo mapa|impacto|consistencia|sintesis|logs|verificar` y `--lote`. "
                  "`--modelo neon`: `--modo verificar-neon|pruebas`, `revision-diff-menor`, `diagnostico-neon`, `desempate`. "
                  "`--modelo flash-low`: listados.\n"
                  "- `--modelo argon` (`revision-plan|revision-diff|postura`); `--modelo carbon` (`--modo verificar-carbon`, `auditoria-carbon`, `revision-plan-critico`); "
                  "bolsa separada `--modelo sonnet|opus` (2.ª opinión cruzada). "
                  "(Ante 429 caen solos: Carbon→Argon→Neon→Hydrogen→Flash→Sonnet.)")
    partes.append(f"## Fuente completa\nTranscripción: {ruta} (eventos {ini}-{fin}). Si falta un detalle "
                  "exacto, búscalo ahí con grep -o '.{0,200}patrón.{0,200}' en lugar de suponerlo.")
    return "\n".join(partes)


def main():
    try:
        datos = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        if datos.get("source") != "compact":
            return
        ruta = datos.get("transcript_path") or ""
        if not os.path.isfile(ruta):
            return
        eventos = []
        for l in open(ruta, encoding="utf-8", errors="replace"):
            try:
                eventos.append(json.loads(l))
            except ValueError:
                pass
        ini, fin = tramo_compactado(eventos)
        if fin <= ini:
            return
        t0 = time.time()
        editados, leidos, errores, usuario, tareas_agy = analizar(eventos, ini, fin)
        if not (editados or leidos or errores or usuario or tareas_agy):
            return
        literal = capa_literal(editados, leidos, errores, usuario, ruta, ini, fin, tareas_agy)
        cabecera = ("[rescate-compactación] Datos literales extraídos automáticamente de la parte de la "
                    "sesión que se acaba de compactar (sin IA, 100 % exacto).")
        cuerpo = (cabecera + "\n" + literal)[:MAX_SALIDA]
        try:
            os.makedirs(CARPETA, exist_ok=True)
            nombre = time.strftime("%Y-%m-%d_%H%M%S") + "_" + (datos.get("session_id") or "sesion")[:8] + ".md"
            with open(os.path.join(CARPETA, nombre), "w", encoding="utf-8") as f:
                f.write(cuerpo + f"\n\n<!-- {time.time() - t0:.2f}s, capa literal determinista -->\n")
        except Exception:
            pass
        sys.stdout.reconfigure(encoding="utf-8")
        print(cuerpo)
    except Exception:
        pass                                    # nunca romper la reanudación de la sesión


if __name__ == "__main__":
    main()
