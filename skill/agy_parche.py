#!/usr/bin/env python3
"""Parches de Antigravity (2026-11-28): convierte las ediciones buscar/reemplazar que propone un
modelo con el esquema parche.json en un diff git EXACTO, validado con `git apply --check`, y
opcionalmente lo aplica escribiendo los bytes calculados (sin pasar por las conversiones de
fin de línea de git: con core.autocrlf=true, `git apply` convierte un archivo LF entero a CRLF).

Reglas de aplicación (las mismas que se le piden al modelo):
- `buscar` es texto exacto del archivo actual y debe aparecer UNA sola vez; si no aparece tal
  cual, se reintenta comparando líneas completas sin los espacios del final de cada línea.
- Las ediciones de un mismo archivo se aplican en orden, sobre el resultado de la anterior.
- `buscar` vacío = archivo nuevo (falla si ya existe). No se borran archivos.
- Nunca fuera del workspace, dentro de .git ni sobre archivos de secretos.
- Archivos CRLF puros se editan normalizados a LF y vuelven a CRLF; los mixtos se editan tal cual.
  UTF-8 (con o sin BOM) o cp1252; binarios y otras codificaciones se rechazan.
Solo librería estándar. Lo importa agy_delegar.py; no tiene interfaz de línea de comandos.
"""
import codecs, difflib, os, re, shutil, subprocess

MAX_LINEAS_DIFF = 600


class ErrorParche(Exception):
    pass


def partir(texto):
    """Líneas conservando su '\\n' (la última puede no tenerlo). No parte en \\x0c ni \\u2028."""
    return re.findall(r"[^\n]*\n|[^\n]+$", texto)


def leer(p):
    """(bytes originales, texto con fines de línea normalizados, codificación, fin de línea)."""
    with open(p, "rb") as f:
        raw = f.read()
    if b"\0" in raw[:8192]:
        raise ErrorParche("archivo binario")
    enc = "utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8"
    try:
        texto = raw.decode(enc)
    except UnicodeDecodeError:
        try:
            texto, enc = raw.decode("cp1252"), "cp1252"
        except UnicodeDecodeError:
            raise ErrorParche("codificación no soportada (ni UTF-8 ni cp1252)")
    crlf, lf = texto.count("\r\n"), texto.count("\n")
    if crlf and crlf == lf:
        return raw, texto.replace("\r\n", "\n"), enc, "\r\n"
    return raw, texto, enc, ("\n" if not crlf else "mixto")


def _linea_de(texto, i):
    return texto.count("\n", 0, i) + 1


def ubicar(texto, buscar):
    """(inicio, fin, modo). Lanza ErrorParche si no aparece o aparece más de una vez."""
    n = texto.count(buscar)
    if n == 1:
        i = texto.find(buscar)
        return i, i + len(buscar), "exacto"
    if n > 1:
        lineas, i = [], texto.find(buscar)
        while i >= 0 and len(lineas) < 6:
            lineas.append(_linea_de(texto, i))
            i = texto.find(buscar, i + 1)
        raise ErrorParche(f"'buscar' aparece {n} veces (líneas {', '.join(map(str, lineas))}): "
                          "añade líneas de contexto para que sea único")
    # Tolerante: bloques de líneas completas ignorando espacios al final de cada línea.
    bl = [x.rstrip() for x in buscar.split("\n")]
    while bl and not bl[0]:
        bl.pop(0)
    while bl and not bl[-1]:
        bl.pop()
    tl = partir(texto)
    if bl and len(bl) <= len(tl):
        offs = [0]
        for l in tl:
            offs.append(offs[-1] + len(l))
        hits = [i for i in range(len(tl) - len(bl) + 1)
                if tl[i].rstrip() == bl[0] and all(tl[i + k].rstrip() == bl[k] for k in range(1, len(bl)))]
        if len(hits) == 1:
            i = hits[0]
            return offs[i], offs[i + len(bl)], "tolerante"
        if len(hits) > 1:
            raise ErrorParche(f"'buscar' aparece {len(hits)} veces ignorando espacios finales (líneas "
                              f"{', '.join(str(h + 1) for h in hits[:6])}): añade contexto")
    raise ErrorParche("'buscar' no aparece en el archivo actual")


def pista(texto, buscar, contexto=3, maximo=40):
    """Tramo numerado del archivo que más se parece al inicio de `buscar` (para el reintento)."""
    bl = [x for x in buscar.split("\n") if x.strip()]
    if not bl:
        return ""
    tl = texto.split("\n")
    if tl and tl[-1] == "":
        tl.pop()  # el "\n" final no abre otra línea
    primera, mejor, idx = bl[0].strip(), 0.0, -1
    for i, l in enumerate(tl):
        s = l.strip()
        if not s:
            continue
        sm = difflib.SequenceMatcher(None, primera, s, autojunk=False)
        if sm.real_quick_ratio() > mejor and sm.quick_ratio() > mejor:
            r = sm.ratio()
            if r > mejor:
                mejor, idx = r, i
    if idx < 0 or mejor < 0.6:
        return ""
    ini, fin = max(0, idx - contexto), min(len(tl), idx + len(buscar.split("\n")) + contexto)
    fin = min(fin, ini + maximo)
    return "\n".join(f"L{n + 1}: {tl[n]}" for n in range(ini, fin))


def _resolver_ruta(ruta, cwd):
    r = (ruta or "").strip().strip('"').strip("'").replace("\\", "/")
    if not r:
        raise ErrorParche("ruta vacía")
    p = os.path.normpath(r if os.path.isabs(r) else os.path.join(cwd, r))
    if not os.path.exists(p) and re.match(r"^[ab]/", r):  # prefijo de diff copiado por el modelo
        alt = os.path.normpath(os.path.join(cwd, r[2:]))
        if os.path.exists(alt):
            p = alt
    return p


def bajo_cwd(cwd, p, fuera_de):
    """Si p (resuelto tras enlaces/junctions) está bajo cwd, devuelve su ruta canónica bajo cwd; si no, None."""
    if "\0" in str(p) or "\0" in str(cwd):
        return None  # Python 3.14: realpath no lanza con \0, pero el open() posterior sí (ValueError)
    try:
        rc, rp = os.path.realpath(cwd), os.path.realpath(p)
        if fuera_de(rc, rp):
            return None
        return os.path.normpath(os.path.join(cwd, os.path.relpath(rp, rc)))
    except (ValueError, OSError):
        return None


def aplicar_ediciones(ediciones, cwd, es_secreto, fuera_de):
    """Calcula en memoria el resultado de todas las ediciones.
    Devuelve (cambios {ruta_abs: [bytes_orig|None, bytes_nuevos, n_ediciones]}, errores, avisos).
    Cada error es dict(indice, ruta, motivo, pista)."""
    estado, errores, avisos, orden = {}, [], [], []
    for n, ed in enumerate(ediciones or [], 1):
        ruta = (ed or {}).get("ruta", "")
        buscar = (ed or {}).get("buscar")
        reemplazar = (ed or {}).get("reemplazar")
        try:
            if not isinstance(buscar, str) or not isinstance(reemplazar, str):
                raise ErrorParche("faltan 'buscar' o 'reemplazar' (texto)")
            p0 = _resolver_ruta(ruta, cwd)
            q = bajo_cwd(cwd, p0, fuera_de)
            if q is None:
                raise ErrorParche("fuera del workspace (--cwd), directo o a través de un enlace/junction")
            p = q
            for cand in (p0, p, os.path.realpath(p0)):
                if ".git" in os.path.normcase(cand).replace("\\", "/").split("/"):
                    raise ErrorParche("dentro de .git")
                if es_secreto(os.path.basename(cand)):
                    raise ErrorParche("parece un archivo de secretos: hazlo a mano")
            if os.path.isdir(p):
                raise ErrorParche("es una carpeta")
            if p not in estado:
                if os.path.exists(p):
                    raw, texto, enc, eol = leer(p)
                    estado[p] = {"orig": raw, "texto": texto, "enc": enc, "eol": eol, "n": 0}
                else:
                    estado[p] = None
                orden.append(p)
            st = estado[p]
            if st is not None and st["eol"] != "mixto" or st is None:
                buscar = buscar.replace("\r\n", "\n")
                reemplazar = reemplazar.replace("\r\n", "\n")
            if not buscar.strip():
                if st is not None:
                    raise ErrorParche("'buscar' vacío pero el archivo ya existe (para editarlo copia un tramo exacto)")
                if not reemplazar.strip():
                    raise ErrorParche("archivo nuevo sin contenido")
                if not reemplazar.endswith("\n"):
                    reemplazar += "\n"
                estado[p] = {"orig": None, "texto": reemplazar, "enc": "utf-8", "eol": "\n", "n": 1}
                continue
            if st is None:
                raise ErrorParche("el archivo no existe (para crearlo deja 'buscar' vacío)")
            texto = st["texto"]
            try:
                ini, fin, modo = ubicar(texto, buscar)
            except ErrorParche as e:
                errores.append({"indice": n, "ruta": ruta, "motivo": str(e), "pista": pista(texto, buscar)})
                continue
            rep = reemplazar
            fragmento = texto[ini:fin]
            if fragmento.endswith("\n") and rep and not rep.endswith("\n"):
                rep += "\n"
            elif not fragmento.endswith("\n") and rep.endswith("\n") and texto[fin:fin + 1] == "\n":
                rep = rep[:-1]
            if rep == fragmento:
                avisos.append(f"edición {n} ({ruta}): no cambia nada")
                continue
            if modo == "tolerante":
                avisos.append(f"edición {n} ({ruta}): ubicada ignorando espacios al final de línea "
                              f"(línea {_linea_de(texto, ini)})")
            st["texto"] = texto[:ini] + rep + texto[fin:]
            st["n"] += 1
        except (ErrorParche, OSError) as e:
            errores.append({"indice": n, "ruta": ruta, "motivo": str(e), "pista": ""})
    cambios = {}
    for p in orden:
        st = estado[p]
        if st is None or not st["n"]:
            continue
        texto = st["texto"].replace("\n", "\r\n") if st["eol"] == "\r\n" else st["texto"]
        try:
            nuevo = texto.encode(st["enc"])
        except UnicodeEncodeError as e:
            errores.append({"indice": 0, "ruta": os.path.relpath(p, cwd),
                            "motivo": f"el reemplazo trae caracteres que no caben en {st['enc']}: {e}",
                            "pista": ""})
            continue
        if nuevo != st["orig"]:
            cambios[p] = [st["orig"], nuevo, st["n"]]
    return cambios, errores, avisos


def _rango(ini, fin):
    n = fin - ini
    return f"{ini + 1}" if n == 1 else f"{ini + 1 if n else ini},{n}"


def _linea_diff(signo, l):
    return signo + l if l.endswith("\n") else signo + l + "\n\\ No newline at end of file\n"


def diff_unificado(rel, viejo, nuevo, contexto=3):
    """Diff estilo git de bytes a bytes (vía latin-1, sin pérdida). rel con '/'.
    viejo None = archivo nuevo; nuevo None = archivo borrado (así `git apply -R` lo restaura)."""
    a = partir(viejo.decode("latin-1")) if viejo is not None else []
    b = partir(nuevo.decode("latin-1")) if nuevo is not None else []
    rh = rel.encode("utf-8").decode("latin-1")
    out = [f"diff --git a/{rh} b/{rh}\n"]
    if viejo is None:
        out += ["new file mode 100644\n", "--- /dev/null\n", f"+++ b/{rh}\n"]
    elif nuevo is None:
        out += ["deleted file mode 100644\n", f"--- a/{rh}\n", "+++ /dev/null\n"]
    else:
        out += [f"--- a/{rh}\n", f"+++ b/{rh}\n"]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for grupo in sm.get_grouped_opcodes(contexto):
        i1, i2, j1, j2 = grupo[0][1], grupo[-1][2], grupo[0][3], grupo[-1][4]
        out.append(f"@@ -{_rango(i1, i2)} +{_rango(j1, j2)} @@\n")
        for tag, x1, x2, y1, y2 in grupo:
            if tag == "equal":
                out += [_linea_diff(" ", l) for l in a[x1:x2]]
                continue
            if tag in ("replace", "delete"):
                out += [_linea_diff("-", l) for l in a[x1:x2]]
            if tag in ("replace", "insert"):
                out += [_linea_diff("+", l) for l in b[y1:y2]]
    return "".join(out).encode("latin-1")


def git_raiz(cwd):
    """Raíz del repositorio git que contiene cwd, o cwd si no hay repositorio."""
    git = shutil.which("git")
    if git:
        try:
            r = subprocess.run([git, "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True,
                               timeout=30, encoding="utf-8", errors="replace")
            if r.returncode == 0 and r.stdout.strip():
                return os.path.normpath(r.stdout.strip()), True
        except (OSError, subprocess.SubprocessError):
            pass
    return cwd, False


def _rel_git(p, raiz):
    """Ruta relativa de p a raiz resolviendo enlaces/junctions (git --show-toplevel da la ruta física)."""
    return os.path.relpath(os.path.realpath(p), os.path.realpath(raiz)).replace("\\", "/")


def comando_git(raiz, ruta_diff, reverso=False, check=False):
    return ["git", "-C", raiz, "-c", "core.autocrlf=false", "apply"] + (["-R"] if reverso else []) \
        + (["--check"] if check else []) + ["--whitespace=nowarn", ruta_diff]


def texto_comando(cmd):
    return " ".join(f'"{c}"' if (" " in c or not c) else c for c in cmd)


def comprobar(raiz, ruta_diff):
    """git apply --check del diff generado. (ok, mensaje)."""
    git = shutil.which("git")
    if not git:
        return None, "git no está instalado: no se pudo validar el diff (las ediciones sí se calcularon)"
    cmd = comando_git(raiz, ruta_diff, check=True)
    cmd[0] = git
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=60, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr or r.stdout).strip()


def escribir(cambios):
    """Escribe los bytes calculados. Antes comprueba que ningún archivo cambió desde que se leyó
    (todo o nada). Devuelve lista de errores (vacía si todo se escribió y se releyó idéntico)."""
    for p, (orig, _, _) in cambios.items():
        actual = None
        if os.path.exists(p):
            with open(p, "rb") as f:
                actual = f.read()
        if actual != orig:
            return [f"{p}: cambió desde que se calculó el parche; no se escribió nada"]
    errores = []
    for p, (_, nuevo, _) in cambios.items():
        try:
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "wb") as f:
                f.write(nuevo)
            with open(p, "rb") as f:
                if f.read() != nuevo:
                    errores.append(f"{p}: el contenido releído no coincide")
        except (OSError, ValueError) as e:   # ValueError: ruta inválida (p. ej. con \0)
            errores.append(f"{p}: {e}")
    return errores


def preparar(datos, cwd, es_secreto, fuera_de):
    """Del JSON del modelo a: cambios, diff (bytes), estadística, errores y avisos."""
    ediciones = datos.get("ediciones") if isinstance(datos, dict) else None
    if not isinstance(ediciones, list):
        return {"errores": [{"indice": 0, "ruta": "", "motivo": "el JSON no trae la lista 'ediciones'",
                             "pista": ""}], "avisos": [], "cambios": {}, "diff": b"", "mas": 0,
                "menos": 0, "raiz": cwd, "en_git": False, "n": 0}
    cambios, errores, avisos = aplicar_ediciones(ediciones, cwd, es_secreto, fuera_de)
    raiz, en_git = git_raiz(cwd)
    partes = []
    for p in sorted(cambios):
        orig, nuevo, _ = cambios[p]
        rel = _rel_git(p, raiz)
        partes.append(diff_unificado(rel, orig, nuevo))
    diff = b"".join(partes)
    mas = menos = 0
    for l in diff.split(b"\n"):
        if l.startswith(b"+") and not l.startswith(b"+++ "):
            mas += 1
        elif l.startswith(b"-") and not l.startswith(b"--- "):
            menos += 1
    return {"cambios": cambios, "errores": errores, "avisos": avisos, "diff": diff, "mas": mas,
            "menos": menos, "raiz": raiz, "en_git": en_git, "n": len(ediciones)}


def detalle_errores(errores, con_pista=True):
    filas = []
    for e in errores:
        cab = f"- edición {e['indice']} ({e['ruta'] or 'sin ruta'}): {e['motivo']}" if e["indice"] \
            else f"- {e['ruta'] or 'parche'}: {e['motivo']}"
        filas.append(cab)
        if con_pista and e.get("pista"):
            filas.append("  Tramo actual más parecido:\n" + "\n".join("    " + l for l in e["pista"].split("\n")))
    return "\n".join(filas)


# ---------------------------------------------------------------------------------------------
# Modo implementar (2026-11-28): Antigravity edita directamente (agy -p en headless SÍ escribe
# archivos sin --dangerously-skip-permissions; verificado 2026-11-28). Antes de llamarlo se toma
# una instantánea del workspace y después se calcula el diff exacto de lo que cambió, para que el
# agente lo revise sin releer archivos y pueda deshacerlo con `git apply -R`.
# ---------------------------------------------------------------------------------------------
def _es_enlace(p):
    """Symlink o junction de Windows (os.walk SÍ entra en junctions aunque followlinks=False)."""
    return os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p)


def _recorrer(cwd, omitir, max_archivos):
    meta, truncado = {}, False
    for raiz, dirs, files in os.walk(cwd):
        dirs[:] = [d for d in dirs if d not in omitir and not _es_enlace(os.path.join(raiz, d))]
        for f in files:
            p = os.path.join(raiz, f)
            if _es_enlace(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            meta[p] = (st.st_mtime_ns, st.st_size)
            if len(meta) >= max_archivos:
                return meta, True
    return meta, truncado


def instantanea(cwd, prioridad=(), omitir=(), binarios=(), es_secreto=lambda n: False,
                contenido=True, presupuesto=96 << 20, max_archivo=4 << 20, max_archivos=60000):
    """Estado previo: (mtime_ns, tamaño) de todo archivo bajo cwd y, si contenido, los bytes de los
    archivos de texto (primero los de `prioridad`) hasta `presupuesto`. Los secretos no se copian."""
    cwd = os.path.normpath(os.path.abspath(cwd))
    meta, truncado = _recorrer(cwd, set(omitir), max_archivos)
    datos, usados = {}, 0
    if contenido:
        prio = []
        for r in prioridad:
            p = os.path.normpath(r if os.path.isabs(r) else os.path.join(cwd, r))
            if os.path.isfile(p):
                prio.append(p)
            elif os.path.isdir(p):
                prio += sorted(x for x in meta if x.startswith(p.rstrip(os.sep + "/") + os.sep))
        resto = sorted((x for x in meta if x not in set(prio)), key=lambda x: meta[x][1])
        for p in prio + resto:
            if p in datos or p not in meta:
                continue
            tam = meta[p][1]
            if (tam > max_archivo or usados + tam > presupuesto or es_secreto(os.path.basename(p))
                    or os.path.splitext(p)[1].lower() in binarios):
                continue
            try:
                with open(p, "rb") as f:
                    b = f.read()
            except OSError:
                continue
            datos[p] = b
            usados += len(b)
    return {"meta": meta, "datos": datos, "truncado": truncado, "cwd": cwd,
            "omitir": set(omitir), "max_archivos": max_archivos}


def cambios_desde(antes, es_secreto=lambda n: False):
    """Compara con la instantánea. Devuelve dict con modificados {p: (orig|None, nuevo)},
    nuevos {p: bytes}, borrados {p: orig|None}, sin_copia [p], secretos [p], binarios [p]."""
    meta2, _ = _recorrer(antes["cwd"], antes["omitir"], antes["max_archivos"] + 5000)
    meta, datos = antes["meta"], antes["datos"]
    r = {"modificados": {}, "nuevos": {}, "borrados": {}, "sin_copia": [], "secretos": [], "binarios": []}
    for p, m in meta2.items():
        if p in meta and meta[p] == m:
            continue
        if es_secreto(os.path.basename(p)):
            r["secretos"].append(p)
            continue
        try:
            with open(p, "rb") as f:
                nuevo = f.read()
        except OSError:
            continue
        if p not in meta:
            if b"\0" in nuevo[:8192]:
                r["binarios"].append(p)
            else:
                r["nuevos"][p] = nuevo
            continue
        orig = datos.get(p)
        if orig is None:
            r["sin_copia"].append(p)
        elif orig != nuevo:
            if b"\0" in nuevo[:8192] or b"\0" in orig[:8192]:
                r["binarios"].append(p)
            else:
                r["modificados"][p] = (orig, nuevo)
    for p in meta:
        if p not in meta2 and not os.path.exists(p):
            r["borrados"][p] = datos.get(p)
    return r


def cambiados_desde(antes):
    """Guardia de los modos de solo lectura: rutas (relativas a cwd) creadas, modificadas o borradas
    desde la instantánea (solo mtime/tamaño, sin leer contenido)."""
    meta2, _ = _recorrer(antes["cwd"], antes["omitir"], antes["max_archivos"] + 5000)
    meta = antes["meta"]
    rutas = [p for p, m in meta2.items() if meta.get(p) != m] + [p for p in meta if p not in meta2]
    return sorted(os.path.relpath(p, antes["cwd"]) for p in rutas)


def _eol(b):
    """'crlf' / 'lf' / 'mixto' según los fines de línea de b; None si no tiene ninguno."""
    crlf, lf = b.count(b"\r\n"), b.count(b"\n")
    if not lf:
        return None
    return "crlf" if crlf == lf else ("lf" if not crlf else "mixto")


def _con_eol(b, destino):
    b = b.replace(b"\r\n", b"\n")
    return b.replace(b"\n", b"\r\n") if destino == "crlf" else b


def _es_utf8(b):
    try:
        b.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def ajustar_formato(cambios, antes):
    """La herramienta de edición de Antigravity puede reescribir un archivo entero con LF, sin BOM o en
    UTF-8. Devuelve a cada modificado el EOL uniforme, el BOM y la codificación cp1252 de su original,
    y da a cada archivo nuevo el EOL unánime de los archivos de texto con su misma extensión. Reescribe
    en disco y en `cambios`, y devuelve notas legibles (también las de lo que no pudo ajustar)."""
    notas, bom = [], codecs.BOM_UTF8
    rel = lambda p: os.path.relpath(p, antes["cwd"])

    def poner(p, b):
        try:
            with open(p, "wb") as f:
                f.write(b)
            return True
        except OSError as e:
            notas.append(f"{rel(p)}: no se pudo reescribir el formato ({e})")
            return False

    for p, (orig, nuevo) in list(cambios["modificados"].items()):
        ajust, hechos = nuevo, []
        if orig and not orig.startswith(bom) and ajust.startswith(bom):
            ajust = ajust[len(bom):]
            hechos.append("sin BOM")
        if orig and not _es_utf8(orig) and _es_utf8(ajust) and not ajust.isascii():
            try:
                ajust = ajust.decode("utf-8").encode("cp1252")
                hechos.append("codificación cp1252")
            except UnicodeEncodeError:
                notas.append(f"{rel(p)}: el original era cp1252 y ahora tiene UTF-8 no convertible; revisar tildes")
        e0, e1 = _eol(orig), _eol(ajust)
        if e0 in ("crlf", "lf") and e1 and e1 != e0:
            ajust = _con_eol(ajust, e0)
            hechos.append("EOL " + e0.upper())
        if orig.startswith(bom) and not ajust.startswith(bom):
            ajust = bom + ajust
            hechos.append("BOM")
        if ajust != nuevo and poner(p, ajust):
            notas.append(f"{rel(p)}: restaurado {', '.join(hechos)} del original")
            if ajust == orig:
                del cambios["modificados"][p]
            else:
                cambios["modificados"][p] = (orig, ajust)

    por_ext = {}
    for p, b in antes["datos"].items():
        e = _eol(b)
        if e in ("crlf", "lf") and b"\0" not in b[:8192]:
            por_ext.setdefault(os.path.splitext(p)[1].lower(), set()).add(e)
    for p, nuevo in list(cambios["nuevos"].items()):
        estilos = por_ext.get(os.path.splitext(p)[1].lower(), set())
        e1 = _eol(nuevo)
        if len(estilos) == 1 and e1 and e1 != next(iter(estilos)):
            destino = next(iter(estilos))
            ajust = _con_eol(nuevo, destino)
            if poner(p, ajust):
                cambios["nuevos"][p] = ajust
                notas.append(f"{rel(p)}: EOL {destino.upper()} como el resto de "
                             f"'{os.path.splitext(p)[1] or 'sin extensión'}' del proyecto")
    return notas


def diff_de_cambios(cambios, raiz):
    """Diff git (bytes) de modificados + nuevos (también vacíos) + borrados con copia previa, rutas
    relativas a raiz, y estadística +/−. Así `git apply -R` deshace también nuevos y borrados."""
    partes = []
    for p in sorted(cambios["modificados"]):
        orig, nuevo = cambios["modificados"][p]
        partes.append(diff_unificado(_rel_git(p, raiz), orig, nuevo))
    for p in sorted(cambios["nuevos"]):
        if cambios["nuevos"][p] is not None:
            partes.append(diff_unificado(_rel_git(p, raiz), None, cambios["nuevos"][p]))
    for p in sorted(cambios.get("borrados") or {}):
        orig = cambios["borrados"][p]
        if orig is not None and b"\0" not in orig[:8192]:   # sin copia o binario: no hay diff
            partes.append(diff_unificado(_rel_git(p, raiz), orig, None))
    diff = b"".join(partes)
    return diff, contar_mas_menos(diff)


def contar_mas_menos(diff):
    mas = menos = 0
    for l in diff.split(b"\n"):
        if l.startswith(b"+") and not l.startswith(b"+++ "):
            mas += 1
        elif l.startswith(b"-") and not l.startswith(b"--- "):
            menos += 1
    return mas, menos


def guardar(directorio, nombre, contenido, conservar=80):
    """Guarda bytes en directorio/nombre y deja solo los `conservar` archivos más recientes."""
    os.makedirs(directorio, exist_ok=True)
    ruta = os.path.join(directorio, nombre)
    with open(ruta, "wb") as f:
        f.write(contenido)
    try:
        viejos = sorted((os.path.join(directorio, x) for x in os.listdir(directorio)), key=os.path.getmtime)
        for x in viejos[:-conservar]:
            if os.path.isfile(x):
                os.remove(x)
    except OSError:
        pass
    return ruta


def recortar_diff(diff, maximo=MAX_LINEAS_DIFF):
    texto = diff.decode("utf-8", errors="replace")
    lineas = texto.split("\n")
    if len(lineas) <= maximo:
        return texto.rstrip("\n"), False
    return "\n".join(lineas[:maximo]), True
