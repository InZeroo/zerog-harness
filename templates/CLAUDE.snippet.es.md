## Delegación de solo lectura en Antigravity (`agy -p` vía `zerog-harness`, skill `antigravity`)
- **Regla:** Tú editas el código; Antigravity actúa como **explorador/auditor de solo lectura** con su propia suscripción y devuelve punteros cortos `ruta:línea` que verificas (`sed -n` o `Read` acotado) antes de editar o afirmar hechos. Nunca enviar secretos (`.env`, claves, credenciales).
- **Lánzalo siempre con `run_in_background`** en Claude Code (sin sondear en bucle ni encadenar prefijos).
- **5 escalones Gemini + bolsa separada `Claude and GPT models` (`--modelo`):**
  1. `hydrogen` (por defecto, cuota semanal amplia): `--modo mapa`, `--modo impacto`, `--modo verificar --git-diff` (`hydrogen-xhigh`), `--modo consistencia`, `--modo logs`, `--modo sintesis` y `--lote` (>6 archivos).
  2. `neon` (`--modelo neon` / `neon-xhigh`): `--modo verificar-neon --git-diff` (hilos/concurrencia, COM/Win32/FFI, shaders/GPU, >=4 archivos no críticos), `--modo pruebas` (huecos de tests), `diagnostico-neon`, `desempate`.
  3. `argon` (`--modelo argon` / `normal` / `argon-high`): plan conjunto (`--esquema revision_plan.json --etiqueta revision-plan`), diffs críticos (`--etiqueta revision-diff --git-diff`), segunda opinión (`segunda-opinion`). No bajar manualmente tareas Argon a Hydrogen/Neon: la cascada 429 actúa sola.
  4. `carbon` (`--modelo carbon` / `orquestador-carbon`): frontera máxima en seguridad/CWE/auth/pagos (`--modo verificar-carbon --git-diff`, `auditoria-carbon`, `revision-plan-critico`).
  5. `flash` (`--modelo flash-low`): barridos mecánicos de símbolos (`triaje`).
  6. Bolsa separada `--modelo sonnet|opus|gpt` (`Claude and GPT models`): revisión cruzada multi-familia (`revision-cruzada`) o desvío cuando la ventana 5h de Gemini baje de `<20%`.
- **Cascada automática 429 (6 niveles):** `Carbon -> Argon High -> Neon XHigh -> Hydrogen XHigh -> Flash High -> Sonnet`.
- **Sensor de cuota y Regla de Holgura Semanal:** `--cuota` mide `/usage` (`0` tokens) y calcula `HOLGURA` / `NORMAL` / `AHORRO`. Ante `[cuota-holgura]`, delega más `--modo pruebas`, `--modo logs`, `--modo sintesis` y `--modo verificar-neon` para ahorrar `cache_read` local. Prohibido rodear los hooks con `[IO.File]::ReadAllLines` o scripts temporales.
- **Invocación y sincronización en background:**
  - El comando EMPIEZA siempre por `python {{AGY_SCRIPT}}` con `--cwd "<raíz>"` (sin `cd ... &&`, `[Console]::OutputEncoding=`, `$env:` delante ni `| tail` detrás).
  - No re-explores ni grepees en paralelo los mismos archivos mientras Antigravity corre; si la sesión compacta, usa la sección `## Tareas Antigravity en segundo plano (literal)` del hook de rescate para leer directo el `.output`.
  - Plan conjunto (`revision_plan.json`): pasa los planes arquitectónicos o de modo plan por Argon (máximo **1** ronda `--seguir`), verifica sus citas y muestra qué cambió y qué desacuerdos quedan abiertos.
