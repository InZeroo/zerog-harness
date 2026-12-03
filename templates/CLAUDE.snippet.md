## Read-only Antigravity Delegation (`agy -p` via `zerog-harness`, skill `antigravity`)
- **Rule:** You edit code; Antigravity acts as a **read-only scout/auditor** on its own subscription quota, returning concise `path:line` pointers that you verify (`sed -n` or bounded `Read`) before editing or asserting facts. Never send `.env`, keys, or credentials.
- **Always use `run_in_background`** in Claude Code (never poll in tight `cat`/`ls` loops or chain shell prefixes).
- **5 Gemini tiers + separate `Claude and GPT models` pool (`--modelo`):**
  1. `hydrogen` (default, high weekly quota): `--modo mapa`, `--modo impacto`, `--modo verificar --git-diff` (`hydrogen-xhigh`), `--modo consistencia`, `--modo logs`, `--modo sintesis`, and `--lote` (>6 files).
  2. `neon` (`--modelo neon` / `neon-xhigh`): `--modo verificar-neon --git-diff` (concurrency, Win32/COM/FFI, shaders/GPU, >=4 non-critical files), `--modo pruebas` (test coverage gaps), `diagnostico-neon`, `desempate`.
  3. `argon` (`--modelo argon` / `normal` / `argon-high`): joint plan review (`--esquema revision_plan.json --etiqueta revision-plan`), critical diffs (`--etiqueta revision-diff --git-diff`), second opinion (`segunda-opinion`). Do NOT downgrade Argon tasks manually; the 429 cascade handles fallback.
  4. `carbon` (`--modelo carbon` / `orquestador-carbon`): security/CWE/auth/payments (`--modo verificar-carbon --git-diff`, `auditoria-carbon`, `revision-plan-critico`).
  5. `flash` (`--modelo flash-low`): mechanical symbol listings (`triaje`).
  6. Separate pool `--modelo sonnet|opus|gpt` (`Claude and GPT models` quota): cross-family review (`revision-cruzada`) or fallback when Gemini 5h window drops `<20%`.
- **Automatic 429 cascade (6 levels):** `Carbon -> Argon High -> Neon XHigh -> Hydrogen XHigh -> Flash High -> Sonnet`.
- **Quota sensor & Weekly Slack Rule:** Run `--cuota` (`0` tokens) to check live `/usage` pools (`HOLGURA`/`NORMAL`/`AHORRO`). When hooks inject `[cuota-holgura]`, delegate more `--modo pruebas`, `--modo logs`, `--modo sintesis`, and `--modo verificar-neon` instead of inflating local `cache_read`. Never bypass delegation hooks via PowerShell `[IO.File]::ReadAllLines` or scratch scripts.
- **Invocation & background sync rules:**
  - Command MUST start with `python {{AGY_SCRIPT}}` and pass `--cwd "<project_root>"` (no `cd ... &&`, `$env:`, encoding prefixes, or trailing pipes).
  - Do NOT re-read or grep the same delegated files in parallel while Antigravity is running; on compaction, check `## Tareas Antigravity en segundo plano (literal)` from the compaction rescue hook to locate active/finished `tasks/*.output` files directly.
  - Joint planning (`revision_plan.json`): run Argon on `plan`-mode or architectural plans (max **1** `--seguir` round), verify its `path:line` citations, and present what changed plus any open disagreements.
