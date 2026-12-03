"""Configurador de la skill antigravity (agy_delegar.py).

Ventana para cambiar la skill sin tocar el código: modelo por defecto, alias, tiempo límite y el
contrato de solo lectura que se antepone a cada tarea. Guarda en config.json, junto al script, y la
skill lo lee en cada llamada. También permite probar una delegación, ver el consumo (uso.csv) y el
estado de agy. Se abre con el acceso directo del escritorio. Solo librería estándar (tkinter).
"""
import csv, json, os, queue, re, shutil, subprocess, sys, threading, time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter import font as tkfont
from collections import defaultdict
from datetime import datetime, timedelta

DIR = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, DIR)
import agy_delegar as ad  # única fuente de los valores de fábrica y de la lectura de config.json

SCRIPT = os.path.join(DIR, "agy_delegar.py")
SKILL_MD = os.path.join(DIR, "SKILL.md")
ICONO = os.path.join(DIR, "icono.ico")
_consola = os.path.join(os.path.dirname(sys.executable), "python.exe")
PYTHON = _consola if os.path.exists(_consola) else sys.executable
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
POR_DEFECTO = "(por defecto)"

# Permiso de Claude Code: reglas "allow" para que la delegación automática no pida aprobación.
# Mismo texto de comando que usa SKILL.md (C:/Users/.../agy_delegar.py, con barras normales).
SETTINGS = os.path.join(os.environ.get("CLAUDE_HOME") or os.path.join(os.path.expanduser("~"), ".claude"), "settings.json")
_script = SCRIPT.replace("\\", "/")
_script = _script[:1].upper() + _script[1:]
REGLAS_PERMISO = [f"Bash(python {_script} *)", f"PowerShell(python {_script} *)"]

SALIDAS = {
    0: "OK",
    2: "agy no instalado o sin sesión",
    3: "error de agy",
    4: "respuesta vacía (agy intentó acciones bloqueadas en solo lectura, o sin motivo visible)",
    5: "tiempo agotado (PRINT_TIMEOUT: si hubo rescate, la respuesta es PARCIAL)",
}


def miles(n):
    return f"{n:,}".replace(",", ".")


def entero(texto):
    try:
        return int(str(texto).strip() or 0)
    except ValueError:
        return 0


def abrir_en_bloc(ruta):
    if os.name == "nt":
        subprocess.Popen(["notepad.exe", ruta])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", ruta])
    else:
        subprocess.Popen(["xdg-open", ruta])


def leer_settings(ruta=None):
    """settings.json de Claude Code como dict ({} si no existe). ValueError si el JSON está roto."""
    try:
        with open(ruta or SETTINGS, encoding="utf-8-sig") as f:
            texto = f.read()
    except FileNotFoundError:
        return {}
    datos = json.loads(texto) if texto.strip() else {}
    if not isinstance(datos, dict):
        raise ValueError("el archivo no es un objeto JSON")
    return datos


def permisos_faltantes(ruta=None):
    permisos = leer_settings(ruta).get("permissions")
    allow = permisos.get("allow") if isinstance(permisos, dict) else None
    allow = allow if isinstance(allow, list) else []
    return [r for r in REGLAS_PERMISO if r not in allow]


def cambiar_permiso(dar, ruta=None):
    """Agrega (dar=True) o quita las reglas de REGLAS_PERMISO en permissions.allow, sin tocar nada
    más del archivo. Deja la versión anterior en settings.json.bak-configurador."""
    ruta = ruta or SETTINGS
    datos = leer_settings(ruta)
    permisos = datos.setdefault("permissions", {})
    if not isinstance(permisos, dict) or not isinstance(permisos.setdefault("allow", []), list):
        raise ValueError("\"permissions.allow\" no tiene el formato esperado; revisarlo a mano")
    allow = permisos["allow"]
    if dar:
        allow.extend([r for r in REGLAS_PERMISO if r not in allow])
    else:
        allow[:] = [r for r in allow if r not in REGLAS_PERMISO]
    fin_de_linea = "\n"
    if os.path.exists(ruta):
        with open(ruta, "rb") as f:
            if b"\r\n" in f.read():
                fin_de_linea = "\r\n"
        shutil.copy2(ruta, ruta + ".bak-configurador")
    else:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
    temporal = ruta + ".tmp"
    with open(temporal, "w", encoding="utf-8", newline=fin_de_linea) as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(temporal, ruta)


class DialogoAlias(tk.Toplevel):
    """Alta o edición de un alias: nombre corto -> id de modelo."""

    def __init__(self, padre, modelos, nombre="", modelo=""):
        super().__init__(padre)
        self.title("Alias")
        self.transient(padre)
        self.resizable(False, False)
        self.resultado = None
        marco = ttk.Frame(self, padding=14)
        marco.pack(fill="both", expand=True)
        ttk.Label(marco, text="Alias (una palabra):").grid(row=0, column=0, sticky="w", pady=4)
        self.v_nombre = tk.StringVar(value=nombre)
        e = ttk.Entry(marco, textvariable=self.v_nombre, width=20)
        e.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(marco, text="Modelo:").grid(row=1, column=0, sticky="w", pady=4)
        self.v_modelo = tk.StringVar(value=modelo)
        ttk.Combobox(marco, textvariable=self.v_modelo, values=modelos, width=34).grid(
            row=1, column=1, sticky="ew", pady=4)
        botones = ttk.Frame(marco)
        botones.grid(row=2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(botones, text="Aceptar", command=self.aceptar).pack(side="left", padx=4)
        ttk.Button(botones, text="Cancelar", command=self.destroy).pack(side="left")
        self.bind("<Return>", lambda _: self.aceptar())
        self.bind("<Escape>", lambda _: self.destroy())
        e.focus_set()
        self.grab_set()
        padre.wait_window(self)

    def aceptar(self):
        nombre, modelo = self.v_nombre.get().strip(), self.v_modelo.get().strip()
        if not nombre or " " in nombre:
            messagebox.showwarning("Alias", "El alias debe ser una palabra, sin espacios.", parent=self)
            return
        if not modelo:
            messagebox.showwarning("Alias", "Falta el modelo.", parent=self)
            return
        self.resultado = (nombre, modelo)
        self.destroy()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Antigravity · Delegación desde los agentes (Claude Code, Gemini CLI, Codex)")
        self.geometry("1000x780")
        self.minsize(860, 640)
        if os.path.exists(ICONO):
            try:
                self.iconbitmap(default=ICONO)
            except tk.TclError:
                pass
        for nombre in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(nombre).configure(size=10)
        self.fuente_mono = tkfont.Font(family="Consolas", size=10)
        estilo = ttk.Style(self)
        estilo.configure("Titulo.TLabel", font=("Segoe UI Semibold", 11))
        estilo.configure("Gris.TLabel", foreground="#666666")
        estilo.configure("Aviso.TLabel", foreground="#a15c00")
        estilo.configure("Bien.TLabel", foreground="#1d7a32")
        estilo.configure("Treeview", rowheight=24)

        self.cola = queue.Queue()
        self.modelos = []          # ids que devuelve `agy models`
        self.nombres_modelo = {}   # id -> nombre legible
        self.proceso = None
        self.inicio_prueba = 0.0
        self.ultima_conversacion = ""

        self.v_barra = tk.StringVar()
        ttk.Label(self, textvariable=self.v_barra, style="Gris.TLabel", padding=(12, 4)).pack(
            fill="x", side="bottom")  # antes que el cuaderno, para que nunca quede tapada

        cuaderno = ttk.Notebook(self)
        cuaderno.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        self.cuaderno = cuaderno
        self.pestana_config = ttk.Frame(cuaderno, padding=12)
        self.pestana_probar = ttk.Frame(cuaderno, padding=12)
        self.pestana_uso = ttk.Frame(cuaderno, padding=12)
        self.pestana_auditoria = ttk.Frame(cuaderno, padding=12)
        self.pestana_estado = ttk.Frame(cuaderno, padding=12)
        cuaderno.add(self.pestana_config, text="  Configuración  ")
        cuaderno.add(self.pestana_probar, text="  Probar  ")
        cuaderno.add(self.pestana_uso, text="  Consumo  ")
        cuaderno.add(self.pestana_auditoria, text="  Auditoría  ")
        cuaderno.add(self.pestana_estado, text="  Estado  ")
        cuaderno.bind("<<NotebookTabChanged>>", self.al_cambiar_pestana)

        self.armar_config()
        self.armar_probar()
        self.armar_uso()
        self.armar_auditoria()
        self.armar_estado()
        self.refrescar_permiso()

        self.cargar_formulario(ad.cargar_config(avisar=False))
        self.guardado = self.formulario()
        self.actualizar_modelos()
        self.vigilar_cambios()
        self.after(100, self.vaciar_cola)
        self.protocol("WM_DELETE_WINDOW", self.cerrar)

    # ---------- utilidades ----------

    def en_segundo_plano(self, trabajo, al_terminar):
        """Corre `trabajo` en un hilo y entrega el resultado a `al_terminar` en el hilo de la UI."""
        def hilo():
            try:
                res, err = trabajo(), None
            except Exception as e:  # se informa en la UI
                res, err = None, e
            self.cola.put((al_terminar, res, err))
        threading.Thread(target=hilo, daemon=True).start()

    def vaciar_cola(self):
        try:
            while True:
                funcion, res, err = self.cola.get_nowait()
                funcion(res, err)
        except queue.Empty:
            pass
        self.after(100, self.vaciar_cola)

    def correr_agy(self, *args, timeout=90):
        r = subprocess.run([ad.AGY, *args], capture_output=True, stdin=subprocess.DEVNULL,
                           timeout=timeout, creationflags=SIN_VENTANA)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")

    def texto_con_barra(self, padre, alto, mono=False, solo_lectura=False):
        marco = ttk.Frame(padre)
        texto = tk.Text(marco, height=alto, wrap="word", undo=True, relief="solid", borderwidth=1,
                        font=self.fuente_mono if mono else tkfont.nametofont("TkTextFont"),
                        padx=8, pady=6)
        barra = ttk.Scrollbar(marco, orient="vertical", command=texto.yview)
        texto.configure(yscrollcommand=barra.set)
        texto.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        if solo_lectura:
            texto.configure(state="disabled", background="#fafafa")
        return marco, texto

    @staticmethod
    def poner_texto(widget, contenido):
        estado = widget.cget("state")
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", contenido)
        widget.configure(state=estado)

    # ---------- pestaña Configuración ----------

    def armar_config(self):
        p = self.pestana_config
        p.columnconfigure(0, weight=1)
        p.rowconfigure(3, weight=1)

        modelo = ttk.LabelFrame(p, text=" Modelo por defecto ", padding=10)
        modelo.grid(row=0, column=0, sticky="ew")
        modelo.columnconfigure(1, weight=1)
        ttk.Label(modelo, text="Modelo:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.v_modelo = tk.StringVar()
        self.combo_modelo = ttk.Combobox(modelo, textvariable=self.v_modelo, width=40)
        self.combo_modelo.grid(row=0, column=1, sticky="w")
        self.boton_modelos = ttk.Button(modelo, text="Actualizar lista",
                                        command=self.actualizar_modelos)
        self.boton_modelos.grid(row=0, column=2, padx=8)
        self.v_nombre_modelo = tk.StringVar()
        ttk.Label(modelo, textvariable=self.v_nombre_modelo, style="Gris.TLabel").grid(
            row=1, column=1, columnspan=2, sticky="w", pady=(4, 0))
        self.v_modelo.trace_add("write", lambda *_: self.describir_modelo())
        ttk.Label(modelo, style="Gris.TLabel", text=(
            "5 escalones (2026-11-25): Defecto = Hydrogen High (exploración/lote); Neon High "
            "(lógica sutil/COM/hilos); Argon Medium (plan conjunto/diff estándar); Carbon High (máximo rigor: seguridad/arquitectura/adversarial); Flash (triaje/fallback).")).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        if os.environ.get("AGY_MODELO"):
            ttk.Label(modelo, style="Aviso.TLabel", text=(
                f"Ojo: la variable de entorno AGY_MODELO={os.environ['AGY_MODELO']} manda sobre "
                "este valor.")).grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))

        limites = ttk.LabelFrame(p, text=" Límites ", padding=10)
        limites.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(limites, text="Tiempo máximo por llamada (s):").grid(row=0, column=0, sticky="w")
        self.v_timeout = tk.StringVar()
        ttk.Spinbox(limites, from_=30, to=3600, increment=30, textvariable=self.v_timeout,
                    width=8).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(limites, text="Caracteres máximos de la instrucción en línea de comandos:").grid(
            row=0, column=2, sticky="w", padx=(24, 0))
        self.v_limite = tk.StringVar()
        ttk.Spinbox(limites, from_=4000, to=30000, increment=1000, textvariable=self.v_limite,
                    width=8).grid(row=0, column=3, sticky="w", padx=8)
        ttk.Label(limites, style="Gris.TLabel", text=(
            "Si la instrucción es más larga, la skill la pasa por un archivo temporal. Windows corta "
            "la línea de comandos hacia 32.000 caracteres.")).grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

        alias = ttk.LabelFrame(p, text=" Alias de modelo (los usa --modelo y la pestaña Probar) ",
                               padding=10)
        alias.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        alias.columnconfigure(0, weight=1)
        self.arbol_alias = ttk.Treeview(alias, columns=("alias", "modelo"), show="headings",
                                        height=5, selectmode="browse")
        self.arbol_alias.heading("alias", text="Alias")
        self.arbol_alias.heading("modelo", text="Modelo")
        self.arbol_alias.column("alias", width=140, stretch=False)
        self.arbol_alias.column("modelo", width=360)
        self.arbol_alias.grid(row=0, column=0, sticky="ew")
        self.arbol_alias.bind("<Double-1>", lambda _: self.editar_alias())
        botones = ttk.Frame(alias)
        botones.grid(row=0, column=1, sticky="n", padx=(8, 0))
        for texto, accion in (("Agregar…", self.agregar_alias), ("Editar…", self.editar_alias),
                              ("Quitar", self.quitar_alias)):
            ttk.Button(botones, text=texto, command=accion, width=12).pack(pady=2)

        contrato = ttk.LabelFrame(p, text=" Contrato (reglas que se anteponen a cada tarea) ",
                                  padding=10)
        contrato.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        contrato.columnconfigure(0, weight=1)
        contrato.rowconfigure(0, weight=1)
        marco, self.texto_contrato = self.texto_con_barra(contrato, 6)
        marco.grid(row=0, column=0, sticky="nsew")
        ttk.Label(contrato, style="Gris.TLabel", text=(
            "La skill agrega \"TAREA:\" y la instrucción al final. Mantener las reglas de solo "
            "lectura, citas ruta:línea y NO ENCONTRADO: el agente que llama depende de ellas para verificar."),
            wraplength=900, justify="left").grid(row=1, column=0, sticky="w", pady=(6, 0))

        pie = ttk.Frame(p)
        pie.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        self.boton_guardar = ttk.Button(pie, text="Guardar", command=self.guardar)
        self.boton_guardar.pack(side="left")
        ttk.Button(pie, text="Descartar cambios", command=self.descartar).pack(side="left", padx=6)
        ttk.Button(pie, text="Valores de fábrica", command=self.de_fabrica).pack(side="left")
        self.v_estado_config = tk.StringVar()
        self.etiqueta_estado_config = ttk.Label(pie, textvariable=self.v_estado_config)
        self.etiqueta_estado_config.pack(side="right")

    def describir_modelo(self):
        m = self.v_modelo.get().strip()
        if m in self.nombres_modelo:
            self.v_nombre_modelo.set(self.nombres_modelo[m])
        elif m and self.modelos:
            self.v_nombre_modelo.set("No aparece en `agy models`: revisar el id.")
        else:
            self.v_nombre_modelo.set("")

    def cargar_formulario(self, cfg):
        self.v_modelo.set(cfg["modelo_defecto"])
        self.v_timeout.set(str(cfg["timeout"]))
        self.v_limite.set(str(cfg["limite_argumento"]))
        self.arbol_alias.delete(*self.arbol_alias.get_children())
        for nombre, modelo in cfg["alias"].items():
            self.arbol_alias.insert("", "end", values=(nombre, modelo))
        self.texto_contrato.delete("1.0", "end")
        self.texto_contrato.insert("1.0", cfg["contrato"])
        self.texto_contrato.edit_reset()
        self.refrescar_modelos_prueba()

    def formulario(self):
        alias = {}
        for item in self.arbol_alias.get_children():
            nombre, modelo = self.arbol_alias.item(item, "values")
            alias[str(nombre)] = str(modelo)
        return {
            "modelo_defecto": self.v_modelo.get().strip(),
            "alias": alias,
            "timeout": entero(self.v_timeout.get()),
            "limite_argumento": entero(self.v_limite.get()),
            "contrato": self.texto_contrato.get("1.0", "end-1c").strip(),
        }

    def hay_cambios(self):
        return self.formulario() != self.guardado

    def vigilar_cambios(self):
        if self.hay_cambios():
            self.v_estado_config.set("● Hay cambios sin guardar")
            self.etiqueta_estado_config.configure(style="Aviso.TLabel")
        elif not self.v_estado_config.get().startswith("✓"):
            self.v_estado_config.set("Sin cambios" if os.path.exists(ad.CONFIG_JSON)
                                     else "Sin cambios (valores de fábrica, no hay config.json)")
            self.etiqueta_estado_config.configure(style="Gris.TLabel")
        self.after(400, self.vigilar_cambios)

    def agregar_alias(self):
        d = DialogoAlias(self, self.modelos)
        if d.resultado:
            self.poner_alias(*d.resultado)

    def editar_alias(self):
        sel = self.arbol_alias.selection()
        if not sel:
            return
        nombre, modelo = self.arbol_alias.item(sel[0], "values")
        d = DialogoAlias(self, self.modelos, nombre, modelo)
        if d.resultado:
            self.arbol_alias.delete(sel[0])
            self.poner_alias(*d.resultado)

    def poner_alias(self, nombre, modelo):
        for item in self.arbol_alias.get_children():
            if self.arbol_alias.item(item, "values")[0] == nombre:
                self.arbol_alias.item(item, values=(nombre, modelo))
                break
        else:
            self.arbol_alias.insert("", "end", values=(nombre, modelo))
        self.refrescar_modelos_prueba()

    def quitar_alias(self):
        for item in self.arbol_alias.selection():
            self.arbol_alias.delete(item)
        self.refrescar_modelos_prueba()

    def validar(self, cfg):
        if not cfg["modelo_defecto"]:
            return "Falta el modelo por defecto."
        if cfg["timeout"] <= 0:
            return "El tiempo máximo debe ser un número de segundos mayor que 0."
        if not 1000 <= cfg["limite_argumento"] <= 30000:
            return "El límite de caracteres debe estar entre 1.000 y 30.000."
        if not cfg["contrato"]:
            return "El contrato no puede quedar vacío."
        return None

    def guardar(self):
        cfg = self.formulario()
        error = self.validar(cfg)
        if error:
            messagebox.showwarning("No se guardó", error, parent=self)
            return False
        modelo = cfg["alias"].get(cfg["modelo_defecto"], cfg["modelo_defecto"])
        if self.modelos and modelo not in self.modelos and not messagebox.askyesno(
                "Modelo desconocido",
                f"\"{cfg['modelo_defecto']}\" no aparece en la lista de `agy models`.\n"
                "Si está mal escrito, cada llamada fallará (de cualquier agente).\n\n¿Guardar igual?",
                parent=self):
            return False
        malos = [f"{n} → {m}" for n, m in cfg["alias"].items() if self.modelos and m not in self.modelos]
        if malos and not messagebox.askyesno(
                "Alias con modelo desconocido",
                "Estos alias apuntan a modelos que no están en la lista:\n\n" + "\n".join(malos)
                + "\n\n¿Guardar igual?", parent=self):
            return False
        try:
            if os.path.exists(ad.CONFIG_JSON):
                with open(ad.CONFIG_JSON, "rb") as f:
                    previo = f.read()
                with open(ad.CONFIG_JSON + ".bak", "wb") as f:
                    f.write(previo)
            temporal = ad.CONFIG_JSON + ".tmp"
            with open(temporal, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(temporal, ad.CONFIG_JSON)
        except OSError as e:
            messagebox.showerror("No se guardó", f"No se pudo escribir config.json:\n{e}", parent=self)
            return False
        self.guardado = cfg
        self.v_estado_config.set(f"✓ Guardado a las {datetime.now():%H:%M:%S}")
        self.etiqueta_estado_config.configure(style="Bien.TLabel")
        self.v_barra.set(f"Configuración guardada en {ad.CONFIG_JSON} (copia anterior en "
                         "config.json.bak). Rige desde la próxima llamada, para todos los agentes.")
        return True

    def descartar(self):
        self.cargar_formulario(ad.cargar_config(avisar=False))
        self.guardado = self.formulario()
        self.v_estado_config.set("")

    def de_fabrica(self):
        if messagebox.askyesno("Valores de fábrica",
                               "Se cargan en el formulario los valores originales de la skill.\n"
                               "No se aplican hasta pulsar Guardar. ¿Seguir?", parent=self):
            self.cargar_formulario(json.loads(json.dumps(ad.DEFECTO)))

    def actualizar_modelos(self):
        self.boton_modelos.configure(state="disabled")
        self.v_barra.set("Pidiendo la lista de modelos a agy…")

        def trabajo():
            if not os.path.exists(ad.AGY):
                raise FileNotFoundError(f"no se encontró agy en {ad.AGY}")
            rc, out, err = self.correr_agy("models")
            if rc != 0:
                raise RuntimeError(err.strip() or out.strip() or f"exit {rc}")
            return out

        def listo(out, err):
            self.boton_modelos.configure(state="normal")
            if err:
                self.v_barra.set(f"No se pudo listar los modelos: {err}")
                return
            self.modelos, self.nombres_modelo = [], {}
            for linea in out.splitlines():
                partes = linea.strip().split("\t")
                if len(partes) >= 2 and re.fullmatch(r"[a-z0-9][a-z0-9.\-]+", partes[0]):
                    self.modelos.append(partes[0])
                    self.nombres_modelo[partes[0]] = partes[1].strip()
            self.combo_modelo.configure(values=self.modelos)
            self.describir_modelo()
            self.refrescar_modelos_prueba()
            aviso = ("" if self.boton_permiso.cget("text") == "Quitar permiso" else
                     "   ⚠ Falta el permiso de Claude Code: pestaña Estado → Dar permiso.")
            self.v_barra.set(f"{len(self.modelos)} modelos disponibles en Antigravity.{aviso}")

        self.en_segundo_plano(trabajo, listo)

    # ---------- pestaña Probar ----------

    def armar_probar(self):
        p = self.pestana_probar
        p.columnconfigure(0, weight=1)
        p.rowconfigure(4, weight=1)

        ttk.Label(p, text="Instrucción (concreta y cerrada; Antigravity solo lee):",
                  style="Titulo.TLabel").grid(row=0, column=0, sticky="w")
        marco, self.texto_instruccion = self.texto_con_barra(p, 4)
        marco.grid(row=1, column=0, sticky="ew", pady=(4, 8))

        opciones = ttk.Frame(p)
        opciones.grid(row=2, column=0, sticky="ew")
        opciones.columnconfigure(1, weight=1)
        ttk.Label(opciones, text="Carpeta del proyecto:").grid(row=0, column=0, sticky="w")
        self.v_cwd = tk.StringVar(value=os.path.expanduser("~"))
        ttk.Entry(opciones, textvariable=self.v_cwd).grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Button(opciones, text="Elegir…", command=self.elegir_cwd).grid(row=0, column=2)

        ttk.Label(opciones, text="Material extra:").grid(row=1, column=0, sticky="nw", pady=(8, 0))
        self.lista_rutas = tk.Listbox(opciones, height=3, relief="solid", borderwidth=1)
        self.lista_rutas.grid(row=1, column=1, sticky="ew", padx=8, pady=(8, 0))
        rutas = ttk.Frame(opciones)
        rutas.grid(row=1, column=2, sticky="n", pady=(8, 0))
        ttk.Button(rutas, text="Archivo…", width=10, command=self.agregar_archivo).pack(pady=1)
        ttk.Button(rutas, text="Carpeta…", width=10, command=self.agregar_carpeta).pack(pady=1)
        ttk.Button(rutas, text="Quitar", width=10, command=self.quitar_ruta).pack(pady=1)

        fila = ttk.Frame(opciones)
        fila.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Label(fila, text="Modelo:").pack(side="left")
        self.v_modelo_prueba = tk.StringVar(value=POR_DEFECTO)
        self.combo_prueba = ttk.Combobox(fila, textvariable=self.v_modelo_prueba, width=32,
                                         state="readonly")
        self.combo_prueba.pack(side="left", padx=8)
        self.v_seguir = tk.BooleanVar(value=False)
        self.check_seguir = ttk.Checkbutton(fila, text="Continuar la conversación anterior",
                                            variable=self.v_seguir, state="disabled")
        self.check_seguir.pack(side="left", padx=(16, 0))

        acciones = ttk.Frame(p)
        acciones.grid(row=3, column=0, sticky="ew", pady=(10, 6))
        self.boton_enviar = ttk.Button(acciones, text="Enviar a Antigravity", command=self.enviar)
        self.boton_enviar.pack(side="left")
        self.boton_cancelar = ttk.Button(acciones, text="Cancelar", command=self.cancelar,
                                         state="disabled")
        self.boton_cancelar.pack(side="left", padx=6)
        self.barra_progreso = ttk.Progressbar(acciones, mode="determinate", length=160)
        self.barra_progreso.pack(side="left", padx=10)
        self.v_reloj = tk.StringVar()
        ttk.Label(acciones, textvariable=self.v_reloj, style="Gris.TLabel").pack(side="left")

        marco, self.texto_respuesta = self.texto_con_barra(p, 10, mono=True, solo_lectura=True)
        marco.grid(row=4, column=0, sticky="nsew")
        self.v_resumen = tk.StringVar(value="Usa la configuración guardada. Cada prueba gasta cuota "
                                            "de Antigravity (unos 30.000-70.000 tokens).")
        ttk.Label(p, textvariable=self.v_resumen, style="Gris.TLabel", wraplength=900,
                  justify="left").grid(row=5, column=0, sticky="w", pady=(6, 0))

    def refrescar_modelos_prueba(self):
        alias = [self.arbol_alias.item(i, "values")[0] for i in self.arbol_alias.get_children()]
        self.combo_prueba.configure(values=[POR_DEFECTO, *alias, *self.modelos])

    def elegir_cwd(self):
        carpeta = filedialog.askdirectory(parent=self, initialdir=self.v_cwd.get() or None,
                                          title="Carpeta del proyecto (workspace de Antigravity)")
        if carpeta:
            self.v_cwd.set(os.path.normpath(carpeta))

    def agregar_archivo(self):
        for ruta in filedialog.askopenfilenames(parent=self, initialdir=self.v_cwd.get() or None):
            self.lista_rutas.insert("end", os.path.normpath(ruta))

    def agregar_carpeta(self):
        carpeta = filedialog.askdirectory(parent=self, initialdir=self.v_cwd.get() or None)
        if carpeta:
            self.lista_rutas.insert("end", os.path.normpath(carpeta))

    def quitar_ruta(self):
        for i in reversed(self.lista_rutas.curselection()):
            self.lista_rutas.delete(i)

    def enviar(self):
        instruccion = self.texto_instruccion.get("1.0", "end-1c").strip()
        cwd = self.v_cwd.get().strip()
        if not instruccion:
            messagebox.showwarning("Falta la instrucción", "Escribir qué tiene que leer o revisar.",
                                   parent=self)
            return
        if not os.path.isdir(cwd):
            messagebox.showwarning("Carpeta", f"No existe la carpeta:\n{cwd}", parent=self)
            return
        if self.hay_cambios() and not messagebox.askyesno(
                "Cambios sin guardar",
                "La prueba usa la configuración GUARDADA, no la que está en pantalla.\n¿Probar igual?",
                parent=self):
            return
        cmd = [PYTHON, SCRIPT, instruccion, *self.lista_rutas.get(0, "end"), "--cwd", cwd]
        if self.v_modelo_prueba.get() not in ("", POR_DEFECTO):
            cmd += ["--modelo", self.v_modelo_prueba.get()]
        if self.v_seguir.get() and self.ultima_conversacion:
            cmd += ["--seguir", self.ultima_conversacion]
        try:
            self.proceso = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            creationflags=SIN_VENTANA)
        except OSError as e:
            messagebox.showerror("No se pudo lanzar", str(e), parent=self)
            return
        self.poner_texto(self.texto_respuesta, "")
        self.v_resumen.set("Antigravity está leyendo…")
        self.boton_enviar.configure(state="disabled")
        self.boton_cancelar.configure(state="normal")
        self.barra_progreso.configure(mode="indeterminate")
        self.barra_progreso.start(12)
        self.inicio_prueba = time.time()
        self.latir()
        proceso = self.proceso

        def trabajo():
            out, err = proceso.communicate()
            return proceso.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

        self.en_segundo_plano(trabajo, self.prueba_terminada)

    def latir(self):
        if self.proceso is not None:
            self.v_reloj.set(f"{time.time() - self.inicio_prueba:.0f} s")
            self.after(500, self.latir)

    def cancelar(self):
        if self.proceso is not None and self.proceso.poll() is None:
            # /T: también corta el agy.exe hijo, no solo el python intermedio
            subprocess.run(["taskkill", "/PID", str(self.proceso.pid), "/T", "/F"],
                           capture_output=True, creationflags=SIN_VENTANA)
            self.v_resumen.set("Cancelado.")

    def prueba_terminada(self, res, err):
        self.proceso = None
        self.barra_progreso.stop()
        self.barra_progreso.configure(mode="determinate", value=0)
        self.boton_enviar.configure(state="normal")
        self.boton_cancelar.configure(state="disabled")
        if err:
            self.v_resumen.set(f"Falló al esperar el proceso: {err}")
            return
        codigo, out, errtxt = res
        self.poner_texto(self.texto_respuesta, out.strip() or "(sin respuesta)")
        lineas = [l.replace("[antigravity] ", "") for l in errtxt.strip().splitlines() if l.strip()]
        conv = re.search(r"conversación ([0-9a-f-]{36})", errtxt)
        if conv:
            self.ultima_conversacion = conv.group(1)
            self.check_seguir.configure(state="normal",
                                        text=f"Continuar la conversación {conv.group(1)[:8]}…")
        significado = SALIDAS.get(codigo, f"exit {codigo}")
        self.v_resumen.set(f"Resultado: {significado}.  " + "  ·  ".join(lineas[-3:]))
        self.cargar_uso()

    # ---------- pestaña Consumo ----------

    def armar_uso(self):
        p = self.pestana_uso
        p.columnconfigure(0, weight=1)
        p.rowconfigure(2, weight=1)
        self.v_totales = tk.StringVar()
        ttk.Label(p, textvariable=self.v_totales, style="Titulo.TLabel", justify="left").grid(
            row=0, column=0, sticky="w")

        f_mod = ttk.Frame(p)
        f_mod.grid(row=1, column=0, sticky="ew", pady=(8, 10))
        f_mod.columnconfigure(0, weight=1)
        self.arbol_modelos = ttk.Treeview(f_mod, columns=("modelo", "llamadas", "tokens", "promedio",
                                                          "cache"), show="headings", height=7)
        for col, titulo, ancho in (("modelo", "Modelo", 260), ("llamadas", "Llamadas", 90),
                                   ("tokens", "Tokens", 130), ("promedio", "Promedio", 130),
                                   ("cache", "Leídos de caché", 140)):
            self.arbol_modelos.heading(col, text=titulo)
            self.arbol_modelos.column(col, width=ancho, anchor="w" if col == "modelo" else "e")
        self.arbol_modelos.grid(row=0, column=0, sticky="ew")
        sb_mod = ttk.Scrollbar(f_mod, orient="vertical", command=self.arbol_modelos.yview)
        self.arbol_modelos.configure(yscrollcommand=sb_mod.set)
        sb_mod.grid(row=0, column=1, sticky="ns")

        marco = ttk.Frame(p)
        marco.grid(row=2, column=0, sticky="nsew")
        marco.columnconfigure(0, weight=1)
        marco.rowconfigure(0, weight=1)
        columnas = (("fecha", "Fecha", 150), ("proyecto", "Proyecto", 220), ("modelo", "Modelo", 190),
                    ("resultado", "Resultado", 150), ("segundos", "Segundos", 80),
                    ("tokens", "Tokens", 100), ("cache", "Caché", 110), ("etiqueta", "Etiqueta", 90))
        self.arbol_uso = ttk.Treeview(marco, columns=[c[0] for c in columnas], show="headings")
        for col, titulo, ancho in columnas:
            self.arbol_uso.heading(col, text=titulo)
            self.arbol_uso.column(col, width=ancho,
                                  anchor="e" if col in ("segundos", "tokens", "cache") else "w")
        barra = ttk.Scrollbar(marco, orient="vertical", command=self.arbol_uso.yview)
        self.arbol_uso.configure(yscrollcommand=barra.set)
        self.arbol_uso.grid(row=0, column=0, sticky="nsew")
        barra.grid(row=0, column=1, sticky="ns")

        pie = ttk.Frame(p)
        pie.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(pie, text="Actualizar", command=self.cargar_uso).pack(side="left")
        ttk.Button(pie, text="Abrir uso.csv", command=self.abrir_csv).pack(side="left", padx=6)
        ttk.Label(pie, style="Gris.TLabel", text=(
            "Tokens gastados en la cuota de Antigravity (no en el agente que llama). La cuota total de la "
            "suscripción aún no está medida.")).pack(side="right")

    def cargar_uso(self):
        self.arbol_uso.delete(*self.arbol_uso.get_children())
        self.arbol_modelos.delete(*self.arbol_modelos.get_children())
        try:
            with open(ad.USO_CSV, encoding="utf-8", newline="") as f:
                filas = list(csv.DictReader(f))
        except FileNotFoundError:
            self.v_totales.set("Todavía no hay llamadas registradas.")
            return
        except OSError as e:
            self.v_totales.set(f"No se pudo leer uso.csv: {e}")
            return
        hoy = datetime.now().date()
        semana = datetime.now() - timedelta(days=7)
        total = cache = n_hoy = t_hoy = n_semana = t_semana = 0
        por_modelo = defaultdict(lambda: [0, 0, 0])
        tope = 290     # las filas viejas de exit 4 por tiempo son de cuando el timeout era 300 s
        for fila in reversed(filas):
            tokens = entero(fila.get("total"))
            leidos = entero(fila.get("cache"))
            try:
                fecha = datetime.fromisoformat(fila.get("fecha", ""))
            except ValueError:
                fecha = None
            total += tokens
            cache += leidos
            por_modelo[fila.get("modelo", "?")][0] += 1
            por_modelo[fila.get("modelo", "?")][1] += tokens
            por_modelo[fila.get("modelo", "?")][2] += leidos
            if fecha and fecha.date() == hoy:
                n_hoy, t_hoy = n_hoy + 1, t_hoy + tokens
            if fecha and fecha >= semana:
                n_semana, t_semana = n_semana + 1, t_semana + tokens
            codigo, status = entero(fila.get("exit")), fila.get("status", "")
            try:
                segundos = float(fila.get("segundos") or 0)
            except ValueError:
                segundos = 0
            if codigo == 4 and status == "SUCCESS" and not fila.get("rechazadas") and segundos >= tope:
                codigo, status = 5, "PRINT_TIMEOUT"     # filas de antes del 2026-10-18 lo marcaban 4
            if status == "RESCATE":
                resultado = "rescate (parcial)"
            else:
                resultado = "OK" if codigo == 0 else f"{codigo} · {status}"
            self.arbol_uso.insert("", "end", values=(
                fecha.strftime("%Y-%m-%d %H:%M") if fecha else fila.get("fecha", ""),
                os.path.basename(fila.get("proyecto", "").rstrip("\\/")) or fila.get("proyecto", ""),
                fila.get("modelo", ""), resultado, fila.get("segundos", ""),
                miles(tokens) if tokens else "", miles(leidos) if leidos else "",
                fila.get("etiqueta") or ""))
        n = len(filas)
        promedio = total // n if n else 0
        self.v_totales.set(
            f"{n} llamadas · {miles(total)} tokens en total (+{miles(cache)} leídos de caché) · "
            f"{miles(promedio)} de promedio\n"
            f"Hoy: {n_hoy} llamadas, {miles(t_hoy)} tokens · Últimos 7 días: {n_semana} llamadas, "
            f"{miles(t_semana)} tokens")
        for modelo, (llamadas, tokens, leidos) in sorted(por_modelo.items(), key=lambda x: -x[1][1]):
            self.arbol_modelos.insert("", "end", values=(
                modelo, llamadas, miles(tokens), miles(tokens // llamadas if llamadas else 0),
                miles(leidos)))

    def abrir_csv(self):
        if os.path.exists(ad.USO_CSV):
            os.startfile(ad.USO_CSV)
        else:
            messagebox.showinfo("uso.csv", "Todavía no existe: se crea con la primera llamada.",
                                parent=self)

    # ---------- pestaña Estado ----------

    def armar_estado(self):
        p = self.pestana_estado
        p.columnconfigure(0, weight=1)
        p.rowconfigure(3, weight=1)

        permiso = ttk.LabelFrame(p, text=" Permiso de Claude Code ", padding=10)
        permiso.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        permiso.columnconfigure(0, weight=1)
        self.v_permiso = tk.StringVar()
        self.etiqueta_permiso = ttk.Label(permiso, textvariable=self.v_permiso,
                                          font=("Segoe UI Semibold", 10))
        self.etiqueta_permiso.grid(row=0, column=0, sticky="w")
        self.boton_permiso = ttk.Button(permiso, text="Dar permiso", width=16,
                                        command=self.alternar_permiso)
        self.boton_permiso.grid(row=0, column=1, padx=(8, 0))
        ttk.Button(permiso, text="Ver settings.json", width=16,
                   command=lambda: abrir_en_bloc(SETTINGS)).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(permiso, style="Gris.TLabel", wraplength=900, justify="left", text=(
            "Agrega a la lista \"allow\" de ~/.claude/settings.json dos reglas que dejan a Claude "
            "correr agy_delegar.py (y nada más) sin pedirte aprobación en cada delegación. "
            "Antigravity sigue siendo de solo lectura. La versión anterior del archivo queda en "
            "settings.json.bak-configurador.")).grid(row=1, column=0, columnspan=3, sticky="w",
                                                    pady=(6, 0))

        datos = ttk.Frame(p)
        datos.grid(row=1, column=0, sticky="ew")
        filas = (
            ("agy:", ad.AGY + ("" if os.path.exists(ad.AGY) else "   (NO ENCONTRADO)")),
            ("Skill:", DIR),
            ("Configuración:", ad.CONFIG_JSON),
            ("Registro de consumo:", ad.USO_CSV),
            ("Permisos de Claude Code:", SETTINGS),
        )
        for i, (etiqueta, valor) in enumerate(filas):
            ttk.Label(datos, text=etiqueta).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Label(datos, text=valor, style="Gris.TLabel").grid(row=i, column=1, sticky="w",
                                                                    padx=8, pady=2)
        botones = ttk.Frame(p)
        botones.grid(row=2, column=0, sticky="w", pady=(10, 8))
        self.boton_comprobar = ttk.Button(botones, text="Comprobar agy (versión, sesión, modelos)",
                                          command=self.comprobar)
        self.boton_comprobar.pack(side="left")
        ttk.Button(botones, text="Abrir carpeta de la skill",
                   command=lambda: os.startfile(DIR)).pack(side="left", padx=6)
        ttk.Button(botones, text="Editar SKILL.md",
                   command=lambda: abrir_en_bloc(SKILL_MD)).pack(side="left")
        ttk.Button(botones, text="Ver agy_delegar.py",
                   command=lambda: abrir_en_bloc(SCRIPT)).pack(side="left", padx=6)
        marco, self.texto_estado = self.texto_con_barra(p, 10, mono=True, solo_lectura=True)
        marco.grid(row=3, column=0, sticky="nsew")
        ttk.Label(p, style="Gris.TLabel", wraplength=900, justify="left", text=(
            "Seguridad: la skill nunca pasa --dangerously-skip-permissions; en modo headless agy "
            "rechaza cualquier comando y la regla global de Antigravity (SOLO CLAUDE PUEDE TOCAR EL "
            "CÓDIGO) le impide editar. El material que se delega sale hacia Google: no usar con "
            "archivos de secretos.")).grid(row=4, column=0, sticky="w", pady=(8, 0))

    def refrescar_permiso(self):
        """Lee settings.json y pone el texto, el botón y la marca de la pestaña. Devuelve la lista
        de reglas que faltan, o None si no se pudo leer."""
        try:
            faltan = permisos_faltantes()
        except (OSError, ValueError) as e:
            self.v_permiso.set(f"No se pudo leer settings.json: {e}")
            self.etiqueta_permiso.configure(style="Aviso.TLabel")
            self.boton_permiso.configure(text="Dar permiso", state="disabled")
            self.cuaderno.tab(self.pestana_estado, text="  Estado ⚠  ")
            return None
        if faltan:
            self.v_permiso.set("✗ Falta el permiso: Claude te pide aprobación cada vez que delega "
                               "en Antigravity.")
            self.etiqueta_permiso.configure(style="Aviso.TLabel")
            self.boton_permiso.configure(text="Dar permiso", state="normal")
            self.cuaderno.tab(self.pestana_estado, text="  Estado ⚠  ")
        else:
            self.v_permiso.set("✓ Permiso concedido: Claude delega en Antigravity sin pedirte "
                               "aprobación.")
            self.etiqueta_permiso.configure(style="Bien.TLabel")
            self.boton_permiso.configure(text="Quitar permiso", state="normal")
            self.cuaderno.tab(self.pestana_estado, text="  Estado  ")
        return faltan

    def alternar_permiso(self):
        faltan = self.refrescar_permiso()
        if faltan is None:
            return
        if faltan:
            pregunta = ("Se agregan a la lista \"allow\" de\n" + SETTINGS + "\nestas reglas:\n\n"
                        + "\n".join(faltan) + "\n\nClaude podrá correr agy_delegar.py sin pedirte "
                        "aprobación cada vez. No cambia nada más del archivo. ¿Agregar?")
            titulo = "Dar permiso"
        else:
            pregunta = ("Se quitan de " + SETTINGS + " las reglas de agy_delegar.py.\n\nClaude "
                        "volverá a pedirte aprobación en cada delegación. ¿Quitar?")
            titulo = "Quitar permiso"
        if not messagebox.askyesno(titulo, pregunta, parent=self):
            return
        try:
            cambiar_permiso(dar=bool(faltan))
        except (OSError, ValueError) as e:
            messagebox.showerror(titulo, f"No se pudo modificar settings.json:\n{e}", parent=self)
            return
        self.refrescar_permiso()
        self.v_barra.set(("Permiso agregado" if faltan else "Permiso quitado")
                         + f" en {SETTINGS} (copia anterior en settings.json.bak-configurador). "
                         "Rige para las sesiones nuevas de Claude Code.")

    def comprobar(self):
        self.boton_comprobar.configure(state="disabled")
        self.poner_texto(self.texto_estado, "Comprobando…")

        def trabajo():
            r = subprocess.run([PYTHON, SCRIPT, "--estado"], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=150, creationflags=SIN_VENTANA)
            return (r.returncode, r.stdout.decode("utf-8", "replace"),
                    r.stderr.decode("utf-8", "replace"))

        def listo(res, err):
            self.boton_comprobar.configure(state="normal")
            if err:
                self.poner_texto(self.texto_estado, f"Falló: {err}")
                return
            codigo, out, errtxt = res
            if codigo == 0:
                cabecera = "TODO BIEN"
            else:
                cabecera = f"PROBLEMA (exit {codigo}: {SALIDAS.get(codigo, '?')})"
            self.poner_texto(self.texto_estado, f"{cabecera}\n\n{out.strip()}\n\n{errtxt.strip()}")

        self.en_segundo_plano(trabajo, listo)

    # ---------- general ----------

    def armar_auditoria(self):
        p = self.pestana_auditoria
        p.columnconfigure(0, weight=1)
        p.rowconfigure(2, weight=1)

        top = ttk.Frame(p)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Button(top, text="Actualizar", command=self.cargar_auditoria).pack(side="left")
        self.v_solo_alertas_aud = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Solo alertas (REVISAR / AVISO)",
                        variable=self.v_solo_alertas_aud,
                        command=self.cargar_auditoria).pack(side="left", padx=(10, 0))
        ttk.Button(top, text="Abrir auditoria.csv",
                   command=self.abrir_auditoria_csv).pack(side="right")
        ttk.Button(top, text="Auditar en consola",
                   command=self.abrir_auditoria_consola).pack(side="right", padx=(0, 8))

        self.lbl_resumen_aud = ttk.Label(p, text="", style="Gris.TLabel", wraplength=780, justify="left")
        self.lbl_resumen_aud.grid(row=1, column=0, sticky="ew", pady=(8, 8))

        cont = ttk.Frame(p)
        cont.grid(row=2, column=0, sticky="nsew")
        cont.columnconfigure(0, weight=1)
        cont.rowconfigure(0, weight=1)

        cols = ("fecha", "proyecto", "seleccion", "pedido_usado", "esperado", "etiqueta", "veredicto")
        self.arbol_auditoria = ttk.Treeview(cont, columns=cols, show="headings", height=12)
        titulos = (
            ("fecha", "Fecha", 132),
            ("proyecto", "Proyecto", 130),
            ("seleccion", "Selección", 118),
            ("pedido_usado", "Pedido -> Usado", 220),
            ("esperado", "Esperado", 72),
            ("etiqueta", "Etiqueta", 120),
            ("veredicto", "Veredicto", 250),
        )
        for col, tit, ancho in titulos:
            self.arbol_auditoria.heading(col, text=tit)
            self.arbol_auditoria.column(col, width=ancho, anchor="w")
        self.arbol_auditoria.tag_configure("revisar", foreground="#b91c1c")
        self.arbol_auditoria.tag_configure("aviso", foreground="#b45309")
        self.arbol_auditoria.tag_configure("fallback", foreground="#1d4ed8")
        self.arbol_auditoria.tag_configure("ok", foreground="#15803d")

        sb_y = ttk.Scrollbar(cont, orient="vertical", command=self.arbol_auditoria.yview)
        sb_x = ttk.Scrollbar(cont, orient="horizontal", command=self.arbol_auditoria.xview)
        self.arbol_auditoria.configure(yscrollcommand=sb_y.set, xscrollcommand=sb_x.set)
        self.arbol_auditoria.grid(row=0, column=0, sticky="nsew")
        sb_y.grid(row=0, column=1, sticky="ns")
        sb_x.grid(row=1, column=0, sticky="ew")

    def cargar_auditoria(self):
        import types
        import agy_delegar as ad
        import auditar_modelos as am

        for item in self.arbol_auditoria.get_children():
            self.arbol_auditoria.delete(item)

        args = types.SimpleNamespace(
            desde=am.FECHA_CAMBIO_3_ESCALONES,
            todo=False,
            dias=3,
            limite=80,
            solo_alertas=bool(self.v_solo_alertas_aud.get()),
            sin_transcripciones=False,
            auditoria=ad.AUDITORIA_CSV,
            uso=ad.USO_CSV,
            claude_dir=am.CLAUDE_PROJECTS_DEFAULT,
        )
        info = am.construir_informe(args)
        res = info["resumen_uso"]
        antes_tot = sum(res["antes"].values())
        desp_tot = sum(res["despues"].values())

        if info["auditoria"]:
            filas_src = []
            for r in reversed(info["auditoria"]):
                vered = r.get("veredicto") or ""
                if args.solo_alertas and not am.es_alerta(vered):
                    continue
                filas_src.append((
                    (r.get("fecha") or "")[:19],
                    am.proyecto_corto(r.get("proyecto")),
                    r.get("seleccion") or "",
                    f"{r.get('modelo_pedido', '')} -> {r.get('modelo_usado', '')}",
                    r.get("esperado") or "",
                    r.get("etiqueta") or "-",
                    vered,
                ))
            fuente = f"auditoria.csv ({len(info['auditoria'])} llamadas desde {am.FECHA_CAMBIO_3_ESCALONES})"
        else:
            filas_src = []
            for r in reversed(info["uso_reciente"]):
                vered = r.get("veredicto") or ""
                if args.solo_alertas and not am.es_alerta(vered):
                    continue
                filas_src.append((
                    (r.get("fecha") or "")[:19],
                    r.get("proyecto") or "",
                    "[uso.csv]",
                    r.get("modelo") or "",
                    r.get("esperado") or "",
                    r.get("etiqueta") or "-",
                    vered,
                ))
            fuente = (f"uso.csv desde {am.FECHA_CAMBIO_3_ESCALONES} (auditoria.csv se creará en la "
                      f"próxima llamada a agy_delegar.py)")

        for vals in filas_src[:200]:
            v = vals[6]
            if v.startswith("REVISAR"):
                tag = "revisar"
            elif v.startswith("AVISO"):
                tag = "aviso"
            elif "fallback" in v:
                tag = "fallback"
            else:
                tag = "ok"
            self.arbol_auditoria.insert("", "end", values=vals, tags=(tag,))

        cuota = ad.leer_cuota_cache() if hasattr(ad, "leer_cuota_cache") else None
        linea_cuota = ""
        if cuota:
            linea_cuota = (f"\nCuota /usage ({cuota.get('actualizado', '?')}): Gemini {cuota.get('gemini_sem_pct', '?')}% sem "
                           f"({cuota.get('gemini_5h_pct', '?')}% 5h)  |  Claude/GPT {cuota.get('claude_sem_pct', '?')}% sem "
                           f"({cuota.get('claude_5h_pct', '?')}% 5h)  |  Modo: {cuota.get('modo_cuota', '?')}")
        self.lbl_resumen_aud.config(text=(
            f"Histórico antes de {am.FECHA_CAMBIO_3_ESCALONES}: {antes_tot} llamadas {dict(res['antes'])} "
            f"(defecto era Argon)  |  Desde {am.FECHA_CAMBIO_3_ESCALONES}: {desp_tot} llamadas {dict(res['despues'])}\n"
            f"Mostrando: {fuente}  |  Logs Claude (3d): {len(info['eventos_claude'])} comandos  |  "
            f"Alertas críticas: {info['alertas_revisar']}{linea_cuota}"
        ))

    def abrir_auditoria_csv(self):
        import os
        import agy_delegar as ad
        if os.path.exists(ad.AUDITORIA_CSV):
            os.startfile(ad.AUDITORIA_CSV)
        else:
            messagebox.showinfo(
                "Auditoría",
                f"Todavía no existe {ad.AUDITORIA_CSV}.\nSe creará automáticamente en la próxima llamada a agy_delegar.py."
            )

    def abrir_auditoria_consola(self):
        import os, subprocess, sys
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auditar_modelos.py")
        subprocess.Popen(["cmd.exe", "/k", sys.executable, script])

    def al_cambiar_pestana(self, _):
        actual = self.cuaderno.select()
        if actual == str(self.pestana_uso):
            self.cargar_uso()
        elif actual == str(self.pestana_auditoria):
            self.cargar_auditoria()
        elif actual == str(self.pestana_estado):
            self.refrescar_permiso()  # por si settings.json cambió por fuera
            if not self.texto_estado.get("1.0", "end-1c"):
                self.comprobar()

    def cerrar(self):
        if self.proceso is not None and self.proceso.poll() is None:
            if not messagebox.askyesno("Prueba en curso", "Hay una prueba en curso. ¿Cancelarla y "
                                                          "salir?", parent=self):
                return
            self.cancelar()
        if self.hay_cambios():
            r = messagebox.askyesnocancel("Cambios sin guardar", "¿Guardar los cambios antes de "
                                                                 "salir?", parent=self)
            if r is None or (r and not self.guardar()):
                return
        self.destroy()


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # texto nítido con escalado de Windows
    except (AttributeError, OSError):
        pass
    App().mainloop()


if __name__ == "__main__":
    main()
