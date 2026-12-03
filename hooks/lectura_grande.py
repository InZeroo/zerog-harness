#!/usr/bin/env python3
"""Hook PreToolUse global: impide volcar archivos grandes enteros en el contexto de Claude.

Bloquea (permissionDecision=deny) y propone alternativas baratas cuando:
  - Read pediría un tramo (offset..offset+limit, 2000 líneas por defecto) de más de LIMITE;
  - Bash/PowerShell vuelca un archivo > LIMITE con cat/type/Get-Content/gc sin filtrar
    (sin pipe, sin redirección a archivo, sin -TotalCount/-Head/-Tail/-First).
Ante cualquier duda o error, deja pasar: nunca bloquea por un fallo propio.
Escape para shell: añadir el comentario  # lectura-completa  al comando.

Recordatorio de delegación (2026-10-14, sin bloquear; endurecido 2026-10-18; reinicio por ciclo
2026-11-13; ampliación Hydrogen 2026-11-17): cuenta lo que la sesión (o el subagente) explora con
Read, Grep y shell (sed/awk/head/tail/cat/grep/rg/Get-Content/gc/Select-String…), sin editar ni
delegar: archivos distintos (UMBRALES) y pasos exploratorios seguidos (UMBRALES_PASOS). Al llegar
sin haber llamado a agy_delegar.py, añade un aviso al contexto (additionalContext) con el comando
de la skill antigravity. Además, tras acumular >=6 ediciones en >=2 archivos sin verificar cambios,
sugiere una sola vez `--modo verificar --git-diff` (`hydrogen-xhigh`). El ciclo exploratorio se
reinicia al editar, al delegar, o tras compactar la sesión. Estado por sesión en %TEMP%/lectura_grande/.
"""
import contextlib, hashlib, json, os, re, shlex, subprocess, sys, tempfile, time
from datetime import datetime, timezone

LIMITE = 60 * 1024          # bytes
VERSION_ESTADO = 3          # migra estados previos sin perder offset
VENTANA_DEDUP = 30          # segundos: evita doble conteo hook/transcripción sin ignorar relecturas

CLAUDE_HOME = os.environ.get("CLAUDE_HOME") or os.path.join(os.path.expanduser("~"), ".claude")
CLIENTE = (os.environ.get("ZEROG_LOCAL_LLM") or "").replace("\\", "/")
AGY = (os.environ.get("ZEROG_AGY_SCRIPT") or os.path.join(CLAUDE_HOME, "skills", "antigravity", "agy_delegar.py")).replace("\\", "/")
CUOTA_CACHE = (os.environ.get("ZEROG_CUOTA_CACHE") or os.path.join(CLAUDE_HOME, "skills", "antigravity", "cuota_cache.json")).replace("\\", "/")
_CUOTA_CACHE_DEFECTO = CUOTA_CACHE
GRACIA_VERIF_CITAS = 90     # segundos de gracia tras leer tasks/*.output para verificar citas ruta:línea
GRACIA_PASOS_MAX = 4        # máximo de lecturas acotadas exentas por ciclo de verificación de citas
RE_TASK_OUTPUT = re.compile(r"(?:[/\\]tasks[/\\][^\s\"']+\.output\b)", re.IGNORECASE)
UMBRALES = (4, 8)           # archivos distintos leídos (Read o shell) y no editados; un aviso por nivel
UMBRALES_PASOS = (6, 12)    # pasos exploratorios seguidos (Read, Grep o shell) sin editar
UMBRAL_VERIF_EDITS = 6      # ediciones acumuladas sin pasar por verificacion / revision-diff
UMBRAL_VERIF_ARCHIVOS = 2   # archivos distintos editados para disparar recordatorio post-edición
EXCLUIR = ("/.claude/", "/.gemini/", "/.agents/skills/", "/appdata/local/temp/")
EXCLUIR_MD = ("/wiki/", "/raw/")     # notas de bóveda (.md): se leen directo
INSTRUCCIONES = {"claude.md", "agents.md", "gemini.md"}
EDITORES = {"Edit", "Write", "NotebookEdit"}
ESTADOS = os.path.join(tempfile.gettempdir(), "lectura_grande")
VOLCADORES = {"cat", "type", "get-content", "gc"}
LECTORES = {"sed", "awk", "head", "tail", "cat", "type", "get-content", "gc", "grep", "egrep",
            "rg", "select-string", "sls", "findstr"}
CAMBIAR_DIR = {"cd", "set-location", "sl", "pushd", "chdir"}
NO_TEXTO = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf", ".ipynb"}


def absoluta(ruta, cwd):
    ruta = ruta.strip().strip("'\"")
    if not ruta:
        return None
    m = re.match(r"^/([a-zA-Z])/(.*)$", ruta)      # /c/Users/... de Git Bash
    if m:
        ruta = f"{m.group(1)}:/{m.group(2)}"
    ruta = os.path.expanduser(ruta)
    if not os.path.isabs(ruta) and cwd:
        ruta = os.path.join(cwd, ruta)
    return ruta


def resolver(ruta, cwd):
    ruta = absoluta(ruta, cwd)
    return ruta if ruta and os.path.isfile(ruta) else None


def negar(ruta, tam):
    kb, tokens = tam // 1024, tam // 3500 * 1000
    extra_privado = ""
    if CLIENTE and os.path.isfile(CLIENTE):
        extra_privado = (
            "4) si el archivo no debe salir de la máquina (secretos, datos privados), un modelo local:\n"
            f"   python {CLIENTE} \"tu pregunta\" \"{ruta}\" -> citas L<n>.\n"
            "Con 3) o 4), lee SOLO las líneas citadas y no leas el archivo en paralelo.\n"
        )
    else:
        extra_privado = (
            "Con 3), lee SOLO las líneas citadas y no leas el archivo en paralelo.\n"
            "No envíes archivos con secretos (.env, credenciales, tokens) a la nube: léelos localmente por tramos.\n"
        )
    motivo = (
        f"[lectura-grande] Bloqueado: leer '{ruta}' así metería {kb} KB (~{tokens:,} tokens) en el "
        "contexto, y se releen en cada vuelta que queda de la sesión. Alternativas:\n"
        "1) grep -n 'patrón' para localizar lo que buscas;\n"
        f"2) Read con offset/limit o sed -n 'A,Bp' sobre un tramo de menos de {LIMITE // 1024} KB;\n"
        "3) si es código o hace falta criterio (entender, localizar sin palabra clave, revisar), "
        f"delégalo en Antigravity con Gemini 4 Hydrogen (~7-20 s, su suscripción, sin aprobación): python {AGY} "
        f"\"pregunta concreta\" \"{ruta}\" --modelo hydrogen --etiqueta exploracion -> devuelve citas ruta:línea;\n"
        + extra_privado
        + "Si necesitas el contenido completo (p.ej. para editarlo), léelo por tramos con offset/limit."
    )
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": motivo}}, ensure_ascii=True))
    sys.exit(0)


def bytes_del_tramo(real, offset, limit):
    """Bytes que devolvería Read: desde offset, hasta limit líneas (2000 si no se indica)."""
    inicio = max(int(offset or 1), 1) - 1
    n = int(limit) if limit else 2000
    total = 0
    with open(real, "rb") as f:
        for i, linea in enumerate(f):
            if i >= inicio + n:
                break
            if i >= inicio:
                total += len(linea)
    return total


def revisar_read(ti, cwd):
    ruta = ti.get("file_path") or ""
    if os.path.splitext(ruta)[1].lower() in NO_TEXTO or ti.get("pages"):
        return
    real = resolver(ruta, cwd)
    if not real or os.path.getsize(real) <= LIMITE:
        return
    tramo = bytes_del_tramo(real, ti.get("offset"), ti.get("limit"))
    if tramo > LIMITE:
        negar(real, tramo)


def revisar_shell(comando, cwd):
    if "lectura-completa" in comando:
        return
    for simple in re.split(r"&&|\|\||;|\r?\n", comando):
        tramos = simple.split("|")
        if len(tramos) > 1:                       # va a un filtro, no al contexto
            continue
        tramo = tramos[0]
        if re.search(r"(?<![0-9&])>", tramo):     # redirigido a archivo
            continue
        try:
            fichas = [t.strip("'\"") for t in shlex.split(tramo, posix=False)]
        except ValueError:
            continue
        if not fichas or fichas[0].lower() not in VOLCADORES:
            continue
        if any(f.lower() in ("-totalcount", "-head", "-tail", "-first", "-last") for f in fichas):
            continue
        for f in fichas[1:]:
            if f.startswith("-"):
                continue
            real = resolver(f, cwd)
            if real and os.path.getsize(real) > LIMITE:
                negar(real, os.path.getsize(real))


def clave_ruta(ruta, cwd):
    """Ruta normalizada para comparar, o None si no cuenta como lectura delegable."""
    if not ruta:
        return None
    if not os.path.isabs(ruta) and cwd:
        ruta = os.path.join(cwd, ruta)
    k = os.path.normpath(ruta).replace("\\", "/").lower()
    ext = os.path.splitext(k)[1]
    if (ext in NO_TEXTO or os.path.basename(k) in INSTRUCCIONES or any(x in k for x in EXCLUIR)
            or (ext == ".md" and any(x in k for x in EXCLUIR_MD))):
        return None
    return k


LLAMA_AGY = re.compile(r"""^\s*&?\s*["']?[^\s"']*\bpy(thon[\d.]*)?(\.exe)?["']?\s+(-\S+\s+)*["']?[^\s"']*agy_delegar\.py""",
                       re.IGNORECASE)


def es_delegacion(comando):
    """Solo si un tramo del comando EJECUTA el script (no si lo menciona un grep o un heredoc)."""
    return any(LLAMA_AGY.match(t) for t in re.split(r"&&|\|\||;|\||\r?\n", comando))


def lecturas_shell(comando, cwd):
    """(lee, rutas): lee si algún tramo EMPIEZA con un lector (sed, grep, Get-Content…; no si
    solo filtra tras un pipe), y los archivos existentes que nombra. `cd X &&` cambia la base."""
    if es_delegacion(comando):
        return False, []
    m = re.search(r"<<-?\s*['\"]?\w+|@['\"]\s*$", comando, re.MULTILINE)   # heredoc: no es comando
    if m:
        corte = comando.find("\n", m.end())
        comando = comando if corte < 0 else comando[:corte]
    lee, rutas, base = False, [], cwd
    for simple in re.split(r"&&|\|\||;|\r?\n", comando):
        fuente = simple.split("|")[0]
        if re.search(r"(?<![0-9&])>", fuente):    # redirigido a archivo: no entra al contexto
            continue
        try:
            fichas = [t.strip("'\"") for t in shlex.split(fuente, posix=False)]
        except ValueError:
            fichas = fuente.split()
        while fichas and (re.match(r"^\w+=", fichas[0]) or fichas[0] in ("&", "time")):
            fichas = fichas[1:]
        if not fichas:
            continue
        cmd = os.path.basename(fichas[0].replace("\\", "/")).lower()
        cmd = cmd[:-4] if cmd.endswith(".exe") else cmd
        if cmd in CAMBIAR_DIR:
            destino = absoluta(fichas[-1], base) if len(fichas) > 1 else None
            if destino and os.path.isdir(destino):
                base = destino
            continue
        if cmd not in LECTORES:
            continue
        lee = True
        for f in fichas[1:]:
            real = None if f.startswith("-") else resolver(f, base)
            if real:
                rutas.append(real)
    if re.search(
        r"\[(?:System\.)?IO\.File\]::Read(?:AllLines|AllText|Lines)\b|\bGet-Content\b|\bSelect-String\b",
        comando, re.IGNORECASE,
    ):
        lee = True
        for m_io in re.finditer(
            r"\[(?:System\.)?IO\.File\]::Read(?:AllLines|AllText|Lines)\s*\(\s*['\"]([^'\"]+)['\"]",
            comando, re.IGNORECASE,
        ):
            real = resolver(m_io.group(1), base)
            if real:
                rutas.append(real)
    return lee, rutas


MARCAS_COMPACT = (
    b'"compact_boundary"',
    b'"isCompactSummary"',
    b"This session is being continued from a previous conversation",
)


def reiniciar_ciclo(est, limpiar_vistos=False):
    """Reinicia contadores del bloque exploratorio actual sin borrar offset ni versión."""
    est["leidos"] = {}
    est["editados"] = {}
    est["racha"] = 0
    est["avisos"] = 0
    est["gracia_hasta"] = 0
    est["gracia_restante"] = 0
    est.pop("delegado", None)
    if limpiar_vistos:
        est["vistos"] = {}


def reiniciar_verificacion(est):
    """Reinicia seguimiento de ediciones pendientes de revisión post-cambio."""
    est["verif_edits"] = 0
    est["verif_archivos"] = {}
    est["verif_avisado"] = False


def _reset_pasado(iso_str):
    s = (iso_str or "").strip()
    if not s or s.startswith("1970-"):
        return False
    try:
        return datetime.now(timezone.utc) >= datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return False


def refrescar_cuota_async():
    """Refresca cuota_cache.json en segundo plano (máx. cada 15 min) sin bloquear el hook."""
    if CUOTA_CACHE != _CUOTA_CACHE_DEFECTO or not os.path.isfile(AGY):
        return
    try:
        os.makedirs(ESTADOS, exist_ok=True)
        sello = os.path.join(ESTADOS, "_cuota_refresh.ts")
        if os.path.isfile(sello) and (time.time() - os.path.getmtime(sello)) < 900:
            return
        with open(sello, "w", encoding="utf-8") as fs:
            fs.write(str(int(time.time())))
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)) if os.name == "nt" else 0
        subprocess.Popen(
            [sys.executable, AGY, "--cuota"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
    except OSError:
        pass


def es_lectura_output_tarea(nombre, ti):
    """True cuando Claude lee el .output de una tarea background (no cuenta como exploración)."""
    if nombre == "Read":
        return bool(RE_TASK_OUTPUT.search(ti.get("file_path") or ""))
    if nombre in ("Bash", "PowerShell"):
        return bool(RE_TASK_OUTPUT.search(ti.get("command") or ""))
    return False


def es_verif_acotada(nombre, ti):
    """True si la herramienta hace una lectura acotada compatible con verificar citas de Antigravity."""
    if nombre == "Read":
        return ti.get("offset") is not None or ti.get("limit") is not None
    if nombre in ("Bash", "PowerShell"):
        cmd = ti.get("command") or ""
        if re.search(r"(?:^|[;&|\n])\s*(?:cat|type)\b", cmd, re.IGNORECASE):
            return False
        if re.search(r"\b(?:Get-Content|gc)\b", cmd, re.IGNORECASE) and not re.search(
            r"-(?:TotalCount|First|Last|Head|Tail)\b", cmd, re.IGNORECASE
        ):
            return False
        return bool(re.search(
            r"\bsed\s+-n\b|\bgrep\b|\brg\b|\bselect-string\b|\bsls\b|\bhead\b|\btail\b|-(?:totalcount|first|last)\b",
            cmd, re.IGNORECASE,
        ))
    return False


def es_verificacion(comando):
    """True si la delegación ya cubre revisión/verificación de cambios."""
    return bool(re.search(r"--modo(?:=|\s+)verificar\b|--git-diff\b|--diff-ref\b|\b(?:verificacion|revision-diff)\b",
                          comando, re.IGNORECASE))


_TOKEN_SHELL = re.compile(r"""(?:[^\s"']+|"[^"]*"|'[^']*')+""")


def es_escritura_delegada(comando):
    """True si la delegación deja a Antigravity escribir código en disco (2026-11-28): por --modo
    (también entre comillas) o por --esquema implementacion.json / parche.json, que activan el mismo flujo."""
    toks = [re.sub(r"""["']""", "", t) for t in _TOKEN_SHELL.findall(comando)]
    modos, esquemas = set(), set()
    for i, t in enumerate(toks):
        for op, dest in (("--modo", modos), ("--esquema", esquemas)):
            if t.lower() == op and i + 1 < len(toks):
                dest.add(toks[i + 1].lower())
            elif t.lower().startswith(op + "="):
                dest.add(t[len(op) + 1:].lower())
    esq = {e.replace("\\", "/").rsplit("/", 1)[-1] for e in esquemas}
    if modos & {"implementar", "implementar-argon", "arreglo"} or "implementacion.json" in esq:
        return True
    return bool((modos & {"parche", "parche-argon"} or "parche.json" in esq) and "--aplicar" in toks)


def es_linea_compactacion(d):
    """True solo ante eventos reales de compactación en el JSONL (nunca en tool_result)."""
    if d.get("subtype") == "compact_boundary" or d.get("isCompactSummary"):
        return True
    m = d.get("message") or {}
    if m.get("role") != "user":
        return False
    c = m.get("content")
    if isinstance(c, str):
        return c.lstrip().startswith("This session is being continued from a previous conversation")
    if isinstance(c, list) and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
        texto = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
        return texto.lstrip().startswith("This session is being continued from a previous conversation")
    return False


def contar(est, nombre, ti, cwd):
    """Suma una llamada una sola vez, venga de la transcripción o del hook actual."""
    ahora = time.time()
    clave = hashlib.sha1(f"{nombre}|{json.dumps(ti, sort_keys=True)}".encode()).hexdigest()[:12]
    ts = est["vistos"].get(clave)
    if isinstance(ts, (int, float)) and ts > 1 and (ahora - ts) < VENTANA_DEDUP:
        return
    if len(est["vistos"]) > 200:
        est["vistos"] = {k: v for k, v in est["vistos"].items()
                         if isinstance(v, (int, float)) and v > 1 and (ahora - v) < VENTANA_DEDUP}
    est["vistos"][clave] = ahora
    if es_lectura_output_tarea(nombre, ti):
        est["gracia_hasta"] = ahora + GRACIA_VERIF_CITAS
        est["gracia_restante"] = GRACIA_PASOS_MAX
        return
    if (nombre in ("Read", "Bash", "PowerShell")
            and not (nombre in ("Bash", "PowerShell") and es_delegacion(ti.get("command") or ""))
            and ahora <= float(est.get("gracia_hasta") or 0)
            and int(est.get("gracia_restante") or 0) > 0
            and es_verif_acotada(nombre, ti)):
        est["gracia_restante"] = int(est.get("gracia_restante") or 0) - 1
        return
    if nombre == "Read":
        k = clave_ruta(ti.get("file_path"), cwd)
        if k:
            est["leidos"][k] = 1
            est["racha"] += 1
    elif nombre == "Grep":
        ruta_g = ti.get("path")
        if ruta_g:
            k = clave_ruta(ruta_g, cwd)
            if not k or any(x in (k + "/") for x in EXCLUIR + EXCLUIR_MD):
                return
        est["racha"] += 1
    elif nombre in EDITORES:
        reiniciar_ciclo(est, limpiar_vistos=True)
        k = clave_ruta(ti.get("file_path") or ti.get("notebook_path"), cwd)
        if k:
            est["verif_edits"] = est.get("verif_edits", 0) + 1
            est.setdefault("verif_archivos", {})[k] = 1
    elif nombre in ("Bash", "PowerShell"):
        comando = ti.get("command") or ""
        if es_delegacion(comando):
            reiniciar_ciclo(est, limpiar_vistos=True)
            if es_escritura_delegada(comando):
                est["verif_edits"] = est.get("verif_edits", 0) + UMBRAL_VERIF_EDITS // 2
                est.setdefault("verif_archivos", {})["agy-escritura:" + clave] = 1
            elif es_verificacion(comando):
                reiniciar_verificacion(est)
            return
        lee, rutas = lecturas_shell(comando, cwd)
        claves = [k for k in (clave_ruta(r, cwd) for r in rutas) if k]
        if lee and (claves or not rutas):         # no cuenta si solo toca rutas excluidas
            est["racha"] += 1
            est["pasos_lectura"] += 1
            for k in claves:
                est["leidos"][k] = 1
    elif nombre == "Skill" and str(ti.get("skill") or "").split(":")[-1] == "antigravity":
        reiniciar_ciclo(est, limpiar_vistos=True)


def leer_transcripcion(est, ruta, cwd):
    """Suma lo nuevo de la transcripción principal desde el último offset (solo líneas completas)."""
    if not ruta or not os.path.isfile(ruta):
        return
    with open(ruta, "rb") as f:
        f.seek(est.get("offset", 0))
        bloque = f.read()
    fin = bloque.rfind(b"\n")
    if fin < 0:
        return
    est["offset"] = est.get("offset", 0) + fin + 1
    for linea in bloque[:fin].split(b"\n"):
        es_uso = b'"tool_use"' in linea
        if not es_uso and not any(m in linea for m in MARCAS_COMPACT):
            continue
        try:
            d = json.loads(linea)
        except ValueError:
            continue
        if es_linea_compactacion(d):
            reiniciar_ciclo(est, limpiar_vistos=True)
            if est.get("verif_avisado"):
                reiniciar_verificacion(est)
            continue
        if not es_uso:
            continue
        for b in (d.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                contar(est, b.get("name"), b.get("input") or {}, cwd)


COMO_DELEGAR = (
    f"  python {AGY} \"pregunta concreta y cerrada\" ruta1 ruta2 ... --cwd \"<raíz del proyecto>\" --modo mapa\n"
    f"El comando debe EMPEZAR por `python {AGY}`: "
    "sin `cd ... &&`, `[Console]::OutputEncoding=` ni `$env:` delante, ni `| tail` detrás (ya fuerza UTF-8 "
    "y si no, rompe auto-permiso); la raíz va en --cwd. Modos JSON listos: `--modo mapa` (explorar), "
    "`--modo impacto` (callers pre-edición), `--modo pruebas` (huecos de tests en Neon), `--modo logs` "
    "(errores/.output en Hydrogen XHigh), `--modo sintesis` (extraer datos/citas antes de redactar docs/specs), "
    "`--modo consistencia` (docs↔código; Hydrogen estándar o `--modelo sonnet` al cierre, sin subir a `hydrogen-xhigh`), "
    "`--modo verificar` / `verificar-neon` / `verificar-argon` / `verificar-carbon --git-diff`, "
    "`--modo responder` (pregunta sobre el código, con evidencia; déjalo en Neon, no lo bajes a Hydrogen), "
    "`--modo plan` (borrador con ruta:línea). Acota `--rutas` o usa `--lote` en >6 archivos. "
    "Para EDITAR 2+ archivos o >15 líneas: `--modo implementar` (Neon edita y devuelve diff + Deshacer; revisa el diff, "
    "no releas los archivos), `--modo arreglo` (bug con traza) o `--modo parche [--aplicar]`; "
    "`--lote` (>6 archivos en paralelo) y bolsa separada `--modelo sonnet`/`opus` (`--cuota` mide ambas bolsas). "
    "Devuelve citas ruta:línea: lee SOLO esas líneas. No con archivos con secretos."
)


def nota_cuota_actual():
    """Lee cuota_cache.json (<4 h), invalida ventanas 5h/semanales vencidas y añade directriz."""
    try:
        if not os.path.isfile(CUOTA_CACHE):
            refrescar_cuota_async()
            return ""
        with open(CUOTA_CACHE, encoding="utf-8") as f:
            d = json.load(f)
        edad = time.time() - float(d.get("ts") or 0)
        reset_5h = _reset_pasado(d.get("gemini_5h_reset"))
        reset_sem = _reset_pasado(d.get("gemini_sem_reset"))
        if edad > 2 * 3600 or reset_5h or reset_sem:
            refrescar_cuota_async()
        if edad > 4 * 3600 or "gemini_sem_pct" not in d:
            return ""
        modo = d.get("modo_cuota", "NORMAL")
        gs, g5 = d.get("gemini_sem_pct", "?"), d.get("gemini_5h_pct", "?")
        cs = d.get("claude_sem_pct", "?")
        if reset_sem:
            return (f"\n[cuota-holgura] Bolsa Gemini semanal recién reiniciada (100% · Claude/GPT {cs}% sem): "
                    "delega MÁS tareas sin escatimar (`--modo pruebas`, `--modo logs`, `--modo sintesis`, "
                    "`--modo verificar-neon`, `--modo verificar-carbon` en crítico y `--modelo sonnet`/`opus`).")
        if reset_5h:
            g5 = "reiniciada"
            if modo == "AHORRO" and (not isinstance(gs, int) or gs >= 20):
                modo = "HOLGURA" if (isinstance(gs, int) and gs >= 65) else "NORMAL"
        if modo == "HOLGURA":
            return (f"\n[cuota-holgura] Sobra cuota semanal (Gemini {gs}% sem / {g5} 5h · Claude/GPT {cs}% sem): "
                    "delega MÁS tareas sin escatimar (`--modo pruebas`, `--modo logs`, `--modo sintesis`, "
                    "`--modo verificar-neon`, `--modo verificar-carbon` en crítico y `--modelo sonnet`/`opus`).")
        if modo == "AHORRO":
            return (f"\n[cuota-ahorro] Ventana Gemini ajustada ({gs}% sem / {g5}% 5h): usa Hydrogen estándar "
                    f"o desvía análisis a `--modelo sonnet` (bolsa Claude/GPT separada al {cs}% sem).")
        return f"\n[cuota] Gemini {gs}% sem / {g5}% 5h · Claude/GPT {cs}% sem."
    except (OSError, ValueError, TypeError):
        refrescar_cuota_async()
        return ""


def texto_aviso(nivel, n, racha):
    extra = nota_cuota_actual()
    if nivel == 1:
        return (f"[delegar-lectura] Llevas {n} archivos distintos leídos sin editar y {racha} "
                "pasos seguidos (Read, Grep o shell) sin editar ni delegar. "
                "Para ENTENDER, LOCALIZAR o COMPARAR, pásale el resto a Antigravity (regla del "
                "CLAUDE.md global; su suscripción, no tu contexto; no pide aprobación):\n" + COMO_DELEGAR + extra)
    return (f"[delegar-lectura] SEGUNDO Y ÚLTIMO AVISO: ya son {n} archivos distintos y {racha} "
            "pasos seguidos sin editar ni delegar. Deja de explorar por tu cuenta y delega AHORA "
            "el resto (regla del CLAUDE.md global). Leer \"para editar\" no justifica seguir "
            "explorando: si vas a editar, edita ya y lee solo el tramo exacto que cambias "
            "(offset/limit).\n" + COMO_DELEGAR + extra)


def texto_verificacion(edits, n_arch, cwd):
    return (f"[verificar-cambios] Llevas {edits} ediciones en {n_arch} archivos distintos sin verificar. "
            "Lanza en `run_in_background`:\n"
            f'- Rutinario (Hydrogen XHigh, cuota amplia): `python {AGY} "Comprueba bugs reales, nulos, fugas y regresiones con ruta:línea en entrada.txt" --modo verificar --git-diff --cwd "{cwd}"`\n'
            "- Lógica sutil / hilos / COM / handles / Win32 / FFI / GPU o >=4 archivos sin ser crítico (Neon High): sustituye `--modo verificar` por `--modo verificar-neon` (y añade `--modo pruebas` si faltan tests).\n"
            "- Si el cambio lo escribió Antigravity (`--modo implementar`/`parche`): autor ≠ revisor, `--modo verificar-argon` si lo hizo Neon y `verificar-neon` si lo hizo Argon (con `--git-diff` o la ruta `parches/*.diff` del informe).\n"
            "- Crítico estándar (>150 líneas críticas o release): `--modelo argon --etiqueta revision-diff --git-diff`; frontera máxima (auth/seguridad/pagos/updater/CWE): `--modo verificar-carbon --git-diff`; 2.ª opinión multi-familia: `--modelo sonnet`/`opus`."
            + nota_cuota_actual())


@contextlib.contextmanager
def candado(archivo):
    """Serializa los hooks en paralelo de una sesión (sin él, dos Read simultáneos daban el mismo
    aviso dos veces, medido 2026-10-15/17). Si no lo consigue en ~1 s, sigue sin él."""
    ruta, fd = archivo + ".lock", None
    for _ in range(50):
        try:
            fd = os.open(ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - os.path.getmtime(ruta) > 5:      # huérfano de un hook muerto
                    os.remove(ruta)
                    continue
            except OSError:
                pass
            time.sleep(0.02)
        except OSError:
            break
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            with contextlib.suppress(OSError):
                os.remove(ruta)


def guardar(archivo, est):
    tmp = f"{archivo}.{os.getpid()}"              # atómico; en Windows os.replace puede chocar
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(est, f)
        for intento in range(3):
            try:
                os.replace(tmp, archivo)
                break
            except PermissionError:
                if intento == 2:
                    raise
                time.sleep(0.02)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)                        # nunca dejar .json.<pid> huérfanos


def limpiar_viejos():
    """Estados de >3 días, y .json.<pid> / .lock huérfanos de >1 min."""
    ahora = time.time()
    for viejo in os.listdir(ESTADOS):
        p = os.path.join(ESTADOS, viejo)
        huerfano = re.search(r"\.json\.\d+$|\.lock$", viejo)
        try:
            if ahora - os.path.getmtime(p) > (60 if huerfano else 3 * 86400):
                os.remove(p)
        except OSError:
            pass


def avisar_delegacion(datos, herramienta, ti, cwd):
    os.makedirs(ESTADOS, exist_ok=True)
    sujeto = f"{datos.get('session_id', '')}|{datos.get('agent_id', '')}"
    archivo = os.path.join(ESTADOS, hashlib.sha1(sujeto.encode()).hexdigest()[:16] + ".json")
    with candado(archivo):
        try:
            with open(archivo, encoding="utf-8") as f:
                est = json.load(f)
        except (OSError, ValueError):
            est = {}
            limpiar_viejos()                      # sesión o subagente nuevo
        for clave, vacio in (("leidos", {}), ("editados", {}), ("vistos", {}), ("avisos", 0),
                             ("racha", 0), ("pasos_lectura", 0), ("verif_edits", 0),
                             ("verif_archivos", {}), ("verif_avisado", False),
                             ("gracia_hasta", 0), ("gracia_restante", 0)):
            est.setdefault(clave, vacio)
        if est.get("version") != VERSION_ESTADO:
            reiniciar_ciclo(est, limpiar_vistos=True)
            reiniciar_verificacion(est)
            est["version"] = VERSION_ESTADO
        if datos.get("agent_id"):                 # subagente: no hay transcripción que lo cuente
            contar(est, herramienta, ti, cwd)
            prueba = est
        else:                                     # sesión principal: la transcripción manda; la
            leer_transcripcion(est, datos.get("transcript_path"), cwd)   # llamada actual quizá
            prueba = dict(est, leidos=dict(est["leidos"]), editados=dict(est["editados"]),
                          vistos=dict(est["vistos"]),
                          verif_archivos=dict(est["verif_archivos"]))    # no está escrita aún
            contar(prueba, herramienta, ti, cwd)
            if float(prueba.get("gracia_hasta") or 0) > float(est.get("gracia_hasta") or 0):
                est["gracia_hasta"] = prueba["gracia_hasta"]
                est["gracia_restante"] = prueba["gracia_restante"]
        mensajes = []
        n = len(set(prueba["leidos"]) - set(prueba["editados"]))
        nivel = est["avisos"]
        if (nivel < len(UMBRALES)
                and (n >= UMBRALES[nivel] or prueba["racha"] >= UMBRALES_PASOS[nivel])):
            est["avisos"] += 1
            mensajes.append(texto_aviso(est["avisos"], n, prueba["racha"]))
        if (not est.get("verif_avisado")
                and prueba.get("verif_edits", 0) >= UMBRAL_VERIF_EDITS
                and len(prueba.get("verif_archivos") or {}) >= UMBRAL_VERIF_ARCHIVOS):
            est["verif_avisado"] = True
            mensajes.append(texto_verificacion(prueba["verif_edits"], len(prueba["verif_archivos"]), cwd))
        if mensajes:
            print(json.dumps({"hookSpecificOutput": {      # antes de guardar: si falla, el aviso sale
                "hookEventName": "PreToolUse",
                "additionalContext": "\n\n".join(mensajes)}}, ensure_ascii=True))
            sys.stdout.flush()
        guardar(archivo, est)


def main():
    try:
        datos = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        herramienta = datos.get("tool_name", "")
        ti = datos.get("tool_input") or {}
        cwd = datos.get("cwd") or os.getcwd()
        if herramienta == "Read":
            revisar_read(ti, cwd)
        elif herramienta in ("Bash", "PowerShell"):
            revisar_shell(ti.get("command") or "", cwd)
        avisar_delegacion(datos, herramienta, ti, cwd)   # solo si no se bloqueó arriba
    except SystemExit:
        raise
    except Exception:
        pass                                      # ante cualquier error: dejar pasar
    sys.exit(0)


if __name__ == "__main__":
    main()
