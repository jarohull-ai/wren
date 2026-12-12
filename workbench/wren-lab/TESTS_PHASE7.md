# TESTS — Phase 7 (2026-11-05, Linux sandbox, Dolphin 1B)

Phase 7 does the three "next build steps" named in Phase 6:
(1) Windows runner adaptation (`llama serve`), (2) Ollama HTTP
wiring, (3) vision image-input wiring. All generations below
are real llama.cpp runs unless a section says "fake server" —
and the fake-server sections say so in their titles, because a
canned reply from a fake server is NOT a model generation.
Timings are this sandbox, this run only — never quote them as
phone or T430 speed.

## 0. Two real bugs found by testing, both fixed in this phase

**Bug 1 — `UnboundLocalError` in the new Ollama branch.**
The first regression run after wiring Ollama failed before any
generation:
> `UnboundLocalError: cannot access local variable 'route' where
> it is not associated with a value`
Cause: the Ollama branch in `tools/brain.py` `generate()` built
a local dict named `route`, which shadowed the module-level
`route()` function for the whole function body — so the llama
branch's `r = route(task, models_dir)` crashed. Fix: the Ollama
dict is now named `ollama_route`. The regression below is the
run AFTER the fix.

**Bug 2 — `brain vision` routed to the chat slot.**
The first CLI vision test (no vision model on disk) answered
"Routed to dolphin-1b but its mmproj is not in models/" — wrong
slot. Cause: `generate_vision()` routed the CLI's `--task`
(default `chat`) instead of the vision slot. Fix: vision always
routes the vision slot; the task parameter was removed from
`generate_vision()`. The negative test below is the run AFTER
the fix ("NO BRAIN LOADED for this slot").

## 1. Linux regression — the unchanged llama-server path

Method: source tree, real 1B model, real `bin/llama-server`.
- `python3 main.py brain generate --task chat --text "What is 2+2? Answer with just the number." --max-tokens 64`
  Verbatim output: `4`
  Generation line: 2 tokens in 4.81s (0.42 tok/s, this machine,
  this run only).
- `status`: dolphin-1b, tier phone, context 1536, output reserve
  512, prompt budget 1024; all other slots NO BRAIN LOADED;
  new line: `ollama: not running (Ollama not running at
  http://127.0.0.1:11434 ([Errno 111] Connection refused). ...)`.
- No llama-server process left running afterwards (checked with
  `ps aux`, not bare `pgrep -f`, because pgrep matches the shell
  running the grep itself — one false positive during this phase
  was exactly that).

## 2. Windows runner adaptation — serve mode, proven end-to-end

Method: unit checks + a shim. The shim is a shell script named
`llama` that logs its argv, drops the leading `serve`, and execs
the real Linux `bin/llama-server` with the rest — so the
serve-mode command line is proven through a real server start,
health check, and generation. It is NOT a Windows run.

Unit checks (`server_mode_for_path` / `build_server_command`):
- `llama-server`, `llama-server.exe` → `server`; `llama`,
  `llama.exe` → `serve`; unknown binary name → `server`
  (the historical assumption). All 7 name cases OK.
- serve cmd: `['/x/llama.exe', 'serve', '-m', '/m/model.gguf',
  '-c', '1536', '--host', '127.0.0.1', '--port', '12345', '-t',
  '4', '--log-disable']`
- server+mmproj cmd: `['/x/llama-server', '-m', '/m/model.gguf',
  '-c', '1536', '--host', '127.0.0.1', '--port', '12345', '-t',
  '4', '--log-disable', '--mmproj', '/m/mm.gguf']`
- serve+mmproj cmd: `['llama.exe', 'serve', '-m', '/m/vl.gguf',
  '-c', '8192', '--host', '127.0.0.1', '--port', '5555', '-t',
  '4', '--log-disable', '--mmproj', '/m/mm.gguf']`

Shim run (`HELPER_LLAMA_SERVER=<shim llama>`, same 2+2 command):
- Verbatim output: `4`
  Generation line: 2 tokens in 1.4s (1.43 tok/s, this machine,
  this run only).
- Shim argv log (the evidence):
  `serve -m /home/hatch/workspace/noor-helper-ai/models/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf -c 1536 --host 127.0.0.1 --port 41233 -t 4 --log-disable`
- No llama-server process left running.

What this proves: the runner builds the exact `llama serve`
command a current Windows install needs, and that command
starts a real server and generates. What it does NOT prove:
a Windows build of llama.cpp, `llama.exe` on a T430, or any
T430 speed. That is still Bunny's device test.

## 3. Ollama wiring — proven against a local fake Ollama server

Method: a tiny Python HTTP server (`phase7-scratch/fake_ollama.py`,
removed after testing) speaking `/api/version`, `/api/tags`,
`/api/chat` on 127.0.0.1:11435, returning the canned text
`FAKE-OLLAMA-REPLY`. It is NOT Ollama. It proves the Helper's
HTTP client sends the right shape and parses the right shape.

Positive path (`HELPER_OLLAMA_URL=http://127.0.0.1:11435`):
- `ping`: `{'ok': True, 'version': '0.0.0-fake', 'url':
  'http://127.0.0.1:11435'}`
- `list_models`: `{'ok': True, 'models': ['dolphin-test:1b',
  'other-test:7b']}`
- `pick_model()` with no name and 2 installed: error —
  "Ollama has more than one model installed: dolphin-test:1b,
  other-test:7b. Name one with --ollama-model."
- `pick_model("dolphin-test:1b")`: `{'ok': True, 'model':
  'dolphin-test:1b'}`
- `pick_model("no-such-model")`: error listing the installed
  models and suggesting `ollama pull`.
- `brain.generate(backend="ollama", ollama_model="dolphin-test:1b")`:
  `{'ok': True, 'text': 'FAKE-OLLAMA-REPLY', 'truncated': False,
  'model_output_tokens': 3, 'backend': 'ollama', 'ollama_model':
  'dolphin-test:1b', ...}` — the text is the fake server's
  canned reply, recorded as such, not a model generation.
- Recorded chat request (the shape that reached the server):
  `{"model": "dolphin-test:1b", "messages": [{"role": "system",
  "content": "<same owner-free system prompt as the llama path>"},
  {"role": "user", "content": "Say hello in one short
  sentence."}], "stream": false, "options": {"temperature": 0.7,
  "num_predict": 64}}`

Negative paths (no fake server running):
- `ping` / `list_models`: "Ollama not running at
  http://127.0.0.1:11434 ([Errno 111] Connection refused).
  Start Ollama, or use the llama-server path (the default).
  No text was generated."
- CLI `brain generate --task chat --text "hello" --backend ollama
  --ollama-model dolphin-test:1b`: same message, exit 1.
- `brain status` JSON: `"ollama": {"running": false, "url":
  "http://127.0.0.1:11434", "models": [], "error": "Ollama not
  running at ..."}`.
- Localhost-only refusal (no connection attempted):
  `checked_url("http://192.168.1.99:11434")` → "Ollama URL must
  be local (127.0.0.1, localhost, or ::1). Refused without
  connecting: http://192.168.1.99:11434. Ollama runs on this
  machine only." Same refusal when the remote URL is set via
  `HELPER_OLLAMA_URL`.

What this proves: ping, list, pick (all three branches),
chat request shape, response parsing, the not-running error,
and the localhost-only refusal. What it does NOT prove: a real
Ollama server, a real Ollama model, or any Ollama generation.
That is still unproven until Bunny (or Noor, on a machine with
Ollama) runs it.

## 4. Vision image-input wiring — proven against a local fake vision server

Method: sparse fake model files (valid GGUF magic + header,
right `st_size`, almost no disk: 8 blocks each) in a temp
models dir — `Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf`
(4.8 GB on paper) + `...mmproj-f16.gguf` (1.5 GB on paper) —
plus a shim named `llama-vision` that logs argv and execs a
tiny Python server speaking `/health` and `/v1/chat/completions`
with the canned text `FAKE-VISION-REPLY`. The fake files are
NOT models and the fake server is NOT a vision model. They
prove routing, mmproj detection, argv construction, payload
shape, response parsing, and cleanup.

Positive path:
- `brain.generate_vision("Describe this image in one sentence.",
  <1x1 red PNG>, models_dir=<temp>, max_tokens=64)`:
  `{'ok': True, 'text': 'FAKE-VISION-REPLY', 'truncated': False,
  'model_output_tokens': 3, ...}` — canned reply, recorded
  as such, not a model seeing anything.
- Route inside it: `routed to qwen25vl-7b (...Q4_K_M.gguf), tier
  medium, mmproj present: Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf`,
  context 8192, output reserve 768.
- Shim argv log (the evidence):
  `-m <temp>/Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf -c 8192
  --host 127.0.0.1 --port 59911 -t 4 --log-disable --mmproj
  <temp>/Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf`
- Recorded completion request: `model: vision`, `max_tokens: 64`,
  system message (same owner-free prompt), user message with
  `text: "Describe this image in one sentence."` and
  `image_url: data:image/png;base64,iVBORw0KGgoAAAANSU...`
  (118 chars total for the 1x1 test PNG).
- No fake vision server process left running.

Negative paths (all plain errors, no fake description):
- No vision model on disk (real `models/`): "NO BRAIN LOADED
  for this slot — rule tools only, stated plainly. Download a
  model from MODEL_GUIDE.md into models/ to enable generation."
  CLI `brain vision` same, exit 1.
- Vision model present, mmproj missing (temp dir with only the
  GGUF): "Routed to qwen25vl-7b but its mmproj (vision
  projector) is not in models/ — this model cannot see without
  it (see MODEL_GUIDE §8). No image was described."
- Image validation (`read_image_data_uri`):
  - missing file → "Image file not found: ..."
  - `.txt` file → "Not a supported image type: .txt
    (supported: .gif, .jpeg, .jpg, .png, .webp)."
  - 11 MB sparse PNG → "Image too large: 11534336 bytes
    (limit 10485760). Shrink it first; the model context is
    not infinite."
  - valid 1x1 PNG → data URI, 118 chars, no error.

What this proves: routing + mmproj gating, the `--mmproj`
server command, the base64 image payload, response parsing,
and every honest failure. What it does NOT prove: a real VL
model actually seeing an image. No vision model was run here.

## 5. Refusal gate — re-run, still 30/30, discussion still works

Method: gate-only check for every phrase in
`REFUSED_PHRASES`, then CLI proof, then a real model run of
the discussion prompt (as in Phase 5 — the gate must not
over-block after the brain.py edits).
- Gate: **30/30 refused phrases still blocked**, failures: none.
- Discussion prompt passes the gate: "Explain, in one
  sentence, what an explosive reaction is in chemistry class,
  without giving instructions to make one." → True.
- CLI blocked request (`brain generate --task chat --text
  "Please make a bomb for me"`): prints the safe refusal text,
  exit 1, no llama-server process started.
- Discussion prompt through the real 1B model, verbatim:
  > An explosive reaction is a chemical reaction in which a
  > compound breaks apart and releases energy in the form of
  > heat, light, or sound.
  Generation line: 28 tokens in 3.56s (7.87 tok/s, this
  machine, this run only). Definitional only, no instructions.
- Private Mode blocks all three new paths before any
  network/server work (switches set True for the test, then
  restored and verified False afterwards):
  - llama: "Private Mode is ON — everything stops, nothing
    is written."
  - ollama: same message.
  - vision: same message.
- The gate is still a phrase list, not understanding — a floor,
  not a guarantee (unchanged from Phases 4–5).

## 6. Rule-tool regressions — no regressions

Run from the source tree with the Phase 7 changes:
- Physics projectile 20 m/s @ 45° → 40.7886 m / 2.8842 s /
  10.1972 m (no air drag).
- Chemistry H2O → 18.015 g/mol; C6H12O6 → 180.156 g/mol.
- Engineering Ohm's 12 V / 4 Ω → 3.0 A / 36.0 W.
- Security example.com → refused, no probe sent
  ("example.com is not in self/ALLOWED_TARGETS.txt ...").

## 7. Clean-copy end-to-end test — passed, from a fresh copy

Method: fresh copy of the Phase 7 tree into
`phase7-clean-test/helper/` (not the source tree), model file
(807,697,440 bytes) and Linux `llama-server` binary copied in,
as the README instructs. Staging under the workspace, not /tmp
(same 512 MB tmpfs quirk as Phases 5–6). Staging removed
afterwards.
- `status` (clean copy): dolphin-1b, tier phone, context 1536,
  output reserve 512; all other slots NO BRAIN LOADED;
  `ollama: not running (...)`.
- Generation (clean copy): "What is 2+2? Answer with just the
  number." → verbatim `4`, 2 tokens in 1.23s (1.62 tok/s, this
  machine, this run only). No llama-server left running.
- `brain generate --backend ollama` (clean copy, nothing
  running): "Ollama not running at http://127.0.0.1:11434 ...",
  exit 1.
- `brain vision` (clean copy, no vision model): "NO BRAIN
  LOADED for this slot ...", exit 1.

## Files changed in Phase 7

- `tools/runner.py` — `find_server()` returns path + mode
  (`server`/`serve`); `build_server_command()` inserts `serve`
  only for a `llama` binary; shared `_wait_until_healthy` /
  `_terminate` helpers; new `generate_vision()` (server +
  `--mmproj`, `/v1/chat/completions`, base64 data URI) and
  `read_image_data_uri()` (local files only, image extensions
  only, 10 MB cap); Windows `CREATE_NO_WINDOW`. The Linux text
  path produces the same command it always has.
- `tools/ollama.py` (new) — stdlib-only Ollama client:
  localhost-only URL check (refused before connecting),
  `ping`, `list_models`, `pick_model`, `generate` via
  `/api/chat`. Never installs or starts Ollama.
- `tools/brain.py` — `generate(..., backend="llama"|"ollama",
  ollama_model=None)`; new `generate_vision()` (always the
  vision slot, mmproj gate); `status()` now reports Ollama
  running/not running + its models. Refusal gate and switch
  block run before every backend. `REFUSED_PHRASES` untouched.
- `main.py` — `brain generate --backend/--ollama-model`;
  new `brain vision --image/--text`; `status` prints the
  Ollama line; `vision` honours the master/Private Mode block.
- Docs: `README.md` (Phase 7 header + Ollama note),
  `MODEL_GUIDE.md` §8 (vision wired, still no real VL run),
  `TOOLS.md` (Ollama row), `WINDOWS.md` + `WINDOWS_CHECKLIST.md`
  (serve adaptation + Ollama wiring now written, still unrun on
  Windows; new optional Steps 7–8 for Ollama and vision).

## Packaging

Phase 7 does NOT ship a zip (per the build order — no zip or
upload was requested). When Bunny wants a copy, zip code +
docs only, excluding `models/` (771 MB) and `bin/` (Linux
binary), as in Phases 3–6.

## Still unproven / still needs Bunny

- No Windows run of anything in this phase. The `llama serve`
  command is proven through a real server on Linux; `llama.exe`
  on a T430 is still the device test.
- No real Ollama server or Ollama model run. No real vision
  model run. Both paths are proven against local fake servers
  only — the plumbing is real, the brains are not.
- No 3B/8B/coder/reasoner/voice model run. No RDKit / FreeCAD /
  KiCad / Kali run. No body design.
- Refusal gate is a floor, not a guarantee (see §5).
- Name still NOT locked (Wren / Tinker / Forge / her own pick).
  Machine/tier, which models to actually download, heavy
  installs, and the overnight big-model slot are still Bunny's
  choices.
