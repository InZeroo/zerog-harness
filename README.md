English | [Español](README.es.md)

# zerog-harness

**Zero-gravity read-only delegation harness** for **Claude Code** and CLI coding agents (`Gemini CLI`, `Codex`, `OpenCode`): offload heavy repo exploration, dependency tracing, test-gap audits, log triage, and cross-family diff reviews to **Antigravity (`agy -p`)** on your Antigravity subscription — keeping the main agent's context lean and strictly read/edit-separated.

> **Disclaimer:** `zerog-harness` is an independent open-source workflow harness. It invokes the official `agy` CLI (`agy -p`) in read-only mode (never passes `--dangerously-skip-permissions`), never spoofs OAuth, and automatically filters secrets before anything reaches the CLI.

---

## Why This Exists

Long Claude Code sessions suffer from two compounding costs:
1. **Context bloat & `cache_read` snowballing:** Reading dozens of files, large test outputs (`.output`), or logs drags tens of thousands of tokens into context that are re-billed on every subsequent turn.
2. **Quota imbalance & blind spots:** Antigravity Pro bundles **two separate quota pools** (`Gemini Models` and `Claude and GPT models`). Without routing, `Claude/GPT` sits unused at `100%` weekly while critical reviews overload one tier or exploratory bursts hit 5-hour caps — and compactions wipe unverified edit counters or orphan running background `agy` tasks.

`zerog-harness` turns Antigravity into a **read-only pointer & auditor service**: Antigravity explores and cites `path:line`; Claude Code verifies only the cited slices (`sed -n` / bounded `Read`) and performs all edits.

---

## Architecture

```
                         ┌───────────────────────────────────────────┐
                         │           Main Coding Agent               │
                         │  (Claude Code / Gemini CLI / Codex)       │
                         │  • Owns edits, builds, tests, git         │
                         └───────────────┬──────────────▲────────────┘
                                         │              │ concise pointers
        PreToolUse hook (lectura_grande) │              │ (path:line / JSON)
     ┌──► • Denies >60 KB raw dumps      │              │
     │    • Tracks Read/Grep/PowerShell  │              │
     │    • Injects [cuota-holgura/ahorro]              │
     │    • Reminds [verificar-cambios]  │              │
     │      (persists across compacts)   │              │
     │                                   ▼              │
┌────┴──────────────────────────────────────────────────┴─────────────────┐
│                     agy_delegar.py (Read-only Bridge)                   │
│  • 5 Gemini tiers + Claude/GPT pool • 6-step 429 cascade • --cuota      │
│  • 9 structured JSON modes (--modo) • secret-filtered --git-diff        │
│  • Parallel batching (--lote)       • 1x auto-rescue on denied_actions  │
└───────────────────────────────────────┬─────────────────────────────────┘
                                        │ agy -p --output-format json
                                        ▼
                         ┌──────────────────────────────┐
                         │  Antigravity CLI (`agy -p`)  │
                         │  Workspace read_file only    │
                         └──────────────────────────────┘

SessionStart ("compact") hook (`rescate_compactacion.py`):
  Rescues edited/read slices, last errors, user prompts, quota summary,
  AND active/finished background `agy_delegar.py` `tasks/*.output` paths.
```

---

## Key Features

### 1. Five Gemini Tiers + Independent `Claude and GPT models` Pool
Model IDs live in [`skill/config.json`](skill/config.json) (and are editable via CLI or [`skill/configurador.pyw`](skill/configurador.pyw) GUI as `agy` updates):

| Tier / Pool | Default Alias / `--modelo` | Best Used For |
| :--- | :--- | :--- |
| **1. Hydrogen** *(default)* | `hydrogen`, `hydrogen-xhigh`, `rapido` (`-medium`) | Repo exploration, call-impact analysis, docs↔code consistency, log triage (`--modo logs`), synthesis (`--modo sintesis`), routine diff checks (`--modo verificar`), parallel batches (`--lote`) |
| **2. Neon** | `neon`, `neon-xhigh`, `orquestador-neon` | Subtle logic / concurrency / Win32-COM-FFI / GPU diffs (`--modo verificar-neon`), test coverage audits (`--modo pruebas`), hard bugs (`diagnostico-neon`), tie-breakers (`desempate`) |
| **3. Argon** | `argon` (`normal`, `fino`, `orquestador-argon`) | Joint architecture planning (`revision_plan.json`), critical code diffs (`revision-diff`), design second opinions (`segunda-opinion`) |
| **4. Carbon** *(frontier)* | `carbon`, `carbon-medium`, `orquestador-carbon` | High-stakes security/CWE/auth/payment audits (`--modo verificar-carbon`), extreme multi-module plans (`revision-plan-critico`) |
| **5. Flash** *(light tier)* | `flash`, `flash-low` (`gemini-4-hydrogen-low` in `agy 1.5.25`) | Pure mechanical symbol inventories (`triaje`) & lightweight runs |
| **6. Separate Pool** *(Claude/GPT)* | `sonnet`, `opus`, `gpt` | Cross-family review (`revision-cruzada`) via an independent `/usage` pool, or automatic fallback when Gemini hits `429` |

### 2. Automatic `429` Fallback Cascade (`agy 1.5.25`)
Never manually downgrade an Argon/Carbon review out of quota fear — `agy_delegar.py` handles `RESOURCE_EXHAUSTED` (`429`) automatically in one invocation:

```
Carbon -> Orchestrator Argon -> Neon XHigh -> Hydrogen XHigh -> Sonnet (Claude/GPT pool)
```

### 3. Nine Structured `--modo` Presets (with JSON Schemas)
Pass `--modo <name>` to bind model tier, tracking label, and [`skill/esquemas/`](skill/esquemas/) JSON schema in one flag:
- `--modo mapa` — Map architecture & relevant spans (`mapa_edicion.json`, `hydrogen`)
- `--modo impacto` — Find definition, callers (`path:line`, risk), and invariants pre-edit (`impacto.json`, `hydrogen`)
- `--modo verificar` — Routine regression/null/bug check with `--git-diff` (`verificacion_h.json`, `hydrogen-xhigh`)
- `--modo verificar-neon` — Concurrency/FFI/GPU/multi-file non-critical check (`verificacion_h.json`, `neon`)
- `--modo verificar-carbon` — Security/CWE/auth/payments boundary audit (`verificacion_h.json`, `carbon`)
- `--modo consistencia` — Verify specs/docs against actual source code (`consistencia.json`, `hydrogen`)
- `--modo pruebas` — Identify untested branches, edge cases, and missing assertions (`pruebas.json`, `neon`)
- `--modo logs` — Summarize heavy build/test/`.output` traces (`diagnostico_log.json`, `hydrogen-xhigh`)
- `--modo sintesis` — Extract verified facts, constants, and unconfirmed gaps (`sintesis.json`, `hydrogen`)

### 4. Dual Quota Sensor (`--cuota`) & Important Attribution Caveat
```bash
python agy_delegar.py --cuota
```
- Runs `agy -p "/usage"` (`0` inference tokens), writes `cuota_cache.json`, and classifies into **`HOLGURA`**, **`NORMAL`**, or **`AHORRO`**.
- **Shared pool caveat:** `/usage` reports total `Gemini Models` consumption across **both** interactive prompts in the Antigravity IDE and `agy_delegar.py` calls. Heavy interactive IDE sessions can drop `5h` remaining even when Claude only sent a handful of calls — use `uso.csv` as the ground truth for Claude-delegated token spend.
- **No phantom `[cuota-ahorro]`:** Both hooks automatically check `gemini_5h_reset` / `gemini_sem_reset` timestamps and trigger a throttled background `--cuota` refresh when stale (`>2h` or past reset).

### 5. Compaction-Safe Claude Code Hooks & Auto-Rescues
- **`hooks/lectura_grande.py` (`PreToolUse`: `Read|Grep|Bash|PowerShell`):**
  - Denies raw `>60 KB` file dumps into Claude's context (`Read` and shell dumpers).
  - Tracks exploration bursts across `Read`, `Grep`, and shell commands including PowerShell `[IO.File]::ReadAllLines` / `Get-Content` / `Select-String`.
  - Grants a brief grace window (`90s`, `4` bounded reads) right after reading `tasks/*.output` so verifying Antigravity's citations with `sed -n` or bounded `Read` doesn't trigger nag warnings.
  - Preserves unverified `verif_edits` across `compact_boundary` until verification runs.
- **`hooks/rescate_compactacion.py` (`SessionStart` `compact`):**
  - Deterministic `<0.2s` compaction recovery rescuing modified files, recent reads, tool errors, last 6 user prompts, quota summary, AND background `agy_delegar.py` tasks (`LISTA SIN LEER` vs `EN CURSO` + exact `.output` path).
- **`hooks/subagentes_antigravity.py` (`PreToolUse`: `Agent|Task`):**
  - Blocks native Anthropic subagents (`Explore`, `Plan`, `general-purpose`) except `web-fetch` / `statusline-setup` and redirects them to `agy_delegar.py` (`--modo mapa`, `--modo plan`, etc.), keeping subagent token spend inside Antigravity.
- **Bridge resilience (`agy_delegar.py`) & validated edits (`agy_parche.py`):**
  - Built-in `--git-diff` / `--diff-ref` (strips `.env`, `*.pem`, `*.key`, credentials).
  - Parallel `--lote` chunking (only for `hydrogen`/`flash`/`gpt`, blocked on `argon`/`neon`/`carbon`/`opus`/`sonnet`).
  - Validated edit & patch modes (`--modo implementar`, `implementar-argon`, `arreglo`, `parche`, `parche-argon`) with git diff + `git apply -R` undo, EOL/BOM/cp1252 preservation, and `vetos_escritura.json` (7-day per-workspace cache when `agy -p` denies `write_file`).
  - Startup transient retry on `"empty conversation id"`, explicit anti-`run_command` lock reminder for Claude (`sonnet`/`opus`), expanded binary/media filter (`400 INVALID_ARGUMENT` prevention), `exit 5` (`PRINT_TIMEOUT`) 60s partial rescue, and `exit 4` (`denied_actions`) 1x read-only retry (`RESCATE_RECHAZADA`).

### 6. Observability, Auditing & Desktop GUI
- **`skill/auditar_modelos.py`:** Audits `uso.csv`, `auditoria.csv`, and Claude Code session transcripts (`~/.claude/projects/*/*.jsonl`), flagging `BYPASS` calls (calling `agy` directly), broken command prefixes that break auto-allow rules (`prefijo_roto`), and tier mismatches.
- **`skill/configurador.pyw`:** Tkinter GUI to configure aliases/models/timeouts/contract, manage `settings.json` permissions, test prompts, inspect `uso.csv` token totals, and browse `auditoria.csv`.

---

## Requirements & Installation

- **Antigravity CLI (`agy`)** installed and authenticated (`agy -p "/usage"` works).
- **Python 3.10+** (standard library only — zero pip dependencies).
- Optional: **Claude Code** for `PreToolUse` / `SessionStart` hooks and `permissions.allow` integration.

```bash
git clone https://github.com/InZeroo/zerog-harness.git
cd zerog-harness
python install.py
```

Useful installer options:
- `python install.py --dry-run` — Preview actions without modifying files.
- `python install.py --claude-home ~/.claude-profile` — Target a non-default Claude profile directory.
- `python install.py --link-agents` — Also link `~/.agents/skills/antigravity` (junction on Windows / symlink on POSIX) for Gemini CLI / Codex.
- `python install.py --no-hooks` or `--no-permissions` — Skip hooks or `settings.json` permission edits.
- `python install.py --force-config` — Overwrite an existing `config.json` (by default your customized `config.json` is preserved).
- `python install.py --print-snippet en` (or `es`) — Print the ready-to-paste `CLAUDE.md` rule block (also in [`templates/CLAUDE.snippet.md`](templates/CLAUDE.snippet.md)).
- `python install.py --uninstall` — Cleanly remove installed hooks, permissions, and skill files while preserving your `uso.csv` / `auditoria.csv` telemetry.

Verify your setup:
```bash
python ~/.claude/skills/antigravity/agy_delegar.py --estado
python ~/.claude/skills/antigravity/agy_delegar.py --cuota
```

---

## Security & Privacy Guarantees

- **No `--dangerously-skip-permissions`:** `agy -p` runs headless in read-only mode; shell execution and file writes are rejected by `agy` itself.
- **Secret filtering:** `.env*`, `*.pem`, `*.key`, `id_rsa*`, `*secret*`, `*credential*`, and `*token*` files are skipped from workspace maps, `--lote` expansion, and `--git-diff` payloads.
- **Scoped read contract:** Prompt rule `(6)` restricts `read_file` strictly to workspace and explicit review paths (blocking system paths outside `--cwd`).

---

## Running the Test Suite

Zero external dependencies or live API calls required (all tests mock `agy` and use temporary directories):

```bash
python tests/run_all.py
```

Covers:
1. `tests/test_agy_delegar.py` — Auto-routing, `--modo` presets, `--git-diff` secret filtering, `--lote`, 6-level `429` cascade, `--cuota`, `denied_actions` auto-rescue, `ERROR_RESCATADA`, and `--ayuda`.
2. `tests/test_agy_parche.py` — Validated search/replace patches, EOL/BOM/cp1252 restoration, junctions/symlinks, `vetos_escritura.json` cache, Claude read-only enforcement, and startup transient retry.
3. `tests/test_lectura_grande.py` — `>60 KB` deny, `Read`/`Grep`/PowerShell `[IO.File]::ReadAllLines` counters, cross-compaction `verif_edits`, expired `gemini_5h_reset` handling, and post-`.output` grace window.
4. `tests/test_rescate_compactacion.py` — Literal recovery, background `agy` task detection (`LISTA SIN LEER` / `EN CURSO` with lookback), and `5h` reset invalidation.
5. `tests/test_subagentes_antigravity.py` — `Agent|Task` interception (`Explore`/`Plan` redirect, `web-fetch` exemption, `.off` toggle).
6. `tests/test_auditar_modelos.py` — CSV/JSONL transcript parsing, `--modo`/`--cuota`/`--ayuda`/`BYPASS`/`prefijo_roto`, `py_compile`/`grep` filtering, `uso.csv`↔`auditoria.csv` matching, and headless Tkinter smoke test.
7. `tests/test_install.py` — `--dry-run`, clean install, idempotency, third-party hook preservation, `SKILL.md` template rendering, and `--uninstall`.

---

## License

[MIT](LICENSE)
