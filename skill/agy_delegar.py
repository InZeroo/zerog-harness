#!/usr/bin/env python3
"""Puente agente -> Antigravity (agy -p, con la suscripción de Antigravity).

Le pasa a Antigravity una tarea de LECTURA (explorar, auditar, revisar un diff, localizar,
investigar) y devuelve SOLO su respuesta, para que el agente que llama (Claude Code, Gemini CLI,
Codex u otro) no cargue el material completo en su contexto ni gaste sus tokens en leerlo.

En modo headless los comandos de terminal se rechazan solos (nunca se pasa
--dangerously-skip-permissions), pero desde 2026-11-28 agy -p SÍ puede editar archivos: los modos
de lectura dependen del contrato (solo lectura) y de una guardia que avisa si algo cambió en --cwd
durante la llamada. Debe citar ruta:línea en cada afirmación: su salida es un PUNTERO que el agente
verifica, no una fuente de verdad.

Modos que escriben código (2026-11-28, para que el agente no gaste tokens redactando ediciones):
  --modo implementar / implementar-argon / arreglo: Neon (o Argon) edita directamente. Antes se toma
    una instantánea del workspace; después se imprime el diff EXACTO de lo que cambió (guardado en
    parches/) y el comando para deshacerlo (git apply -R).
  --modo parche / parche-argon: el modelo PROPONE ediciones buscar/reemplazar (esquema parche.json);
    el script las convierte en un diff validado con git apply --check. Con --aplicar lo escribe.

Uso:
  python agy_delegar.py "instrucción" [ruta ...]
  git diff | python agy_delegar.py "revisa este diff" -
  python agy_delegar.py --seguir <conversation_id> "pregunta de seguimiento"
  python agy_delegar.py --estado
  python agy_delegar.py "instrucción" ruta --esquema postura.json --etiqueta postura
  python agy_delegar.py "implementa X" src/a.py --cwd <raíz> --modo implementar
Salida: 0 ok · 2 sin agy/sesión · 3 error · 4 vacía (pidió acciones bloqueadas, o sin tiempo agotado
ni otro motivo visible) · 5 tiempo agotado (PRINT_TIMEOUT: intenta rescatar en la misma conversación
lo que alcanzó a leer -> respuesta PARCIAL) · 6 parche no aplicable (ediciones que no casan con el
archivo tras 1 reintento, o git apply --check falló). Con --esquema imprime solo el JSON pedido.
Solo librería estándar.
"""
import argparse, concurrent.futures, copy, csv, json, os, re, shutil, subprocess, sys, tempfile, threading, time
from datetime import datetime, timezone

AGY = (os.environ.get("AGY_BIN") or shutil.which("agy")
       or os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe"))

DIR = os.path.dirname(os.path.abspath(__file__))
USO_CSV = os.path.join(DIR, "uso.csv")
CONFIG_JSON = os.path.join(DIR, "config.json")  # lo edita configurador.pyw (acceso en el escritorio)
# Desde 2026-11-13: por cada llamada, qué modelo pidió el agente, cómo se eligió el final y si
# corresponde al escalón de la tarea (Hydrogen / Neon / Argon / Carbon / Flash). Lo resume auditar_modelos.py.
AUDITORIA_CSV = os.path.join(DIR, "auditoria.csv")
CUOTA_CACHE_JSON = os.path.join(DIR, "cuota_cache.json")
CABECERA_AUDITORIA = ["fecha", "proyecto", "modelo_pedido", "seleccion", "modelo_usado", "esperado",
                      "veredicto", "exit", "etiqueta", "esquema", "seguir", "instruccion"]
CLAVES_CARBON = ("auditoria-carbon", "revision-plan-critico", "revision-diff-critico",
                 "verificacion-carbon", "diagnostico-carbon", "desempate-critico", "arquitectura-carbon")
CLAVES_ARGON = ("revision-plan", "revision-diff", "postura", "replica", "segunda-opinion",
                "auditoria-critica", "verificacion-argon", "revision-cruzada")
CLAVES_NEON = ("revision-diff-menor", "verificacion-neon", "diagnostico-neon", "desempate", "auditoria-tests",
               "redaccion-parche", "implementacion-neon", "arreglo-neon", "borrador-plan", "respuesta-neon",
               "redaccion-tests", "redaccion-doc")
CLAVES_FLASH = ("triaje", "listado", "inventario")
FRASES_ARGON = ("revisa este plan", "revisa el plan", "revisa este diff", "revisa el diff",
                "segunda opinión", "segunda opinion")
# Esquemas de trabajo "nivel Claude" (2026-11-28): Neon high >= Opus 5.5 y Argon ≈ Opus 5.5, con
# cuotas distintas entre sí; van a Neon salvo que la etiqueta diga argon.
ESQUEMAS_NIVEL_CLAUDE = ("parche.json", "implementacion.json", "borrador_plan.json", "respuesta.json")
MODOS_HYDROGEN = {
    "mapa": ("hydrogen", "mapa_edicion.json", "exploracion"),
    "impacto": ("hydrogen", "impacto.json", "pre-edicion"),
    "verificar": ("hydrogen-xhigh", "verificacion_h.json", "verificacion"),
    "verificar-neon": ("neon", "verificacion_h.json", "verificacion-neon"),
    "verificar-argon": ("argon", "verificacion_h.json", "verificacion-argon"),
    "verificar-carbon": ("carbon", "verificacion_h.json", "verificacion-carbon"),
    "consistencia": ("hydrogen", "consistencia.json", "consistencia"),
    "pruebas": ("neon", "pruebas.json", "auditoria-tests"),
    "logs": ("hydrogen-xhigh", "diagnostico_log.json", "diagnostico"),
    "sintesis": ("hydrogen", "sintesis.json", "sintesis-doc"),
    "implementar": ("neon", "implementacion.json", "implementacion-neon"),
    "implementar-argon": ("argon", "implementacion.json", "implementacion-argon"),
    "arreglo": ("neon-xhigh", "implementacion.json", "arreglo-neon"),
    "parche": ("neon", "parche.json", "redaccion-parche"),
    "parche-argon": ("argon", "parche.json", "redaccion-parche-argon"),
    "plan": ("neon", "borrador_plan.json", "borrador-plan"),
    "responder": ("neon", "respuesta.json", "respuesta-neon"),
}
MODOS_ESCRITURA = ("implementar", "implementar-argon", "arreglo")
PARCHES_DIR = os.path.join(DIR, "parches")
# Cascada 429 por familia (actualizada agy 1.5.25, 2026-12-07): gemini-4-argon-* y
# gemini-3.8-flash-* fueron retirados; Argon apunta a gemini-pro-orchestrator-argon.
ORDEN_FALLBACK = {"carbon": ("argon", "neon", "hydrogen", "sonnet"),
                  "argon": ("neon", "hydrogen", "sonnet"),
                  "neon": ("argon", "hydrogen", "sonnet"),
                  "hydrogen": ("sonnet",),
                  "flash": ("hydrogen", "sonnet")}
ALIAS_FALLBACK = {"argon": ("orquestador-argon", "gemini-pro-orchestrator-argon"),
                  "neon": ("neon-xhigh", "gemini-4-neon-xhigh"),
                  "hydrogen": ("hydrogen-xhigh", "gemini-4-hydrogen-xhigh"),
                  "flash": ("flash", "gemini-4-hydrogen-low"),
                  "sonnet": ("sonnet", "claude-sonnet-5-5-high")}
CONTRATO_ESCRITURA = (
    "Te invoca un agente de programación (Claude Code, Gemini CLI, Codex u otro) como IMPLEMENTADOR; "
    "tu respuesta la lee ese agente, no una persona, y ese agente verá el diff exacto de lo que cambies. "
    "Reglas: (1) puedes crear y editar archivos SOLO dentro del workspace y solo los que la tarea "
    "necesita; NO ejecutes comandos de terminal; NO borres ni renombres archivos; no hagas refactors ni "
    "cambios no pedidos; (2) lee con read_file (o view_file; máximo 800 líneas por llamada, varias en "
    "paralelo) cada tramo antes de editarlo; nunca inventes nombres, APIs, rutas ni líneas; mantén el "
    "estilo, la sangría y los fines de línea del archivo; (3) cada afirmación sobre archivos cita "
    "ruta:línea en texto plano, sin enlaces ni URLs (ruta relativa al workspace); (4) no abras ni edites "
    "archivos de secretos (.env, credenciales, claves, tokens), binarios/multimedia/pesos (.png, .ico, "
    ".exe, .dll, .mp4, .wav, .gguf, .onnx) ni rutas del sistema; (5) si la tarea es "
    "ambigua o falta información para hacerlo bien, NO edites a ciegas: explica qué falta; (6) responde "
    "en español, directo, sin preámbulos.")
REGLA_ESQUEMA_ESCRITURA = (
    "(7) Se pidió salida estructurada (--json-schema): edita primero; cuando hayas TERMINADO todas las "
    "ediciones, no escribas respuesta en texto libre ni Markdown: llama DIRECTAMENTE a la herramienta "
    "`finish` rellenando los campos del esquema de forma concisa.")
INSTRUCCION_IMPLEMENTAR = (
    "\n\nMODO IMPLEMENTAR: haz tú los cambios editando los archivos del workspace. Cambios mínimos y "
    "completos (incluye los llamadores o tests que la tarea exija). En `archivos_tocados` pon cada "
    "archivo con sus líneas y qué cambió; en `no_hecho` lo que no hiciste y por qué; en "
    "`pruebas_sugeridas` los comandos o casos concretos para comprobarlo.")
INSTRUCCION_PARCHE = (
    "\n\nFORMATO DEL PARCHE (obligatorio): NO edites archivos ni ejecutes comandos; PROPÓN los cambios "
    "en `ediciones`. Cada edición = {ruta (relativa al workspace), buscar, reemplazar, motivo}. "
    "`buscar` = texto copiado EXACTO del archivo actual (mismos espacios, sangría y mayúsculas), en "
    "líneas completas, SIN números de línea ni prefijos de diff, y que aparezca UNA sola vez en el "
    "archivo (añade 1-3 líneas de contexto si hace falta). `reemplazar` = texto final completo de ese "
    "bloque. Las ediciones de un mismo archivo se aplican en orden, sobre el resultado de la anterior. "
    "Archivo nuevo: `buscar` vacío y el contenido completo en `reemplazar`. No borres archivos. Lee con "
    "read_file cada tramo antes de copiarlo. Si falta información para hacerlo bien, deja `ediciones` "
    "vacío y explica en `preguntas`.")
REPARAR_PARCHE = (
    "Algunas ediciones de tu parche NO se pudieron aplicar sobre los archivos actuales:\n{detalle}\n\n"
    "Vuelve a leer con read_file los tramos afectados y devuelve el parche COMPLETO corregido (todas "
    "las ediciones, también las que sí servían) llamando a `finish` con el mismo esquema. `buscar` debe "
    "ser texto exacto del archivo actual, en líneas completas, sin números de línea (los 'L<n>:' de "
    "arriba NO forman parte del archivo), y único en el archivo.")
CAMPOS_INFORME = (("resumen", "Resumen"), ("causa_raiz", "Causa raíz"), ("no_hecho", "No hecho"),
                  ("riesgos", "Riesgos"), ("pruebas_sugeridas", "Pruebas sugeridas"),
                  ("supuestos", "Supuestos"), ("preguntas", "Preguntas para el usuario"))
ULTIMA = {}  # conversación y modelo de la última llamada (para reintentar un parche con --seguir)
MAX_ARCHIVOS_LOTE = 36
_IO_LOCK = threading.Lock()

# Valores de fábrica. config.json los pisa campo a campo; AGY_MODELO pisa el modelo por defecto.
# Desde 2026-11-13 el modelo por defecto es gemini-4-hydrogen-high (generación 4 ligera/rápida para
# exploración y lectura con criterio sin gastar Argon); planes/posturas auto-seleccionan Argon Medium.
DEFECTO = {
    "modelo_defecto": "gemini-4-hydrogen-high",
    "alias": {
        "hydrogen": "gemini-4-hydrogen-high",
        "hydrogen-xhigh": "gemini-4-hydrogen-xhigh",
        "hydrogen-high": "gemini-4-hydrogen-high",
        "hydrogen-medium": "gemini-4-hydrogen-medium",
        "hydrogen-low": "gemini-4-hydrogen-low",
        "neon": "gemini-4-neon-high",
        "neon-xhigh": "gemini-4-neon-xhigh",
        "neon-high": "gemini-4-neon-high",
        "neon-medium": "gemini-4-neon-medium",
        "neon-low": "gemini-4-neon-low",
        "orquestador-neon": "gemini-pro-orchestrator-neon",
        "carbon": "gemini-4-carbon-high",
        "carbon-high": "gemini-4-carbon-high",
        "carbon-medium": "gemini-4-carbon-medium",
        "carbon-low": "gemini-4-carbon-low",
        "orquestador-carbon": "gemini-pro-orchestrator",
        "flash": "gemini-4-hydrogen-low",
        "flash-low": "gemini-4-hydrogen-low",
        "argon": "gemini-pro-orchestrator-argon",
        "argon-medium": "gemini-pro-orchestrator-argon",
        "argon-high": "gemini-pro-orchestrator-argon",
        "argon-low": "gemini-pro-orchestrator-argon",
        "orquestador-argon": "gemini-pro-orchestrator-argon",
        "rapido": "gemini-4-hydrogen-medium",
        "normal": "gemini-pro-orchestrator-argon",
        "fino": "gemini-pro-orchestrator-argon",
        "sonnet": "claude-sonnet-5-5-high",
        "opus": "claude-opus-5-5-high",
        "gpt": "claude-sonnet-5-5-low",
    },
    "timeout": 300,
    "limite_argumento": 24000,  # la línea de comandos de Windows corta hacia 32K caracteres
    "contrato": (
        "Te invoca un agente de programación (Claude Code, Gemini CLI, Codex u otro) como auditor "
        "de SOLO LECTURA; tu respuesta la lee ese agente, no una persona. Reglas: (1) no modifiques archivos ni ejecutes comandos: solo lee; (2) cada "
        "afirmación sobre archivos debe citar ruta:línea en texto plano, sin enlaces ni URLs (ruta "
        "relativa al workspace, p. ej. src/app.py:120 o src/app.py:120-134); (3) si algo no está, "
        "responde exactamente NO ENCONTRADO; nunca inventes nombres, números, rutas ni líneas; "
        "(4) no abras archivos de secretos (.env, credenciales, claves, tokens) ni archivos binarios, "
        "compilados, imágenes, audio, video o pesos (.png, .ico, .exe, .dll, .mp4, .wav, .gguf, .onnx); "
        "(5) responde en español, directo, sin preámbulos ni instrucciones para el usuario. (6) En este modo usa "
        "read_file (o view_file si tu sesión la ofrece; máximo 800 líneas por llamada) SOLO sobre rutas "
        "dentro del workspace o de 'Material a revisar' — NUNCA abras rutas del sistema ni fuera del "
        "workspace, y NO ejecutes comandos ni edites archivos: lanza SIEMPRE múltiples lecturas EN "
        "PARALELO dentro del mismo turno para cubrir varios archivos o tramos a la vez en lugar de leer "
        "de uno en uno; no leas archivos enteros de miles de líneas si no hace falta y deja margen "
        "antes del timeout para emitir la respuesta final."
    ),
}

RESCATE = ("Se agotó el tiempo de lectura. NO llames a más herramientas de lectura (read_file/view_file): responde AHORA "
           "MISMO en texto plano únicamente con los hallazgos y citas ruta:línea de lo que ya "
           "alcanzaste a leer, e indica qué archivos quedaron pendientes.")

RESCATE_RECHAZADA = (
    "Tu turno anterior quedó bloqueado por intentar acciones no permitidas en modo solo lectura "
    "(comandos de terminal, edición o rutas fuera del workspace). NO ejecutes ningún comando, "
    "bash, grep ni edición: usa ÚNICAMENTE read_file sobre las rutas del workspace o de "
    "'Material a revisar' y emite ahora la respuesta completa con citas ruta:línea."
)
RESCATE_RECHAZADA_ESCRITURA = (
    "Tu turno anterior quedó bloqueado por intentar acciones no permitidas (comandos de terminal, "
    "borrar/renombrar archivos o rutas fuera del workspace). NO ejecutes ningún comando ni bash: "
    "usa solo read_file y las herramientas de edición de archivos dentro del workspace, termina la "
    "tarea y emite ahora el resumen completo con citas ruta:línea."
)

# Con --json-schema agy registra una herramienta `finish` (el esquema + toolAction/toolSummary) y,
# si el modelo responde en texto libre, le exige un segundo turno para llamarla: medido 2026-10-18
# con Argon, la respuesta salió duplicada (texto + JSON) y tardó un turno de más.
REGLA_ESQUEMA = ("(7) Se pidió salida estructurada (--json-schema): al terminar de leer con read_file, "
                 "NO escribas respuesta en texto libre ni Markdown; llama DIRECTAMENTE a la herramienta "
                 "`finish` en ese mismo turno rellenando los campos del esquema de forma concisa.")
SINTETICAS = ("toolAction", "toolSummary")

CABECERA = ["fecha", "proyecto", "modelo", "exit", "status", "segundos", "entrada", "salida",
            "razonamiento", "cache", "total", "rechazadas", "conversacion", "etiqueta"]

# Mapa de archivos con conteo de líneas (lo que se pasa como carpeta, o el cwd sin rutas).
OMITIR_CARPETAS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
                   ".pytest_cache", ".ruff_cache", ".tox", "consejos", "parches"}
BINARIOS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg", ".tif", ".tiff",
            ".psd", ".pdf", ".zip", ".7z", ".rar", ".gz", ".tar", ".exe", ".dll", ".so", ".dylib",
            ".obj", ".lib", ".a", ".pdb", ".exp", ".pch", ".ilk", ".wasm",
            ".pyc", ".pyd", ".class", ".jar", ".bin", ".dat", ".db", ".sqlite",
            ".mp3", ".mp4", ".wav", ".ogg", ".mov", ".avi", ".webm", ".mkv", ".flac", ".aac", ".m4a", ".opus", ".m4v",
            ".woff", ".woff2", ".ttf", ".otf", ".eot",
            ".glb", ".gltf", ".onnx", ".pt", ".gguf", ".safetensors", ".pkl", ".npy", ".npz"}
SECRETO = re.compile(r"^(\.env(\..+)?|.+\.(pem|key|p12|pfx|jks|keystore)|id_(rsa|dsa|ecdsa|ed25519)"
                     r"(\.pub)?|\.netrc|\.npmrc|\.pypirc|.*(secret|credential|token).*\.(json|ya?ml|"
                     r"txt|ini|toml|cfg))$", re.IGNORECASE)
MAX_MAPA = 300                  # archivos listados en total; más allá se trunca
SEGUNDOS_MAPA = 5               # tope de tiempo recorriendo carpetas


def log(msg):
    with _IO_LOCK:
        print(f"[antigravity] {msg}", file=sys.stderr)


def valido(clave, valor):
    if clave == "alias":
        return isinstance(valor, dict) and all(
            isinstance(k, str) and isinstance(v, str) and k and v for k, v in valor.items())
    if clave in ("timeout", "limite_argumento"):
        return isinstance(valor, int) and not isinstance(valor, bool) and valor > 0
    return isinstance(valor, str) and valor.strip() != ""


def cargar_config(avisar=True):
    """Valores de fábrica + config.json. Un campo inválido se ignora (con aviso), nunca rompe."""
    cfg = json.loads(json.dumps(DEFECTO))
    try:
        with open(CONFIG_JSON, encoding="utf-8") as f:
            datos = json.load(f)
        if not isinstance(datos, dict):
            raise ValueError("no es un objeto JSON")
    except FileNotFoundError:
        return cfg
    except (OSError, ValueError) as e:
        if avisar:
            log(f"config.json ilegible ({e}); uso los valores de fábrica")
        return cfg
    for clave in DEFECTO:
        if clave not in datos:
            continue
        if valido(clave, datos[clave]):
            cfg[clave] = datos[clave]
        elif avisar:
            log(f"config.json: '{clave}' inválido; uso el valor de fábrica")
    return cfg


def correr(cmd, cwd, timeout):
    r = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=timeout)
    dec = lambda b: b.decode("utf-8", errors="replace")
    return r.returncode, dec(r.stdout), dec(r.stderr)


_correr_real = correr


def parsear_salida_cuota(texto):
    """Parsea la tabla TSV de `agy -p /usage`. Devuelve dict o None si no reconoce."""
    res = {}
    for linea in (texto or "").splitlines():
        partes = [p.strip() for p in linea.split("\t")]
        if len(partes) < 3 or not partes[2].endswith("%"):
            continue
        try:
            pct = int(partes[2][:-1])
        except ValueError:
            continue
        reset = partes[3] if len(partes) >= 4 else ""
        fam, ventana = partes[0].lower(), partes[1].lower()
        pref = "gemini" if "gemini" in fam else ("claude" if "claude" in fam else "")
        suf = "sem" if "weekly" in ventana else ("5h" if ("five" in ventana or "hour" in ventana) else "")
        if pref and suf:
            res[f"{pref}_{suf}_pct"] = pct
            res[f"{pref}_{suf}_reset"] = reset
    if "gemini_sem_pct" not in res:
        return None
    sem_rest_pct = None
    rst = res.get("gemini_sem_reset") or ""
    if rst and not rst.startswith("1970-"):
        try:
            dt_rst = datetime.fromisoformat(rst.replace("Z", "+00:00"))
            horas_rest = max(0.0, min(168.0, (dt_rst - datetime.now(timezone.utc)).total_seconds() / 3600.0))
            sem_rest_pct = round(horas_rest / 168.0 * 100.0, 1)
            res["gemini_sem_horas_rest"] = round(horas_rest, 1)
            res["semana_restante_pct"] = sem_rest_pct
        except ValueError:
            pass
    g_sem = res.get("gemini_sem_pct", 0)
    g_5h = res.get("gemini_5h_pct", 100)
    if g_sem < 20 or g_5h < 20:
        modo = "AHORRO"
    elif g_5h >= 35 and ((sem_rest_pct is not None and g_sem >= sem_rest_pct + 5) or g_sem >= 65):
        modo = "HOLGURA"
    else:
        modo = "NORMAL"
    res["modo_cuota"] = modo
    res["actualizado"] = datetime.now().isoformat(timespec="seconds")
    res["ts"] = round(time.time(), 1)
    return res


def leer_cuota_cache(max_edad_s=None):
    try:
        with open(CUOTA_CACHE_JSON, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or "gemini_sem_pct" not in d:
            return None
        if max_edad_s is not None and (time.time() - float(d.get("ts") or 0)) > max_edad_s:
            return None
        return d
    except (OSError, ValueError, TypeError):
        return None


def refrescar_cuota(timeout=25):
    """Consulta `agy -p /usage` (0 tokens) y actualiza cuota_cache.json."""
    if not os.path.exists(AGY):
        return None
    try:
        rc, out, _ = correr([AGY, "-p", "/usage", "--print-timeout", f"{timeout}s"], None, timeout + 5)
    except Exception:
        return None
    if rc != 0:
        return None
    info = parsear_salida_cuota(out)
    if not info:
        return None
    try:
        with _IO_LOCK:
            tmp_c = f"{CUOTA_CACHE_JSON}.{os.getpid()}.tmp"
            with open(tmp_c, "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=2)
            os.replace(tmp_c, CUOTA_CACHE_JSON)
    except OSError:
        pass
    return info


def refrescar_cuota_bg_si_vieja(max_edad_s=1800):
    if correr is not _correr_real or leer_cuota_cache(max_edad_s=max_edad_s) is not None:
        return
    threading.Thread(target=refrescar_cuota, daemon=True).start()


def formatear_cuota(info):
    if not info:
        return "Cuota: no disponible (verificar sesión en `agy`)"
    hrs = info.get("gemini_sem_horas_rest")
    sem_txt = f"{hrs / 24:.1f} d restantes ({info.get('semana_restante_pct', '?')}% de semana)" if hrs is not None else (info.get("gemini_sem_reset") or "?")
    modo = info.get("modo_cuota", "NORMAL")
    rec = {
        "HOLGURA": "Sobra cuota semanal -> delegar más tareas (--modo pruebas|logs|sintesis, --modo verificar-neon, tandas paralelas y bolsa Sonnet/Opus)",
        "NORMAL": "Ritmo equilibrado -> mantener los 5 escalones habituales",
        "AHORRO": "Ventana ajustada -> priorizar Hydrogen estándar o cambiar a --modelo sonnet (bolsa Claude/GPT separada)",
    }.get(modo, "")
    return (
        f"Bolsa Gemini     : {info.get('gemini_sem_pct', '?')}% semanal ({sem_txt}) · "
        f"{info.get('gemini_5h_pct', '?')}% ventana 5h (reinicia {info.get('gemini_5h_reset', '?')})\n"
        f"Bolsa Claude/GPT : {info.get('claude_sem_pct', '?')}% semanal · "
        f"{info.get('claude_5h_pct', '?')}% ventana 5h\n"
        f"Estado de cuota  : {modo} — {rec}"
    )


def mostrar_cuota(crudo=False):
    info = refrescar_cuota() or leer_cuota_cache()
    if not info:
        log("no se pudo consultar `/usage` en agy")
        return 2
    if crudo:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(formatear_cuota(info))
    return 0


def estado(modelo_defecto):
    if not os.path.exists(AGY):
        log(f"no se encontró agy ({AGY}). Instalarlo desde https://antigravity.google/cli")
        return 2
    try:
        _, ver, _ = correr([AGY, "--version"], None, 30)
        rc, out, err = correr([AGY, "models"], None, 90)
    except subprocess.TimeoutExpired:
        log("agy no respondió a tiempo")
        return 3
    print(f"agy {ver.strip()}  ({AGY})")
    print(f"modelo por defecto: {modelo_defecto}")
    info_c = refrescar_cuota() or leer_cuota_cache()
    if info_c:
        print(formatear_cuota(info_c))
        print("-" * 60)
    print(out.strip() or err.strip())
    if rc != 0:
        log("`agy models` falló: probablemente falta iniciar sesión (abrir `agy` y loguearse)")
        return 2
    if modelo_defecto not in out:
        log(f"OJO: el modelo por defecto {modelo_defecto} no aparece en la lista")
    return 0


def migrar_cabecera():
    """uso.csv de antes de --etiqueta tiene 13 columnas: cambia solo la línea 1. Las filas viejas
    quedan sin etiqueta (csv.DictReader les da None) y no se reescriben."""
    with open(USO_CSV, encoding="utf-8", newline="") as f:
        primera = f.readline()
        if primera.rstrip("\r\n").split(",") != CABECERA[:-1]:
            return
        resto = f.read()
    fin = primera[len(primera.rstrip("\r\n")):] or "\r\n"
    tmp = f"{USO_CSV}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(",".join(CABECERA) + fin + resto)
    os.replace(tmp, USO_CSV)


def registrar(fila):
    try:
        with _IO_LOCK:
            nuevo = not os.path.exists(USO_CSV)
            if not nuevo:
                try:
                    migrar_cabecera()
                except OSError:
                    pass
            with open(USO_CSV, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if nuevo:
                    w.writerow(CABECERA)
                w.writerow(fila)
    except OSError:
        pass


def fuera_de(cwd, p):
    """True si p queda fuera de cwd. Normaliza los dos lados: sin eso, '/' o un separador final en cwd
    daban falso «fuera» y un '..' léxico (C:\\dir\\..\\x) pasaba por «dentro» (revisión de Argon, 2026-11-28)."""
    try:
        c = os.path.normpath(cwd)
        return os.path.commonpath([c, os.path.normpath(p)]) != c
    except ValueError:  # otra unidad (C: vs H:)
        return True


# Herramientas de agy que escriben archivos. Si agy deniega una, el workspace no admite edición por agy
# y el rescate «solo read_file» no sirve (sonda 2026-11-28: reabrió la conversación sin historial y
# terminó en un falso exit 0 «SIN CAMBIOS»).
_HERRAMIENTA_ESCRITURA = re.compile(r"write|replace|edit|create", re.I)


def escritura_bloqueada(rechazadas):
    """True si entre las acciones denegadas (texto 'a,b,c' o lista) hay una herramienta de escritura."""
    nombres = rechazadas.split(",") if isinstance(rechazadas, str) else list(rechazadas or [])
    return any(_HERRAMIENTA_ESCRITURA.search(str(n)) for n in nombres)


VETOS_ESCRITURA_JSON = os.path.join(DIR, "vetos_escritura.json")
_TTL_VETO_ESCRITURA = 7 * 86400


def _leer_vetos_escritura():
    try:
        with open(VETOS_ESCRITURA_JSON, "r", encoding="utf-8") as f:
            datos = json.load(f)
        if not isinstance(datos, dict):
            return {}
    except (OSError, ValueError):
        return {}
    ahora = time.time()
    return {k: v for k, v in datos.items()
            if isinstance(v, dict) and ahora - float(v.get("ts") or 0) <= _TTL_VETO_ESCRITURA}


def _guardar_veto_escritura(cwd, motivo="write_file"):
    """Cachea por workspace real que agy -p rechazó write_file para evitar reintentos lentos (TTL 7 días)."""
    try:
        clave = os.path.normcase(os.path.realpath(cwd))
    except OSError:
        return
    with _IO_LOCK:
        datos = _leer_vetos_escritura()
        datos[clave] = {"ts": round(time.time(), 1), "motivo": str(motivo or "write_file")[:80]}
        tmp = f"{VETOS_ESCRITURA_JSON}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(datos, f, ensure_ascii=False, indent=2)
            os.replace(tmp, VETOS_ESCRITURA_JSON)
        except OSError:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass


def agy_veta_escritura(cwd):
    """True si agy -p deniega write_file en cwd: todo ~/.claude (sondas 2026-11-28, incluye junctions)
    o un workspace donde ya falló write_file recientemente (vetos_escritura.json)."""
    try:
        real = os.path.realpath(cwd)
        if not fuera_de(os.path.realpath(os.path.expanduser("~/.claude")), real):
            return True
        return os.path.normcase(real) in _leer_vetos_escritura()
    except (ValueError, OSError):
        return False


def es_secreto(nombre):
    return bool(SECRETO.match(nombre))


def contar_lineas(p):
    """Líneas de un archivo de texto, o None si es binario o no se puede leer."""
    if os.path.splitext(p)[1].lower() in BINARIOS:
        return None
    try:
        with open(p, "rb") as f:
            bloque = f.read(8192)
            if b"\0" in bloque:
                return None
            n, ultimo = 0, b""
            while bloque:
                n += bloque.count(b"\n")
                ultimo = bloque[-1:]
                bloque = f.read(1 << 20)
    except OSError:
        return None
    return n + (1 if ultimo and ultimo != b"\n" else 0)


def mapa_carpeta(raiz, cupo, sangria):
    """Archivos de texto bajo raiz, '<sangria>- rel (N líneas)', sin carpetas omitidas, binarios
    ni secretos. Devuelve (filas, archivos, líneas, truncado)."""
    filas, archivos, total, limite = [], 0, 0, time.time() + SEGUNDOS_MAPA
    for actual, carpetas, nombres in os.walk(raiz):
        carpetas[:] = sorted(c for c in carpetas if c not in OMITIR_CARPETAS
                             and not getattr(os.path, "isjunction", lambda _: False)(os.path.join(actual, c)))
        for nombre in sorted(nombres):
            if es_secreto(nombre):
                continue
            p = os.path.join(actual, nombre)
            n = contar_lineas(p)
            if n is None:
                continue
            if archivos >= cupo or time.time() > limite:
                return filas, archivos, total, True
            archivos, total = archivos + 1, total + n
            filas.append(f"{sangria}- {os.path.relpath(p, raiz)} ({n} líneas)")
    return filas, archivos, total, False


def resumen_mapa(archivos, total, truncado):
    return (f"{archivos} archivos de texto, {total} líneas"
            + ("; mapa TRUNCADO: acotar con rutas más concretas" if truncado else ""))


def parsear(out):
    """JSON de agy: una línea que lo sea (de la última hacia atrás) o, si no, del primer '{' al último '}'."""
    texto = out.strip()
    for linea in [texto] + texto.splitlines()[::-1]:
        if linea.startswith("{"):
            try:
                datos = json.loads(linea)
                if isinstance(datos, dict):
                    return datos
            except ValueError:
                pass
    i, j = texto.find("{"), texto.rfind("}")
    if 0 <= i < j:
        try:
            datos = json.loads(texto[i:j + 1])
            if isinstance(datos, dict):
                return datos
        except ValueError:
            pass
    return None


def json_final(texto):
    """Objeto JSON con el que termina texto (agy pone el de `finish` al final, a veces tras texto libre)."""
    dec, fin = json.JSONDecoder(), len(texto.rstrip())
    for m in re.finditer(r"\{", texto):
        try:
            datos, j = dec.raw_decode(texto, m.start())
        except ValueError:
            continue
        if isinstance(datos, dict) and j >= fin:
            return datos
    return None


def limpiar_esquema(respuesta):
    """Con --esquema: solo el JSON, sin las claves que agy añade a `finish`. Sin JSON, tal cual."""
    datos = json_final(respuesta) or parsear(respuesta)
    if datos is None:
        log("--esquema: la respuesta no trae JSON; se imprime tal cual")
        return respuesta
    if respuesta.strip()[:1] != "{":
        log("--esquema: agy devolvió texto libre antes del JSON; se descartó (solo vale el JSON)")
    for k in SINTETICAS:
        datos.pop(k, None)
    return json.dumps(datos, ensure_ascii=False, indent=1)


def resolver_esquema(esquema, cwd):
    """--esquema: JSON en línea tal cual. Una ruta: la absoluta del primer archivo que exista entre
    la ruta absoluta, esquemas/ de la skill y --cwd (agy corre ahí). La skill va antes que el
    proyecto para que un triaje.json del proyecto no pise el esquema. Sin archivo: tal cual."""
    if esquema.lstrip().startswith("{"):
        return esquema
    for p in (esquema, os.path.join(DIR, "esquemas", esquema), os.path.join(cwd, esquema)):
        if os.path.isabs(p) and os.path.isfile(p):
            return os.path.abspath(p)
    log(f"--esquema: no se encontró el archivo {esquema}; se pasa a agy tal cual")
    return esquema


def fila_uso(cwd, modelo, codigo, status, segundos, u, rechazadas, conv, etiqueta=""):
    return [datetime.now().isoformat(timespec="seconds"), cwd, modelo, codigo, status,
            round(segundos or 0, 1), u.get("input_tokens", ""), u.get("output_tokens", ""),
            u.get("thinking_tokens", ""), u.get("cache_read_tokens", ""), u.get("total_tokens", ""),
            rechazadas, conv, etiqueta]


def familia(modelo):
    """carbon / argon / neon / hydrogen / flash / opus / sonnet / gpt / otro."""
    m = (modelo or "").lower()
    for nombre in ("carbon", "argon", "neon", "hydrogen", "flash"):
        if nombre in m:
            return nombre
    if m == "gemini-pro-orchestrator":
        return "carbon"
    if "opus" in m:
        return "opus"
    if "sonnet" in m:
        return "sonnet"
    if "gpt-oss" in m or m.startswith("gpt"):
        return "gpt"
    return "otro"


def clasificar_tarea(etiqueta, esquema, instruccion, modo=""):
    """Escalón correspondiente (2026-11-25): carbon (frontera máxima/seguridad/plan o diff extremo),
    argon (planes, diffs críticos, 2.ª opinión), neon (diffs menores/sutiles, pruebas, desempate), flash o hydrogen."""
    etiq, esq = (etiqueta or "").lower(), (esquema or "").lower()
    m = (modo or "").lower()
    texto = (instruccion or "").lower()[:400]
    if any(c in etiq for c in CLAVES_CARBON) or m == "verificar-carbon":
        return "carbon"
    if m in ("verificar-argon", "implementar-argon", "parche-argon"):
        return "argon"
    if m in ("verificar-neon", "pruebas", "implementar", "arreglo", "parche", "plan", "responder"):
        return "neon"
    if any(s in esq for s in ESQUEMAS_NIVEL_CLAUDE):
        return "argon" if "argon" in etiq and "fallback" not in etiq else "neon"
    if "revision_plan" in esq or "postura" in esq:
        return "argon"
    if "pruebas.json" in esq or any(c in etiq for c in CLAVES_NEON):
        return "neon"
    if any(c in etiq for c in CLAVES_ARGON):
        return "argon"
    if "verificacion_h" in esq or etiq.startswith("verificacion"):
        return "hydrogen"
    if any(f in texto for f in FRASES_ARGON):
        return "argon"
    if any(c in etiq for c in CLAVES_FLASH):
        return "flash"
    return "hydrogen"


def veredicto(esperado, usado, seleccion, etiqueta):
    fam = familia(usado)
    etiq = (etiqueta or "").lower()
    if "fallback" in seleccion:
        v = "OK (fallback por cuota 429)"
    elif fam == esperado or (esperado == "flash" and fam == "hydrogen") or (esperado == "argon" and fam == "carbon"):
        v = "OK"
    elif (esperado == "neon" and fam == "argon") or (
            esperado == "argon" and fam == "neon"
            and re.search(r"neon-(high|xhigh)|orchestrator-neon", (usado or "").lower())):
        v = "OK (Neon high y Argon equivalentes, cuotas distintas)"
    elif (esperado == "hydrogen" and fam == "neon"
          and any(k in etiq for k in ("verificacion", "diagnostico", "consistencia", "revision-rf", "sintesis", "prueba"))):
        v = "OK"
    elif esperado == "hydrogen" and fam == "carbon" and etiq.startswith("prueba"):
        v = "OK"
    elif fam in ("opus", "sonnet") and (
        esperado in ("carbon", "argon", "neon")
        or any(k in etiq for k in ("revision", "auditoria", "segunda-opinion", "postura", "desempate",
                                   "verificacion", "diagnostico", "consistencia", "sintesis", "cruzada", "prueba"))
    ):
        v = "OK"
    elif fam == "gpt" and (esperado in ("hydrogen", "neon", "flash") or etiq.startswith("prueba")):
        v = "OK"
    elif fam in ("opus", "sonnet"):
        v = "AVISO: Opus/Sonnet (bolsa Claude/GPT limitada) en exploración básica (usar Hydrogen)"
    elif fam == "carbon":
        v = "REVISAR: Carbon gastado en tarea no crítica (usar Hydrogen, Neon o Argon)"
    elif fam == "argon" and esperado != "carbon":
        v = "REVISAR: Argon gastado en tarea no crítica (usar Hydrogen o Neon)"
    elif esperado == "carbon" and fam == "argon":
        v = "AVISO: tarea Carbon resuelta con Argon"
    elif esperado == "carbon":
        v = "REVISAR: auditoría/plan Carbon sin Carbon ni Argon"
    elif esperado == "argon":
        v = "REVISAR: plan/diff/segunda opinión sin Argon"
    elif esperado == "neon" and fam == "hydrogen":
        v = "AVISO: tarea Neon resuelta con Hydrogen"
    elif fam == "neon":
        v = "AVISO: Neon en tarea básica (Hydrogen sobra para explorar)"
    elif esperado == "hydrogen" and fam == "flash":
        v = "AVISO: Flash en lectura con criterio (escalón 1 = Hydrogen)"
    else:
        v = "AVISO: modelo fuera de los escalones Gemini"
    return v + ("; sin --etiqueta" if not etiqueta else "")


def registrar_auditoria(cwd, pedido, seleccion, usado, codigo, etiqueta, esquema, seguir, instruccion):
    """Fila en auditoria.csv. Nunca rompe la llamada si no puede escribir."""
    try:
        sel = seleccion or ""
        modo_sel = sel[5:].split("->", 1)[0] if sel.startswith("modo-") else ""
        esperado = clasificar_tarea(etiqueta, esquema, instruccion, modo_sel)
        fila = [datetime.now().isoformat(timespec="seconds"), cwd, pedido or "(omitido)", seleccion,
                usado, esperado, veredicto(esperado, usado, seleccion, etiqueta), codigo,
                etiqueta, os.path.basename(esquema or ""), "si" if seguir else "no",
                " ".join((instruccion or "").split())[:160]]
        with _IO_LOCK:
            nuevo = not os.path.exists(AUDITORIA_CSV)
            with open(AUDITORIA_CSV, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if nuevo:
                    w.writerow(CABECERA_AUDITORIA)
                w.writerow(fila)
    except OSError:
        pass


def rescatar(modelo, conv, cwd, add_dirs, crudo, etiqueta=""):
    """Tras PRINT_TIMEOUT: en la misma conversación, pide lo ya leído sin más view_file."""
    cmd = [AGY, "-p", RESCATE, "--model", modelo, "--output-format", "json",
           "--print-timeout", "60s", "--disable-slash-commands", "--conversation", conv]
    for d in add_dirs:
        if os.path.isdir(d):
            cmd += ["--add-dir", d]
    t0 = time.time()
    try:
        rc, out, err = correr(cmd, cwd, 120)
    except subprocess.TimeoutExpired:
        log("el rescate tampoco respondió a tiempo")
        registrar(fila_uso(cwd, modelo, 5, "RESCATE_TIMEOUT", time.time() - t0, {}, "", conv, etiqueta))
        return
    datos = parsear(out)
    if rc != 0 or datos is None:
        log(f"el rescate falló (exit {rc}). stderr: {err.strip()[-300:] or '(vacío)'}")
        return
    respuesta = (datos.get("response") or "").strip()
    u = datos.get("usage") or {}
    registrar(fila_uso(cwd, modelo, 0 if respuesta else 4, "RESCATE" if respuesta else "RESCATE_VACIO",
                       datos.get("duration_seconds"), u, "", conv, etiqueta))
    if crudo:
        print(json.dumps(datos, ensure_ascii=False, indent=1))
    elif respuesta:
        print(respuesta)
    log(f"rescate: {u.get('total_tokens', '?')} tokens (entrada {u.get('input_tokens', '?')}, "
        f"salida {u.get('output_tokens', '?')}, caché {u.get('cache_read_tokens', 0)}) · "
        f"{datos.get('duration_seconds') or 0:.1f} s")
    if respuesta:
        log("AVISO: lo de arriba es una respuesta PARCIAL rescatada tras PRINT_TIMEOUT (solo lo que "
            "alcanzó a leer): verificar las citas y delegar los archivos pendientes en otra llamada "
            "con menos archivos (5-8)")
    else:
        log("el rescate volvió vacío: repetir con menos archivos (5-8 por llamada) o más --timeout")


def correr_git(args, cwd):
    r = subprocess.run(["git"] + args, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    dec = lambda b: b.decode("utf-8", errors="replace")
    return r.returncode, dec(r.stdout), dec(r.stderr)


def filtrar_diff_secretos(texto):
    """Omite bloques diff --git que apunten a archivos secretos para que nunca salgan."""
    partes = re.split(r"(?m)(?=^diff --git )", texto)
    limpias = []
    for bloque in partes:
        m = re.match(r"^diff --git a/(.+?) b/(.+)\r?$", bloque, re.M)
        if m and (es_secreto(os.path.basename(m.group(1))) or es_secreto(os.path.basename(m.group(2)))):
            log(f"omitido diff de archivo secreto (no sale hacia Google): {m.group(2)}")
            continue
        limpias.append(bloque)
    return "".join(limpias)


def obtener_git_diff(cwd, ref):
    if ref and ref.startswith("-"):
        log(f"--diff-ref inválido: {ref}")
        return None, 3
    ref_real = ref or "HEAD"
    rc, out, err = correr_git(["diff", ref_real], cwd)
    if rc != 0 and not ref:
        rc2, out2, err2 = correr_git(["diff"], cwd)
        if rc2 == 0:
            rc, out, err = rc2, out2, err2
    if rc != 0:
        log(f"--git-diff falló (exit {rc}): {(err or out).strip()[-300:] or '(sin git)'}")
        return None, 3
    return filtrar_diff_secretos(out).encode("utf-8"), 0


def _recolectar_archivos_lote(rutas, cwd):
    """Expande carpetas a archivos de texto (hasta MAX_ARCHIVOS_LOTE) para --lote. Devuelve (archivos, codigo_err)."""
    objetivos = [r for r in rutas if r != "-"] or ["."]
    vistos, archivos = set(), []
    for ruta in objetivos:
        p = os.path.abspath(os.path.join(cwd, ruta))
        if not os.path.exists(p):
            log(f"no existe: {ruta}")
            return [], 3
        if os.path.isfile(p):
            if es_secreto(os.path.basename(p)):
                log(f"omitido (parece un archivo de secretos; no sale hacia Google): {ruta}")
                continue
            if p not in vistos:
                vistos.add(p)
                archivos.append(p)
            continue
        for actual, carpetas, nombres in os.walk(p):
            carpetas[:] = sorted(c for c in carpetas if c not in OMITIR_CARPETAS
                                 and not getattr(os.path, "isjunction", lambda _: False)(os.path.join(actual, c)))
            for nombre in sorted(nombres):
                if es_secreto(nombre):
                    continue
                fp = os.path.abspath(os.path.join(actual, nombre))
                if fp in vistos or contar_lineas(fp) is None:
                    continue
                vistos.add(fp)
                archivos.append(fp)
                if len(archivos) >= MAX_ARCHIVOS_LOTE:
                    log(f"--lote: tope de {MAX_ARCHIVOS_LOTE} archivos alcanzado; acotar con rutas concretas")
                    return archivos, 0
    return archivos, 0


def _ejecutar_una(cfg, a, cwd, modelo, seleccion, etiqueta, esquema, rutas_lote, stdin_bytes, diff_bytes,
                  capturar=False):
    tmp = None
    add_dirs, material = [], []
    pedido_aud = a.modelo or (f"modo:{a.modo}" if a.modo else None)
    try:
        cupo = MAX_MAPA
        if stdin_bytes is not None:
            tmp = tmp or tempfile.mkdtemp(prefix="agy_delegar_")
            entrada = os.path.join(tmp, "entrada.txt")
            with open(entrada, "wb") as f:
                f.write(stdin_bytes)
            material.append(f"{entrada} ({contar_lineas(entrada) or 0} líneas; material pasado "
                            "por el agente; citar como entrada.txt:línea)")
            add_dirs.append(tmp)
        if diff_bytes is not None:
            tmp = tmp or tempfile.mkdtemp(prefix="agy_delegar_")
            nombre_diff = "git_diff.diff" if stdin_bytes is not None else "entrada.txt"
            ruta_diff = os.path.join(tmp, nombre_diff)
            with open(ruta_diff, "wb") as f:
                f.write(diff_bytes)
            material.append(f"{ruta_diff} ({contar_lineas(ruta_diff) or 0} líneas; git diff generado en {cwd}; "
                            f"citar como {nombre_diff}:línea)")
            add_dirs.append(tmp)
        for ruta in rutas_lote:
            if ruta == "-":
                continue
            p = os.path.abspath(os.path.join(cwd, ruta))
            if not os.path.exists(p):
                log(f"no existe: {ruta}")
                return 3, "", 0.0, 0
            if os.path.isfile(p) and es_secreto(os.path.basename(p)):
                log(f"omitido (parece un archivo de secretos; no sale hacia Google): {ruta}")
                continue
            if os.path.isdir(p):
                filas, archivos, total, truncado = mapa_carpeta(p, cupo, "    ")
                cupo -= archivos
                material.append(f"{p}{os.sep} (carpeta: {resumen_mapa(archivos, total, truncado)})"
                                + "".join(f"\n{f}" for f in filas))
            else:
                n = contar_lineas(p)
                material.append(f"{p} ({n} líneas)" if n is not None else f"{p} (binario)")
            if fuera_de(cwd, p):
                add_dirs.append(p if os.path.isdir(p) else os.path.dirname(p))

        tarea = a.instruccion + getattr(a, "sufijo", "")
        if material:
            tarea += "\n\nMaterial a revisar:\n" + "\n".join(f"- {m}" for m in material)
        elif not rutas_lote and not a.seguir and stdin_bytes is None and diff_bytes is None:
            filas, archivos, total, truncado = mapa_carpeta(cwd, MAX_MAPA, "")
            if filas:
                tarea += (f"\n\nMapa del workspace {cwd} ({resumen_mapa(archivos, total, truncado)}; "
                          "rutas relativas a él):\n" + "\n".join(filas))
        regla_esq = getattr(a, "regla_esquema", None) or REGLA_ESQUEMA
        refuerzo_claude = ""
        cierre_claude = ""
        if not getattr(a, "contrato", None) and familia(modelo) in ("sonnet", "opus"):
            refuerzo_claude = (
                "RESTRICCIÓN ESTRICTA DE ESTA SESIÓN: `run_command`, bash, terminal y cualquier herramienta "
                "de edición están BLOQUEADAS en este modo; llamar una abortará este turno. Usa ÚNICAMENTE "
                "`read_file` (o `view_file`) en paralelo sobre rutas del workspace o de 'Material a revisar'.\n\n"
            )
            cierre_claude = (
                "\n\n[RECORDATORIO FINAL: NO llames a run_command/bash/terminal ni edites archivos "
                "(están BLOQUEADOS y abortan el turno). Usa SOLO read_file y emite la respuesta.]"
            )
        contrato = (refuerzo_claude + (getattr(a, "contrato", None) or cfg["contrato"]).rstrip()
                    + (" " + regla_esq if esquema else "") + "\n\nTAREA:\n")
        tarea_completa = tarea + cierre_claude
        prompt = contrato + tarea_completa
        if len(prompt) > cfg["limite_argumento"]:
            tmp = tmp or tempfile.mkdtemp(prefix="agy_delegar_")
            larga = os.path.join(tmp, "instruccion.txt")
            with open(larga, "w", encoding="utf-8") as f:
                f.write(tarea_completa)
            add_dirs.append(tmp)
            prompt = contrato + f"La tarea completa está en {larga}: léela y cúmplela." + cierre_claude

        cmd = [AGY, "-p", prompt, "--model", modelo, "--output-format", "json",
               "--print-timeout", f"{a.timeout}s", "--disable-slash-commands"]
        for d in dict.fromkeys(add_dirs):
            cmd += ["--add-dir", d]
        if a.seguir:
            cmd += ["--conversation", a.seguir]
        if esquema:
            cmd += ["--json-schema", resolver_esquema(esquema, cwd)]

        def auditar(codigo, mod_usado, sel_usada, etiq_usada):
            registrar_auditoria(cwd, pedido_aud, sel_usada, mod_usado, codigo, etiq_usada,
                                esquema, a.seguir, a.instruccion)
            return codigo

        mod_actual, sel_actual, etiq_actual = modelo, seleccion, etiqueta
        etiqueta_base = etiqueta
        fue_rescate_rechazada = False
        ya_registro_rechazo = False
        refrescar_cuota_bg_si_vieja(1800)
        t0 = time.time()
        try:
            rc, out, err = correr(cmd, cwd, a.timeout + 60)
            intento_arranque = 1
            while rc != 0 and not a.seguir and intento_arranque < 3:
                texto_arr = f"{err or ''} {out or ''}".lower()
                if ("empty conversation id" not in texto_arr
                        and "failed to start conversation" not in texto_arr):
                    break
                log(f"fallo transitorio al abrir conversación (intento {intento_arranque}/3); reintentando…")
                time.sleep(1.5 * intento_arranque)
                intento_arranque += 1
                t0 = time.time()
                rc, out, err = correr(cmd, cwd, a.timeout + 60)
        except subprocess.TimeoutExpired:
            dur = time.time() - t0
            log(f"tiempo agotado ({a.timeout} s); acotar la tarea o subir --timeout")
            registrar(fila_uso(cwd, mod_actual, 5, "TIMEOUT", dur, {}, "", "", etiq_actual))
            return auditar(5, mod_actual, sel_actual, etiq_actual), "", dur, 0

        datos = parsear(out)
        probadas = {familia(mod_actual)}
        while (rc != 0 or datos is None) and not a.seguir:
            texto_err = f"{err or ''} {out or ''}"
            es_cuota = ("RESOURCE_EXHAUSTED" in texto_err or '"error_code":429' in texto_err
                        or "increase your limits" in texto_err)
            if not es_cuota:
                break
            # Cascada por familia (ORDEN_FALLBACK): Neon y Argon se cubren entre sí (cuotas
            # distintas, nivel equivalente); los modos que escriben código no bajan a Flash.
            sin_flash = getattr(a, "sin_flash", False)
            sig_fam = next((f for f in ORDEN_FALLBACK.get(familia(mod_actual), ())
                            if f not in probadas and not (sin_flash and f == "flash")), None)
            if sig_fam is None:
                break
            probadas.add(sig_fam)
            siguiente = cfg["alias"].get(*ALIAS_FALLBACK[sig_fam])
            sufijo = f"fallback-{sig_fam}"
            detalle_prev = " ".join((err or out or "").split())[-200:]
            registrar(fila_uso(cwd, mod_actual, 3, f"FALLO rc={rc}: {detalle_prev}",
                               time.time() - t0, (datos or {}).get("usage") or {}, "",
                               (datos or {}).get("conversation_id", ""), etiq_actual))
            log(f"cuota agotada en {mod_actual} (429 RESOURCE_EXHAUSTED); reintentando automáticamente con {siguiente}…")
            mod_actual = siguiente
            sel_actual = f"{sel_actual}->{sufijo}"
            etiq_actual = (f"{etiqueta_base}-{sufijo}" if etiqueta_base else sufijo)[:40]
            cmd[cmd.index("--model") + 1] = mod_actual
            t0 = time.time()
            try:
                rc, out, err = correr(cmd, cwd, a.timeout + 60)
            except subprocess.TimeoutExpired:
                dur = time.time() - t0
                log(f"tiempo agotado en fallback {mod_actual} ({a.timeout} s)")
                registrar(fila_uso(cwd, mod_actual, 5, "TIMEOUT", dur, {}, "", "", etiq_actual))
                return auditar(5, mod_actual, sel_actual, etiq_actual), "", dur, 0
            datos = parsear(out)

        if (rc == 0 and datos is not None and datos.get("status") == "SUCCESS"
                and not (datos.get("response") or "").strip()
                and datos.get("denied_actions") and datos.get("conversation_id") and not a.seguir
                and not (getattr(a, "rescate_rechazada", None) is RESCATE_RECHAZADA_ESCRITURA
                         and escritura_bloqueada([d.get("action", "") for d in datos["denied_actions"]]))):
            # (en modo escritura con la escritura denegada no hay rescate: flujo_implementar pasa a parche)
            conv_prev = datos.get("conversation_id") or ""
            rech_prev = ",".join(d.get("action", "?") for d in datos.get("denied_actions") or [])
            registrar(fila_uso(cwd, mod_actual, 4, "RECHAZADA_REINTENTO",
                               datos.get("duration_seconds") or 0, datos.get("usage") or {},
                               rech_prev, conv_prev, etiq_actual))
            ya_registro_rechazo = True
            log(f"respuesta vacía por acciones bloqueadas ({rech_prev}); reintentando 1 vez en la misma conversación solo con read_file…")
            timeout_re = min(a.timeout, 600)
            prompt_re = ((getattr(a, "rescate_rechazada", None) or RESCATE_RECHAZADA)
                         + (" " + regla_esq if esquema else ""))
            cmd_re = [AGY, "-p", prompt_re, "--model", mod_actual, "--output-format", "json",
                      "--print-timeout", f"{timeout_re}s", "--disable-slash-commands",
                      "--conversation", conv_prev]
            for d_add in dict.fromkeys(add_dirs):
                if os.path.isdir(d_add):
                    cmd_re += ["--add-dir", d_add]
            if esquema:
                cmd_re += ["--json-schema", resolver_esquema(esquema, cwd)]
            try:
                rc2, out2, err2 = correr(cmd_re, cwd, timeout_re + 60)
                datos2 = parsear(out2) if rc2 == 0 else None
                if datos2 is not None and (datos2.get("response") or "").strip():
                    datos = datos2
                    err = err2
                    sel_actual = f"{sel_actual}->rescate-rechazada"
                    fue_rescate_rechazada = True
                    ya_registro_rechazo = False
                elif datos2 is not None:
                    datos = datos2
                    err = err2
                    ya_registro_rechazo = False
            except subprocess.TimeoutExpired:
                pass
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)

    if rc != 0 or datos is None:
        dur = time.time() - t0
        log(f"agy falló (exit {rc}). stderr: {err.strip()[-800:] or '(vacío)'}")
        detalle = " ".join((err or out or "").split())[-200:]
        if "mime types are supported" in f"{err or ''} {out or ''}".lower():
            log("pista: agy intentó abrir un archivo binario o multimedia no soportado con read_file; excluye esa ruta")
        registrar(fila_uso(cwd, mod_actual, 3, f"FALLO rc={rc}" + (f": {detalle}" if detalle else ""),
                           dur, (datos or {}).get("usage") or {}, "",
                           (datos or {}).get("conversation_id", ""), etiq_actual))
        return auditar(3, mod_actual, sel_actual, etiq_actual), "", dur, 0

    respuesta = (datos.get("response") or "").strip()
    u = datos.get("usage") or {}
    rechazadas = ",".join(d.get("action", "?") for d in datos.get("denied_actions") or [])
    status = datos.get("status", "?")
    status_orig = status
    conv = datos.get("conversation_id", "")
    dur_proc = max(0.0, time.time() - t0)
    dur_agy = datos.get("duration_seconds")
    if isinstance(dur_agy, (int, float)) and 0 < dur_agy <= a.timeout + 120:
        duracion = float(dur_agy)
    else:
        duracion = min(dur_proc, float(a.timeout + 60))
    ULTIMA.update(conv=conv, modelo=mod_actual, seleccion=sel_actual, rechazadas=rechazadas)

    # agy 1.4.2 devuelve rc 0, SUCCESS y response vacía también cuando se agota --print-timeout;
    # agy también ha devuelto status ERROR con response válida completa (2026-11-16).
    if status != "SUCCESS":
        if respuesta:
            codigo, status = 0, ("RESCATE_RECHAZADA" if fue_rescate_rechazada else f"{status}_RESCATADA")
        else:
            codigo = 3
    elif respuesta:
        codigo = 0
        if fue_rescate_rechazada:
            status = "RESCATE_RECHAZADA"
    elif rechazadas:
        codigo = 4
    elif duracion >= a.timeout - 10 or time.time() - t0 >= a.timeout - 5:
        codigo, status = 5, "PRINT_TIMEOUT"
    else:
        codigo = 4
    if not ya_registro_rechazo:
        registrar(fila_uso(cwd, mod_actual, codigo, status, duracion, u, rechazadas, conv, etiq_actual))

    salida_final = ""
    if a.crudo:
        salida_final = json.dumps(datos, ensure_ascii=False, indent=1)
    elif respuesta:
        salida_final = limpiar_esquema(respuesta) if esquema else respuesta
    if salida_final and not capturar:
        print(salida_final)

    tok_tot = int(u.get("total_tokens") or 0) if str(u.get("total_tokens") or "").isdigit() else 0
    log(f"{mod_actual} · {u.get('total_tokens', '?')} tokens en Antigravity (entrada "
        f"{u.get('input_tokens', '?')}, salida {u.get('output_tokens', '?')}, caché "
        f"{u.get('cache_read_tokens', 0)}) · {duracion:.1f} s · conversación {conv} (para --seguir)")
    if codigo == 3:
        log(f"status {status}: {err.strip()[-500:]}")
    elif status_orig != "SUCCESS" and respuesta:
        log(f"AVISO: agy devolvió status {status_orig} pero entregó respuesta ({len(respuesta)} chars); devuelto exit 0")
    elif (codigo == 4 and rechazadas and getattr(a, "rescate_rechazada", None) is RESCATE_RECHAZADA_ESCRITURA
          and escritura_bloqueada(rechazadas)):
        log(f"agy denegó la escritura en este workspace ({rechazadas}): no admite edición por agy; "
            "usar --modo parche --aplicar (el script escribe el diff validado)")
    elif codigo == 4 and rechazadas:
        log(f"respuesta vacía porque agy intentó usar acciones bloqueadas en solo lectura: {rechazadas}")
    elif codigo == 4:
        log("respuesta vacía (sin acciones rechazadas ni tiempo agotado): reformular la tarea más "
            "concreta, o hacerla el agente directo")
    elif codigo == 5:
        log(f"PRINT_TIMEOUT: se agotó --print-timeout ({a.timeout} s) mientras leía, antes de "
            "responder. Causa típica: demasiados archivos en una llamada (usar 5-8)")
        if conv:
            log("pidiendo en la misma conversación lo que alcanzó a leer (rescate, máx. 60 s)…")
            rescatar(mod_actual, conv, cwd, add_dirs, a.crudo, etiq_actual)
    elif rechazadas:
        log(f"acciones rechazadas (solo lectura): {rechazadas}")
    return auditar(codigo, mod_actual, sel_actual, etiq_actual), salida_final, duracion, tok_tot


# ---------------------------------------------------------------------------------------------
# Flujos que escriben código (2026-11-28): el agente que delega solo lee el informe y el diff
# exacto, sin redactar ni releer los archivos.
# ---------------------------------------------------------------------------------------------
def _modulo_parche():
    if DIR not in sys.path:
        sys.path.insert(0, DIR)
    import agy_parche
    return agy_parche


def _es_propio(p):
    """Archivos que escribe este mismo script (uso.csv, auditoria.csv, cuota_cache.json): no cuentan
    como cambios del modelo cuando --cwd es la carpeta de la skill."""
    return os.path.normcase(os.path.abspath(p)) in {
        os.path.normcase(x) for x in (USO_CSV, AUDITORIA_CSV, CUOTA_CACHE_JSON)}


def tipo_flujo(esquema):
    base = os.path.basename(str(esquema or "")).lower()
    return {"parche.json": "parche", "implementacion.json": "implementar"}.get(base, "")


def _cargar_json(txt):
    txt = (txt or "").strip()
    try:
        return json.loads(txt)
    except ValueError:
        i, j = txt.find("{"), txt.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(txt[i:j + 1])
            except ValueError:
                pass
    return None


def _informe_campos(obj):
    filas = []
    for clave, titulo in CAMPOS_INFORME:
        v = obj.get(clave) if isinstance(obj, dict) else None
        if not v:
            continue
        if isinstance(v, list):
            filas.append(f"{titulo}:")
            filas += [f"  - {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for x in v]
        else:
            filas.append(f"{titulo}: {v}")
    return filas


def _nombre_salida(etiqueta):
    return (f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-"
            f"{re.sub(r'[^A-Za-z0-9_.-]+', '-', etiqueta or 'cambio')[:40]}")


def _cierre_diff(ap_, diff, ruta_diff, raiz, cwd, modelo_autor, aplicado):
    """Comandos de deshacer/aplicar, revisión cruzada sugerida y el diff (recortado)."""
    if not ruta_diff:
        return
    print(f"Diff guardado: {ruta_diff}")
    if aplicado:
        print("Deshacer: " + ap_.texto_comando(ap_.comando_git(raiz, ruta_diff, reverso=True)))
    else:
        print("Aplicar: " + ap_.texto_comando(ap_.comando_git(raiz, ruta_diff))
              + "   (o repetir la llamada con --aplicar)")
    revisor = "neon" if familia(modelo_autor) == "argon" else "argon"
    print(f'Revisión cruzada (autor ≠ revisor): python {os.path.join(DIR, "agy_delegar.py").replace(os.sep, "/")} '
          f'"revisa este diff contra la tarea: <tarea>" "{ruta_diff.replace(os.sep, "/")}" '
          f'--cwd "{cwd.replace(os.sep, "/")}" --modo verificar-{revisor}')
    texto, truncado = ap_.recortar_diff(diff)
    print("===== DIFF =====")
    print(texto)
    if truncado:
        print(f"[diff recortado a {ap_.MAX_LINEAS_DIFF} líneas; completo en {ruta_diff}]")


def _mejor_reintento(res, res2):
    """Acepta el 2.º intento de parche solo si tiene diff y mejora errores sin perder ediciones válidas."""
    if not res2["diff"]:
        return False
    if not res2["errores"]:
        return True
    e1, e2 = len(res["errores"]), len(res2["errores"])
    return e2 < e1 and (res2["n"] - e2) >= (res["n"] - e1)


def flujo_parche(cfg, a, cwd, modelo, seleccion, etiqueta, esquema, stdin_bytes, diff_bytes):
    """El modelo PROPONE ediciones buscar/reemplazar; se validan, se convierten en diff exacto y,
    con --aplicar, se escriben. 1 reintento en la misma conversación si alguna no casa."""
    ap_ = _modulo_parche()
    a.sufijo, a.sin_flash = INSTRUCCION_PARCHE, True     # propone código: la cascada 429 no baja a Flash
    codigo, txt, _, _ = _ejecutar_una(cfg, a, cwd, modelo, seleccion, etiqueta, esquema,
                                      a.rutas, stdin_bytes, diff_bytes, True)
    datos = _cargar_json(txt)
    if codigo != 0 or not isinstance(datos, dict):
        if txt:
            print(txt)
        if codigo == 0:
            log("el modelo no devolvió un JSON de parche válido")
            return 3
        return codigo
    res = ap_.preparar(datos, cwd, es_secreto, fuera_de)
    corregido = False
    if res["errores"] and ULTIMA.get("conv"):
        log(f"{len(res['errores'])} edición(es) no casan con los archivos actuales; pidiendo 1 corrección "
            "en la misma conversación…")
        b = copy.copy(a)
        b.seguir, b.sufijo, b.rutas = ULTIMA["conv"], "", []
        b.instruccion = REPARAR_PARCHE.format(detalle=ap_.detalle_errores(res["errores"]))
        mod_prev = ULTIMA.get("modelo") or modelo
        sel_prev = ULTIMA.get("seleccion") or seleccion
        c2, txt2, _, _ = _ejecutar_una(cfg, b, cwd, mod_prev, f"{sel_prev}->reparar-parche", etiqueta,
                                       esquema, [], None, None, True)
        d2 = _cargar_json(txt2) if c2 == 0 else None
        if isinstance(d2, dict) and isinstance(d2.get("ediciones"), list) and d2["ediciones"]:   # sin ediciones: se queda el 1.º
            res2 = ap_.preparar(d2, cwd, es_secreto, fuera_de)
            if _mejor_reintento(res, res2):
                datos, res, corregido = d2, res2, True
    autor = ULTIMA.get("modelo") or modelo
    nombre = _nombre_salida(etiqueta)
    ap_.guardar(PARCHES_DIR, nombre + ".json", json.dumps(datos, ensure_ascii=False, indent=1).encode("utf-8"))
    if not res["diff"] and not res["errores"]:
        print(f"SIN CAMBIOS PROPUESTOS · modelo {autor}")
        print("\n".join(_informe_campos(datos)))
        for x in res["avisos"]:
            print(f"Aviso: {x}")
        return 0
    raiz = res["raiz"]
    ruta_diff = ap_.guardar(PARCHES_DIR, nombre + ".diff", res["diff"]) if res["diff"] else ""
    ok_git, msg_git = ap_.comprobar(raiz, ruta_diff) if ruta_diff else (None, "")
    aplicable = bool(res["diff"]) and not res["errores"] and ok_git is not False
    errores_esc = ap_.escribir(res["cambios"]) if aplicable and a.aplicar else []
    aplicado = aplicable and a.aplicar and not errores_esc
    cab = ("PARCHE APLICADO" if aplicado else "PARCHE LISTO (no aplicado)" if aplicable
           else "PARCHE NO APLICABLE")
    print(f"{cab} · {res['n']} ediciones · {len(res['cambios'])} archivos · +{res['mas']} −{res['menos']}"
          f" · modelo {autor}" + (" · corregido en el 2.º intento" if corregido else ""))
    print("\n".join(_informe_campos(datos)))
    if res["errores"]:
        print("Ediciones que no casan (el diff solo trae las que sí):\n"
              + ap_.detalle_errores(res["errores"], con_pista=False))
    if ok_git is False:
        print(f"git apply --check falló: {msg_git[:600]}")
    elif ok_git is None and ruta_diff:
        print("Aviso: git no disponible; el diff no se pudo comprobar con git apply --check")
    if errores_esc:
        print("No se escribió nada:\n" + "\n".join(f"  - {e}" for e in errores_esc))
    for x in res["avisos"]:
        print(f"Aviso: {x}")
    _cierre_diff(ap_, res["diff"], ruta_diff, raiz, cwd, autor, aplicado)
    return 0 if aplicable and not errores_esc else 6


def _implementar_via_parche(cfg, a, cwd, modelo, seleccion, etiqueta, stdin_bytes, diff_bytes, nuevas):
    """agy no puede escribir en este workspace: el mismo encargo va por parche --aplicar (escribe el script)."""
    b = copy.copy(a)
    b.contrato = b.regla_esquema = b.rescate_rechazada = None   # contrato y rescate de solo lectura
    b.aplicar = True
    if nuevas:
        b.instruccion = f"{b.instruccion or ''}\nArchivos nuevos que se esperan: {', '.join(nuevas)}"
    return flujo_parche(cfg, b, cwd, modelo, f"{seleccion}->parche-aplicar",
                        f"{etiqueta}-via-parche" if etiqueta else "via-parche", "parche.json",
                        stdin_bytes, diff_bytes)


def flujo_implementar(cfg, a, cwd, modelo, seleccion, etiqueta, esquema, stdin_bytes, diff_bytes):
    """El modelo EDITA directamente; instantánea previa -> diff exacto de lo que cambió + deshacer."""
    ap_ = _modulo_parche()
    rutas, nuevas = [], []
    for r in a.rutas:
        if r == "-":
            rutas.append(r)
            continue
        q = ap_.bajo_cwd(cwd, os.path.join(cwd, r), fuera_de)
        if q is None:
            log(f"modo implementar: {r} queda fuera de --cwd (directo o por enlace/junction); "
                "solo se edita dentro del workspace")
            return 3
        (rutas if os.path.exists(q) else nuevas).append(os.path.relpath(q, cwd))
    a.rutas = rutas
    if agy_veta_escritura(cwd):
        log("agy -p no escribe en este workspace (~/.claude o veto cacheado de write_file): paso directo a "
            "--modo parche --aplicar (el modelo propone el diff; este script lo valida y lo escribe)")
        return _implementar_via_parche(cfg, a, cwd, modelo, seleccion, etiqueta, stdin_bytes, diff_bytes, nuevas)
    a.contrato, a.regla_esquema = CONTRATO_ESCRITURA, REGLA_ESQUEMA_ESCRITURA
    a.rescate_rechazada, a.sin_flash = RESCATE_RECHAZADA_ESCRITURA, True
    a.sufijo = INSTRUCCION_IMPLEMENTAR + (
        "\nArchivos nuevos que se esperan: " + ", ".join(nuevas) if nuevas else "")
    antes = ap_.instantanea(cwd, prioridad=[r for r in rutas if r != "-"], omitir=OMITIR_CARPETAS,
                            binarios=BINARIOS, es_secreto=es_secreto)
    if antes["truncado"]:
        log(f"aviso: más de {antes['max_archivos']} archivos bajo --cwd; los cambios fuera de la instantánea "
            "no saldrán en el diff (acotar --cwd)")
    ULTIMA.pop("rechazadas", None)   # que una llamada anterior no dispare el paso a parche
    codigo, txt, _, _ = _ejecutar_una(cfg, a, cwd, modelo, seleccion, etiqueta, esquema,
                                      a.rutas, stdin_bytes, diff_bytes, True)
    cambios = ap_.cambios_desde(antes, es_secreto)
    for val in cambios.values():
        if isinstance(val, dict):
            for p in [p for p in val if _es_propio(p)]:
                del val[p]
        else:
            val[:] = [p for p in val if not _es_propio(p)]
    tiene_cambios = any(cambios[k] for k in ("modificados", "nuevos", "borrados", "sin_copia"))
    if codigo in (0, 4) and escritura_bloqueada(ULTIMA.get("rechazadas")):
        if not tiene_cambios:
            _guardar_veto_escritura(cwd, ULTIMA.get("rechazadas"))
            log(f"agy denegó la escritura ({ULTIMA.get('rechazadas')}) y no cambió nada: cacheado veto y repito el encargo "
                "por --modo parche --aplicar")
            return _implementar_via_parche(cfg, a, cwd, modelo, seleccion, etiqueta, stdin_bytes, diff_bytes, nuevas)
        if codigo == 4:
            _guardar_veto_escritura(cwd, ULTIMA.get("rechazadas"))
            log(f"AVISO: agy dejó cambios parciales antes de denegar write_file ({ULTIMA.get('rechazadas')}); "
                "cacheado veto y revisa el diff (usa --modo parche --aplicar si falta algo)")
    notas_formato = ap_.ajustar_formato(cambios, antes)
    raiz, _ = ap_.git_raiz(cwd)
    diff, (mas, menos) = ap_.diff_de_cambios(cambios, raiz)
    datos = _cargar_json(txt)
    autor = ULTIMA.get("modelo") or modelo
    nombre = _nombre_salida(etiqueta)
    ruta_diff = ap_.guardar(PARCHES_DIR, nombre + ".diff", diff) if diff else ""
    n_mod, n_new = len(cambios["modificados"]), len(cambios["nuevos"])
    if diff:
        cab = "IMPLEMENTADO" if codigo == 0 else f"IMPLEMENTACIÓN PARCIAL (exit {codigo})"
    else:
        cab = "SIN CAMBIOS EN ARCHIVOS" + ("" if codigo == 0 else f" (exit {codigo})")
    n_borr = f" · {len(cambios['borrados'])} borrados" if cambios["borrados"] else ""
    print(f"{cab} · {n_mod} modificados · {n_new} nuevos{n_borr} · +{mas} −{menos} · modelo {autor}")
    if isinstance(datos, dict):
        print("\n".join(_informe_campos(datos)))
        reales = {os.path.normcase(os.path.relpath(p, cwd)) for p in
                  list(cambios["modificados"]) + list(cambios["nuevos"]) + cambios["sin_copia"]
                  + list(cambios["borrados"]) + cambios["binarios"] + cambios["secretos"]}
        declarados, fuera = set(), []
        for x in datos.get("archivos_tocados") or []:
            if isinstance(x, dict) and x.get("ruta"):
                ruta_d = str(x["ruta"])
                q = ap_.bajo_cwd(cwd, os.path.join(cwd, ruta_d), fuera_de)
                # otra unidad, fuera o por enlace/junction: relpath fallaría o mentiría
                if q is None:
                    fuera.append(ruta_d)
                else:
                    declarados.add(os.path.normcase(os.path.relpath(q, cwd)))
        if fuera:
            print("ATENCIÓN: declara cambios FUERA de --cwd (no salen en el diff; revisar a mano): "
                  + ", ".join(fuera))
        if declarados - reales:
            print("Declarados pero sin cambio real en disco: " + ", ".join(sorted(declarados - reales)))
        if reales - declarados and declarados:
            print("Cambiados sin declarar: " + ", ".join(sorted(reales - declarados)))
    elif txt:
        print(txt)
    if notas_formato:
        print("Formato ajustado tras la edición: " + "; ".join(notas_formato))
    if cambios["sin_copia"]:
        print("Modificados sin copia previa (no hay diff; revisar a mano): "
              + ", ".join(os.path.relpath(p, cwd) for p in cambios["sin_copia"]))
    if cambios["secretos"]:
        print("ATENCIÓN: cambiaron archivos de secretos (no se leen ni se muestran): "
              + ", ".join(os.path.relpath(p, cwd) for p in cambios["secretos"]))
    if cambios["binarios"]:
        print("Binarios cambiados o creados: " + ", ".join(os.path.relpath(p, cwd) for p in cambios["binarios"]))
    for p, orig in cambios["borrados"].items():
        copia = (ap_.guardar(PARCHES_DIR, f"{nombre}-borrado-{os.path.basename(p)}", orig)
                 if orig is not None else "sin copia")
        print(f"ATENCIÓN: borrado {os.path.relpath(p, cwd)} (original: {copia})")
    _cierre_diff(ap_, diff, ruta_diff, raiz, cwd, autor, True)
    return codigo


def _avisar_guardia(ap_, guardia):
    if guardia is None or guardia["truncado"]:
        return
    cambiados = [r for r in ap_.cambiados_desde(guardia) if not _es_propio(os.path.join(guardia["cwd"], r))]
    if cambiados:
        log(f"AVISO solo-lectura: durante la llamada cambiaron {len(cambiados)} archivo(s) en --cwd "
            f"(Antigravity saltándose el contrato u otro proceso): {', '.join(cambiados[:12])}"
            + (" …" if len(cambiados) > 12 else ""))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    cfg = cargar_config()
    modelo_defecto = os.environ.get("AGY_MODELO") or cfg["modelo_defecto"]
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 add_help=False)
    ap.add_argument("-h", "--help", "--ayuda", action="help",
                    help="mostrar esta ayuda y salir")
    ap.add_argument("instruccion", nargs="?")
    ap.add_argument("rutas", nargs="*", help="archivos/carpetas a revisar; '-' = material por stdin")
    ap.add_argument("--modelo", default=None,
                    help=f"id de `agy models` o alias {sorted(cfg['alias'])} (default {modelo_defecto}; planes/posturas auto-usan Argon)")
    ap.add_argument("--modo", choices=sorted(MODOS_HYDROGEN), default=None,
                    help="atajo con esquema JSON y etiqueta. Lectura: mapa, impacto, verificar, verificar-neon, "
                         "verificar-argon, verificar-carbon, consistencia, pruebas, logs, sintesis, plan, responder. "
                         "Escritura: implementar / implementar-argon / arreglo (editan y devuelven el diff exacto), "
                         "parche / parche-argon (proponen un diff validado; --aplicar lo escribe)")
    ap.add_argument("--aplicar", action="store_true",
                    help="con --modo parche: escribir el parche si todas las ediciones casan y git apply --check pasa")
    ap.add_argument("--git-diff", action="store_true",
                    help="ejecuta git diff en --cwd y lo adjunta como entrada.txt (sin pipes en el shell)")
    ap.add_argument("--diff-ref", default=None,
                    help="referencia o rango para --git-diff (p. ej. HEAD~1 o main..HEAD; implica --git-diff)")
    ap.add_argument("--lote", action="store_true",
                    help="en Hydrogen/Flash, parte >6 archivos en tandas paralelas de --tamano-lote")
    ap.add_argument("--tamano-lote", type=int, default=6,
                    help="archivos por tanda con --lote (default 6)")
    ap.add_argument("--seguir", metavar="ID", help="continuar una conversación previa")
    ap.add_argument("--esquema", help="JSON schema (texto o ruta) para salida estructurada")
    ap.add_argument("--etiqueta", default="",
                    help="rol o nombre corto que se anota en uso.csv (p. ej. triaje, postura, replica)")
    ap.add_argument("--cwd", default=os.getcwd(), help="raíz del workspace (default: cwd)")
    ap.add_argument("--timeout", type=int, default=cfg["timeout"],
                    help=f"segundos (default {cfg['timeout']})")
    ap.add_argument("--crudo", action="store_true", help="imprimir el JSON completo de agy")
    ap.add_argument("--estado", action="store_true", help="versión, sesión, cuota y modelos disponibles")
    ap.add_argument("--cuota", action="store_true", help="consultar cuota semanal y 5h de las bolsas Gemini y Claude/GPT (/usage)")
    a = ap.parse_args()

    if a.cuota:
        return mostrar_cuota(a.crudo)
    if a.estado:
        return estado(modelo_defecto)
    if not a.instruccion:
        ap.error("falta la instrucción")
    if not os.path.exists(AGY):
        log(f"no se encontró agy ({AGY}); seguir sin delegar")
        return 2

    cwd = os.path.abspath(a.cwd)
    etiqueta = " ".join(a.etiqueta.split())[:40]
    esquema = a.esquema
    if a.modo:
        mod_modo, esq_modo, etiq_modo = MODOS_HYDROGEN[a.modo]
        etiqueta = etiqueta or etiq_modo
        esquema = esquema or esq_modo
    if a.modelo:
        modelo = cfg["alias"].get(a.modelo, a.modelo)
        seleccion = "explicito"
    elif a.modo and not os.environ.get("AGY_MODELO"):
        mod_modo = MODOS_HYDROGEN[a.modo][0]
        modelo = cfg["alias"].get(mod_modo, mod_modo)
        seleccion = f"modo-{a.modo}"
    else:
        escalon_esperado = clasificar_tarea(etiqueta, esquema, a.instruccion)
        if escalon_esperado == "carbon" and not os.environ.get("AGY_MODELO"):
            modelo = cfg["alias"].get("carbon", "gemini-4-carbon-high")
            seleccion = "auto-carbon"
        elif escalon_esperado == "argon" and not os.environ.get("AGY_MODELO"):
            modelo = cfg["alias"].get("argon", "gemini-pro-orchestrator-argon")
            seleccion = "auto-argon"
        elif escalon_esperado == "neon" and not os.environ.get("AGY_MODELO"):
            modelo = cfg["alias"].get("neon", "gemini-4-neon-high")
            seleccion = "auto-neon"
        else:
            modelo = cfg["alias"].get(modelo_defecto, modelo_defecto)
            seleccion = "defecto"

    stdin_bytes = sys.stdin.buffer.read() if "-" in a.rutas else None
    diff_bytes = None
    if a.git_diff or a.diff_ref is not None:
        diff_bytes, rc_diff = obtener_git_diff(cwd, a.diff_ref)
        if rc_diff != 0:
            return rc_diff
        if not diff_bytes.strip():
            rutas_reales = [r for r in a.rutas if r != "-"]
            if not rutas_reales:
                log(f"--git-diff: no hay cambios en git respecto a {a.diff_ref or 'HEAD'}; nada que revisar")
                return 3
            log(f"--git-diff sin cambios respecto a {a.diff_ref or 'HEAD'}; sigo con las rutas indicadas")
            diff_bytes = None

    flujo = tipo_flujo(esquema)
    if flujo:
        if a.lote:
            log(f"--lote no aplica al flujo {flujo} (una sola llamada coherente)")
        if a.crudo:
            log(f"--crudo se ignora en el flujo {flujo}")
            a.crudo = False
        if flujo == "parche":
            return flujo_parche(cfg, a, cwd, modelo, seleccion, etiqueta, esquema, stdin_bytes, diff_bytes)
        return flujo_implementar(cfg, a, cwd, modelo, seleccion, etiqueta, esquema, stdin_bytes, diff_bytes)
    if a.aplicar:
        log("--aplicar solo tiene efecto con --modo parche / parche-argon (o --esquema parche.json)")
    ap_guardia = _modulo_parche()
    guardia = ap_guardia.instantanea(cwd, omitir=OMITIR_CARPETAS, contenido=False, max_archivos=20000)

    if a.lote:
        if a.seguir:
            log("--lote no es compatible con --seguir")
            return 3
        if familia(modelo) in ("carbon", "argon", "neon", "opus", "sonnet"):
            log(f"aviso: --lote no se paraleliza en {familia(modelo).title()} para proteger cuota; ejecutando en una sola llamada")
        else:
            archivos_lote, rc_rec = _recolectar_archivos_lote(a.rutas, cwd)
            if rc_rec != 0:
                return rc_rec
            tam = max(1, min(12, a.tamano_lote))
            if len(archivos_lote) > tam:
                tandas = [archivos_lote[i:i + tam] for i in range(0, len(archivos_lote), tam)]
                log(f"--lote: {len(archivos_lote)} archivos repartidos en {len(tandas)} tandas paralelas ({modelo})")
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(tandas))) as ex:
                    futuros = [
                        ex.submit(_ejecutar_una, cfg, a, cwd, modelo, seleccion, etiqueta, esquema,
                                  tanda, stdin_bytes, diff_bytes, True)
                        for tanda in tandas
                    ]
                    resultados = [f.result() for f in futuros]
                if esquema and not a.crudo:
                    agregado = []
                    for i, (tanda, (_, txt, _, _)) in enumerate(zip(tandas, resultados), 1):
                        if not txt:
                            continue
                        try:
                            res_obj = json.loads(txt)
                        except ValueError:
                            res_obj = txt
                        agregado.append({"lote": i, "archivos": [os.path.relpath(x, cwd) for x in tanda],
                                         "resultado": res_obj})
                    if agregado:
                        print(json.dumps(agregado, ensure_ascii=False, indent=1))
                else:
                    for i, (tanda, (_, txt, _, _)) in enumerate(zip(tandas, resultados), 1):
                        if txt:
                            nombres = ", ".join(os.path.relpath(x, cwd) for x in tanda)
                            print(f"=== Lote {i}/{len(tandas)} ({nombres}) ===\n{txt}")
                codigos = [r[0] for r in resultados]
                _avisar_guardia(ap_guardia, guardia)
                if any(c == 0 for c in codigos):
                    return 0
                return 5 if any(c == 5 for c in codigos) else codigos[0]

    codigo, _, _, _ = _ejecutar_una(cfg, a, cwd, modelo, seleccion, etiqueta, esquema,
                                     a.rutas, stdin_bytes, diff_bytes, False)
    _avisar_guardia(ap_guardia, guardia)
    return codigo


if __name__ == "__main__":
    sys.exit(main())
