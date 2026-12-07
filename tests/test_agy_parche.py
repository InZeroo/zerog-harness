import os, sys, shutil, subprocess, tempfile
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "skill")))
import agy_parche as P
import agy_delegar as D
def _wb(p, b):
    with open(p, "wb") as f:
        f.write(b)
def _rb(p):
    with open(p, "rb") as f:
        return f.read()
fallos = []
def check(nombre, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + nombre + (f"  [{extra}]" if extra and not cond else ""))
    if not cond: fallos.append(nombre)

base = tempfile.mkdtemp(prefix="tparche_")
def w(rel, b):
    p = os.path.join(base, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    _wb(p, b); return p
def r(rel): return _rb(os.path.join(base, rel))

w("lf.py", b"def f():\n    return 1\n\nprint(f())\n")
w("crlf.py", b"a = 1\r\nb = 2\r\nc = 3\r\n")
w("mixto.txt", b"uno\r\ndos\ntres\r\n")
w("cp.txt", "caf\xe9 = 1\nfin\n".encode("cp1252"))
w("bom.py", b"\xef\xbb\xbfx = 'a'\ny = 2\n")
w("sin_eol.py", b"x = 1\ny = 2")
w("amb.py", b"x = 1\nx = 1\n")
w("espacios.py", b"def g():  \n    pass   \n")
w("carpeta con espacio/ñandú.py", "z = 'ñ'\n".encode("utf-8"))
w(".env", b"SECRET=1\n")
w("bin.dat", b"\x00\x01\x02")

ed = [
 {"ruta":"lf.py","buscar":"    return 1\n","reemplazar":"    return 2\n"},
 {"ruta":"crlf.py","buscar":"b = 2","reemplazar":"b = 20"},
 {"ruta":"cp.txt","buscar":"café = 1","reemplazar":"café = 2"},
 {"ruta":"bom.py","buscar":"y = 2\n","reemplazar":"y = 3\n"},
 {"ruta":"sin_eol.py","buscar":"y = 2","reemplazar":"y = 3"},
 {"ruta":"espacios.py","buscar":"def g():\n    pass","reemplazar":"def g():\n    return 0"},
 {"ruta":"carpeta con espacio/ñandú.py","buscar":"z = 'ñ'","reemplazar":"z = 'ü'"},
 {"ruta":"nuevo/n.py","buscar":"","reemplazar":"print('nuevo')"},
 {"ruta":"mixto.txt","buscar":"dos\n","reemplazar":"DOS\n"},
]
res = P.preparar({"ediciones": ed}, base, D.es_secreto, D.fuera_de)
check("sin errores en ediciones válidas", not res["errores"], res["errores"])
check("9 archivos cambiados", len(res["cambios"]) == 9, len(res["cambios"]))
check("aviso de coincidencia tolerante", any("tolerante" in a or "espacios" in a for a in res["avisos"]), res["avisos"])
raiz = res["raiz"]
rd = P.guardar(os.path.join(base, "_parches"), "t.diff", res["diff"])
ok, msg = P.comprobar(raiz, rd)
check("git apply --check pasa", ok is True, msg)
# aplicar con git en una copia y comparar con escribir()
copia = tempfile.mkdtemp(prefix="tparche_git_")
for x in os.listdir(base):
    if x != "_parches":
        s = os.path.join(base, x); (shutil.copytree if os.path.isdir(s) else shutil.copy2)(s, os.path.join(copia, x))
rg = subprocess.run(P.comando_git(copia, rd), capture_output=True, text=True)
check("git apply real en copia", rg.returncode == 0, rg.stderr)
errs = P.escribir(res["cambios"])
check("escribir sin errores", not errs, errs)
for rel in ["lf.py","crlf.py","cp.txt","bom.py","sin_eol.py","espacios.py","carpeta con espacio/ñandú.py","nuevo/n.py","mixto.txt"]:
    check(f"git == escribir: {rel}", _rb(os.path.join(copia, rel)) == r(rel), (_rb(os.path.join(copia, rel)), r(rel)))
check("lf intacto LF", r("lf.py") == b"def f():\n    return 2\n\nprint(f())\n", r("lf.py"))
check("crlf conserva CRLF", r("crlf.py") == b"a = 1\r\nb = 20\r\nc = 3\r\n", r("crlf.py"))
check("cp1252 conservado", r("cp.txt") == "caf\xe9 = 2\nfin\n".encode("cp1252"), r("cp.txt"))
check("BOM conservado", r("bom.py") == b"\xef\xbb\xbfx = 'a'\ny = 3\n", r("bom.py"))
check("sin EOL final conservado", r("sin_eol.py") == b"x = 1\ny = 3", r("sin_eol.py"))
check("nuevo con EOL final", r("nuevo/n.py") == b"print('nuevo')\n", r("nuevo/n.py"))
check("mixto byte a byte", r("mixto.txt") == b"uno\r\nDOS\ntres\r\n", r("mixto.txt"))
# deshacer
rr = subprocess.run(P.comando_git(raiz, rd, reverso=True), capture_output=True, text=True)
check("deshacer (apply -R)", rr.returncode == 0 and r("crlf.py") == b"a = 1\r\nb = 2\r\nc = 3\r\n" and not os.path.exists(os.path.join(base,"nuevo/n.py")), rr.stderr)
# errores
malos = [
 {"ruta":"amb.py","buscar":"x = 1","reemplazar":"x = 2"},
 {"ruta":"lf.py","buscar":"no existe","reemplazar":"x"},
 {"ruta":".env","buscar":"SECRET=1","reemplazar":"SECRET=2"},
 {"ruta":"../fuera.py","buscar":"","reemplazar":"x"},
 {"ruta":"lf.py","buscar":"","reemplazar":"pisar"},
 {"ruta":"bin.dat","buscar":"a","reemplazar":"b"},
 {"ruta":".git/config","buscar":"","reemplazar":"x"},
]
res2 = P.preparar({"ediciones": malos}, base, D.es_secreto, D.fuera_de)
check("7 errores esperados", len(res2["errores"]) == 7, [e["motivo"] for e in res2["errores"]])
print(P.detalle_errores(res2["errores"]))
check("sin lista ediciones", P.preparar({"x":1}, base, D.es_secreto, D.fuera_de)["errores"])
# pista con L<n>
res3 = P.preparar({"ediciones":[{"ruta":"lf.py","buscar":"    return 9\n","reemplazar":"x\n"}]}, base, D.es_secreto, D.fuera_de)
check("pista con líneas cercanas", "L2:" in (res3["errores"][0].get("pista") or ""), res3["errores"])
# escribir rechaza si el archivo cambió entre medias
res4 = P.preparar({"ediciones":[{"ruta":"lf.py","buscar":"    return 1\n","reemplazar":"    return 5\n"}]}, base, D.es_secreto, D.fuera_de)
w("lf.py", b"cambiado por otro\n")
check("escribir detecta cambio concurrente", P.escribir(res4["cambios"]) and r("lf.py") == b"cambiado por otro\n")
# instantánea + cambios_desde + guardia
w("lf.py", b"a\nb\n")
ant = P.instantanea(base, prioridad=["lf.py"], omitir={"_parches"}, binarios=D.BINARIOS, es_secreto=D.es_secreto)
g = P.instantanea(base, omitir={"_parches"}, contenido=False)
import time; time.sleep(0.05)
w("lf.py", b"a\nB\n"); w("otro/nuevo.txt", b"hola\n"); os.remove(os.path.join(base, "amb.py")); w(".env", b"SECRET=9\n")
c = P.cambios_desde(ant, D.es_secreto)
check("modificado detectado", os.path.join(base, "lf.py") in c["modificados"], c)
check("nuevo detectado", os.path.join(base, "otro", "nuevo.txt") in c["nuevos"], c["nuevos"].keys())
check("borrado con copia", c["borrados"].get(os.path.join(base, "amb.py")) == b"x = 1\nx = 1\n", c["borrados"])
check("secreto listado y no leído", os.path.join(base, ".env") in c["secretos"], c["secretos"])
diff, (mas, menos) = P.diff_de_cambios(c, base)
check("diff +2 -3 (incluye el borrado de amb.py)", (mas, menos) == (2, 3), (mas, menos, diff))
cg = P.cambiados_desde(g)
check("guardia ve 4 rutas", len(cg) == 4, cg)
ant2 = P.instantanea(base.replace("\\", "/"), prioridad=["lf.py"], omitir={"_parches"})
check("prioridad con cwd con barras /", os.path.join(base, "lf.py") in ant2["datos"])
# ajustar_formato: la herramienta de agy reescribe con LF / sin BOM / en UTF-8
fb = tempfile.mkdtemp(prefix="tformato_")
def wf(rel, b):
    p = os.path.join(fb, rel); _wb(p, b); return p
def rf(rel): return _rb(os.path.join(fb, rel))
wf("crlf.py", b"a = 1\r\nb = 2\r\n"); wf("bom.cs", b"\xef\xbb\xbfint a;\r\nint b;\r\n")
wf("ansi.pas", "x := 'canción';\r\ny := 1;\r\n".encode("cp1252")); wf("lf.txt", b"uno\ndos\n")
wf("crlf2.py", b"c = 3\r\n"); wf("igual.py", b"z = 0\r\n"); wf("euro.pas", "a := 'é';\r\n".encode("cp1252"))
fa = P.instantanea(fb)
import time; time.sleep(0.05)
wf("crlf.py", b"a = 1\nb = 3\n")                       # CRLF -> LF entero
wf("bom.cs", b"int a;\r\nint c;\r\n")                  # pierde BOM
wf("ansi.pas", "x := 'canción';\ny := 2;\n".encode("utf-8"))  # cp1252 -> UTF-8 + LF
wf("lf.txt", b"uno\r\ntres\n")                         # LF con un CRLF metido
wf("igual.py", b"z = 0\n")                             # solo cambió el EOL
wf("euro.pas", "a := 'é ☃';\n".encode("utf-8"))  # UTF-8 no convertible a cp1252
wf("nuevo_test.py", b"import x\nx.y()\n"); wf("nuevo.md", b"# t\n")
fc = P.cambios_desde(fa)
notas = P.ajustar_formato(fc, fa)
check("fmt: CRLF restaurado", rf("crlf.py") == b"a = 1\r\nb = 3\r\n", rf("crlf.py"))
check("fmt: BOM restaurado", rf("bom.cs") == b"\xef\xbb\xbfint a;\r\nint c;\r\n", rf("bom.cs"))
check("fmt: cp1252 + CRLF restaurados", rf("ansi.pas") == "x := 'canción';\r\ny := 2;\r\n".encode("cp1252"), rf("ansi.pas"))
check("fmt: LF restaurado", rf("lf.txt") == b"uno\ntres\n", rf("lf.txt"))
check("fmt: solo-EOL sale de modificados", os.path.join(fb, "igual.py") not in fc["modificados"] and rf("igual.py") == b"z = 0\r\n")
check("fmt: no convertible avisado y sin tocar", rf("euro.pas") == "a := 'é ☃';\r\n".encode("utf-8")
      and any("euro.pas" in n and "revisar tildes" in n for n in notas), (rf("euro.pas"), notas))
check("fmt: nuevo .py a CRLF (unánime)", rf("nuevo_test.py") == b"import x\r\nx.y()\r\n", rf("nuevo_test.py"))
check("fmt: nuevo .md sin referencia queda igual", rf("nuevo.md") == b"# t\n")
check("fmt: cambios coherentes con disco", all(fc["modificados"][p][1] == _rb(p) for p in fc["modificados"])
      and all(fc["nuevos"][p] == _rb(p) for p in fc["nuevos"]))
fd, _ = P.diff_de_cambios(fc, fb)
check("fmt: diff sin líneas de contexto falsas", b"-a = 1" not in fd and b"+b = 3\r\n" in fd, fd)
shutil.rmtree(fb, ignore_errors=True)

# --- revisión cruzada de Argon (2026-11-28) ----------------------------------------------------
# borrados y nuevos vacíos en el diff (git apply -R los deshace), ediciones encadenadas en el mismo
# archivo, --cwd en subcarpeta de un repo git, junctions, detector de escritura del hook y sin_flash.
import inspect, importlib.util
fr, fx, fj, fg = tempfile.mkdtemp(prefix="trevision_"), tempfile.mkdtemp(prefix="trevdiff_"), \
    tempfile.mkdtemp(prefix="trevjunc_"), None
def wr(rel, b):
    p = os.path.join(fr, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    _wb(p, b); return p
def rv(rel): return _rb(os.path.join(fr, rel))
def ex(rel): return os.path.exists(os.path.join(fr, rel))
wr("queda.py", b"a = 1\r\nb = 2\r\n"); wr("se_va.py", b"x = 1\r\ny = 2\r\n"); wr("vacio.txt", b"")
wr("nul.txt", b"ab\x00cd\n")
fra = P.instantanea(fr, binarios=D.BINARIOS, es_secreto=D.es_secreto)
time.sleep(0.05)
wr("queda.py", b"a = 1\r\nb = 3\r\n"); wr("nuevo_vacio.py", b""); wr("sub/nuevo.py", b"n = 1\r\n")
for x in ("se_va.py", "vacio.txt", "nul.txt"):
    os.remove(os.path.join(fr, x))
frc = P.cambios_desde(fra, D.es_secreto)
check("rev: 3 borrados con copia", len(frc["borrados"]) == 3
      and all(v is not None for v in frc["borrados"].values()), frc["borrados"])
frd, est = P.diff_de_cambios(frc, fr)
check("rev: diff con borrado y nuevo vacío",
      b"deleted file mode 100644\n--- a/se_va.py\n+++ /dev/null\n" in frd
      and b"new file mode 100644\n--- /dev/null\n+++ b/nuevo_vacio.py\n" in frd, frd)
check("rev: borrado con \\0 queda fuera del diff", b"nul.txt" not in frd, frd)
check("rev: estadística +2 -3", est == (2, 3), est)
frp = P.guardar(fx, "rev.diff", frd)
g1 = subprocess.run(P.comando_git(fr, frp, reverso=True, check=True), capture_output=True, text=True)
check("rev: apply -R --check pasa", g1.returncode == 0, g1.stderr)
g2 = subprocess.run(P.comando_git(fr, frp, reverso=True), capture_output=True, text=True)
check("rev: -R restaura el borrado byte a byte (CRLF)",
      g2.returncode == 0 and ex("se_va.py") and rv("se_va.py") == b"x = 1\r\ny = 2\r\n", g2.stderr)
check("rev: -R restaura el borrado vacío", ex("vacio.txt") and rv("vacio.txt") == b"")
check("rev: -R quita los nuevos (también el vacío)", not ex("nuevo_vacio.py") and not ex("sub/nuevo.py"))
check("rev: -R revierte el modificado", rv("queda.py") == b"a = 1\r\nb = 2\r\n", rv("queda.py"))
g3 = subprocess.run(P.comando_git(fr, frp), capture_output=True, text=True)
check("rev: aplicar de nuevo rehace todo", g3.returncode == 0 and not ex("se_va.py") and not ex("vacio.txt")
      and ex("nuevo_vacio.py") and rv("sub/nuevo.py") == b"n = 1\r\n"
      and rv("queda.py") == b"a = 1\r\nb = 3\r\n", g3.stderr)

# ediciones encadenadas sobre el MISMO archivo: la 2.ª se busca en el resultado de la 1.ª
pc = wr("cadena.py", b"def f():\r\n    a = 1\r\n    return a\r\n")
rc = P.preparar({"ediciones": [
    {"ruta": "cadena.py", "buscar": "    a = 1\n", "reemplazar": "    a = 2\n    b = a\n"},
    {"ruta": "cadena.py", "buscar": "    b = a\n    return a\n", "reemplazar": "    b = a\n    return b\n"}]},
    fr, D.es_secreto, D.fuera_de)
check("rev: 2 ediciones encadenadas, 1 archivo", not rc["errores"] and list(rc["cambios"]) == [pc],
      (rc["errores"], list(rc["cambios"])))
check("rev: la 2.ª ve el resultado de la 1.ª y se conserva CRLF",
      tuple(rc["cambios"].get(pc, (0, b"", 0))[1:]) == (b"def f():\r\n    a = 2\r\n    b = a\r\n    return b\r\n", 2),
      rc["cambios"].get(pc))
rc2 = P.preparar({"ediciones": [
    {"ruta": "cadena.py", "buscar": "    a = 1\n", "reemplazar": "    a = 2\n"},
    {"ruta": "cadena.py", "buscar": "    a = 1\n", "reemplazar": "    a = 3\n"}]}, fr, D.es_secreto, D.fuera_de)
check("rev: la 2.ª sobre texto ya reemplazado falla (solo índice 2)",
      [e["indice"] for e in rc2["errores"]] == [2], rc2["errores"])

# --cwd en subcarpeta de un repo git: rutas del diff relativas a la raíz y deshacer desde la raíz
git = shutil.which("git")
if git:
    fg = tempfile.mkdtemp(prefix="trevgit_")
    subprocess.run([git, "-C", fg, "init", "-q"], capture_output=True)
    cwd_sub = os.path.join(fg, "pkg"); os.makedirs(cwd_sub)
    _wb(os.path.join(cwd_sub, "m.py"), b"m = 1\r\n")
    rs = P.preparar({"ediciones": [{"ruta": "m.py", "buscar": "m = 1\n", "reemplazar": "m = 2\n"}]},
                    cwd_sub, D.es_secreto, D.fuera_de)
    check("rev: cwd subcarpeta -> raíz del repo",
          rs["en_git"] and os.path.normcase(os.path.realpath(rs["raiz"])) == os.path.normcase(os.path.realpath(fg)),
          (rs["raiz"], fg))
    check("rev: diff con ruta relativa a la raíz", b"--- a/pkg/m.py\n+++ b/pkg/m.py\n" in rs["diff"], rs["diff"])
    okg, msgg = P.comprobar(rs["raiz"], P.guardar(fx, "sub.diff", rs["diff"]))
    check("rev: git apply --check desde la raíz", okg is True, msgg)
    ia = P.instantanea(cwd_sub, binarios=D.BINARIOS, es_secreto=D.es_secreto)
    time.sleep(0.05)
    _wb(os.path.join(cwd_sub, "m.py"), b"m = 9\r\n")
    _wb(os.path.join(cwd_sub, "n.py"), b"n = 1\r\n")
    idf, _ = P.diff_de_cambios(P.cambios_desde(ia, D.es_secreto), rs["raiz"])
    gi = subprocess.run(P.comando_git(rs["raiz"], P.guardar(fx, "subi.diff", idf), reverso=True),
                        capture_output=True, text=True)
    check("rev: implementar en subcarpeta: -R desde la raíz deshace", gi.returncode == 0
          and _rb(os.path.join(cwd_sub, "m.py")) == b"m = 1\r\n"
          and not os.path.exists(os.path.join(cwd_sub, "n.py")), (gi.stderr, idf))

# junction dentro de --cwd que apunta fuera: ni se edita ni se crea por ella, y la instantánea no entra
ws, afuera = os.path.join(fj, "ws"), os.path.join(fj, "afuera")
os.makedirs(ws); os.makedirs(afuera)
_wb(os.path.join(afuera, "victima.py"), b"v = 1\n")
_wb(os.path.join(ws, "dentro.py"), b"d = 1\n")
enlace = os.path.join(ws, "enlace")
try:
    import _winapi
    _winapi.CreateJunction(afuera, enlace)
except (ImportError, AttributeError, OSError) as e:
    print("SKIP junction (no se pudo crear):", e)
if os.path.isdir(enlace):
    check("rev: junction creada y reconocida", P._es_enlace(enlace), enlace)
    rj = P.preparar({"ediciones": [{"ruta": "enlace/victima.py", "buscar": "v = 1\n", "reemplazar": "v = 2\n"}]},
                    ws, D.es_secreto, D.fuera_de)
    check("rev: editar por junction se rechaza", not rj["cambios"] and rj["errores"]
          and "junction" in rj["errores"][0]["motivo"], rj["errores"])
    rj2 = P.preparar({"ediciones": [{"ruta": "enlace/nuevo.py", "buscar": "", "reemplazar": "n = 1\n"}]},
                     ws, D.es_secreto, D.fuera_de)
    check("rev: crear por junction se rechaza", not rj2["cambios"] and rj2["errores"], rj2["errores"])
    rj3 = P.preparar({"ediciones": [{"ruta": "victima.py", "buscar": "v = 1\n", "reemplazar": "v = 2\n"}]},
                     enlace, D.es_secreto, D.fuera_de)
    check("rev: --cwd que ES una junction sigue permitido", not rj3["errores"] and len(rj3["cambios"]) == 1,
          rj3["errores"])
    mj = P.instantanea(ws)["meta"]
    check("rev: instantánea no entra en la junction", os.path.join(ws, "dentro.py") in mj
          and not any(p.startswith(enlace + os.sep) for p in mj), list(mj))
    check("rev: el destino de la junction sigue intacto",
          _rb(os.path.join(afuera, "victima.py")) == b"v = 1\n")
    os.rmdir(enlace)                 # quita solo la junction, nunca su destino

# detector del hook: qué comandos cuentan como escritura delegada
ruta_hook = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hooks", "lectura_grande.py"))
if os.path.exists(ruta_hook):
    sp = importlib.util.spec_from_file_location("lectura_grande_prueba", ruta_hook)
    H = importlib.util.module_from_spec(sp); sp.loader.exec_module(H)
    pre = 'python /mock/.claude/skills/antigravity/agy_delegar.py "tarea" a.py --cwd "/mock/p" '
    casos = {"--modo implementar": True, "--modo implementar-argon": True, "--modo arreglo": True,
             "--modo=implementar": True, '--modo "implementar"': True, "--modo parche --aplicar": True,
             "--modo parche-argon --aplicar": True, "--modo parche": False, "--modo parche-argon": False,
             "--esquema implementacion.json": True,
             "--esquema /mock/.claude/skills/antigravity/esquemas/implementacion.json": True,
             '--esquema "C:/x/parche.json" --aplicar': True, "--esquema parche.json": False,
             "--modo verificar-argon": False, "--modo plan": False, "--modo implementarx": False}
    fallan_h = [k for k, v in casos.items() if H.es_escritura_delegada(pre + k) != v]
    check(f"rev: hook detecta la escritura delegada ({len(casos)} casos)", not fallan_h, fallan_h)
else:
    print("SKIP hook (no existe):", ruta_hook)
check("rev: parche e implementar no bajan a Flash (sin_flash)",
      all("sin_flash" in inspect.getsource(f) for f in (D.flujo_parche, D.flujo_implementar)))
for d in (fr, fx, fj, fg):
    if d:
        shutil.rmtree(d, ignore_errors=True)

# --- revisión de Neon (2026-11-28) -------------------------------------------------------------
fn = tempfile.mkdtemp(prefix="tneon_")
juncs_n = []
try:
    ws_n = os.path.join(fn, "ws")
    os.makedirs(os.path.join(ws_n, ".git"))
    _wb(os.path.join(ws_n, ".git", "config"), b"[core]\n")
    _wb(os.path.join(ws_n, ".env"), b"SECRET=1\n")
    real_ws = os.path.join(fn, "real_ws")
    os.makedirs(real_ws)
    px_n = os.path.join(real_ws, "x.py")
    _wb(px_n, b"x = 1\n")
    try:
        import _winapi as _wn
        _cj = _wn.CreateJunction
    except (ImportError, AttributeError):
        _cj = None
    if _cj:
        def _mkj(dst, lnk):
            _cj(dst, lnk)
            juncs_n.append(lnk)
            return lnk
        _mkj(os.path.join(ws_n, ".git"), os.path.join(ws_n, "j_git"))
        _mkj(os.path.join(ws_n, ".env"), os.path.join(ws_n, "j_env"))
        c_git, e_git, _ = P.aplicar_ediciones(
            [{"ruta": "j_git/config", "buscar": "[core]\n", "reemplazar": "[core]\nx = 1\n"}],
            ws_n, D.es_secreto, D.fuera_de)
        check("neon: junction interna hacia .git rechazada",
              not c_git and e_git and ".git" in e_git[0]["motivo"], e_git)
        c_env, e_env, _ = P.aplicar_ediciones(
            [{"ruta": "j_env", "buscar": "SECRET=1\n", "reemplazar": "SECRET=2\n"}],
            ws_n, D.es_secreto, D.fuera_de)
        # Una junction a un ARCHIVO no la resuelve realpath: se rechaza como «fuera del workspace»
        # (o como secreto); lo que importa es que no se escriba nada.
        check("neon: junction interna hacia .env rechazada",
              not c_env and bool(e_env), e_env)

        j_cwd = _mkj(real_ws, os.path.join(fn, "j_cwd"))
        rn = P.preparar({"ediciones": [{"ruta": px_n, "buscar": "x = 1\n", "reemplazar": "x = 2\n"}]},
                        j_cwd, D.es_secreto, D.fuera_de)
        check("neon: cwd junction acepta ruta absoluta física",
              not rn["errores"] and len(rn["cambios"]) == 1, rn["errores"])
        check("neon: diff con cwd junction usa a/x.py sin ../",
              b"--- a/x.py\n+++ b/x.py\n" in rn["diff"] and b"../" not in rn["diff"], rn["diff"])

        if git:
            repo_n = os.path.join(fn, "repo")
            os.makedirs(os.path.join(repo_n, "sub"))
            subprocess.run([git, "-C", repo_n, "init", "-q"], capture_output=True)
            _wb(os.path.join(repo_n, "a.py"), b"a = 1\n")
            _wb(os.path.join(repo_n, "sub", "b.py"), b"b = 1\n")
            j_repo = _mkj(repo_n, os.path.join(fn, "j_repo"))
            j_sub = _mkj(os.path.join(repo_n, "sub"), os.path.join(fn, "j_sub"))
            r_gr = P.preparar({"ediciones": [{"ruta": "a.py", "buscar": "a = 1\n", "reemplazar": "a = 2\n"}]},
                              j_repo, D.es_secreto, D.fuera_de)
            check("neon: cwd junction a repo git -> diff sin ../",
                  not r_gr["errores"] and b"--- a/a.py\n+++ b/a.py\n" in r_gr["diff"]
                  and b"../" not in r_gr["diff"], (r_gr["errores"], r_gr["diff"]))
            df_gr = P.guardar(fn, "j_repo.diff", r_gr["diff"])
            g_gr = subprocess.run(P.comando_git(r_gr["raiz"], df_gr, check=True), capture_output=True, text=True)
            check("neon: git apply --check en cwd junction a repo", g_gr.returncode == 0, g_gr.stderr)
            r_gs = P.preparar({"ediciones": [{"ruta": "b.py", "buscar": "b = 1\n", "reemplazar": "b = 2\n"}]},
                              j_sub, D.es_secreto, D.fuera_de)
            check("neon: cwd junction a subcarpeta git -> diff sub/b.py sin ../",
                  not r_gs["errores"] and b"--- a/sub/b.py\n+++ b/sub/b.py\n" in r_gs["diff"]
                  and b"../" not in r_gs["diff"], (r_gs["errores"], r_gs["diff"]))
            df_gs = P.guardar(fn, "j_sub.diff", r_gs["diff"])
            g_gs = subprocess.run(P.comando_git(r_gs["raiz"], df_gs, check=True), capture_output=True, text=True)
            check("neon: git apply --check en cwd junction a subcarpeta", g_gs.returncode == 0, g_gs.stderr)
    else:
        print("OMITIDA junctions Neon (_winapi.CreateJunction no disponible)")

    sym_dir = os.path.join(fn, "sym_ws")
    os.makedirs(sym_dir)
    real_f = os.path.join(sym_dir, "real.py")
    _wb(real_f, b"r = 1\n")
    link_f = os.path.join(sym_dir, "link.py")
    try:
        os.symlink(real_f, link_f)
    except (OSError, NotImplementedError) as e:
        print("OMITIDA symlink de archivo:", e)
    else:
        m_sym, _ = P._recorrer(sym_dir, set(), 100)
        check("neon: _recorrer omite symlink de archivo", real_f in m_sym and link_f not in m_sym, list(m_sym))
        os.unlink(link_f)

    fn_fmt = os.path.join(fn, "fmt")
    os.makedirs(fn_fmt)
    _wb(os.path.join(fn_fmt, "cp_nobom.pas"), "café = 1\n".encode("cp1252"))
    _wb(os.path.join(fn_fmt, "lf_nobom.py"), b"a = 1\nb = 2\n")
    _wb(os.path.join(fn_fmt, "bom_lf.py"), b"\xef\xbb\xbfa = 1\nb = 2\n")
    fa_n = P.instantanea(fn_fmt)
    time.sleep(0.05)
    _wb(os.path.join(fn_fmt, "cp_nobom.pas"), b"\xef\xbb\xbf" + "café = 2\n".encode("utf-8"))
    _wb(os.path.join(fn_fmt, "lf_nobom.py"), b"\xef\xbb\xbfa = 1\nb = 3\n")
    _wb(os.path.join(fn_fmt, "bom_lf.py"), b"a = 1\r\nb = 3\r\n")
    fc_n = P.cambios_desde(fa_n)
    notas_n = P.ajustar_formato(fc_n, fa_n)
    check("neon: fmt cp1252 sin BOM + nuevo UTF-8 con BOM -> sin BOM y cp1252",
          _rb(os.path.join(fn_fmt, "cp_nobom.pas")) == "café = 2\n".encode("cp1252")
          and not any("revisar tildes" in n for n in notas_n),
          (_rb(os.path.join(fn_fmt, "cp_nobom.pas")), notas_n))
    check("neon: fmt LF sin BOM + nuevo con BOM -> sin BOM",
          _rb(os.path.join(fn_fmt, "lf_nobom.py")) == b"a = 1\nb = 3\n",
          _rb(os.path.join(fn_fmt, "lf_nobom.py")))
    check("neon: fmt BOM+LF + nuevo sin BOM en CRLF -> BOM y LF",
          _rb(os.path.join(fn_fmt, "bom_lf.py")) == b"\xef\xbb\xbfa = 1\nb = 3\n",
          _rb(os.path.join(fn_fmt, "bom_lf.py")))

    otra_un = ("Z:" if os.path.splitdrive(fn)[0].upper() != "Z:" else "Y:") + "\\otro.py"
    check("neon: bajo_cwd con carácter nulo -> None",
          P.bajo_cwd(fn, os.path.join(fn, "a\x00b.py"), D.fuera_de) is None)
    check("neon: bajo_cwd con otra unidad -> None",
          P.bajo_cwd(fn, otra_un, D.fuera_de) is None)

    res_base = {"diff": b"diff --git a/x.py b/x.py\n+a\n", "errores": [{"i": 1}, {"i": 2}], "n": 4}
    res_vacio = P.preparar({"ediciones": []}, fn, D.es_secreto, D.fuera_de)
    check("neon: _mejor_reintento rechaza {'ediciones': []}",
          D._mejor_reintento(res_base, res_vacio) is False)
    check("neon: _mejor_reintento rechaza 0 cambios y 1 error frente a cambios válidos y 2 errores",
          D._mejor_reintento(res_base, {"diff": b"", "errores": [{"i": 1}], "n": 1}) is False)
    check("neon: _mejor_reintento rechaza menos ediciones válidas aunque tenga diff",
          D._mejor_reintento(res_base, {"diff": b"diff --git a/x.py b/x.py\n+a\n", "errores": [{"i": 1}], "n": 2}) is False)
    check("neon: _mejor_reintento acepta sin errores y con diff",
          D._mejor_reintento(res_base, {"diff": b"diff --git a/x.py b/x.py\n+a\n", "errores": [], "n": 4}) is True)

    # --- implementar cuando agy no puede escribir (sondas 2026-11-28: write_file denegado bajo ~/.claude) ---
    check("escritura_bloqueada: write_file entre varias", D.escritura_bloqueada("run_command,write_file") is True)
    check("escritura_bloqueada: replace_file_content en lista", D.escritura_bloqueada(["replace_file_content"]) is True)
    check("escritura_bloqueada: solo run_command -> False", D.escritura_bloqueada("run_command") is False)
    check("escritura_bloqueada: vacío y None -> False",
          not D.escritura_bloqueada("") and not D.escritura_bloqueada(None))
    check("agy_veta_escritura: ruta bajo ~/.claude", D.agy_veta_escritura(os.path.expanduser("~/.claude/skills/antigravity")) is True)
    check("agy_veta_escritura: carpeta temporal -> False", D.agy_veta_escritura(fn) is False)
    check("fuera_de: '..' que sale de cwd -> fuera", D.fuera_de(r"C:\dir", r"C:\dir\..\fuera\a.py") is True)
    check("fuera_de: cwd con '/' y separador final -> dentro", D.fuera_de("C:/dir/", r"C:\dir\a.py") is False)
    check("fuera_de: otra capitalización -> dentro", D.fuera_de(r"C:\Dir", r"c:\DIR\a.py") is False)
    check("fuera_de: otra unidad -> fuera", D.fuera_de(r"C:\dir", r"D:\dir\a.py") is True)
    check("fuera_de: la propia cwd -> dentro", D.fuera_de(r"C:\dir", "C:/dir") is False)

    import argparse
    fi = tempfile.mkdtemp(prefix="timpl_")
    llamadas = []
    orig_d = (D.flujo_parche, D._ejecutar_una, D.agy_veta_escritura, dict(D.ULTIMA), D.VETOS_ESCRITURA_JSON)

    def falso_parche(cfg, b, cwd, modelo, sel, etiq, esq, sb, db):
        llamadas.append((b, sel, etiq, esq, sb, db, modelo))
        return 0

    def ejecucion_con(rechazadas):
        def f(cfg, a, cwd, *r, **k):
            D.ULTIMA.update(conv="c1", modelo="neon", seleccion="s", rechazadas=rechazadas)
            return 4, "", 0, 0
        return f

    def nueva_a():
        return argparse.Namespace(rutas=[], instruccion="tarea", aplicar=False, seguir=None)

    try:
        D.VETOS_ESCRITURA_JSON = os.path.join(fi, "vetos_escritura.json")
        D.flujo_parche = falso_parche
        D._ejecutar_una = ejecucion_con("write_file")     # si se llamara en el caso previo, se notaría
        D.agy_veta_escritura = lambda c: True
        a1 = nueva_a()
        rc1 = D.flujo_implementar({}, a1, fi, "neon", "modo", "implementacion-neon", "implementacion.json",
                                  None, None)
        b1 = llamadas[-1] if llamadas else None
        check("implementar bajo ~/.claude -> parche --aplicar directo (1 sola llamada, esquema parche.json)",
              rc1 == 0 and len(llamadas) == 1 and b1[0].aplicar and b1[3] == "parche.json"
              and b1[0].contrato is None and b1[0].rescate_rechazada is None and a1.aplicar is False
              and b1[2] == "implementacion-neon-via-parche", llamadas)
        D.agy_veta_escritura = orig_d[2]
        rc2 = D.flujo_implementar({}, nueva_a(), fi, "neon", "modo", "implementacion-neon",
                                  "implementacion.json", None, None)
        check("implementar con write_file denegado y sin cambios -> repite por parche --aplicar",
              rc2 == 0 and len(llamadas) == 2 and llamadas[-1][0].aplicar
              and llamadas[-1][1].endswith("->parche-aplicar"), llamadas[1:])
        check("veto de escritura cacheado en vetos_escritura.json evita nuevo intento directo",
              D.agy_veta_escritura(fi) is True)
        rc2_cache = D.flujo_implementar({}, nueva_a(), fi, "neon", "modo", "implementacion-neon",
                                        "implementacion.json", None, None)
        check("segunda llamada en workspace vetado va directo a via-parche sin pasar por _ejecutar_una",
              rc2_cache == 0 and len(llamadas) == 3 and llamadas[-1][2] == "implementacion-neon-via-parche",
              llamadas[2:])
        if os.path.exists(D.VETOS_ESCRITURA_JSON):
            os.remove(D.VETOS_ESCRITURA_JSON)
        D._ejecutar_una = ejecucion_con("run_command")
        rc3 = D.flujo_implementar({}, nueva_a(), fi, "neon", "modo", "implementacion-neon",
                                  "implementacion.json", None, None)
        check("implementar con solo run_command denegado -> no pasa a parche (exit 4)",
              rc3 == 4 and len(llamadas) == 3, (rc3, llamadas[3:]))
        with open(os.path.join(fi, "x.py"), "w", encoding="utf-8") as f_x:
            f_x.write("x = 1\n")
        D._ejecutar_una = ejecucion_con("write_file")
        a4 = argparse.Namespace(rutas=["x.py", "nuevo.py"], instruccion="tarea", aplicar=False, seguir=None)
        rc4 = D.flujo_implementar({}, a4, fi, "argon", "modo", "implementacion-argon", "implementacion.json",
                                  b"entrada", b"diff")
        b4 = llamadas[-1]
        check("implementar->parche conserva rutas, archivo nuevo (1 vez), stdin, diff, modelo y etiqueta",
              rc4 == 0 and len(llamadas) == 4 and b4[0].rutas == ["x.py"]
              and b4[0].instruccion.count("Archivos nuevos que se esperan: nuevo.py") == 1
              and b4[4] == b"entrada" and b4[5] == b"diff" and b4[6] == "argon"
              and b4[2] == "implementacion-argon-via-parche", b4[0].__dict__ if b4 else None)
        if os.path.exists(D.VETOS_ESCRITURA_JSON):
            os.remove(D.VETOS_ESCRITURA_JSON)
        D.ULTIMA["rechazadas"] = "write_file"            # resto de una llamada anterior
        D._ejecutar_una = lambda *r, **k: (4, "", 0, 0)  # esta llamada no llega a actualizar ULTIMA
        rc5 = D.flujo_implementar({}, nueva_a(), fi, "neon", "modo", "implementacion-neon",
                                  "implementacion.json", None, None)
        check("ULTIMA['rechazadas'] de una llamada anterior no dispara el paso a parche",
              rc5 == 4 and len(llamadas) == 4, (rc5, llamadas[4:]))
    finally:
        D.flujo_parche, D._ejecutar_una, D.agy_veta_escritura = orig_d[:3]
        D.VETOS_ESCRITURA_JSON = orig_d[4]
        D.ULTIMA.clear()
        D.ULTIMA.update(orig_d[3])
        shutil.rmtree(fi, ignore_errors=True)
    # --- clasificación verificar-argon / revision-cruzada y reintento arranque / refuerzo Sonnet ---
    check("clasificar_tarea: modo verificar-argon con etiqueta custom -> argon",
          D.clasificar_tarea("revision-cruzada-ronda-neon", "verificacion_h.json", "revisa", "verificar-argon") == "argon")
    check("clasificar_tarea: modo verificar-carbon con etiqueta custom -> carbon",
          D.clasificar_tarea("auditoria-auth", "verificacion_h.json", "revisa", "verificar-carbon") == "carbon")
    check("BINARIOS incluye multimedia/compilados/pesos (.gguf, .mkv, .obj)",
          all(ext in D.BINARIOS for ext in (".gguf", ".mkv", ".obj", ".onnx")))
    orig_exec_deps = (D.correr, D.registrar, D.registrar_auditoria, D.refrescar_cuota_bg_si_vieja, D.time.sleep)
    f_arr = tempfile.mkdtemp(prefix="tarr_")
    try:
        prompts_vistos = []
        intentos = [0]
        def correr_arranque(cmd, cwd, timeout):
            intentos[0] += 1
            prompts_vistos.append(cmd[cmd.index("-p") + 1])
            if intentos[0] == 1:
                return 1, "", "error: failed to start conversation: backend returned an empty conversation id"
            return 0, '{"status":"SUCCESS","response":"OK a.py:1","usage":{"total_tokens":10},"duration_seconds":181645.9,"conversation_id":"c-retry"}', ""
        D.correr = correr_arranque
        D.registrar = lambda *x: None
        D.registrar_auditoria = lambda *x: None
        D.refrescar_cuota_bg_si_vieja = lambda *x: None
        D.time.sleep = lambda *x: None
        a_sonnet = argparse.Namespace(modelo="sonnet", modo=None, instruccion="Audita", seguir=None, timeout=60, crudo=False)
        rc_s, txt_s, dur_s, _ = D._ejecutar_una({"contrato": "Contrato base.", "limite_argumento": 24000, "alias": D.DEFECTO["alias"]},
                                                 a_sonnet, f_arr, "claude-sonnet-5-5-high", "explicito", "revision-cruzada", "", [], None, None, True)
        check("reintento arranque empty conversation id recupera en intento 2",
              rc_s == 0 and intentos[0] == 2 and "OK a.py:1" in txt_s, (rc_s, intentos, txt_s))
        check("contrato Sonnet abre con bloqueo y cierra con RECORDATORIO FINAL",
              prompts_vistos and prompts_vistos[0].startswith("RESTRICCIÓN ESTRICTA")
              and "[RECORDATORIO FINAL:" in prompts_vistos[0])
        check("duración inflada por hibernación (>timeout+120) se acota al tiempo real del proceso",
              dur_s <= 120.0, dur_s)
        check("alias argon/normal/fino apuntan a gemini-pro-orchestrator-argon (agy 1.5.25)",
              all(D.DEFECTO["alias"][k] == "gemini-pro-orchestrator-argon" for k in ("argon", "normal", "fino")))
    finally:
        D.correr, D.registrar, D.registrar_auditoria, D.refrescar_cuota_bg_si_vieja, D.time.sleep = orig_exec_deps
        shutil.rmtree(f_arr, ignore_errors=True)
    check("bajo_cwd con \\0 en cwd -> None", P.bajo_cwd("C:/x\0y", "C:/x\0y/a.py", D.fuera_de) is None)
finally:
    for j in reversed(juncs_n):
        if os.path.lexists(j):
            os.rmdir(j)
    shutil.rmtree(fn, ignore_errors=True)

print("\n".join("  nota: " + n for n in notas))
print("\nFALLOS:", fallos or "ninguno")
shutil.rmtree(base, ignore_errors=True); shutil.rmtree(copia, ignore_errors=True)
sys.exit(1 if fallos else 0)
