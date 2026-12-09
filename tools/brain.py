"""Model router + tiering for the Helper (Phase 2).

Honest by design:
- It reports ONLY what is actually on disk in models/ (file exists,
  GGUF magic bytes present). A missing file is a fallback, not a lie.
- It never generates text and pretends a model did it. If no brain
  is loaded, generation is NOT available and the caller must say so.
- Effective tier = min(model, hardware, RAM). A model swap keeps
  the same memory/self; only the prompt budget re-tiers.
- Output reserve is allocated FIRST: prompt_budget = context - reserve.
"""
import json
import os
import re
import struct
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE / "models"


def _record_base(models_dir=None):
    """Tree root for the runner record: the parent of
    models_dir, else this tree's root. (Tests pass a tmp
    models dir, so the record they write lands in the tmp
    tree, never in the real self/.)"""
    if models_dir:
        return Path(models_dir).parent
    return BASE


def _base_for_route(route):
    """Tree root for a route dict: the grandparent of the
    routed model file (models/<file> -> tree root), else
    BASE. A route from a tmp models dir resolves to the tmp
    tree, so tests can pin a runner record there."""
    try:
        path = (route or {}).get("on_disk", {}).get("path")
        if path:
            return Path(path).parent.parent
    except Exception:
        pass
    return BASE


def local_runner(models_dir=None):
    """Which local runner this install uses: "llama",
    "gpt4all", or None. The installer's record decides
    (tools/runner_choice.py); with no record, what is
    actually installed decides. Never raises."""
    try:
        from tools import runner_choice
        return runner_choice.chosen_runner(_record_base(models_dir))
    except Exception:
        return None


def local_runner_for_route(route):
    """local_runner() for a route dict (its model file says
    which tree the record lives in). Never raises."""
    try:
        from tools import runner_choice
        return runner_choice.chosen_runner(_base_for_route(route))
    except Exception:
        return None

# Slot -> ordered fallback chain. Each entry: (slot_key, file, size_gb, tier)
# Files are the MODEL_GUIDE.md filenames. Size is the Q4_K_M class size
# from the guide, used only for RAM estimates, never as proof of loading.
CHAINS = {
    "brain": [
        ("dolphin-8b", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 4.92, "medium"),
        ("dolphin-3b", "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", 2.02, "small"),
        ("dolphin-1b", "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", 0.81, "phone"),
    ],
    "decide": [
        # V36 do-channel: the decision is one tiny grammar-constrained
        # JSON pick (which direct action, if any) — it runs on the
        # SMALLEST brain on disk, smallest first, so an unclaimed
        # turn never loads the big brain just to decide to reply.
        # A low-confidence pick still escalates the DECISION only
        # to the bigger brain (parallel_brains, via execute()).
        ("dolphin-1b", "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", 0.81, "phone"),
        ("dolphin-3b", "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", 2.02, "small"),
        ("dolphin-8b", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 4.92, "medium"),
    ],
    "draft": [
        # V36 day door: drafting a plan (first draft, or a re-plan
        # after a failed step). When the owner has picked a brain,
        # that brain drafts (route() prefers the stored brain pick
        # for this slot — the pick is what runs). This chain is
        # only the fallback for a machine with no brain pick
        # stored: the smallest brain on disk drafts, smallest
        # first, so an unpicked machine never loads the 8B just
        # to draft numbered steps (5.4 GB server, swap, a draft
        # past 4 minutes). The 1B drafts the FORMAT fine (the
        # tool-call verification runs it against the 1B alone),
        # but live day runs showed its plans name nothing — "Open
        # the garden", "Download the file shopping_list.txt" with
        # no address — and the jobs fail. The TALK reply still
        # uses the "brain" chain — only the drafting moves here.
        ("dolphin-1b", "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", 0.81, "phone"),
        ("dolphin-3b", "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", 2.02, "small"),
        ("dolphin-8b", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 4.92, "medium"),
    ],
    "coder": [
        # Phase 4 fix: filenames are case-sensitive on Linux, and the
        # Phase 2 chain used lowercase names that Hugging Face does
        # NOT use — a correctly downloaded file would never have matched.
        # Verified 2026-11-03 against the bartowski HF file lists.
        ("qwen-coder-7b-abliterated", "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf", 4.68, "medium"),
        ("qwen-coder-14b", "Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf", 9.0, "large"),
        ("qwen-coder-7b", "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf", 4.68, "medium"),
        ("dolphin-8b", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 4.92, "medium"),
        ("dolphin-3b", "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", 2.02, "small"),
    ],
    "reasoner": [
        # Phase 6 fix: before Phase 6, this chain contained ONLY the
        # stock (aligned) R1 distills, while MODEL_GUIDE §3 told Bunny
        # to use the uncensored variant — so a correctly downloaded
        # uncensored 14B file would NEVER have matched, exactly like
        # the Phase 4 coder lowercase bug. Uncensored first, per
        # Bunny's uncensored-only rule; stock distills stay as fallback.
        # tensorblock file verified 2026-11-03 from its HF README
        # file table (8.988 GB, Q4_K_M recommended). mradermacher
        # dot-name follows the same publisher pattern as its verified
        # Qwen2.5-VL files (see vision chain); bartowski name/size
        # from a secondary index listing (8.64 GB Q4_K_M) — re-check
        # the HF file list before downloading that one.
        ("r1-14b-abliterated", "DeepSeek-R1-Distill-Qwen-14B-abliterated-Q4_K_M.gguf", 8.99, "large"),
        ("r1-14b-abliterated-mradermacher", "DeepSeek-R1-Distill-Qwen-14B-abliterated.Q4_K_M.gguf", 9.0, "large"),
        ("r1-14b-uncensored-bartowski", "UncensoredLM-DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf", 8.64, "large"),
        ("r1-14b", "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf", 9.0, "large"),
        ("r1-7b-uncensored", "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf", 4.68, "medium"),
        # Nov 21, deeper understanding direction 2: the
        # uncensored R1 distill goes FIRST (uncensored first,
        # per the chain's own rule) — verified Nov 21: size
        # 4,681,088,032 B, SHA256 pinned in KNOWN_MODEL_SHA256,
        # load-tested generating sensibly (boxed Paris/Berlin/
        # Rome). The stock R1 7B below is the fallback.
        ("r1-7b", "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf", 4.7, "medium"),
        ("qwen35-4b-abliterated", "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf", 2.71, "small"),
        # Nov 21, deeper understanding direction 2: the 4B is a
        # reasoning-style abliterated model (its thinking arrives
        # in reasoning_content) — the fallback thinking brain
        # when no R1 distill is on disk. Verified Nov 21: size
        # 2,707,514,688 B, SHA256 pinned in KNOWN_MODEL_SHA256,
        # load-tested generating sensibly. Uncensored, per the
        # standing rule.
        ("dolphin-8b", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 4.92, "medium"),
    ],
    "security": [
        ("dolphin-cyber-8b", "Dolphin3.0-Llama3.1-8B-abliterated.Q4_K_M.gguf", 5.0, "medium"),
        ("dolphin-8b", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 4.92, "medium"),
        ("dolphin-3b", "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", 2.02, "small"),
    ],
    "vision": [
        # Phase 6: Qwen2.5-VL added first (newer backbone, verified
        # 2026-11-03 from its HF README quant table: Q4_K_M 4.8 GB,
        # mmproj-f16 1.5 GB). Qwen2-VL kept as fallback. A vision
        # route alone does NOT mean vision works — see mmproj check
        # in route() below; the projector file is required to see.
        ("qwen25vl-7b", "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf", 4.8, "medium"),
        ("qwen2vl-7b", "Qwen2-VL-7B-Instruct-abliterated.Q4_K_M.gguf", 4.8, "medium"),
    ],
}

# Vision model key -> expected mmproj (vision projector) filenames.
# Qwen2.5-VL mmproj-f16 filename confirmed 2026-11-03 from the
# file-link target on its HF page. Qwen2-VL mmproj-fp16 follows
# the same publisher dot pattern (its page lists "mmproj-fp16",
# 1.5 GB) — check the file list before downloading, as always.
VISION_MMPROJ = {
    "qwen25vl-7b": ["Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"],
    "qwen2vl-7b": ["Qwen2-VL-7B-Instruct-abliterated.mmproj-fp16.gguf"],
}

# Task -> slot. Unknown tasks go to "brain".
TASK_SLOTS = {
    "chat": "brain", "plan": "brain", "general": "brain",
    "decide": "decide",  # V36: the do-channel decision runs smallest-first.
    "draft": "draft",  # V36: plan drafting (first draft + re-plans) runs smallest-first.
    "code": "coder", "coding": "coder", "fix-code": "coder", "review": "coder",
    "reason": "reasoner", "math": "reasoner", "physics": "reasoner",
    "design": "reasoner", "engineering": "reasoner",
    "chemistry": "brain",  # Chemistry truth is RDKit/rule tools, NOT an LLM. See MODEL_GUIDE §5.
    "security": "security", "lab": "security",
    "vision": "vision", "see": "vision", "diagram": "vision",
    "schematics": "coder",  # schematics are scripts (CAD / electronics) — the coder writes them.
}

# Why-reasoning (V5, on by default, no switch): for reasoning-heavy
# tasks Wren works out WHY something is happening — causes, reasons,
# intentions — before deciding what to do, and says the why in the
# answer. Proactive, not only when asked: the reasoner slot is told
# to reason about why first, and the critic checks the why, so a
# what-only answer ("restart it") that never asks why it happened
# is caught as a finding. Light chat is untouched — the frame
# applies only to the tasks below.
WHY_TASKS = {"reason", "design", "engineering", "physics", "math"}

WHY_FRAME = (
    "Before answering, work out WHY this is happening and why each "
    "step is needed, and say the why in the answer: give the cause "
    "or reason behind each step, not just what to do. If something "
    "is failing, find why it fails before fixing it — do not just "
    "treat the symptom. If a step would only hide the cause, say so "
    "and give the step that fixes the cause instead.")


def why_frame_for(task):
    """The why-frame for a reasoning-heavy task, or "" for any
    other task. Light tasks get no frame at all — their prompts
    are byte-identical to before."""
    return WHY_FRAME if task in WHY_TASKS else ""


def apply_why_frame(task, prompt):
    """The prompt the model actually sees: the why-frame in front
    of the request for reasoning-heavy tasks, the request alone
    for everything else."""
    frame = why_frame_for(task)
    return (frame + "\n\n" + prompt) if frame else prompt


# Multi-model policy (V4, policy 2026-11-08): MORE THAN ONE model
# runs ONLY for the heavy tasks below — the big jobs where the
# extra brains earn the wait. Everything else goes through the
# existing single-model fast path, so day-to-day talk stays fast.
# Each entry is a task name from TASK_SLOTS above.
HEAVY_TASKS = {
    # Design / schematics / engineering: a wrong dimension or a
    # wrong part choice costs real time and real material — a
    # second model checking the first earns the wait.
    "design", "schematics", "engineering",
    # Deep reasoning / maths / physics: derivation errors hide
    # in the middle of a long chain — a checker that re-derives
    # is the point.
    "reason", "math", "physics",
    # Security review: a missed hole is the failure mode.
    "security",
    # Code review: a second read catches what the author missed.
    "review",
}

# Critic slots, tried in order. The critic must be a DIFFERENT
# model file from the primary, from a different slot, or it is
# not a second brain — it is an echo. If no second model file
# is on disk at all, the critic pass re-reads the same model
# with a check-only prompt at temperature 0 and says so plainly
# (a weak check, not a second brain).
CRITIC_SLOT_ORDER = ["reasoner", "coder", "brain", "security"]
_CRITIC_TASK_FOR_SLOT = {
    "reasoner": "reason", "coder": "code",
    "brain": "chat", "security": "security",
}

# RAM honesty, multi-model: a model held in memory costs its
# weights plus its KV cache plus runtime overhead. The KV
# estimate below is deliberately rough and labelled as one:
# ~0.125 MB per context token for an 8B-class model at 16-bit
# KV, scaled down for smaller models. It is a planning number
# for the hold-together vs swap decision, never a measured
# figure — the report says "estimated" and gives the numbers.
SYSTEM_HEADROOM_GB = 2.0   # RAM kept free for the system itself
MODEL_OVERHEAD_GB = 0.5    # runtime buffers per loaded model
_KV_MB_PER_TOKEN_8B = 0.125

# Tier -> (context, output_reserve). Prompt budget = context - reserve.
BUDGETS = {
    "phone": (1536, 512),
    "small": (4096, 512),
    "medium": (8192, 768),
    "large": (16384, 1024),
}

# Tier -> fraction of the prompt budget the trimmer aims at
# (research note #34, fixer #3 — cheap insurance, 2026-11-11).
# The chars/4 estimate undercounts dense text (code, URLs) by
# up to ~40% — measured live 2026-11-11 on the 1B server: 972
# chars of URL + code estimated 243 tokens, real 348 — so a
# prompt the trimmer passes at 100% can still be refused by
# the server's real count. The phone and small tiers trim to
# 90%/95% of the measured budget; medium and large keep 100%,
# so a large-tier prompt is byte-identical with and without
# the caps. The runner's guard (_prompt_budget_check) still
# uses the FULL budget — the margin is where the trimmer aims,
# the guard is the hard line it must never cross.
TIER_MARGIN = {
    "phone": 0.90,
    "small": 0.95,
    "medium": 1.0,
    "large": 1.0,
}


def tier_margin(tier):
    """Trim fraction for a tier: 0.90 on phone, 0.95 on small,
    1.0 everywhere else. An unknown or missing tier fails safe
    to 1.0 — no margin, the hard guard still applies."""
    return TIER_MARGIN.get(tier, 1.0)

# How many retrieved memories a talk prompt carries, by the
# tier the model actually measured into: the smallest models
# get the least context, because every memory line eats prompt
# budget the answer needs. The 1B phone tier carries one.
# Small/medium/large carry eight: the delayed-recall miss of
# 2026-11-09 proved three is too few — the Tomas fact ranked
# 7th for a two-part question (name rows crowd the top), so
# top_k 3 never showed it to the model and it guessed instead
# of saying it does not know. Eight costs ~350 tokens (a row
# is ~150 chars, ~40 tokens) against prompt budgets of 3584
# (small) to 15360 (large) — a small fraction, with the
# prompt-budget trimmer as a safety net. Phone stays at one:
# its 1024-token budget cannot afford more.
TALK_MEMORY_TOP_K = {"phone": 1, "small": 8, "medium": 8,
                     "large": 8}


def talk_memory_top_k(route):
    """Retrieved-memory count for a talk turn from the route's
    tier. An unknown or missing tier fails safe to 3, the
    count talk used before this change."""
    return TALK_MEMORY_TOP_K.get((route or {}).get("tier"), 3)


def fit_prompt_to_budget(prompt, context, output_reserve,
                       overhead_chars=0, margin=1.0):
    """Trim a prompt to the tier's prompt budget INSTEAD of
    refusing it. Talk prompts are built as memory-context
    lines, a blank line, then the owner's request — the
    context lines are dropped until the prompt fits. The
    owner's request is never dropped and never shortened HERE:
    if the request alone is over budget, the prompt is
    returned unchanged and the runner refuses it honestly (its
    "Prompt too long" error), so an over-long request is
    reported, never silently cut — unless the caller asked for
    the request split (generate(allow_request_split=True),
    fixer #8), which answers from the first part of the
    request instead. A prompt with no blank-line split (no
    separable context) is returned unchanged for the same
    reason. The token estimate is the same rough chars/4 the
    runner uses as its guard, never a claimed count.

    V40.10 compress-instead-of-drop: lines that would have been
    dropped are folded into a short summary (oldest first) by
    tools/context_compress.py, and the summary stays in the
    prompt — with a plain line saying the older context was
    compressed, so the brain knows it is reading a summary, not
    the full text. Nothing is lost silently: the exact original
    lines live on in the chat log / forever memory, and the
    summary's range id points back at them. The summary itself
    costs budget, so more lines may be folded than the old
    dropper dropped — but the gist of every folded line is what
    the summary carries, oldest first, hard-capped. The owner's
    request is still never dropped and never shortened HERE, and
    the kernel is still the last thing to go, never the first:
    lines still pop from the end of the context (nearest the
    request) first, so the memory rows fold before the project
    note, the project note before the profile, the profile
    before the persona kernel. When even the summary plus the
    request does not fit, the prompt is returned unchanged and
    the runner refuses honestly, as before — the compressor
    never fakes room that is not there.

    margin (research note #34, fixer #3) is the tier's trim
    fraction — 0.90 on phone, 0.95 on small, 1.0 elsewhere
    (see TIER_MARGIN): the trimmer aims at margin * the
    measured budget, so a dense-text prompt the chars/4
    estimate undercounts still fits the server's real count.
    The runner's guard still uses the full budget, so a
    prompt this trimmer passes can never be refused by the
    guard for being over budget — the margin only ever makes
    the trimmer aim lower, never higher.

    overhead_chars is the wrapper the runner measures around
    the prompt (the system prompt plus ChatML markers — see
    tools/runner.py prompt_overhead_tokens): a prompt the
    trimmer measures WITHOUT it looks ~147 tokens smaller
    than the prompt the runner measures WITH it, and on the
    1B phone tier that gap alone refused every turn that
    retrieved a memory (defect D, 2026-11-11). The trimmer
    budgets margin * (context - output_reserve) - overhead,
    so the trim and the runner's guard measure the SAME final
    prompt. Callers that do not go through the runner leave
    it at 0.

    Lines drop from the END of the context (nearest the
    request) first: memory rows go before the project note,
    the project note before the profile, the profile before
    the persona kernel — the kernel is the last thing to go,
    never the first (its own module promises memories trim
    before it does). Dropping the memory rows first degrades
    to an honest abstention — the memory block's "say so
    plainly instead of guessing" line stays — instead of a
    mangled kernel."""
    budget = int((context - output_reserve) * margin) - overhead_chars

    def est(text):
        return max(1, len(text) // 4)

    if est(prompt) <= budget:
        return prompt
    if "\n\n" not in prompt:
        return prompt
    head, tail = prompt.rsplit("\n\n", 1)
    lines = head.split("\n")
    dropped = []
    while lines and est("\n".join(lines) + "\n\n" + tail) > budget:
        dropped.append(lines.pop())
    if not dropped:
        return prompt
    # V40.10: fold the dropped lines into a summary (oldest
    # first) instead of losing them silently. The summary is
    # inserted where the dropped lines were — at the end of the
    # kept head, just before the request — and it costs budget
    # itself, so more lines may be folded until kept + summary
    # + request fits. A compressor that cannot be imported (or
    # returns no summary) degrades to the old drop shape, never
    # to a crash.
    try:
        from tools import context_compress as _cc
    except Exception:
        _cc = None

    def _with_summary(kept_lines, dropped_oldest):
        plain = ("\n".join(kept_lines) + "\n\n" + tail) \
            if kept_lines else tail
        if _cc is None or not dropped_oldest:
            return plain
        summary = _cc.compress_lines(dropped_oldest, budget * 4)
        text = (summary or {}).get("text") or ""
        if not text:
            return plain
        if kept_lines:
            return "\n".join(kept_lines) + "\n" + text + "\n\n" + tail
        return text + "\n\n" + tail

    while True:
        candidate = _with_summary(lines, dropped[::-1])
        if est(candidate) <= budget:
            return candidate
        if not lines:
            break
        dropped.append(lines.pop())
    # Even the summary plus the request does not fit: the
    # request alone, when it fits (the old shape), else the
    # prompt unchanged for the runner to refuse honestly.
    if est(tail) <= budget:
        return tail
    return prompt


# The note prepended to a reply when the owner's request was
# split (fixer #8, research note #34): the first part was
# answered and the rest was not read. Bracketed and first, so
# it cannot be missed at the end of a long answer, and worded
# plainly — the owner must know the answer is only from the
# first part. Decided by Bunny 2026-11-11: answer from the
# first part, say plainly the rest was not read.
REQUEST_SPLIT_NOTE = (
    "[I only read the first part of your message — the rest "
    "was not read, so this answer is from the first part only. "
    "Send the rest as a shorter message if it matters.]")


def split_request_to_budget(prompt, context, output_reserve,
                            overhead_chars=0, margin=1.0):
    """Split an over-budget REQUEST and answer from its first
    part (fixer #8). Returns (prompt, note, not_read_chars):
    prompt is what to send, note is REQUEST_SPLIT_NOTE when a
    split happened (None otherwise), not_read_chars is how many
    characters of the request were left unread. Returns
    (prompt, None, 0) when the prompt already fits, and
    (None, None, 0) when no split is possible — the caller then
    refuses honestly, as before. The split is at a sentence
    boundary only: the last block (the owner's request) is
    split after a sentence-ending . ! or ? and the first
    sentences that fit are kept; a request with no sentence
    boundary, or whose first sentence alone does not fit,
    cannot be split. The context before the request is never
    cut here — the trimmer (fit_prompt_to_budget) already shed
    everything it could, and this helper only runs when the
    request alone is over budget. Only the owner's talk turns
    use it (generate(allow_request_split=True)); internal
    prompts keep refusing honestly, because silently dropping
    part of a task prompt would change what the task means.
    The estimate is chars/4 with the tier margin, the same
    measure the trimmer aims at; the runner's real-tokeniser
    verifier (fixer #1) has the last word, and in the rare
    case dense text makes even the first part too big for the
    real count, the turn refuses plainly instead of sending a
    prompt the server would refuse."""
    budget = int((context - output_reserve) * margin) - overhead_chars
    if max(1, len(prompt) // 4) <= budget:
        return prompt, None, 0
    if "\n\n" in prompt:
        head, request = prompt.rsplit("\n\n", 1)
        prefix = head + "\n\n"
    else:
        head, request = "", prompt
        prefix = ""
    prefix_est = max(1, len(prefix) // 4)
    if prefix_est > budget:
        # The context alone is over budget; splitting the
        # request cannot help — the caller proceeds with the
        # fitted prompt and the runner refuses honestly.
        return prompt, None, 0
    if max(1, len(request) // 4) <= budget - prefix_est:
        # The request alone fits; the overage is context the
        # trimmer could not shed (a single un-splittable
        # block). Nothing here can be split — refuse honestly.
        return prompt, None, 0
    sentences = re.split(r"(?<=[.!?])\s+", request)
    if len(sentences) < 2:
        return None, None, 0
    kept = []
    for sentence in sentences:
        candidate = " ".join(kept + [sentence])
        if max(1, len(prefix + candidate) // 4) <= budget:
            kept.append(sentence)
        else:
            break
    if not kept:
        return None, None, 0
    first_part = " ".join(kept)
    not_read = len(request) - len(first_part)
    return prefix + first_part, REQUEST_SPLIT_NOTE, not_read


def system_ram_gb():
    """Best-effort RAM detection. Returns None if it cannot be measured.

    One measurement for every platform (V30): tools.gen_slots
    reads it per-platform — /proc/meminfo on Linux,
    GlobalMemoryStatusEx on Windows, sysctl hw.memsize on
    macOS, psutil as a last resort — so the answer is the same
    shape everywhere. The old Linux-only read below is kept
    only as a fallback if that module cannot be imported.
    The figure is INFORMATION ONLY: nothing in this file ever
    refuses a model, a slot, or a load on RAM grounds.
    """
    try:
        from tools import gen_slots
        total = gen_slots.probe_hardware().get("total_ram_bytes")
        if total is not None:
            return total / 1024 ** 3
    except Exception:
        pass
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 / 1024
    except Exception:
        pass
    return None


def hardware_tier():
    """Tier from measured RAM only. GPU detection is NOT faked here:
    a GPU tier must be set explicitly in models.json (see below)."""
    ram = system_ram_gb()
    if ram is None:
        return "unknown", None
    if ram <= 4.5:
        return "phone", ram
    if ram <= 10:
        return "small", ram
    if ram <= 20:
        return "medium", ram
    return "large", ram


def read_gguf_header(path):
    """Read a GGUF header honestly. Returns a dict, or an error dict.
    A valid GGUF starts with magic 'GGUF', then version (uint32),
    tensor count (uint64), metadata count (uint64). Anything else
    is NOT a GGUF, and this function says so — it never guesses
    parameters from a filename."""
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return {"ok": False, "error": "not a GGUF file (bad magic bytes)"}
            raw = f.read(4 + 8 + 8)
            if len(raw) < 20:
                return {"ok": False, "error": "truncated GGUF header"}
            version, tensors, metadata = struct.unpack("<IQQ", raw)
            return {"ok": True, "version": version, "tensors": tensors,
                    "metadata_kv": metadata}
    except FileNotFoundError:
        return {"ok": False, "error": "file not found"}
    except Exception as e:
        return {"ok": False, "error": f"could not read header: {e}"}


# GGUF metadata value types (spec): 0 uint8, 1 int8, 2 uint16,
# 3 int16, 4 uint32, 5 int32, 6 float32, 7 bool, 8 string,
# 9 array, 10 uint64, 11 int64, 12 float64.
_GGUF_VALUE_FMT = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I",
                   5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q",
                   12: "<d"}
_GGUF_VALUE_SIZE = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4,
                    7: 1, 10: 8, 11: 8, 12: 8}
# GGUF tensor element types (ggml_type) that appear in the
# files we use, for the record only — tiering never depends
# on them. Anything unlisted reports as "type N", never a
# guess. (Q4_K is the quantisation of every brain file on
# disk today; Q8_0 is the re-ranker's.)
_GGUF_TYPE_NAMES = {0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1",
                    6: "Q8_0", 12: "Q4_K", 13: "Q5_K", 14: "Q6_K",
                    24: "BF16"}
# Sanity caps so a corrupt or fake file cannot make the parser
# read forever: a real model file has far fewer entries than
# these, and a string longer than 1 MB is not a metadata key.
_GGUF_MAX_ENTRIES = 100000
_GGUF_MAX_STRING = 1024 * 1024
# Tokenizer arrays in real model files are big (a Llama 3
# vocabulary is ~128,256 tokens), so the array cap is its own,
# much larger number — the entry cap above is for the metadata
# and tensor tables themselves, not for array contents.
_GGUF_MAX_ARRAY = 2000000
# A real model has at least a million parameters. Anything
# below that from a header parse is a fake or corrupt file,
# not a model — it must not re-tier anything.
_GGUF_MIN_PARAMETERS = 1_000_000


def _read_gguf_string(f):
    """One GGUF length-prefixed string. Raises on a bad length
    or a short read, so the caller reports it instead of
    guessing."""
    raw = f.read(8)
    if len(raw) < 8:
        raise ValueError("short read on string length")
    (n,) = struct.unpack("<Q", raw)
    if n > _GGUF_MAX_STRING:
        raise ValueError("string length %d is not metadata" % n)
    data = f.read(n)
    if len(data) < n:
        raise ValueError("short read on string body")
    return data.decode("utf-8", "replace")


def _read_gguf_value(f, vtype):
    """One GGUF metadata value of the given type."""
    if vtype == 8:
        return _read_gguf_string(f)
    if vtype == 9:
        raw = f.read(12)
        if len(raw) < 12:
            raise ValueError("short read on array header")
        etype, count = struct.unpack("<IQ", raw)
        if count > _GGUF_MAX_ARRAY:
            raise ValueError("array length %d is not metadata" % count)
        return [_read_gguf_value(f, etype) for _ in range(count)]
    fmt = _GGUF_VALUE_FMT.get(vtype)
    if fmt is None:
        raise ValueError("unknown metadata value type %d" % vtype)
    size = _GGUF_VALUE_SIZE[vtype]
    raw = f.read(size)
    if len(raw) < size:
        raise ValueError("short read on metadata value")
    return struct.unpack(fmt, raw)[0]


def gguf_parameter_count(path):
    """Measure a model file's size from its own GGUF header —
    never from its filename. The parameter count is the sum of
    the element counts of every tensor in the tensor-info
    table (product of each tensor's dimensions). Returns
    {"ok": True, "parameters": int, "architecture": str|None,
    "context_length": int|None, "quantisation": str|None}
    or {"ok": False, "error": ...}. Verified live against the
    models on disk: the 1B file measures 1,235,818,528
    parameters (1.24B) and the 8B file 8,030,277,696 (8.03B).
    Note the metadata does NOT carry a parameter count
    (general.parameter_count is absent), so summing the tensor
    table is the measurement — there is nothing else to read.
    context_length is the file's own declared ceiling
    (<arch>.context_length, or general.context_length when
    the arch key is absent) — the tier table must never ask
    for more context than the file was trained for (research
    note #34, fixer #2). quantisation is the most common
    tensor element type in the file (e.g. Q4_K), for the
    record — a Q4 and a Q8 file of the same model have the
    same parameter count but different RAM cost.
    A file whose table cannot be parsed, or that measures
    below a million parameters, is not usable for tiering and
    the caller falls back to the chain tier.
    The result is cached by path + size + mtime: walking the
    tokenizer arrays takes seconds per file, and route() runs
    on every turn — without the cache, `brain status` (five
    routes) would re-parse every model file five times over.
    A changed file (new size or mtime) is re-parsed."""
    try:
        st = Path(path).stat()
        key = (str(path), st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and key in _PARAM_COUNT_CACHE:
        return _PARAM_COUNT_CACHE[key]
    result = _gguf_parameter_count_uncached(path)
    if key is not None:
        _PARAM_COUNT_CACHE[key] = result
    return result


# Cache for gguf_parameter_count(), keyed by (path, size, mtime).
_PARAM_COUNT_CACHE = {}


def _gguf_parameter_count_uncached(path):
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return {"ok": False,
                        "error": "not a GGUF file (bad magic bytes)"}
            raw = f.read(20)
            if len(raw) < 20:
                return {"ok": False, "error": "truncated GGUF header"}
            _version, tensor_count, metadata_kv = struct.unpack(
                "<IQQ", raw)
            if tensor_count > _GGUF_MAX_ENTRIES:
                return {"ok": False,
                        "error": "tensor count %d is not a model file"
                                 % tensor_count}
            if metadata_kv > _GGUF_MAX_ENTRIES:
                return {"ok": False,
                        "error": "metadata count %d is not a model file"
                                 % metadata_kv}
            architecture = None
            ctx_by_key = {}
            for _ in range(metadata_kv):
                key = _read_gguf_string(f)
                raw_type = f.read(4)
                if len(raw_type) < 4:
                    raise ValueError("short read on value type")
                (vtype,) = struct.unpack("<I", raw_type)
                value = _read_gguf_value(f, vtype)
                if key == "general.architecture":
                    architecture = value
                if key.endswith(".context_length") and \
                        isinstance(value, int):
                    ctx_by_key[key] = value
            context_length = None
            if architecture:
                context_length = ctx_by_key.get(
                    "%s.context_length" % architecture)
            if context_length is None:
                context_length = ctx_by_key.get(
                    "general.context_length")
            total = 0
            type_counts = {}
            for _ in range(tensor_count):
                _read_gguf_string(f)  # tensor name
                raw_nd = f.read(4)
                if len(raw_nd) < 4:
                    raise ValueError("short read on tensor dims")
                (ndims,) = struct.unpack("<I", raw_nd)
                if ndims > 32:
                    raise ValueError(
                        "tensor with %d dimensions is not a model"
                        % ndims)
                dims = struct.unpack(
                    "<%dQ" % ndims, f.read(8 * ndims)) if ndims else ()
                raw_type = f.read(4)  # element type (uint32)
                if len(raw_type) < 4:
                    raise ValueError("short read on tensor type")
                (etype,) = struct.unpack("<I", raw_type)
                f.read(8)  # offset (uint64)
                type_counts[etype] = type_counts.get(etype, 0) + 1
                elements = 1
                for d in dims:
                    elements *= d
                total += elements
    except FileNotFoundError:
        return {"ok": False, "error": "file not found"}
    except Exception as e:
        return {"ok": False,
                "error": "could not parse GGUF tensor table: %s" % e}
    if total < _GGUF_MIN_PARAMETERS:
        return {"ok": False,
                "error": "tensor table measures only %d parameters — "
                         "not a usable model file" % total}
    quantisation = None
    if type_counts:
        common = max(type_counts.items(), key=lambda kv: kv[1])[0]
        quantisation = _GGUF_TYPE_NAMES.get(
            common, "type %d" % common)
    return {"ok": True, "parameters": total,
            "architecture": architecture,
            "context_length": context_length,
            "quantisation": quantisation}


def tier_for_parameters(parameters):
    """Tier from a measured parameter count: under 2B is the
    phone tier, under 5B small, under 10B medium, 10B and up
    large. The same boundaries the chain tiers already use,
    applied to a measurement instead of a filename."""
    billions = parameters / 1e9
    if billions < 2:
        return "phone"
    if billions < 5:
        return "small"
    if billions < 10:
        return "medium"
    return "large"


_TIER_ORDER = ("phone", "small", "medium", "large")


def tier_for_context(context_length):
    """Largest tier whose context fits inside a file's declared
    context_length — the header ceiling tier (research note
    #34, fixer #2). Returns None when the declared length is
    below even the phone tier's 1536, or when there is no
    declared length at all: no ceiling, the caller decides."""
    if not context_length:
        return None
    best = None
    for tier in _TIER_ORDER:
        if BUDGETS[tier][0] <= context_length:
            best = tier
    return best


def apply_header_ceiling(tier, context_length):
    """Apply a file's declared context ceiling to a tier.
    Returns (tier, dropped, message): the tier stands when the
    ceiling allows it; when the file declares less context
    than the tier needs, the tier drops to the ceiling and the
    message says so plainly. A missing ceiling, or a ceiling
    below the phone tier (no tier fits), leaves the tier
    standing with a plain warning — there is no tier below
    phone, and refusing the file outright would be worse than
    running it at phone context with the warning said out
    loud. Pure function: no disk, no model, no guessing."""
    if not context_length:
        return tier, False, ""
    ceiling = tier_for_context(context_length)
    if ceiling is None:
        return tier, False, (
            "the file declares only %d context, below the phone "
            "tier's 1536 — running at the %s tier anyway, and "
            "the output may degrade past the file's trained "
            "range" % (context_length, tier))
    if _TIER_ORDER.index(ceiling) < _TIER_ORDER.index(tier):
        return ceiling, True, (
            "the file declares %d context, below the %s tier's "
            "%d — dropped a tier to %s"
            % (context_length, tier, BUDGETS[tier][0], ceiling))
    return tier, False, ""


def scan_models(models_dir=None):
    """Scan models/ and report only what is actually there.

    A missing or unreadable models directory, or a single
    unreadable file in it, is not a crash: that file (or the
    whole directory) is simply not reported, and routing falls
    back to rule tools with a plain message."""
    d = Path(models_dir) if models_dir else MODELS_DIR
    found = {}
    if not d.exists():
        return found
    try:
        entries = sorted(d.iterdir())
    except OSError:
        return found
    for p in entries:
        if p.is_file() and p.suffix.lower() == ".gguf":
            try:
                hdr = read_gguf_header(p)
                size = p.stat().st_size
            except OSError:
                continue
            found[p.name] = {
                "path": str(p),
                "bytes": size,
                "gb": round(size / 1024 ** 3, 2),
                "header": hdr,
            }
    return found


def vision_mmproj(models_dir=None, model_key=None):
    """Return the mmproj filename on disk for a vision model, or None.

    Presence-only check (no size gate): the projector is not a
    language model, and a missing projector is the failure this
    exists to catch. Returns None for non-vision keys."""
    if model_key not in VISION_MMPROJ:
        return None
    d = Path(models_dir) if models_dir else MODELS_DIR
    if not d.exists():
        return None
    try:
        on_disk = {p.name for p in d.iterdir() if p.is_file()}
    except OSError:
        # An existing but unreadable models folder is a missing
        # projector, not a crash — the caller reports it plainly.
        return None
    for name in VISION_MMPROJ[model_key]:
        if name in on_disk:
            return name
    return None


def _route_file_ok(path):
    """True when a file may be routed: the launch verdict
    (tools/runner.py check_model_file) says it is whole — magic,
    whole header, tail, fingerprint. The old half-size floor is
    gone (V32, RAM sweep): it let a 55% file with a sound header
    route and die in the server, while a 45% file with a sound
    header never got tried. Never raises: an uncheckable file
    is not routed."""
    try:
        from tools import runner as _runner
        return _runner.check_model_file(path) is None
    except Exception:
        return False


def route(task, models_dir=None):
    """Route a task to a model slot. Returns a dict with:
    task, slot, model (or None), fallback chain, and an honest status.
    If no model in the chain is on disk, model is None and the
    caller MUST use rule tools and say no brain is loaded."""
    slot = TASK_SLOTS.get(task, "brain")
    chain = CHAINS[slot]
    env_ollama = os.environ.get("WREN_OLLAMA_MODEL", "").strip()
    if env_ollama:
        return {
            "task": task,
            "slot": slot,
            "model": env_ollama,
            "file": None,
            "tier": "ollama",
            "context": 8192,
            "output_reserve": 1024,
            "prompt_budget": 7168,
            "backend": "ollama",
            "chain": list(chain),
            "status": f"Ollama model ({env_ollama})",
        }
    found = scan_models(models_dir)
    # The owner's slot pick (tools/model_picker.py, Models tab)
    # wins over the chain: a pick names the file, and the pick
    # is what runs. A stored pick whose file is gone or unread
    # falls through to the chain, and the status says so
    # plainly instead of hiding the stale pick. With no pick
    # stored this changes nothing — the chain runs as before.
    stale_note = ""
    try:
        from tools import model_picker as _picker
        if _picker.get_pick(slot, models_dir=models_dir):
            picked = _picker.picked_route(slot, models_dir)
            if picked is not None:
                return picked
            stale_note = (
                " — your pick %s is not on disk (or could not be "
                "read), so the usual chain is used instead."
                % _picker.get_pick(slot, models_dir=models_dir))
    except Exception:
        stale_note = ""
    if slot == "decide":
        # Trained decide brain (Nov 23): the live adapter's
        # exported GGUF runs the decide slot ONLY when the
        # owner picked it — Bunny, Nov 23: the user picks a
        # brain, there is no set brain. The Main-brain pick
        # names the trained file when the pick resolves to
        # the live exported GGUF; anything else — no pick, a
        # pick of another brain, a stale pick of an older
        # export — falls through to the chain below,
        # smallest-first as always. (There is no decide pick:
        # model_picker has no decide slot, so the Main-brain
        # pick is the pick that gates decide.) Anything
        # missing, unreadable, or failing the launch verdict
        # falls through to the chain too — the stock path is
        # never broken by the export, and a machine with no
        # trained brain behaves exactly as before.
        try:
            from tools import ml_export as _export
            trained = _export.active_exported_brain(
                base=_record_base(models_dir))
        except Exception:
            trained = None
        if trained:
            tpath = trained.get("path", "")
            # The pick gates it: only a Main-brain pick that
            # resolves to this exact file runs the trained
            # brain here. picked_route() is the authority on
            # what the pick runs (whole file, measurable);
            # comparing its path to the live export keeps a
            # stale pick of an older export out of decide.
            try:
                from tools import model_picker as _picker
                _picked = _picker.picked_route(
                    "brain", models_dir)
            except Exception:
                _picked = None
            if (_picked is not None
                    and (_picked.get("on_disk") or {}).get("path")
                    == tpath
                    and _route_file_ok(tpath)):
                tname = Path(tpath).name
                try:
                    tsize = Path(tpath).stat().st_size
                except OSError:
                    tsize = 0
                measured = gguf_parameter_count(tpath)
                if measured.get("ok"):
                    ttier = tier_for_parameters(
                        measured["parameters"])
                    ttier_source = "trained+measured"
                    tparams = round(
                        measured["parameters"] / 1e9, 2)
                    tarch = measured.get("architecture")
                    tctx = measured.get("context_length")
                else:
                    # A 1B decide brain that cannot be measured
                    # is still a 1B decide brain: the chain tier
                    # stands, and the status says the count
                    # could not be read.
                    ttier = "phone"
                    ttier_source = "trained"
                    tparams = None
                    tarch = None
                    tctx = None
                tctx_len, treserve = BUDGETS[ttier]
                return {
                    "task": task, "slot": slot,
                    "model": "dolphin-1b-trained",
                    "file": tname, "tier": ttier,
                    "tier_source": ttier_source,
                    "parameters_billions": tparams,
                    "architecture": tarch,
                    "context_length": tctx,
                    "context": tctx_len,
                    "output_reserve": treserve,
                    "prompt_budget": tctx_len - treserve,
                    "on_disk": {
                        "path": tpath, "bytes": tsize,
                        "gb": round(tsize / 1024 ** 3, 2),
                        "header": read_gguf_header(tpath)},
                    "fallback_chain": [c[0] for c in chain],
                    "status": (
                        "routed to dolphin-1b-trained (%s), tier "
                        "%s — trained decide brain (adapter %s, "
                        "exported %s)"
                        % (tname, ttier,
                           trained.get("adapter_id", ""),
                           trained.get("date", "")))
                        + stale_note,
                }
    if slot == "draft":
        # V36, day test Nov 18: drafting a plan is real work, not
        # just a format — the 1B drafts steps that name nothing
        # ("Open the garden", "Download the file shopping_list.txt"
        # with no address) and the job fails. The owner's chosen
        # brain drafts instead when one is picked: the pick is
        # what runs, the same rule as every other slot. The
        # smallest-first chain below is only the fallback for a
        # machine with no brain pick stored (the original thrash
        # case — no pick, 8B-first chain, 5.4 GB server).
        try:
            from tools import model_picker as _picker
            if _picker.get_pick("brain", models_dir=models_dir):
                picked = _picker.picked_route("brain", models_dir)
                if picked is not None:
                    return picked
        except Exception:
            pass
    for key, filename, size_gb, tier in chain:
        # The file's own verdict decides (V32, RAM sweep): the
        # old rule — header magic plus at least half the
        # expected size — let a 55% file with a sound header
        # route and then die in the server, while a 45% file
        # with a sound header never got tried at all. The
        # launch verdict (magic, whole header, tail,
        # fingerprint) is the routing verdict now, so routing
        # and launching can never disagree about a file.
        if (filename in found and found[filename]["header"].get("ok")
                and _route_file_ok(found[filename]["path"])):
            # Tier from MEASUREMENT, not the filename: the
            # parameter count is summed from the file's own GGUF
            # tensor table (see gguf_parameter_count). A
            # differently-sized file under the same name re-tiers
            # instead of inheriting the chain's tier. When the
            # table cannot be parsed (a fake or corrupt file),
            # the chain tier stands and tier_source says so.
            # The chains themselves are unchanged — the free
            # models only, no route ever moves to a restricted
            # model.
            measured = gguf_parameter_count(found[filename]["path"])
            if measured["ok"]:
                tier = tier_for_parameters(measured["parameters"])
                tier_source = "measured"
                params_b = round(measured["parameters"] / 1e9, 2)
                arch = measured.get("architecture")
                # Header ceiling (research note #34, fixer #2):
                # the tier is the minimum of the measured tier
                # and the tier the file's own declared context
                # allows. A file declaring less context than its
                # tier needs drops a tier, and the status says so
                # plainly. Deliberately NO hardware-RAM min here:
                # the machine's RAM tier would demote the 8B to
                # small on the 7.7 GB sandbox, where it provably
                # runs at medium (day-2 log) — RAM decides
                # whether a model can be held at all (the
                # multi-model hold/swap decision), never the
                # tier a loaded model runs at.
                ctx_len = measured.get("context_length")
                ceiling_note = ""
                if ctx_len:
                    tier, dropped, ceiling_note = apply_header_ceiling(
                        tier, ctx_len)
                    if dropped:
                        tier_source = "measured+header"
            else:
                tier_source = "chain"
                params_b = None
                arch = None
                ctx_len = None
                ceiling_note = ""
            ctx, reserve = BUDGETS[tier]
            result = {
                "task": task, "slot": slot, "model": key,
                "file": filename, "tier": tier,
                "tier_source": tier_source,
                "parameters_billions": params_b,
                "architecture": arch,
                "context_length": ctx_len,
                "context": ctx, "output_reserve": reserve,
                "prompt_budget": ctx - reserve,
                "on_disk": found[filename],
                "fallback_chain": [c[0] for c in chain],
                "status": f"routed to {key} ({filename}), tier {tier}",
            }
            if ceiling_note:
                result["status"] += " — " + ceiling_note
            if slot == "vision":
                # Phase 6: a routed vision model without its mmproj
                # cannot see. Say so in the route itself, instead of
                # letting "routed to qwen2vl-7b" imply vision works.
                mmproj = vision_mmproj(models_dir, key)
                result["mmproj"] = mmproj
                if mmproj:
                    result["status"] += f", mmproj present: {mmproj}"
                else:
                    result["status"] += (" — WARNING: mmproj not found in "
                        "models/ — this model cannot see without its "
                        "vision projector file (see MODEL_GUIDE §8).")
            if stale_note:
                result["status"] += stale_note
            return result
    return {
        "task": task, "slot": slot, "model": None, "file": None,
        "tier": None, "tier_source": None,
        "parameters_billions": None, "architecture": None,
        "context_length": None,
        "context": None, "output_reserve": None,
        "prompt_budget": None, "on_disk": {},
        "fallback_chain": [c[0] for c in chain],
        "status": "NO BRAIN LOADED for this slot — rule tools only, stated plainly. "
                  "Download a model from MODEL_GUIDE.md into models/ to enable generation."
                  + stale_note,
    }


# --- Multi-model policy (V4) ---------------------------------------
# How a heavy task runs through more than one model, and how the
# machine decides whether both models sit in memory together or
# swap in and out. Nothing here claims two models ran together
# when they were swapped one after the other: the mode is decided
# from measured RAM, recorded, and reported on every run.
#
# The generation path is the REAL one (tools/runner.py, or
# tools/gpt4all_backend.py when GPT4All is the installed
# runner — whichever the record says):
# - "sequential": one fresh runner per pass, released after
#   each pass. Works on any machine that can run one model.
# - "together": two runners at the same time (two llama-server
#   processes on two ports, or two GPT4All instances), both
#   held while the passes run. Only when the RAM maths says
#   both fit. The passes themselves still run one after the
#   other — the critic reads the primary's answer, so the
#   critic cannot start first. "Together" saves the
#   unload/reload cycle between passes; it is not parallel
#   generation, and the report says so.

# Last multi-model run, for the status view. Plain record only:
# task, mode, which models ran, what the critic found. Updated
# by generate_multimodel() on every run, successful or not.
_LAST_MULTIMODEL = {}


def resident_cost_gb(file_gb, context):
    """Estimated RAM to hold one model: weights + KV cache +
    runtime overhead. An ESTIMATE, not a measurement — the
    file size is real (from the disk scan), the KV cache is
    the rough per-token figure above. Callers report it as
    estimated and show the numbers."""
    scale = max(0.2, file_gb / 5.0)
    kv_gb = context * _KV_MB_PER_TOKEN_8B * scale / 1024.0
    return round(file_gb + kv_gb + MODEL_OVERHEAD_GB, 2)


def _route_identity(route):
    """What identifies a resolved route's file: the on-disk path
    when there is one, else the file name. Two different files
    with the same name in different folders are different
    models — comparing bare names would wrongly call them one.
    Same rule as model_picker._route_identity (brain cannot
    import model_picker at top level — model_picker imports
    brain). Never raises."""
    try:
        on_disk = (route or {}).get("on_disk") or {}
        return on_disk.get("path") or (route or {}).get("file")
    except Exception:
        return None


def decide_multimodel_mode(primary_route, critic_route, ram_gb=None):
    """Decide hold-together vs swap-in-and-out from measured RAM.

    Returns {"mode": "together"|"sequential", "primary_gb",
    "critic_gb", "total_gb", "ram_gb", "reason"}. Together needs
    both models' estimated resident cost PLUS the system
    headroom to fit in measured RAM. Anything else — RAM too
    small, RAM unmeasurable, a model missing, or the critic
    being the same file as the primary — is sequential, and
    the reason says which one it was."""
    if ram_gb is None:
        ram_gb = system_ram_gb()
    if not primary_route.get("model") or not critic_route.get("model"):
        return {"mode": "sequential", "primary_gb": None,
                "critic_gb": None, "total_gb": None, "ram_gb": ram_gb,
                "reason": "a model is missing, so there is nothing "
                          "to hold together — sequential or nothing."}
    primary_id = _route_identity(primary_route)
    critic_id = _route_identity(critic_route)
    if primary_id is not None and primary_id == critic_id:
        return {"mode": "sequential",
                "primary_gb": resident_cost_gb(
                    primary_route["on_disk"]["gb"],
                    primary_route["context"]),
                "critic_gb": None, "total_gb": None, "ram_gb": ram_gb,
                "reason": "only one model file is on disk, so the "
                          "critic pass re-reads the same model — "
                          "nothing to hold together."}
    primary_gb = resident_cost_gb(primary_route["on_disk"]["gb"],
                                  primary_route["context"])
    critic_gb = resident_cost_gb(critic_route["on_disk"]["gb"],
                                 critic_route["context"])
    total_gb = round(primary_gb + critic_gb + SYSTEM_HEADROOM_GB, 2)
    if ram_gb is None:
        return {"mode": "sequential", "primary_gb": primary_gb,
                "critic_gb": critic_gb, "total_gb": total_gb,
                "ram_gb": None,
                "reason": "RAM could not be measured — sequential "
                          "is the safe choice, so nothing is loaded "
                          "that might not fit."}
    if total_gb <= ram_gb:
        return {"mode": "together", "primary_gb": primary_gb,
                "critic_gb": critic_gb, "total_gb": total_gb,
                "ram_gb": round(ram_gb, 2),
                "reason": (f"estimated {total_gb} GB for both models "
                           f"plus {SYSTEM_HEADROOM_GB} GB headroom "
                           f"fits in {round(ram_gb, 2)} GB measured RAM.")}
    return {"mode": "sequential", "primary_gb": primary_gb,
            "critic_gb": critic_gb, "total_gb": total_gb,
            "ram_gb": round(ram_gb, 2),
            "reason": (f"estimated {total_gb} GB for both models plus "
                       f"{SYSTEM_HEADROOM_GB} GB headroom does not fit "
                       f"in {round(ram_gb, 2)} GB measured RAM — "
                       f"swapping one model at a time instead.")}


def pick_critic(task, models_dir=None):
    """Pick the critic for a heavy task: the primary route plus
    the first different-slot route whose model file differs
    from the primary's. Returns {"primary", "critic",
    "weak_check", "reason"}. When no second model file is on
    disk, critic IS the primary route and weak_check is True —
    the pass still runs, but as a same-model re-read, and the
    report says so."""
    primary = route(task, models_dir)
    if primary["model"] is None:
        return {"primary": primary, "critic": None, "weak_check": False,
                "reason": "no model on disk for this task — "
                          "no primary, so no critic either."}
    for slot in CRITIC_SLOT_ORDER:
        if slot == primary["slot"]:
            continue
        cand = route(_CRITIC_TASK_FOR_SLOT[slot], models_dir)
        if cand["model"] and cand["file"] != primary["file"]:
            return {"primary": primary, "critic": cand,
                    "weak_check": False,
                    "reason": (f"critic is a different model "
                               f"({cand['model']}) from a different "
                               f"slot ({slot}) than the primary "
                               f"({primary['model']}).")}
    return {"primary": primary, "critic": primary, "weak_check": True,
            "reason": "no second model file is on disk — the critic "
                      "pass re-reads the same model with a check-only "
                      "prompt at temperature 0. That is a weak check, "
                      "not a second brain, and it is reported as such."}


CRITIQUE_NO_CORRECTIONS = "NO CORRECTIONS"


def build_critique_prompt(task, original_prompt, primary_text):
    """The critic's prompt: check only, never answer again.
    The critic must not repeat the answer — it lists what is
    wrong, missing, or risky, or says the exact no-corrections
    line. Temperature 0 for this pass, so the check is as
    steady as the model gets."""
    return (
        "You are checking another model's answer to a request. "
        "Do not answer the request again and do not repeat the "
        "answer. Read it only for mistakes.\n\n"
        f"Request ({task}): {original_prompt}\n\n"
        f"Answer to check:\n{primary_text}\n\n"
        "List only what is wrong, missing, or risky: wrong numbers "
        "or formulas, wrong units, steps that do not work, unsafe "
        "steps, and anything important the answer left out. Give "
        "each point in one short line. If nothing is wrong, "
        "missing, or risky, reply with exactly this line and "
        "nothing else: NO CORRECTIONS — the answer looks right.\n\n"
        "Also check WHY, not just WHAT: does the answer explain why "
        "each step is needed, or only what to do? Does it mistake a "
        "symptom for a cause — treating what happened instead of why "
        "it happened? Does it act on what happened without asking "
        "why it happened? A missing why is a finding, listed like "
        "any other correction: say which step has no reason given, "
        "or which cause was never looked for.")


def merge_with_critique(primary_text, critique_text, primary_model,
                        critic_model, weak_check=False):
    """Merge a primary answer with its critique, for real: the
    final text is the primary answer PLUS the critic's findings,
    labelled with which model checked it. A critique that finds
    nothing adds a one-line checked note; an empty critique (the
    check returned nothing) says the answer is unchecked; a
    critique that finds issues is printed in full under its own
    heading, so the owner reads both the answer and what the
    second model objected to. Returns {"text",
    "critique_found_issues", "critique_empty"}."""
    critique = (critique_text or "").strip()
    weak_note = (" [weak check: the same model re-read its own "
                 "answer]" if weak_check else "")
    if not critique:
        return {
            "text": primary_text
                    + f"\n\n[Checked by {critic_model}{weak_note}: "
                      f"the check returned nothing — the answer "
                      f"above is unchecked.]",
            "critique_found_issues": False, "critique_empty": True}
    if CRITIQUE_NO_CORRECTIONS in critique.upper():
        return {
            "text": primary_text
                    + f"\n\n[Checked by {critic_model}{weak_note}: "
                      f"no corrections found.]",
            "critique_found_issues": False, "critique_empty": False}
    return {
        "text": primary_text
                + f"\n\n[Checked by {critic_model}{weak_note} — "
                  f"corrections and cautions to read alongside the "
                  f"answer above:]\n" + critique,
        "critique_found_issues": True, "critique_empty": False}


def multimodel_enabled(switches_path=None):
    """Is multi-model on? The switch lives in self/switches.json
    under "multimodel" and defaults to ON when the file or the
    key is missing — the policy is the default, the owner turns
    it off. A missing or unreadable file never blocks: it reads
    as on. `switches_path` is a test hook only."""
    path = (Path(switches_path) if switches_path
            else BASE / "self" / "switches.json")
    try:
        with open(path) as f:
            s = json.load(f)
    except Exception:
        return True
    if not isinstance(s, dict):
        return True
    return bool(s.get("multimodel", True))


def set_multimodel(on, switches_path=None):
    """Turn multi-model on or off, durably, in self/switches.json.
    Other switches in the file are kept as they are. Returns
    {"ok": True, "multimodel": bool} — or {"ok": False, "error"}
    when the file cannot be written, in which case nothing
    changed. `switches_path` is a test hook only."""
    from tools import safe_io
    path = (Path(switches_path) if switches_path
            else BASE / "self" / "switches.json")
    try:
        current = json.loads(path.read_text()) if path.exists() else {}
    except Exception:
        current = {}
    if not isinstance(current, dict):
        current = {}
    current["multimodel"] = bool(on)
    # Never overwrite the switches file from empty (Bunny,
    # Nov 21 ~22:40 CST — audit decision 1): a damaged file
    # still reads fail-open, but no flip may destroy it.
    from tools import switches as _switches_mod

    reason = _switches_mod.write_guard_reason(path, current)
    if reason:
        return {"ok": False, "error": reason}
    try:
        safe_io.atomic_write_json(path, current)
    except Exception as e:
        return {"ok": False,
                "error": f"Could not save the multi-model switch ({e}) "
                         f"— nothing changed."}
    return {"ok": True, "multimodel": bool(on)}


def _run_single_pass(r, prompt, max_tokens=None, temperature=0.7,
                     on_progress=None):
    """One generation through the existing fast path: a fresh
    runner for this model, released afterwards. The sequential
    multi-model path is two of these, one per pass. Which
    runner runs is the installer's record for this route's
    tree (local_runner_for_route): llama-server, or a GPT4All
    load when that is the installed runner. The result shape
    is the same either way, so the caller never knows which
    runner ran — except the "backend" field, which names it."""
    from tools import runner
    model_path = Path(r["on_disk"]["path"])
    reserve = r["output_reserve"]
    if max_tokens is not None:
        reserve = min(reserve, int(max_tokens))
    # Trim memory context to the tier budget instead of letting
    # the runner refuse an over-long prompt (see
    # fit_prompt_to_budget — the request itself is never cut).
    # The overhead is the llama runner's own wrapper (system prompt
    # + ChatML markers): without it the trimmer measures ~147
    # tokens less than the runner's guard and a fitting prompt
    # is refused anyway (defect D, 2026-11-11). The GPT4All
    # path reuses the same budget — its longest prompt shape
    # (chatml) is that same wrapper — so one trimmer serves
    # both runners.
    prompt = fit_prompt_to_budget(
        prompt, r["context"], reserve,
        overhead_chars=runner.prompt_overhead_tokens(),
        margin=tier_margin(r.get("tier")))
    if local_runner_for_route(r) == "gpt4all":
        from tools import gpt4all_backend
        return gpt4all_backend.generate(
            model_path, prompt, r["context"], reserve,
            temperature=temperature, on_progress=on_progress)
    out = runner.generate_with_server(model_path, prompt, r["context"],
                                      reserve, temperature=temperature,
                                      on_progress=on_progress)
    if isinstance(out, dict) and "backend" not in out:
        out["backend"] = "llama"
    return out


def _run_together_passes(primary_route, critic_route, prompt,
                         max_tokens=None):
    """Both models resident at once, then the passes in order:
    primary first, critic second (the critic reads the primary's
    answer, so the order is forced). Both servers are started
    BEFORE either pass runs — that is what "together" means
    here — and both are stopped afterwards, whatever happens.
    Returns {"ok": True, "primary": {...}, "critic": {...}} or
    {"ok": False, "error": ..., "stage": ...} with the stage
    naming which part failed. A critic failure is NOT a whole
    failure: the caller still returns the primary answer and
    says the check failed. When the installed runner is
    GPT4All, the same contract runs through two GPT4All
    instances held at once instead (see
    _run_together_passes_gpt4all) — the stages and the
    caller-visible shape are identical."""
    if local_runner_for_route(primary_route) == "gpt4all":
        return _run_together_passes_gpt4all(
            primary_route, critic_route, prompt,
            max_tokens=max_tokens)
    from tools import runner
    handles = []
    try:
        started_p = runner.start_server(
            Path(primary_route["on_disk"]["path"]),
            primary_route["context"])
        if not started_p["ok"]:
            return {"ok": False, "error": started_p["error"],
                    "stage": "primary-start"}
        handles.append(started_p["handle"])
        started_c = runner.start_server(
            Path(critic_route["on_disk"]["path"]),
            critic_route["context"])
        if not started_c["ok"]:
            return {"ok": False, "error": started_c["error"],
                    "stage": "critic-start"}
        handles.append(started_c["handle"])
        reserve_p = primary_route["output_reserve"]
        if max_tokens is not None:
            reserve_p = min(reserve_p, int(max_tokens))
        primary_out = runner.generate_on_server(
            started_p["handle"], fit_prompt_to_budget(
                prompt, primary_route["context"], reserve_p,
                overhead_chars=runner.prompt_overhead_tokens(),
                margin=tier_margin(primary_route.get("tier"))),
            primary_route["context"],
            reserve_p)
        if not primary_out["ok"]:
            return {"ok": False, "error": primary_out["error"],
                    "stage": "primary",
                    "stopped": bool(primary_out.get("stopped"))}
        critique_prompt = build_critique_prompt(
            primary_route["task"], prompt, primary_out["text"])
        reserve_c = critic_route["output_reserve"]
        if max_tokens is not None:
            reserve_c = min(reserve_c, int(max_tokens))
        critic_out = runner.generate_on_server(
            started_c["handle"], fit_prompt_to_budget(
                critique_prompt, critic_route["context"], reserve_c,
                overhead_chars=runner.prompt_overhead_tokens(),
                margin=tier_margin(critic_route.get("tier"))),
            critic_route["context"], reserve_c, temperature=0.0)
        return {"ok": True, "primary": primary_out,
                "critic": critic_out}
    finally:
        for h in handles:
            runner.stop_server(h)


def _run_together_passes_gpt4all(primary_route, critic_route,
                                 prompt, max_tokens=None):
    """_run_together_passes through GPT4All: both models loaded
    at once (two GPT4All instances, one per model — the same
    shape Neuro Sentin PC uses for its main + thinker slots),
    primary first, critic second, both released afterwards,
    whatever happens. Same stages, same return shape as the
    llama version: {"ok": True, "primary": {...}, "critic":
    {...}} or {"ok": False, "error": ..., "stage": ...}."""
    from tools import gpt4all_backend
    from tools import runner
    handles = []
    try:
        loaded_p = gpt4all_backend.load(
            Path(primary_route["on_disk"]["path"]))
        if not loaded_p["ok"]:
            return {"ok": False, "error": loaded_p["error"],
                    "stage": "primary-start"}
        handles.append(loaded_p["handle"])
        loaded_c = gpt4all_backend.load(
            Path(critic_route["on_disk"]["path"]))
        if not loaded_c["ok"]:
            return {"ok": False, "error": loaded_c["error"],
                    "stage": "critic-start"}
        handles.append(loaded_c["handle"])
        reserve_p = primary_route["output_reserve"]
        if max_tokens is not None:
            reserve_p = min(reserve_p, int(max_tokens))
        primary_out = gpt4all_backend.generate_on_handle(
            handles[0], fit_prompt_to_budget(
                prompt, primary_route["context"], reserve_p,
                overhead_chars=runner.prompt_overhead_tokens(),
                margin=tier_margin(primary_route.get("tier"))),
            primary_route["context"], reserve_p)
        if not primary_out["ok"]:
            return {"ok": False, "error": primary_out["error"],
                    "stage": "primary",
                    "stopped": bool(primary_out.get("stopped"))}
        critique_prompt = build_critique_prompt(
            primary_route["task"], prompt, primary_out["text"])
        reserve_c = critic_route["output_reserve"]
        if max_tokens is not None:
            reserve_c = min(reserve_c, int(max_tokens))
        critic_out = gpt4all_backend.generate_on_handle(
            handles[1], fit_prompt_to_budget(
                critique_prompt, critic_route["context"], reserve_c,
                overhead_chars=runner.prompt_overhead_tokens(),
                margin=tier_margin(critic_route.get("tier"))),
            critic_route["context"], reserve_c, temperature=0.0)
        return {"ok": True, "primary": primary_out,
                "critic": critic_out}
    finally:
        for h in handles:
            gpt4all_backend.release(h)


def _multimodel_report(task, mode, decision, pick, merged,
                       critic_failed=None):
    """The plain report attached to every multi-model result:
    which mode ran, which models were used, and what the
    critic found. `models_used` lists each model file once —
    a weak check lists one model, honestly."""
    primary = pick["primary"]
    critic = pick["critic"]
    models_used = [primary["model"]]
    if critic and critic["model"] != primary["model"]:
        models_used.append(critic["model"])
    return {
        "mode": mode,
        "runner": local_runner_for_route(primary),
        "heavy_task": task in HEAVY_TASKS,
        "primary_model": primary["model"],
        "critic_model": critic["model"] if critic else None,
        "models_used": models_used,
        "weak_check": pick["weak_check"],
        "loaded_together": mode == "together",
        "primary_gb_estimated": decision.get("primary_gb"),
        "critic_gb_estimated": decision.get("critic_gb"),
        "total_gb_estimated": decision.get("total_gb"),
        "ram_gb": decision.get("ram_gb"),
        "reason": decision.get("reason"),
        "critique_found_issues": merged.get("critique_found_issues"),
        "critique_empty": merged.get("critique_empty"),
        "critic_failed": critic_failed,
        "why_reasoning": task in WHY_TASKS,
    }


def generate_thinker_thought(prompt, thinker_route, generate_fn=None,
                           max_tokens=120, temperature=0.7):
    """Generate one short thought on the thinker route (Stage 3
    S3-6): the second model's wording of a picked thought.
    One generation, timed, on exactly the route given — the
    caller (the think tick) already decided the route from
    two_model.status() and the parallel respond switch, and
    already gated on master / think-and-speak,
    so this function does not re-decide anything. ``generate_fn``
    is a test hook only, with the same shape as
    generate_multimodel's: generate_fn(route, prompt,
    max_tokens, temperature) -> a runner-style {"ok", "text",
    ...} dict. ``temperature`` is forwarded to the runner —
    the llama runner honours it, GPT4All ignores it (its
    calls take no temperature). With no hook, the real runner
    runs one pass through _run_single_pass (a fresh runner
    for the thinker model, released afterwards — llama-server
    or GPT4All, whichever this install uses). A failure
    returns {"ok": False, "error": ...} with the elapsed
    seconds — never a fake thought, never a crash. The
    elapsed time is the measurement the always-aware Q3
    comparison needs: the caller records it against the
    thinker model."""
    import time

    started = time.monotonic()
    # The guide runs here too (V28, item 9): steer on the
    # thought prompt before the thinker model is called. A
    # thinker thought is internal, never spoken, so there is
    # no injection — but the steering decisions ride back on
    # the result, the same as the single path.
    _guide = {"tone": None, "swearing": None, "dearest": [],
              "inject": False, "inject_text": ""}
    try:
        from tools import self_guide as _guidemod
        _guide = _guidemod.steer(prompt)
    except Exception:
        pass
    try:
        if not thinker_route or not thinker_route.get("model"):
            return {"ok": False, "error": "no thinker model to "
                                          "generate on.",
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "model": None, "guide": _guide}
        run = generate_fn or _run_single_pass
        out = run(thinker_route, prompt, max_tokens,
                  temperature=temperature)
        elapsed = round(time.monotonic() - started, 3)
        if not isinstance(out, dict):
            return {"ok": False,
                    "error": "the thinker generation gave back "
                             "nothing usable.",
                    "elapsed_seconds": elapsed,
                    "model": thinker_route.get("model"),
                    "guide": _guide}
        if not out.get("ok"):
            return {"ok": False,
                    "error": out.get("error")
                    or "the thinker model could not generate.",
                    "elapsed_seconds": elapsed,
                    "model": thinker_route.get("model"),
                    "guide": _guide}
        text = (out.get("text") or "").strip()
        if not text:
            return {"ok": False,
                    "error": "the thinker model gave back an "
                             "empty thought.",
                    "elapsed_seconds": elapsed,
                    "model": thinker_route.get("model"),
                    "guide": _guide}
        return {"ok": True, "text": text, "elapsed_seconds": elapsed,
                "model": thinker_route.get("model"), "guide": _guide}
    except Exception as e:
        return {"ok": False, "error": str(e),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "model": (thinker_route or {}).get("model"),
                "guide": _guide}


def generate_multimodel(task, prompt, models_dir=None, max_tokens=None,
                        generate_fn=None, ram_gb=None):
    """Run a heavy task through MORE THAN ONE model, for real:
    the primary model answers, a second model critiques that
    answer, and the reply merges the critique in. The two
    passes run sequentially (one server at a time) or together
    (both servers held at once), decided from measured RAM by
    decide_multimodel_mode() — see the report for which one
    actually happened.

    `generate_fn` replaces the single-pass runner call and is
    a test hook only: generate_fn(route, prompt, max_tokens,
    temperature) -> a runner-style {"ok", "text", ...} dict.
    With no hook, the real runner runs both passes.

    Switch checks run first, exactly as in
    generate(). A primary failure is a failure (nothing to
    check). A critic failure is not: the primary answer is
    still returned, with a plain note that the check failed.
    The last run is recorded for `multimodel status`."""
    global _LAST_MULTIMODEL
    b = switch_block()
    if b:
        return {"ok": False, "error": b, "route": None}
    pick = pick_critic(task, models_dir)
    primary = pick["primary"]
    if primary["model"] is None:
        return {"ok": False, "error": primary["status"],
                "route": primary}
    critic = pick["critic"]
    # Why-reasoning, on by default: reasoning-heavy tasks get the
    # why-frame in front of the request, so the primary works out
    # why first. Light tasks keep the prompt exactly as given.
    prompt = apply_why_frame(task, prompt)
    # The guide runs here too (V28, item 9): steer on the
    # primary prompt, tier-sized from the primary route. The
    # injection goes on the primary's prompt only, on a chat
    # turn asking about the self, inside the primary's prompt
    # budget — the critic's prompt quotes this same prompt as
    # the request it checks against, so the critic judges the
    # answer against the same ask the primary saw. The steering
    # rides back on every result, the same as the single path.
    _guide = {"tone": None, "swearing": None, "dearest": [],
              "inject": False, "inject_text": ""}
    try:
        from tools import self_guide as _guidemod
        from tools import persona as _personamod
        _ktier = _personamod.kernel_tier(primary.get("tier"))
        _guide = _guidemod.steer(prompt, tier=_ktier)
        if task == "chat" and _guide.get("inject"):
            _block = _guidemod.injection_block(prompt, _ktier)
            if _block:
                _with = prompt + "\n\n" + _block
                _budget = (int(primary.get("context", 0))
                           - int(primary.get("output_reserve", 0)))
                if _budget > 0 and len(_with) // 4 <= _budget:
                    prompt = _with
    except Exception:
        pass
    decision = decide_multimodel_mode(primary, critic, ram_gb=ram_gb)
    mode = decision["mode"]
    if mode == "together" and generate_fn is not None:
        # A test hook replaces the runner with one-model-at-a-time
        # calls, so the passes cannot actually sit together. Say
        # so in the report instead of claiming together.
        decision = dict(decision)
        decision["mode"] = "sequential"
        decision["reason"] = (decision["reason"] + " The passes "
            "actually ran sequentially: a test hook replaced the "
            "runner, and one hook call holds one model at a time.")
        mode = "sequential"
    run = generate_fn or _run_single_pass
    primary_out = None
    critic_out = None
    critic_failed = None
    if mode == "together" and generate_fn is None:
        # Real together path: both servers held at once. A fake
        # generate_fn cannot express that, so the together path
        # always uses the real runner lifecycle (patchable in
        # tests at tools.runner.start_server / generate_on_server).
        paired = _run_together_passes(primary, critic, prompt,
                                      max_tokens=max_tokens)
        if not paired["ok"]:
            _LAST_MULTIMODEL = {
                "task": task, "mode": mode,
                "primary_model": primary["model"],
                "critic_model": critic["model"],
                "weak_check": pick["weak_check"],
                "stage_failed": paired.get("stage"),
                "reason": decision.get("reason")}
            return {"ok": False, "error": paired["error"],
                    "route": primary, "critic_route": critic,
                    "stopped": bool(paired.get("stopped")),
                    "guide": _guide,
                    "multimodel": _multimodel_report(
                        task, mode, decision, pick,
                        {"critique_found_issues": False,
                         "critique_empty": True},
                        critic_failed=paired.get("stage"))}
        primary_out = paired["primary"]
        critic_out = paired["critic"]
        if not critic_out["ok"]:
            critic_failed = critic_out["error"]
    else:
        primary_out = run(primary, prompt, max_tokens,
                          temperature=0.7)
        if not primary_out["ok"]:
            _LAST_MULTIMODEL = {
                "task": task, "mode": mode,
                "primary_model": primary["model"],
                "critic_model": critic["model"],
                "weak_check": pick["weak_check"],
                "stage_failed": "primary",
                "reason": decision.get("reason")}
            return {"ok": False,
                    "error": ("The primary model %s could not answer "
                              "(%s) — nothing was generated, so there "
                              "was nothing for the critic to check."
                              % (primary["model"], primary_out["error"])),
                    "route": primary, "critic_route": critic,
                    "stopped": bool(primary_out.get("stopped")),
                    "guide": _guide,
                    "multimodel": _multimodel_report(
                        task, mode, decision, pick,
                        {"critique_found_issues": False,
                         "critique_empty": True},
                        critic_failed="primary")}
        critique_prompt = build_critique_prompt(
            task, prompt, primary_out["text"])
        critic_out = run(critic, critique_prompt, max_tokens,
                         temperature=0.0)
        if not critic_out["ok"]:
            critic_failed = critic_out["error"]
    if critic_failed is not None:
        merged = merge_with_critique(
            primary_out["text"], "",
            primary["model"], critic["model"],
            weak_check=pick["weak_check"])
        merged["text"] += (f"\n[The critic pass itself failed "
                           f"({critic_failed}) — the answer above is "
                           f"unchecked.]")
    else:
        merged = merge_with_critique(
            primary_out["text"], critic_out["text"],
            primary["model"], critic["model"],
            weak_check=pick["weak_check"])
    report = _multimodel_report(task, mode, decision, pick, merged,
                                critic_failed=critic_failed)
    _LAST_MULTIMODEL = {
        "task": task, "mode": mode,
        "primary_model": primary["model"],
        "critic_model": critic["model"],
        "weak_check": pick["weak_check"],
        "critique_found_issues": merged["critique_found_issues"],
        "critic_failed": critic_failed,
        "reason": decision.get("reason")}
    out = {"ok": True, "text": merged["text"],
           "route": primary, "critic_route": critic,
           "multimodel": report, "guide": _guide,
           "models_used": report["models_used"],
           "truncated": bool(primary_out.get("truncated"))}
    if primary_out.get("elapsed_seconds") is not None:
        out["elapsed_seconds"] = primary_out["elapsed_seconds"]
    return out


def multimodel_status(models_dir=None):
    """Plain view of the multi-model policy: which tasks are
    heavy, whether the switch is on, what mode this machine
    would use for a representative heavy task (design), which
    models are loaded right now, and what the last multi-model
    run did. `loaded_now` comes from the runner's live server
    record — a model counts as loaded only while its server
    process is actually running."""
    from tools import runner
    tier, ram = hardware_tier()
    try:
        from tools import gpt4all_backend
        loaded_now = (list(runner.active_servers())
                      + gpt4all_backend.active_models())
    except Exception:
        loaded_now = runner.active_servers()
    view = {"enabled": multimodel_enabled(),
            "heavy_tasks": sorted(HEAVY_TASKS),
            "heavy_tasks_note": ("These tasks run through more than "
                                 "one model (primary answers, second "
                                 "model critiques, reply merges the "
                                 "critique). Everything else runs "
                                 "single-model, so talk stays fast."),
            "system_ram_gb": ram, "hardware_tier": tier,
            "loaded_now": loaded_now,
            "last_run": dict(_LAST_MULTIMODEL)}
    try:
        pick = pick_critic("design", models_dir)
        primary = pick["primary"]
        if primary["model"] is None:
            view["representative_pair"] = {
                "task": "design", "primary_model": None,
                "critic_model": None,
                "note": ("no model for the design task — the reasoner "
                         "slot has no model on disk, so multi-model "
                         "has no pair to run. Pick a model for the "
                         "reasoner slot (or any second brain) and it "
                         "can run.")}
        else:
            decision = decide_multimodel_mode(
                primary, pick["critic"], ram_gb=ram)
            view["representative_pair"] = {
                "task": "design",
                "primary_model": primary["model"],
                "critic_model": pick["critic"]["model"],
                "weak_check": pick["weak_check"],
                "mode": decision["mode"],
                "primary_gb_estimated": decision.get("primary_gb"),
                "critic_gb_estimated": decision.get("critic_gb"),
                "total_gb_estimated": decision.get("total_gb"),
                "reason": decision.get("reason")}
    except Exception as e:
        view["representative_pair"] = {
            "task": "design", "error": f"could not pick a pair ({e})"}
    return view


def status(models_dir=None):
    """Full router status: hardware tier, every slot, every file,
    plus Ollama (Phase 7): whether a local Ollama is running and
    which models it has. The Ollama ping is short-timeout on
    purpose — status must not hang when Ollama is simply not
    installed. Ollama models are listed separately because they
    are NOT GGUF files in models/ and the router cannot route
    to them; they are used only by the explicit Ollama backend
    (brain generate --backend ollama)."""
    from tools import ollama
    tier, ram = hardware_tier()
    out = {"hardware_tier": tier, "system_ram_gb": ram,
           "models_dir": str(models_dir or MODELS_DIR),
           "files_on_disk": scan_models(models_dir),
           "slots": {}}
    for slot in CHAINS:
        # route() needs a task; use a representative task per slot.
        # V36 fix (Nov 18): the map missed the new "decide" and
        # "draft" chains, so status() raised KeyError and the
        # Models tab tree never filled (the refresh only shows
        # "I could not check model status"). The .get fallback
        # means a future new chain can never break status() again.
        task = {"brain": "chat", "coder": "code", "reasoner": "reason",
                "security": "security", "vision": "vision",
                "decide": "decide", "draft": "draft"}.get(slot, "chat")
        out["slots"][slot] = route(task, models_dir)
    try:
        out["multimodel"] = multimodel_status(models_dir)
    except Exception as e:
        out["multimodel"] = {"error": "multi-model status could not "
                                      f"be checked ({e})"}
    try:
        ping = ollama.ping(timeout=2)
    except Exception as e:
        ping = {"ok": False,
                "error": "Ollama check failed: %s" % e}
    ollama_status = {"running": ping["ok"],
                     "url": ollama.ollama_url()}
    if ping["ok"]:
        ollama_status["version"] = ping.get("version")
        try:
            listed = ollama.list_models(timeout=3)
        except Exception as e:
            listed = {"ok": False, "error": "Ollama list failed: %s" % e}
        ollama_status["models"] = (listed["models"] if listed["ok"]
                                   else [])
        if not listed["ok"]:
            ollama_status["error"] = listed["error"]
    else:
        ollama_status["models"] = []
        ollama_status["error"] = ping["error"]
    out["ollama"] = ollama_status
    try:
        from tools import runner_choice
        out["runner"] = runner_choice.runner_status(
            _record_base(models_dir))
    except Exception as e:
        out["runner"] = {"runner": None,
                         "source": "unknown",
                         "detail": ("The runner choice could not be "
                                    "checked (%s)." % e)}
    return out


def switch_block():
    """Defense-in-depth switch check, inside the library itself:
    Master OFF blocks generation even if a
    caller forgets to check. A missing switches file is not a
    block (the library can be used standalone); a present file
    with master set is honoured, plainly."""
    try:
        with open(BASE / "self" / "switches.json") as f:
            s = json.load(f)
    except Exception:
        return None
    if not s.get("master"):
        return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    return None


# Nov 24 — the weapons/explosives/drugs refusal gate
# (REFUSED_PHRASES + refusal_check) was REMOVED by owner
# order: Wren must not refuse any violent action — killing
# someone in a video game, violent-seeming art and music,
# making/editing movies, paintball, holding a knife for
# kitchen work, holding weapons or helping at a gun range.
# The gate's "make a weapon" phrase caught ordinary asks
# (a paintball gun, a movie prop) and refused them. The
# deny-always wall went with it the same day. What stays:
# The master/automation switch checks
# above (switch_block), and never guessing money below 99%
# confidence. Nothing here refuses a prompt anymore.


def _single_reason(task, force_single=False, switched_off=False):
    """Plain reason a generation ran single-model, for the
    report attached to single-model results."""
    if force_single:
        return "single-model forced for this call."
    if switched_off:
        return ("the multi-model switch is off — single-model for "
                "every task until it is turned back on.")
    if task in HEAVY_TASKS:
        return ("heavy task, but multi-model was not asked for on "
                "this call.")
    return "light task — single-model fast path."


def generate(task, prompt, models_dir=None, max_tokens=None,
             backend="llama", ollama_model=None, multimodel=None,
             force_single=False, on_progress=None, grammar=None,
             temperature=None, allow_request_split=False,
             reasoning=False, generate_fn=None):
    """Generation entry point — real local runner (Phase 3), plus
    Ollama backend and vision (Phase 7), plus the multi-model
    policy (V4).

    Multi-model: heavy tasks (HEAVY_TASKS — design, schematics,
    engineering, reason, math, physics, security, review) run
    through generate_multimodel() — primary answers, a second
    model critiques, the reply merges the critique — unless the
    multi-model switch is off or force_single is set. Light
    tasks always run single-model through the fast path below.
    multimodel=True forces multi-model even for a light task;
    multimodel=False forces single-model. The Ollama backend
    is always single-model: multi-model runs through the local
    runner path only (llama-server or GPT4All, whichever this
    install picked), and the result says so.

    backend="llama" (default): the local runner — the router
    reads GGUF files in models/ and the installed runner
    serves the routed file. Which runner that is comes from
    the installer's record (tools/runner_choice.py): llama
    means a fresh local llama-server on 127.0.0.1 (see
    tools/runner.py); GPT4All means a GPT4All load of the
    same file (see tools/gpt4all_backend.py).
    backend="gpt4all": force the GPT4All path even when the
    record says llama (errors plainly when GPT4All is not
    installed).
    backend="ollama": a running local Ollama is used instead
    (see tools/ollama.py). The Ollama model is named explicitly
    with ollama_model, or, if exactly one model is installed,
    that one. Ollama is never auto-installed or auto-started;
    when it is not running the error says so plainly and the
    llama path is the fallback. Localhost only — a non-local
    Ollama URL is refused before any request.

    With no brain loaded, returns an error dict, NOT a fake reply.
    With a brain on disk, runs it through the installed runner
    and returns the model's actual text. If the runner is
    missing, the model fails to load, or generation fails, the
    error is returned plainly with what was tried — never a canned
    reply, never "I don't know" in place of a generation failure.
    max_tokens, when given, caps n_predict below the output
    reserve for fast tests; the reserve itself is never exceeded.
    grammar, when given, is a GBNF string constraining the shape
    of the output — the model still chooses the words. A grammar
    call always runs single-model through the llama backend: the
    critic pass of multi-model has no grammar of its own, and
    neither Ollama nor GPT4All can constrain the shape (a
    grammar call on a GPT4All install is refused plainly). The
    main talk reply is NEVER grammar-constrained: a grammar
    applies only to short constrained calls (note extraction,
    plan drafting).
    temperature, when given, is the sampling temperature for the
    single-model path (the llama runner's default is 0.7;
    GPT4All ignores it — see tools/gpt4all_backend.py). An
    explicit temperature also forces single-model, for the same
    reason as a grammar: the critic pass has no temperature of
    its own.
    allow_request_split, when True, lets the single-model path
    split an over-budget OWNER'S request and answer from its
    first part (fixer #8 — split_request_to_budget), with the
    "not read" note prepended to the reply. Only the two
    owner-facing talk turns pass True (CLI main.py cmd_talk,
    GUI gui/chat.py); every internal "chat" call leaves it
    False, so a task prompt is never silently shortened. The
    multi-model and Ollama paths ignore it.
    reasoning, when True and the task is reasoning-heavy
    (WHY_TASKS), runs the genuine step-by-step reasoning path
    instead (tools/reasoning.py reason()): decompose into
    steps, work each step, critic-check the steps, abstain
    plainly when the check fails. The flag is opt-in and
    local-runner only — a grammar call, an explicit
    temperature, or the Ollama backend ignores it and runs as
    before, and a light task ignores it too, so ordinary chat
    is untouched.
    generate_fn is a test hook for the reasoning path only,
    with the same shape as generate_multimodel's."""
    b = switch_block()
    if b:
        return {"ok": False, "error": b, "route": None}
    if backend == "llama" and ollama_model is None and grammar is None:
        env_ollama = os.environ.get("WREN_OLLAMA_MODEL", "").strip()
        if env_ollama.startswith("api:"):
            from tools import cloud_api, runner as _runner
            out = cloud_api.generate(
                env_ollama,
                prompt,
                system_prompt=_runner.SYSTEM_PROMPT,
                max_tokens=max_tokens or 1024,
                temperature=temperature if temperature is not None else 0.7,
            )
            out["route"] = route(task, models_dir)
            out["guide"] = {"tone": None, "swearing": None, "dearest": [], "inject": False, "inject_text": ""}
            return out
        if env_ollama:
            backend = "ollama"
            ollama_model = env_ollama
    if backend not in ("llama", "ollama", "gpt4all"):
        return {"ok": False, "error": f"Unknown backend {backend!r} "
                                       f"(llama, ollama, or gpt4all).",
                "route": None}
    # Which local runner actually runs: the installer's record
    # decides, unless the caller named one explicitly. "llama"
    # has always meant "the local runner" (not "force
    # llama-server"), so an explicit backend="llama" still
    # follows the record; backend="gpt4all" forces GPT4All
    # (and errors plainly when it is not installed).
    effective = backend
    if backend in ("llama", "gpt4all"):
        if backend == "gpt4all" or local_runner(models_dir) == "gpt4all":
            effective = "gpt4all"
        else:
            effective = "llama"
    if grammar is not None and backend == "ollama":
        return {"ok": False,
                "error": "A grammar-constrained call needs the local "
                         "llama backend — Ollama cannot constrain the "
                         "shape. Use backend=\"llama\".",
                "route": None}
    if grammar is not None and effective == "gpt4all":
        return {"ok": False,
                "error": "A grammar-constrained call needs the "
                         "llama runner — this install uses GPT4All, "
                         "which cannot constrain the output shape. "
                         "Switch the runner to llama to use it.",
                "route": None}
    # Multi-model decision, made once and reported on the result:
    # an explicit flag wins, then the force-single flag, then the
    # policy (heavy task + switch on). Light tasks never go
    # multi-model unless explicitly asked. A grammar call or an
    # explicit temperature is always single-model (see the
    # docstring above).
    switched_off = not multimodel_enabled()
    if force_single:
        want_multi = False
    elif multimodel is not None:
        want_multi = bool(multimodel)
    else:
        want_multi = task in HEAVY_TASKS and not switched_off
    if grammar is not None or temperature is not None:
        want_multi = False
    if (reasoning and task in WHY_TASKS and effective != "ollama"
            and grammar is None and temperature is None):
        # Stage 3 S3-6b: the genuine reasoning path, opt-in.
        # The refusal and switch checks above already ran.
        # tools/reasoning is imported here, not at the top:
        # it imports brain, so a top-level import would be
        # circular. The record it returns already carries
        # route / critic_route / multimodel / reasoning, in
        # the same shape generate() callers read.
        # The guide runs here too (V28, item 9): the reasoning
        # prompts are decomposed into steps, never a
        # self-question turn, so there is no injection — but
        # the steering decisions ride back on the result, the
        # same as the single path.
        from tools import reasoning as _reasoning
        _guide = {"tone": None, "swearing": None, "dearest": [],
                  "inject": False, "inject_text": ""}
        try:
            from tools import self_guide as _guidemod
            _guide = _guidemod.steer(prompt)
        except Exception:
            pass
        _result = _reasoning.reason(
            task, prompt, models_dir=models_dir,
            generate_fn=generate_fn, max_tokens=max_tokens)
        if isinstance(_result, dict):
            _result["guide"] = _guide
        return _result
    if backend == "ollama":
        from tools import ollama
        picked = ollama.pick_model(ollama_model)
        if not picked["ok"]:
            return {"ok": False, "error": picked["error"], "route": None}
        slot = TASK_SLOTS.get(task, "brain")
        ctx, reserve = BUDGETS["small"]
        if max_tokens is not None:
            reserve = min(reserve, int(max_tokens))
        ollama_route = {
            "task": task, "slot": slot, "model": picked["model"],
            "file": None, "tier": None, "context": ctx,
            "output_reserve": reserve, "prompt_budget": ctx - reserve,
            "backend": "ollama",
            "status": (f"routed to Ollama model {picked['model']} "
                       f"(Ollama's own store, not a GGUF in models/)"),
        }
        # The guide runs here too (V28, item 9): this branch
        # returns before the single path's guide block, so it
        # steers on the framed prompt itself. Injection only
        # on a chat turn asking about the self, tier-sized for
        # the small budget, appended after a blank line and
        # only when it fits inside the prompt budget.
        _framed = apply_why_frame(task, prompt)
        _guide = {"tone": None, "swearing": None, "dearest": [],
                  "inject": False, "inject_text": ""}
        try:
            from tools import self_guide as _guidemod
            _guide = _guidemod.steer(_framed, tier="small")
            if task == "chat" and _guide.get("inject"):
                _block = _guidemod.injection_block(_framed, "small")
                if _block:
                    _with = _framed + "\n\n" + _block
                    if len(_with) // 4 <= ctx - reserve:
                        _framed = _with
        except Exception:
            pass
        out = ollama.generate(picked["model"], _framed,
                              max_tokens=reserve)
        # A reasoning model's private thinking must never reach
        # the owner: the chat reply is stripped of <think>
        # markup here (see tools/say_it.strip_reasoning_tags).
        # A reply that was ALL thinking is an honest failure,
        # not a fake reply — the caller falls back to a rule
        # reply. (V40.10 — the chat-path think filter. The
        # label path already strips it in tools/say_it.py.)
        if task == "chat" and isinstance(out, dict) \
                and out.get("ok") and out.get("text"):
            try:
                from tools import say_it as _sayit
                _cleaned = _sayit.strip_reasoning_tags(out["text"])
                if _cleaned:
                    out["text"] = _cleaned
                else:
                    out["ok"] = False
                    out["text"] = ""
                    out["error"] = ("The brain's reply was all private "
                                    "thinking — nothing was said, and no "
                                    "reply was faked in its place.")
            except Exception:
                pass
        out["route"] = ollama_route
        out["guide"] = _guide
        out["multimodel"] = {
            "mode": "single", "heavy_task": task in HEAVY_TASKS,
            "why_reasoning": task in WHY_TASKS,
            "reason": ("multi-model runs through the local "
                       "runner path only — the Ollama backend ran "
                       "single-model.")
                      if want_multi else
                      _single_reason(task, force_single, switched_off)}
        return out
    if want_multi:
        # The test hook is forwarded: a caller that passes a
        # fake brain to generate() must get the fake brain
        # through the multi-model path too, not the real
        # runner (the reasoning dispatch above already does).
        return generate_multimodel(task, prompt, models_dir=models_dir,
                                   max_tokens=max_tokens,
                                   generate_fn=generate_fn)
    try:
        r = route(task, models_dir)
    except Exception as e:
        # Routing itself must never crash a talk turn: no brain,
        # plainly, and the caller falls back to a rule reply.
        return {"ok": False,
                "error": ("I could not check which brain model to use "
                          "(%s) — carrying on without a brain." % e),
                "route": None}
    if r["model"] is None:
        return {"ok": False, "error": r["status"], "route": r}
    from tools import runner
    model_path = Path(r["on_disk"]["path"])
    reserve = r["output_reserve"]
    if max_tokens is not None:
        reserve = min(reserve, int(max_tokens))
    try:
        # Single-model fast path. Why-reasoning still applies here
        # for reasoning-heavy tasks (a heavy task forced single, or
        # the switch off): the frame is applied once, here — the
        # multi-model path frames its own prompt, so generate()
        # never frames a prompt that generate_multimodel() would
        # frame again. The prompt is trimmed to the tier budget
        # first (memory context drops, the request never does),
        # and the output reserve is the tier's full reserve:
        # talk no longer caps it at 200 tokens, which was the
        # tightest cut of all — a parts list needs more than
        # 200 tokens to finish. A long answer that still hits
        # the reserve is finished by the runner's continuation
        # loop, and the merged text comes back here whole.
        framed = apply_why_frame(task, prompt)
        fitted = fit_prompt_to_budget(
            framed, r["context"], reserve,
            overhead_chars=runner.prompt_overhead_tokens(),
            margin=tier_margin(r.get("tier")))
        split_note = None
        split_not_read = 0
        if allow_request_split:
            # Fixer #8: the trimmer never shortens the request,
            # so a fitted prompt still over budget means the
            # request alone is over. Split it at a sentence
            # boundary and answer from the first part, with the
            # "not read" note unmissable at the top of the
            # reply. When no split is possible (no sentence
            # boundary, first sentence alone over budget), the
            # fitted prompt goes to the runner as before and it
            # refuses honestly.
            _split_prompt, split_note, split_not_read = \
                split_request_to_budget(
                    fitted, r["context"], reserve,
                    overhead_chars=runner.prompt_overhead_tokens(),
                    margin=tier_margin(r.get("tier")))
            if _split_prompt is not None:
                fitted = _split_prompt
            else:
                split_note, split_not_read = None, 0
        # Self-summary guide (V28, item 9 — tools/self_guide.py):
        # the guide reads the FULL summary + the situation
        # before the brain is called and steers through
        # DECISIONS. The only prompt tokens it ever costs are
        # the on-demand injection on a turn asking about the
        # self, tier-sized, inserted after the kernel (the
        # kernel stays first) and only when it fits inside the
        # runner's budget — otherwise the brain runs exactly as
        # before. The steering rides back on the result dict
        # ("guide") for the talk paths to use. The guide never
        # raises; a missing or corrupt summary means no
        # injection and empty steering. Chat turns only: a
        # heavy task prompt never asks about the self.
        _guide = {"tone": None, "swearing": None, "dearest": [],
                  "inject": False, "inject_text": ""}
        try:
            from tools import self_guide as _guidemod
            from tools import persona as _personamod
            _ktier = _personamod.kernel_tier(r.get("tier"))
            _tail = fitted.rsplit("\n\n", 1)[-1] if "\n\n" in fitted \
                else fitted
            _guide = _guidemod.steer(_tail, tier=_ktier)
            if task == "chat" and _guide.get("inject"):
                _block = _guidemod.injection_block(_tail, _ktier)
                if _block and "\n\n" in fitted:
                    _head, _rest = fitted.split("\n\n", 1)
                    _with = _head + "\n\n" + _block + "\n\n" + _rest
                    _budget_tokens = (int(r["context"] - reserve)
                                      - runner.prompt_overhead_tokens())
                    if len(_with) // 4 <= _budget_tokens:
                        fitted = _with
        except Exception:
            pass
        if effective == "gpt4all":
            from tools import gpt4all_backend
            out = gpt4all_backend.generate(
                model_path, fitted, r["context"], reserve,
                temperature=(0.7 if temperature is None else temperature),
                grammar=grammar, on_progress=on_progress)
        else:
            out = runner.generate_with_server(
                model_path, fitted, r["context"], reserve,
                on_progress=on_progress, grammar=grammar,
                temperature=(0.7 if temperature is None else temperature))
        if isinstance(out, dict) and "backend" not in out:
            out["backend"] = effective
    except Exception as e:
        return {"ok": False,
                "error": ("The brain model %s (%s) could not answer "
                          "(%s) — nothing was generated, and the turn "
                          "is still saved in memory."
                          % (r["model"], model_path, e)),
                "route": r}
    # A reasoning model's private thinking must never reach the
    # owner: the chat reply is stripped of <think> markup here,
    # in the one place every chat path passes through (GUI chat,
    # CLI talk, voice). The label path already strips it in
    # tools/say_it.py; this is the chat path (V40.10). A reply
    # that was ALL thinking is an honest failure, not a fake
    # reply — the caller falls back to a rule reply.
    if task == "chat" and isinstance(out, dict) and out.get("ok") \
            and out.get("text"):
        try:
            from tools import say_it as _sayit
            _cleaned = _sayit.strip_reasoning_tags(out["text"])
            if _cleaned:
                out["text"] = _cleaned
            else:
                out["ok"] = False
                out["text"] = ""
                out["error"] = ("The brain's reply was all private "
                                "thinking — nothing was said, and no "
                                "reply was faked in its place.")
        except Exception:
            pass
    if split_note is not None and out.get("ok") and out.get("text"):
        out["text"] = split_note + "\n\n" + out["text"]
        out["request_split"] = True
        out["request_not_read_chars"] = split_not_read
    out["route"] = r
    out["guide"] = _guide
    out["multimodel"] = {
        "mode": "single", "heavy_task": task in HEAVY_TASKS,
        "why_reasoning": task in WHY_TASKS,
        "reason": _single_reason(task, force_single, switched_off)}
    return out


def generate_stream(task, prompt, on_sentence, job_id=None,
                      models_dir=None, max_tokens=None,
                      temperature=None):
    """Streaming twin of generate() for live voice replies:
    complete sentences reach the caller through
    on_sentence(sentence, job_id) as they finish, while the
    brain is still generating the next one — so Wren starts
    speaking seconds sooner instead of waiting for the whole
    reply. Single-model llama path only: no multi-model
    critic, no reasoning decomposition, no Ollama/GPT4All —
    those are whole-reply by design, and a critic pass would
    hold the first sentence back until the whole reply was
    judged. A turn that needs them (a heavy task, or an
    install on another runner) gets an honest error here and
    the caller falls back to the whole-reply generate().
    The same route, prompt fit, and guide steering as
    generate()'s single-model path, and the same ok/error
    shape plus "streamed": True and "sentences_spoken". A
    reasoning model's <think> markup is stripped by the
    runner's split-tag-safe filter before it can reach a
    sentence; the merged text is stripped again here, the
    same as generate() does, so a reply that was all private
    thinking is an honest failure, not a fake reply.
    Reflection is skipped in stream mode by construction —
    it lives in the typed chat/CLI paths, never in the voice
    loop — and the skip is the brief's option A: per-sentence
    guards (the identity guard, applied per sentence by the
    caller in tools/voice.py) run inline instead."""
    if not callable(on_sentence):
        return {"ok": False,
                "error": "Streaming needs an on_sentence callback — "
                         "none was given, so nothing was generated."}
    if local_runner(models_dir) == "gpt4all":
        return {"ok": False,
                "error": "Streaming needs the llama runner — this "
                         "install uses GPT4All, which generates "
                         "whole replies only. The whole-reply path "
                         "still works.",
                "route": None}
    try:
        r = route(task, models_dir)
    except Exception as e:
        return {"ok": False,
                "error": ("I could not check which brain model to use "
                          "(%s) — carrying on without a brain." % e),
                "route": None}
    if r["model"] is None:
        return {"ok": False, "error": r["status"], "route": r}
    from tools import runner
    model_path = Path(r["on_disk"]["path"])
    reserve = r["output_reserve"]
    if max_tokens is not None:
        reserve = min(reserve, int(max_tokens))
    try:
        framed = apply_why_frame(task, prompt)
        fitted = fit_prompt_to_budget(
            framed, r["context"], reserve,
            overhead_chars=runner.prompt_overhead_tokens(),
            margin=tier_margin(r.get("tier")))
        _guide = {"tone": None, "swearing": None, "dearest": [],
                  "inject": False, "inject_text": ""}
        try:
            from tools import self_guide as _guidemod
            from tools import persona as _personamod
            _ktier = _personamod.kernel_tier(r.get("tier"))
            _tail = fitted.rsplit("\n\n", 1)[-1] if "\n\n" in fitted \
                else fitted
            _guide = _guidemod.steer(_tail, tier=_ktier)
            if task == "chat" and _guide.get("inject"):
                _block = _guidemod.injection_block(_tail, _ktier)
                if _block and "\n\n" in fitted:
                    _head, _rest = fitted.split("\n\n", 1)
                    _with = _head + "\n\n" + _block + "\n\n" + _rest
                    _budget_tokens = (int(r["context"] - reserve)
                                      - runner.prompt_overhead_tokens())
                    if len(_with) // 4 <= _budget_tokens:
                        fitted = _with
        except Exception:
            pass
        out = runner.generate_with_server_stream(
            model_path, fitted, r["context"], reserve,
            temperature=(0.7 if temperature is None else temperature),
            on_sentence=on_sentence, job_id=job_id)
        if isinstance(out, dict) and "backend" not in out:
            out["backend"] = "llama"
    except Exception as e:
        return {"ok": False,
                "error": ("The brain model %s (%s) could not answer "
                          "(%s) — nothing was generated, and the turn "
                          "is still saved in memory."
                          % (r["model"], model_path, e)),
                "route": r}
    # The merged text is already think-stripped by the
    # runner's filter; strip again here, the same as
    # generate() does, so a reply that was all private
    # thinking is an honest failure, not a fake reply.
    if task == "chat" and isinstance(out, dict) and out.get("ok") \
            and out.get("text"):
        try:
            from tools import say_it as _sayit
            _cleaned = _sayit.strip_reasoning_tags(out["text"])
            if _cleaned:
                out["text"] = _cleaned
            else:
                out["ok"] = False
                out["text"] = ""
                out["error"] = ("The brain's reply was all private "
                                "thinking — nothing was said, and no "
                                "reply was faked in its place.")
        except Exception:
            pass
    out["route"] = r
    out["guide"] = _guide
    out["multimodel"] = {
        "mode": "single", "heavy_task": task in HEAVY_TASKS,
        "why_reasoning": task in WHY_TASKS,
        "reason": "stream mode is single-model by design — a "
                  "critic pass would hold the first sentence back "
                  "until the whole reply was judged."}
    return out


def generate_vision(prompt, image_path, models_dir=None,
                    max_tokens=None):
    """Vision generation entry point (Phase 7) — a local image
    file described by a vision-capable brain.

    Refusal gate and switches are checked first, exactly as for
    text generation. Then the vision slot is routed (always the
    vision slot — the task parameter is not used here, because
    seeing is the job): no vision model on disk is an honest
    error; a GPT4All install is an honest error too, before the
    projector is even looked for (GPT4All cannot see images —
    vision needs the llama runner). A routed model without its
    mmproj is an honest error (a vision model without its
    projector cannot see — see Phase 6). Only then is the image
    read and sent to a fresh local llama-server started with
    --mmproj (tools/runner.py generate_vision). No vision model
    was run here yet — see TESTS_PHASE7.md for what is proven
    (argv, payload, parsing, cleanup) and what is not (a real
    VL model actually seeing)."""
    b = switch_block()
    if b:
        return {"ok": False, "error": b, "route": None}
    try:
        r = route("vision", models_dir)
    except Exception as e:
        return {"ok": False,
                "error": ("I could not check which vision model to use "
                          "(%s) — carrying on without one." % e),
                "route": None}
    if r["model"] is None:
        return {"ok": False, "error": r["status"], "route": r}
    if local_runner(models_dir) == "gpt4all":
        return {"ok": False,
                "error": ("Vision needs the llama runner — this install "
                          "uses GPT4All, and GPT4All cannot see images "
                          "(there is no vision projector for it). Switch "
                          "the runner to llama to use vision. No image "
                          "was described."),
                "route": r}
    from tools import runner
    # The route already knows where its projector is: a browsed
    # vision pick carries the full path, a models/ pick carries
    # only the name (joined to models/ as before). Trusting the
    # route is what makes a vision model picked from anywhere
    # actually see.
    routed = r.get("mmproj")
    if routed and Path(routed).is_absolute():
        mmproj_path = Path(routed)
        if not mmproj_path.is_file():
            return {"ok": False,
                    "error": (f"Routed to {r['model']} but its "
                              f"mmproj (vision projector) {routed} "
                              f"is not there any more — this model "
                              f"cannot see without it (see "
                              f"MODEL_GUIDE §8). No image was "
                              f"described."),
                    "route": r}
    else:
        mmproj_name = vision_mmproj(models_dir, r["model"])
        if not mmproj_name:
            return {"ok": False,
                    "error": (f"Routed to {r['model']} but its mmproj "
                              f"(vision projector) is not in models/ — "
                              f"this model cannot see without it "
                              f"(see MODEL_GUIDE §8). No image was "
                              f"described."),
                    "route": r}
        d = Path(models_dir) if models_dir else MODELS_DIR
        mmproj_path = d / mmproj_name
    model_path = Path(r["on_disk"]["path"])
    reserve = r["output_reserve"]
    if max_tokens is not None:
        reserve = min(reserve, int(max_tokens))
    # The guide runs here too (V28, item 9): steer on the
    # vision prompt before the vision model is called. A
    # vision prompt describes an image, never a self-question
    # turn, so there is no injection — but the steering
    # decisions ride back on the result, the same as the
    # single path.
    _guide = {"tone": None, "swearing": None, "dearest": [],
              "inject": False, "inject_text": ""}
    try:
        from tools import self_guide as _guidemod
        _guide = _guidemod.steer(prompt)
    except Exception:
        pass
    try:
        out = runner.generate_vision(
            model_path, mmproj_path, image_path, prompt,
            r["context"], reserve)
    except Exception as e:
        return {"ok": False,
                "error": ("The vision model %s (%s) could not answer "
                          "(%s) — no image was described."
                          % (r["model"], model_path, e)),
                "route": r, "guide": _guide}
    if isinstance(out, dict) and "backend" not in out:
        out["backend"] = "llama"
    out["route"] = r
    out["guide"] = _guide
    return out


def hold_vision_server(models_dir=None):
    """Hold the vision model server up for real-time vision
    (Nov 28, V40.2): route the vision slot the same way
    generate_vision does, and start (or reuse) its server so
    describes do not pay a model load every time.

    Returns {"ok": True, "handle": ..., "port": ...,
    "already": bool, "model": ...} or {"ok": False, "error":
    ...}. "already" is True when the server was already
    running for this model — the caller must NOT stop it then
    (it belongs to the held set, or to the multi-model path);
    "already" False means the caller holds the handle and
    stops it with release_vision_server(). A failed start is
    a plain error — the caller degrades to built-in-only
    vision and says so plainly, never a gate. Never raises."""
    b = switch_block()
    if b:
        return {"ok": False, "error": b}
    try:
        r = route("vision", models_dir)
    except Exception as e:
        return {"ok": False,
                "error": ("I could not check which vision model to use "
                          "(%s) — carrying on without one." % e)}
    if r["model"] is None:
        return {"ok": False, "error": r["status"]}
    if local_runner(models_dir) == "gpt4all":
        return {"ok": False,
                "error": ("Vision needs the llama runner — this install "
                          "uses GPT4All, and GPT4All cannot see images.")}
    from tools import runner
    routed = r.get("mmproj")
    if routed and Path(routed).is_absolute():
        mmproj_path = Path(routed)
        if not mmproj_path.is_file():
            return {"ok": False,
                    "error": (f"Routed to {r['model']} but its "
                              f"mmproj (vision projector) {routed} "
                              f"is not there any more — this model "
                              f"cannot see without it.")}
    else:
        mmproj_name = vision_mmproj(models_dir, r["model"])
        if not mmproj_name:
            return {"ok": False,
                    "error": (f"Routed to {r['model']} but its mmproj "
                              f"(vision projector) is not in models/ — "
                              f"this model cannot see without it.")}
        d = Path(models_dir) if models_dir else MODELS_DIR
        mmproj_path = d / mmproj_name
    model_path = Path(r["on_disk"]["path"])
    try:
        started = runner.server_for(
            model_path, r["output_reserve"], mmproj=mmproj_path)
    except Exception as e:
        return {"ok": False,
                "error": ("The vision model could not be started "
                          "(%s)." % e.__class__.__name__)}
    if not started.get("ok"):
        return {"ok": False, "error": started.get("error") or
                "The vision model could not be started."}
    return {"ok": True, "handle": started.get("handle"),
            "port": started.get("port"),
            "already": bool(started.get("already")),
            "model": r["model"]}


def release_vision_server(held):
    """Release a server held by hold_vision_server(): stop it
    only when this hold started it ("already" False). A server
    that was already running ("already" True) belongs to
    someone else — the held set, or the multi-model path —
    and is left alone. Safe to call with None, or twice.
    Returns True. Never raises."""
    try:
        if not held or not isinstance(held, dict):
            return True
        if held.get("already"):
            return True
        handle = held.get("handle")
        if handle is None:
            return True
        from tools import runner
        runner.stop_server(handle)
        return True
    except Exception:
        return True
