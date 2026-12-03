#!/usr/bin/env python3
"""Audita si Claude Code / agentes usan el escalón correcto en Antigravity:
  1. Gemini 4 Hydrogen  -> exploración, lectura, impacto, verificación y consistencia (defecto)
  2. Gemini 4 Neon      -> implementador por defecto (implementar/arreglo/parche/plan/responder),
                           diffs con lógica sutil, diagnóstico difícil y desempates (Neon high > Opus 5.5)
  3. Gemini 4 Argon     -> planes conjuntos, diffs críticos, segunda opinión, revisor de lo que
                           escribe Neon (verificar-argon) e implementador alterno (≈ Opus 5.5, cuota
                           distinta a Neon: Argon y Neon son intercambiables en tareas nivel Claude)
  4. Gemini 4 Carbon    -> frontera máxima (seguridad/CWE, arquitectura extrema, último recurso)
  5. Gemini 3.8 Flash   -> barrido mecánico (triaje/listado) y último fallback 429

Cruza tres fuentes:
  - auditoria.csv (registro exacto por llamada de agy_delegar.py desde 2026-11-13)
  - uso.csv       (histórico completo: compara antes vs. después del cambio de arquitectura)
  - ~/.claude/projects/*/*.jsonl (comandos Bash reales lanzados por Claude Code)

Solo librería estándar.
"""
import argparse, csv, json, os, re, shlex, sys, time
from collections import Counter
from datetime import datetime

DIR = os.path.dirname(os.path.abspath(__file__))
if DIR not in sys.path:
    sys.path.insert(0, DIR)

import agy_delegar as ad

FECHA_CAMBIO_3_ESCALONES = "2026-11-13"
CLAUDE_PROJECTS_DEFAULT = os.path.join(
    os.environ.get("CLAUDE_HOME") or os.path.join(os.path.expanduser("~"), ".claude"), "projects"
)

RE_AGY = re.compile(r"\bagy_delegar\.py\b|\bagy(?:\.exe)?\b")
RE_PUENTE_TOKEN = re.compile(r"^(?:[A-Za-z]:)?[^\s\"']*?(?:[\\/]|^)agy_delegar\.py$", re.IGNORECASE)
RE_DIRECTO_AGY = re.compile(r"(^|[;&|\s\"'])agy(?:\.exe)?\s+(?=.*(?:-p\b|--model\b))")
RE_PREFIJO_ROTO = re.compile(r"(?:^|[;\r\n&]\s*)(?:cd\s+|Set-Location\b|\[Console\]::OutputEncoding\b|\$env:)", re.IGNORECASE)


def configurar_salida():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def leer_csv(ruta):
    if not ruta or not os.path.exists(ruta):
        return []
    with open(ruta, "r", newline="", encoding="utf-8", errors="replace") as f:
        return list(csv.DictReader(f))


def proyecto_corto(ruta):
    p = (ruta or "").rstrip("\\/")
    if not p:
        return "?"
    partes = re.split(r"[\\/]", p)
    return "/".join(partes[-2:]) if len(partes) >= 2 else partes[-1]


def es_alerta(vered):
    v = vered or ""
    return v.startswith("REVISAR") or v.startswith("AVISO")


def es_revisar(vered):
    return (vered or "").startswith("REVISAR")


def tokens_int(fila):
    try:
        return int(fila.get("total") or 0)
    except ValueError:
        return 0


def resumir_uso(filas, fecha_corte):
    antes = Counter()
    despues = Counter()
    modelos_antes = Counter()
    modelos_despues = Counter()
    tokens_era = Counter()
    for r in filas:
        fecha = (r.get("fecha") or "")[:10]
        mod = r.get("modelo") or "?"
        fam = ad.familia(mod)
        tok = tokens_int(r)
        if fecha < fecha_corte:
            antes[fam] += 1
            modelos_antes[mod] += 1
            tokens_era["antes"] += tok
        else:
            despues[fam] += 1
            modelos_despues[mod] += 1
            tokens_era["despues"] += tok
    return {
        "antes": antes,
        "despues": despues,
        "modelos_antes": modelos_antes,
        "modelos_despues": modelos_despues,
        "tokens_era": tokens_era,
    }


RE_PYTHON_EXE = re.compile(r"^(?:[A-Za-z]:)?(?:.*[\\/])?(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?$", re.IGNORECASE)
_PY_FLAGS_CON_ARG = {"-W", "-X"}
_PY_FLAGS_SIN_ARG = {"-u", "-B", "-E", "-I", "-s", "-S", "-O", "-OO", "-q", "-v", "-x", "-b", "-d"}


def _fecha_epoch(ts):
    s = (ts or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt.timestamp()
    except ValueError:
        return None


def _emparejar_auditoria(aud_filas):
    indice = {}
    for idx, a in enumerate(aud_filas or ()):
        clave = (proyecto_corto(a.get("proyecto")), a.get("modelo_usado") or "", a.get("etiqueta") or "")
        indice.setdefault(clave, []).append((idx, _fecha_epoch(a.get("fecha")), a))
    return indice


def evaluar_uso_reciente(filas, desde, aud_filas=None):
    hallazgos = []
    indice_aud = _emparejar_auditoria(aud_filas)
    usados_aud = set()
    for r in filas:
        fecha = r.get("fecha") or ""
        if desde and fecha[:10] < desde:
            continue
        etiqueta = r.get("etiqueta") or ""
        modelo = r.get("modelo") or ""
        esquema = ""
        instruccion = ""
        modo = ""
        if "fallback-" in etiqueta:
            sel = "fallback"
        elif "auto-argon" in etiqueta:
            sel = "auto-argon"
        else:
            sel = "uso"

        clave = (proyecto_corto(r.get("proyecto")), modelo, etiqueta)
        t_uso = _fecha_epoch(fecha)
        if clave in indice_aud and t_uso is not None:
            mejor = None
            for idx, t_aud, row_a in indice_aud[clave]:
                if idx in usados_aud or t_aud is None:
                    continue
                diff = abs(t_aud - t_uso)
                if diff <= 5.0 and (mejor is None or diff < mejor[0]):
                    mejor = (diff, idx, row_a)
            if mejor is not None:
                _, idx, row_a = mejor
                usados_aud.add(idx)
                sel = row_a.get("seleccion") or sel
                esquema = row_a.get("esquema") or ""
                instruccion = row_a.get("instruccion") or ""
                if sel.startswith("modo-"):
                    modo = sel[5:].split("->", 1)[0]

        esperado = ad.clasificar_tarea(etiqueta, esquema, instruccion, modo)
        vered = ad.veredicto(esperado, modelo, sel, etiqueta)
        hallazgos.append({
            "fecha": fecha,
            "proyecto": proyecto_corto(r.get("proyecto")),
            "modelo": modelo,
            "esperado": esperado,
            "veredicto": vered,
            "exit": r.get("exit", ""),
            "etiqueta": etiqueta,
            "tokens": tokens_int(r),
        })
    return hallazgos


def _partir_segmentos_shell(cmd):
    """Parte cmd en [(texto_seg, op_prev, op_sig)] respetando comillas y operadores ; && || | \\n."""
    segmentos = []
    buf = []
    op_prev = ""
    comilla = ""
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if comilla:
            buf.append(ch)
            if ch == "\\" and comilla == '"' and i + 1 < n:
                i += 1
                buf.append(cmd[i])
            elif ch == comilla:
                comilla = ""
            i += 1
            continue
        if ch in ("'", '"'):
            comilla = ch
            buf.append(ch)
            i += 1
            continue
        op = ""
        salto = 1
        if cmd[i:i + 2] in ("&&", "||"):
            op, salto = cmd[i:i + 2], 2
        elif ch in (";", "|", "\n"):
            op = "\n" if ch == "\r" else ch
        if op:
            segmentos.append(("".join(buf).strip(), op_prev, op))
            buf = []
            op_prev = op
            i += salto
            continue
        buf.append(ch)
        i += 1
    if buf or not segmentos:
        segmentos.append(("".join(buf).strip(), op_prev, ""))
    return [(s, p, q) for s, p, q in segmentos if s]


def _indice_puente_en_segmento(tokens):
    """Índice de agy_delegar.py si el segmento lo ejecuta directo con python; si no, -1."""
    i, n = 0, len(tokens)
    while i < n and (re.match(r"^[A-Za-z_]\w*=.*$", tokens[i]) or tokens[i].lower().startswith("$env:")):
        i += 1
    if i >= n or not RE_PYTHON_EXE.match(tokens[i]):
        return -1
    i += 1
    while i < n:
        t = tokens[i]
        if t in ("-m", "-c"):
            return -1
        if t in _PY_FLAGS_CON_ARG:
            i += 2
            continue
        if t in _PY_FLAGS_SIN_ARG or (t.startswith("-") and len(t) >= 2 and t[1] in "uBEIsSOqvxbd"
                                      and not t.startswith("--")):
            i += 1
            continue
        if t.startswith("-W") or t.startswith("-X"):
            i += 1
            continue
        return i if RE_PUENTE_TOKEN.match(t) else -1
    return -1


def extraer_flags_comando(cmd):
    segmentos = _partir_segmentos_shell(cmd)
    for seg, op_prev, op_sig in segmentos:
        try:
            tokens_raw = shlex.split(seg, posix=False)
        except ValueError:
            tokens_raw = seg.split()
        tokens = [t.strip("\"'") for t in tokens_raw]
        idx_puente = _indice_puente_en_segmento(tokens)
        if idx_puente < 0:
            continue

        args_raw = tokens_raw[idx_puente + 1:]
        args_toks = tokens[idx_puente + 1:]

        def flag(nombre):
            for i, tok in enumerate(args_toks):
                if tok == nombre and i + 1 < len(args_toks):
                    return args_toks[i + 1]
                if tok.startswith(nombre + "="):
                    return tok.split("=", 1)[1]
            return ""

        es_meta = any(t in ("--estado", "--cuota", "--help", "--ayuda", "-h") for t in args_raw)
        prefijo_roto = False
        if not es_meta:
            m_p = re.search(r"agy_delegar\.py\b", seg)
            antes_puente = seg[:m_p.start()] if m_p else ""
            prev_no_pipe = bool(op_prev and op_prev != "|")
            prefijo_roto = prev_no_pipe or bool(RE_PREFIJO_ROTO.search(antes_puente)) or op_sig == "|"
        modo = flag("--modo")
        modelo_ped = flag("--modelo") or flag("--model") or flag("-m")
        etiq = flag("--etiqueta")
        esq = flag("--esquema")
        if modo in ad.MODOS_HYDROGEN:
            mod_m, esq_m, etiq_m = ad.MODOS_HYDROGEN[modo]
            modelo_ped = modelo_ped or mod_m
            esq = esq or esq_m
            etiq = etiq or etiq_m
        return {
            "usa_puente": True,
            "usa_agy_directo": False,
            "es_meta": es_meta,
            "prefijo_roto": prefijo_roto,
            "modo": modo,
            "model": modelo_ped,
            "etiqueta": etiq,
            "esquema": esq,
            "seguir": "--seguir" in args_toks,
        }

    usa_directo = ("agy_delegar.py" not in cmd) and any(
        RE_DIRECTO_AGY.search(seg) and not re.match(r"^(?:grep|rg|sed|awk|echo|cat|findstr|Select-String)\b", seg, re.I)
        for seg, _, _ in segmentos
    )
    return {
        "usa_puente": False,
        "usa_agy_directo": usa_directo,
        "es_meta": False,
        "prefijo_roto": False,
        "modo": "",
        "model": "",
        "etiqueta": "",
        "esquema": "",
        "seguir": False,
    }


def fecha_local(ts):
    s = (ts or "").strip()
    if not s:
        return "?"
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return s[:19]


def extraer_tool_uses_agy(entry):
    msg = entry.get("message") or {}
    content = msg.get("content")
    if not isinstance(content, list):
        return
    ts = fecha_local(entry.get("timestamp") or "")
    for item in content:
        if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") in ("Bash", "PowerShell"):
            inp = item.get("input") or {}
            cmd = inp.get("command") or ""
            if RE_AGY.search(cmd) and "auditar_modelos.py" not in cmd:
                yield item.get("id") or "", cmd, ts


def escanear_transcripciones(claude_dir, dias, desde=""):
    if not claude_dir or not os.path.isdir(claude_dir):
        return [], 0
    limite_mtime = time.time() - max(dias, 0) * 86400 if dias > 0 else 0
    archivos = []
    for raiz, _, nombres in os.walk(claude_dir):
        for n in nombres:
            if not n.endswith(".jsonl"):
                continue
            ruta = os.path.join(raiz, n)
            try:
                if limite_mtime and os.path.getmtime(ruta) < limite_mtime:
                    continue
                archivos.append((os.path.getmtime(ruta), ruta))
            except OSError:
                continue
    archivos.sort(reverse=True)

    alias = ad.cargar_config(avisar=False)["alias"]
    vistos = {}
    sin_id = []
    for _, ruta in archivos:
        sesion = os.path.splitext(os.path.basename(ruta))[0][:8]
        proy = os.path.basename(os.path.dirname(ruta))
        try:
            with open(ruta, "r", encoding="utf-8", errors="replace") as f:
                for linea in f:
                    if "agy" not in linea:
                        continue
                    try:
                        entry = json.loads(linea)
                    except ValueError:
                        continue
                    for tool_id, cmd, ts in extraer_tool_uses_agy(entry):
                        info = extraer_flags_comando(cmd)
                        if info["es_meta"]:
                            continue
                        if not info["usa_puente"] and not info["usa_agy_directo"]:
                            continue
                        nota = []
                        if info["usa_agy_directo"]:
                            nota.append("BYPASS (agy directo sin agy_delegar.py)")
                        esperado = ad.clasificar_tarea(info["etiqueta"], info["esquema"], cmd, info.get("modo", ""))
                        sel_cmd = f"modo-{info['modo']}" if info.get("modo") else "explicito"
                        if info["model"]:
                            modelo_resuelto = alias.get(info["model"], info["model"])
                            v_mod = ad.veredicto(esperado, modelo_resuelto, sel_cmd, info["etiqueta"] or "-")
                            if v_mod != "OK":
                                nota.append(v_mod)
                        if info["usa_puente"] and not info["etiqueta"] and not info["seguir"]:
                            nota.append("sin --etiqueta")
                        if info["prefijo_roto"]:
                            nota.append("AVISO: prefijo/pipe rompe auto-permiso (agy_delegar.py ya fuerza UTF-8)")
                        ev = {
                            "fecha": ts,
                            "sesion": sesion,
                            "proyecto": proy[-32:],
                            "via": "agy-directo" if info["usa_agy_directo"] else "agy_delegar",
                            "model": info["model"] or "(defecto/auto)",
                            "etiqueta": info["etiqueta"] or "-",
                            "esquema": os.path.basename(info["esquema"]) if info["esquema"] else "-",
                            "nota": "; ".join(nota) if nota else "OK",
                            "cmd": " ".join(cmd.split())[:140],
                        }
                        if tool_id:
                            prev = vistos.get(tool_id)
                            if not prev or (prev["fecha"] == "?" and ts != "?"):
                                vistos[tool_id] = ev
                        else:
                            sin_id.append(ev)
        except OSError:
            continue

    eventos = list(vistos.values()) + sin_id
    if desde:
        eventos = [e for e in eventos if e["fecha"] != "?" and e["fecha"][:10] >= desde]
    eventos.sort(key=lambda e: e["fecha"])
    return eventos, len(archivos)


def fmt_tabla(cabeceras, filas):
    if not filas:
        return "(sin registros)"
    anchos = [len(c) for c in cabeceras]
    filas_str = []
    for fila in filas:
        celdas = [str(c) for c in fila]
        filas_str.append(celdas)
        for i, c in enumerate(celdas):
            if len(c) > anchos[i]:
                anchos[i] = len(c)
    sep = " | "
    out = [
        sep.join(c.ljust(anchos[i]) for i, c in enumerate(cabeceras)),
        "-+-".join("-" * a for a in anchos),
    ]
    for celdas in filas_str:
        out.append(sep.join(c.ljust(anchos[i]) for i, c in enumerate(celdas)))
    return "\n".join(out)


def construir_informe(args):
    uso_filas = leer_csv(args.uso)
    aud_filas = leer_csv(args.auditoria)
    desde = "" if args.todo else args.desde

    resumen = resumir_uso(uso_filas, FECHA_CAMBIO_3_ESCALONES)
    uso_rec = evaluar_uso_reciente(uso_filas, desde, aud_filas=aud_filas)

    if desde:
        aud_filtradas = [r for r in aud_filas if (r.get("fecha") or "")[:10] >= desde]
    else:
        aud_filtradas = list(aud_filas)

    if args.sin_transcripciones:
        eventos_claude, n_archivos = [], 0
    else:
        eventos_claude, n_archivos = escanear_transcripciones(args.claude_dir, args.dias, desde)

    revisar_aud = [r for r in aud_filtradas if es_revisar(r.get("veredicto"))]
    revisar_uso = [r for r in uso_rec if es_revisar(r.get("veredicto"))]
    bypass_claude = [e for e in eventos_claude if "BYPASS" in e["nota"] or "REVISAR" in e["nota"]]

    return {
        "desde": desde or "(todo el histórico)",
        "uso_total": len(uso_filas),
        "resumen_uso": resumen,
        "uso_reciente": uso_rec,
        "auditoria_total": len(aud_filas),
        "auditoria": aud_filtradas,
        "transcripciones_archivos": n_archivos,
        "eventos_claude": eventos_claude,
        "alertas_revisar": len(revisar_aud) + len(revisar_uso) + len(bypass_claude),
    }


def imprimir_informe(info, args):
    res = info["resumen_uso"]
    print("=" * 78)
    print("AUDITORÍA DE MODELOS ANTIGRAVITY (Hydrogen / Neon / Argon / Carbon / Flash)")
    print(f"Filtro detalle: desde {info['desde']} | Máx filas/sección: {args.limite}")
    cuota = ad.leer_cuota_cache() if hasattr(ad, "leer_cuota_cache") else None
    if cuota:
        print(f"Cuota /usage ({cuota.get('actualizado', '?')}): Gemini sem={cuota.get('gemini_sem_pct', '?')}% "
              f"(5h={cuota.get('gemini_5h_pct', '?')}%) | Claude/GPT sem={cuota.get('claude_sem_pct', '?')}% "
              f"(5h={cuota.get('claude_5h_pct', '?')}%) -> [{cuota.get('modo_cuota', '?')}]")
    print("=" * 78)

    print(f"\n[1] HISTÓRICO uso.csv ({info['uso_total']} llamadas totales)")
    antes_tot = sum(res["antes"].values())
    desp_tot = sum(res["despues"].values())
    print(f"  - Antes de {FECHA_CAMBIO_3_ESCALONES} (defecto era Argon Medium): {antes_tot} llamadas, "
          f"{res['tokens_era']['antes']:,} tokens -> {dict(res['antes'])}")
    print(f"    Modelos: {dict(res['modelos_antes'])}")
    print(f"  - Desde {FECHA_CAMBIO_3_ESCALONES} (Hydrogen/Neon/Argon/Carbon/Flash): {desp_tot} llamadas, "
          f"{res['tokens_era']['despues']:,} tokens -> {dict(res['despues'])}")
    print(f"    Modelos: {dict(res['modelos_despues'])}")

    uso_rec = info["uso_reciente"]
    uso_mostrar = [r for r in uso_rec if es_alerta(r["veredicto"])] if args.solo_alertas else uso_rec
    print(f"\n[2] uso.csv desde {info['desde']} ({len(uso_rec)} llamadas; mostrando {min(len(uso_mostrar), args.limite)}):")
    filas_t = [[r["fecha"][:19], r["proyecto"][:26], r["modelo"], r["esperado"], r["etiqueta"][:22], r["veredicto"]]
               for r in uso_mostrar[-args.limite:]]
    print(fmt_tabla(["Fecha", "Proyecto", "Modelo", "Esperado", "Etiqueta", "Veredicto"], filas_t))

    aud = info["auditoria"]
    print(f"\n[3] auditoria.csv (registro exacto con selección y prompt; {len(aud)} filas en rango / {info['auditoria_total']} totales):")
    if not aud:
        print(f"  (Aún sin filas en {args.auditoria}. Se llenará automáticamente en cada llamada nueva a agy_delegar.py.)")
    else:
        por_sel = Counter(r.get("seleccion") or "?" for r in aud)
        por_fam = Counter(ad.familia(r.get("modelo_usado")) for r in aud)
        por_ver = Counter((r.get("veredicto") or "?").split(";")[0] for r in aud)
        print(f"  Por familia usada : {dict(por_fam)}")
        print(f"  Por selección     : {dict(por_sel)}")
        print(f"  Por veredicto     : {dict(por_ver)}")
        aud_mostrar = [r for r in aud if es_alerta(r.get("veredicto"))] if args.solo_alertas else aud
        filas_a = [[
            (r.get("fecha") or "")[:19],
            proyecto_corto(r.get("proyecto"))[:24],
            (r.get("seleccion") or "")[:20],
            f"{r.get('modelo_pedido', '')} -> {r.get('modelo_usado', '')}",
            r.get("esperado", ""),
            (r.get("etiqueta") or "-")[:20],
            r.get("veredicto", ""),
        ] for r in aud_mostrar[-args.limite:]]
        print(fmt_tabla(["Fecha", "Proyecto", "Selección", "Pedido -> Usado", "Esperado", "Etiqueta", "Veredicto"], filas_a))

    if not args.sin_transcripciones:
        ev = info["eventos_claude"]
        print(f"\n[4] Comandos agy en sesiones Claude Code (últimos {args.dias} días, {info['transcripciones_archivos']} logs, {len(ev)} comandos):")
        ev_mostrar = [e for e in ev if e["nota"] != "OK"] if args.solo_alertas else ev
        filas_e = [[e["fecha"], e["sesion"], e["via"], e["model"], e["etiqueta"][:20], e["esquema"][:18], e["nota"]]
                   for e in ev_mostrar[-args.limite:]]
        print(fmt_tabla(["Fecha", "Sesión", "Vía", "Modelo pedido", "Etiqueta", "Esquema", "Observación"], filas_e))

    print("\n" + "-" * 78)
    print(f"Alertas críticas (REVISAR / BYPASS): {info['alertas_revisar']}")


def main():
    configurar_salida()
    p = argparse.ArgumentParser(description="Audita selección de modelos Antigravity (Hydrogen / Neon / Argon / Carbon / Flash).")
    p.add_argument("--desde", default=FECHA_CAMBIO_3_ESCALONES,
                   help=f"Fecha mínima YYYY-MM-DD para detalle (defecto: {FECHA_CAMBIO_3_ESCALONES})")
    p.add_argument("--todo", action="store_true", help="Mostrar todo el histórico sin filtrar por --desde")
    p.add_argument("--dias", type=int, default=3,
                   help="Días atrás a revisar en logs de Claude Code (defecto: 3)")
    p.add_argument("--limite", type=int, default=30, help="Máximo de filas por tabla (defecto: 30)")
    p.add_argument("--solo-alertas", action="store_true", help="Listar solo filas con REVISAR, AVISO o BYPASS")
    p.add_argument("--sin-transcripciones", action="store_true", help="No escanear ~/.claude/projects")
    p.add_argument("--estricto", action="store_true", help="Exit 1 si hay alertas críticas (REVISAR / BYPASS)")
    p.add_argument("--json", action="store_true", help="Imprimir resumen en JSON")
    p.add_argument("--auditoria", default=ad.AUDITORIA_CSV, help=argparse.SUPPRESS)
    p.add_argument("--uso", default=ad.USO_CSV, help=argparse.SUPPRESS)
    p.add_argument("--claude-dir", default=CLAUDE_PROJECTS_DEFAULT, help=argparse.SUPPRESS)
    args = p.parse_args()

    info = construir_informe(args)
    if args.json:
        serial = dict(info)
        serial["resumen_uso"] = {k: dict(v) for k, v in info["resumen_uso"].items()}
        print(json.dumps(serial, ensure_ascii=False, indent=2))
    else:
        imprimir_informe(info, args)
    return 1 if (args.estricto and info["alertas_revisar"] > 0) else 0


if __name__ == "__main__":
    sys.exit(main())
