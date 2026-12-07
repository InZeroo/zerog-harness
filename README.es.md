[English](README.md) | Español

# zerog-harness

**Arnés de delegación en solo lectura** para **Claude Code** y agentes CLI (`Gemini CLI`, `Codex`, `OpenCode`): descarga a **Antigravity (`agy -p`)** —sobre su propia suscripción— la exploración de repositorios grandes, análisis de impacto, triaje de logs, auditoría de huecos de tests y revisión cruzada de diffs, manteniendo limpio el contexto del agente principal.

> **Nota de cumplimiento:** `zerog-harness` invoca únicamente el CLI oficial `agy -p` en solo lectura (nunca pasa `--dangerously-skip-permissions`), no suplanta credenciales OAuth y filtra archivos sensibles antes de enviar cualquier contexto.

---

## Por qué existe

En sesiones largas de Claude Code aparecen dos problemas acumulativos:
1. **Inflación de contexto y `cache_read`:** Leer decenas de archivos, salidas `.output` pesadas o logs extensos arrastra decenas de miles de tokens que se refacturan en cada turno restante.
2. **Desaprovechamiento de bolsas y pérdida de estado al compactar:** Antigravity Pro incluye **dos bolsas independientes** (`Gemini Models` y `Claude and GPT models`). Sin enrutamiento ni sensor real, una bolsa queda al `100 %` semanal, los contadores de cambios sin verificar se pierden tras cada compactación y las tareas en segundo plano quedan huérfanas.

`zerog-harness` convierte a Antigravity en un **explorador y auditor con citas exactas `ruta:línea`**: Antigravity lee y localiza; Claude Code verifica únicamente las líneas citadas (`sed -n` / `Read` acotado) y realiza todas las ediciones.

---

## Características principales

### 1. Cinco escalones Gemini + bolsa separada `Claude and GPT models`
Los IDs de modelo viven en [`skill/config.json`](skill/config.json) (editables a mano o desde la GUI [`skill/configurador.pyw`](skill/configurador.pyw) cuando `agy` actualiza su catálogo):

| Escalón / Bolsa | Alias / `--modelo` | Uso recomendado |
| :--- | :--- | :--- |
| **1. Hydrogen** *(por defecto)* | `hydrogen`, `hydrogen-xhigh`, `rapido` (`-medium`) | Exploración, análisis de impacto, consistencia docs↔código, triaje de logs (`--modo logs`), síntesis (`--modo sintesis`), verificación rutinaria (`--modo verificar`) y tandas `--lote` |
| **2. Neon** | `neon`, `neon-xhigh`, `orquestador-neon` | Diffs medianos con lógica sutil / hilos / Win32-COM-FFI / GPU (`--modo verificar-neon`), huecos de tests (`--modo pruebas`), bugs esquivos (`diagnostico-neon`), desempate (`desempate`) |
| **3. Argon** | `argon` (`normal`), `argon-high` (`fino`), `orquestador-argon` | Plan conjunto (`revision_plan.json`), diffs críticos estándar (`revision-diff`) y segunda opinión arquitectónica (`segunda-opinion`) |
| **4. Carbon** *(frontera)* | `carbon`, `carbon-medium`, `orquestador-carbon` | Auditorías de seguridad/CWE/auth/pagos (`--modo verificar-carbon`), planes y arquitectura crítica multi-módulo (`revision-plan-critico`) |
| **5. Flash** | `flash`, `flash-low` | Listados mecánicos puros (`triaje`) y último peldaño Gemini del fallback |
| **6. Bolsa separada** *(Claude/GPT)* | `sonnet`, `opus`, `gpt` | Revisión cruzada multi-familia (`revision-cruzada`) o desvío automático cuando la ventana de 5 h de Gemini baja `<20 %` |

### 2. Cascada automática `429` (`agy 1.5.25`)
Nunca bajes manualmente un plan o diff crítico por miedo a la cuota; ante `RESOURCE_EXHAUSTED` (`429`), `agy_delegar.py` desciende en una sola invocación (actualizado a `agy 1.5.25`, donde Argon apunta a `gemini-pro-orchestrator-argon` y `flash` a `gemini-4-hydrogen-low`):

```
Carbon -> Orquestador Argon -> Neon XHigh -> Hydrogen XHigh -> Sonnet (bolsa Claude/GPT)
```

### 3. Modos JSON listos (`--modo`)
Cada modo en [`skill/esquemas/`](skill/esquemas/) fija modelo, etiqueta y JSON Schema con un solo flag:
- **Lectura y auditoría:** `--modo mapa` · `--modo impacto` · `--modo consistencia` · `--modo verificar` · `--modo verificar-neon` · `--modo verificar-argon` · `--modo verificar-carbon` · `--modo pruebas` · `--modo logs` · `--modo sintesis` · `--modo plan` · `--modo responder`
- **Implementación validada:** `--modo implementar` · `--modo implementar-argon` · `--modo arreglo` · `--modo parche` · `--modo parche-argon` *(junto con [`skill/agy_parche.py`](skill/agy_parche.py), diff git y comando Deshacer `git apply -R`; incluye caché `vetos_escritura.json` por workspace)*

### 4. Sensor real `--cuota` y criterio de atribución
- `python agy_delegar.py --cuota` consulta `agy -p "/usage"` (`0` tokens), actualiza `cuota_cache.json` y clasifica en `HOLGURA` / `NORMAL` / `AHORRO`.
- **Importante sobre `/usage`:** la cuota de `Gemini Models` es compartida entre las consultas interactivas en el IDE de Antigravity y las delegaciones de Claude vía `agy_delegar.py`. Si el IDE consume ventana de 5 h en paralelo, `/usage` baja aunque Claude apenas haya delegado; la fuente de verdad exacta del gasto de Claude es `uso.csv`.
- **Sin falsos `[cuota-ahorro]`:** si venció `gemini_5h_reset` o `gemini_sem_reset`, los hooks invalidan la etiqueta caducada y disparan un refresco silencioso en segundo plano (máx. cada `15 min`).

### 5. Hooks resilientes a compactaciones + auto-rescates
- **[`hooks/lectura_grande.py`](hooks/lectura_grande.py) (`PreToolUse`: `Read|Grep|Bash|PowerShell`):** bloquea lecturas enteras `>60 KB`, contabiliza ráfagas de exploración (incluyendo PowerShell `[IO.File]::ReadAllLines` / `Get-Content` / `Select-String`) y escrituras delegadas, conserva `verif_edits` entre compactaciones hasta verificar, y concede una ventana de gracia breve (`90 s` / `4` lecturas acotadas) al verificar citas tras leer `tasks/*.output`.
- **[`hooks/rescate_compactacion.py`](hooks/rescate_compactacion.py) (`SessionStart` `compact`):** recupera de forma determinista archivos editados/leídos, errores recientes, instrucciones del usuario, cuota en caché y tareas `agy_delegar.py` en segundo plano (`LISTA SIN LEER` o `EN CURSO` + ruta exacta al `.output`).
- **[`hooks/subagentes_antigravity.py`](hooks/subagentes_antigravity.py) (`PreToolUse`: `Agent|Task`):** intercepta subagentes de Anthropic (`Explore`, `Plan`, `general-purpose`, excepto `web-fetch` y `statusline-setup`) y redirige a `agy_delegar.py` (`--modo mapa`, `--modo plan`, etc.).
- **Resiliencia en [`skill/agy_delegar.py`](skill/agy_delegar.py):** `--git-diff` interno sin pipes ni secretos, `--lote` en paralelo para Hydrogen/Flash/GPT, reintento automático de arranque ante `empty conversation id`, refuerzo anti-`command` para `sonnet`/`opus`, filtro ampliado de binarios/multimedia, rescate tras `exit 5` (`PRINT_TIMEOUT`), y auto-reintento en la misma conversación tras `exit 4` (`denied_actions`, `RESCATE_RECHAZADA`).

---

## Instalación rápida

Requisitos: **Antigravity CLI (`agy`)** autenticado y **Python 3.10+** (solo librería estándar).

```bash
git clone https://github.com/InZeroo/zerog-harness.git
cd zerog-harness
python install.py
```

Opciones del instalador:
- `--dry-run`: simula los cambios sin escribir en disco.
- `--claude-home <ruta>`: instala en otro perfil distinto de `~/.claude`.
- `--link-agents`: enlaza también `~/.agents/skills/antigravity` para `Gemini CLI` o `Codex`.
- `--force-config`: sobrescribe `config.json` si ya existía (por defecto conserva tu configuración).
- `--print-snippet es` (o `en`): imprime el bloque recomendado para pegar en `~/.claude/CLAUDE.md` (también disponible en [`templates/CLAUDE.snippet.es.md`](templates/CLAUDE.snippet.es.md)).
- `--uninstall`: limpia entradas en `settings.json` y archivos instalados conservando tus historiales `uso.csv` y `auditoria.csv`.

---

## Pruebas automatizadas

No requiere claves de API ni llamadas reales a `agy`:

```bash
python tests/run_all.py
```

Licencia [MIT](LICENSE).
