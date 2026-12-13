"""Lightweight multi-provider Cloud API adapter (stdlib only, zero extra deps).

Auto-detects provider from API key prefix, stores keys locally in self/api_keys.json
with 0600 permissions (gitignored), and routes chat calls for api:<provider>:<model>.
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
KEYS_PATH = BASE / "self" / "api_keys.json"

# --- Rate-limit pacing -------------------------------------------------
# Free-tier Gemini allows ~15 requests/min per model. Wren's agent loop
# (chat + autonomy planner + executor summaries) can burst past that and
# then every call fails at once. Pace call starts per model spec and
# remember a cooldown after any 429 so all callers in this process wait
# quietly instead of hammering. Tests may set MIN_INTERVAL_S to 0.
try:
    MIN_INTERVAL_S = float(os.environ.get("WREN_CLOUD_MIN_INTERVAL", "4.0"))
except ValueError:
    MIN_INTERVAL_S = 4.0
MAX_RETRIES = 2  # retries after the first attempt, on 429 only
RATE_LIMIT_USER_MESSAGE = (
    "Chwilowo przekroczyłam limit zapytań do modelu (za dużo naraz). "
    "Odczekam chwilę i spróbuję jeszcze raz — jeśli to się powtórzy, "
    "po prostu napisz to samo za kilkanaście sekund."
)
_PACE_LOCK = threading.Lock()
_last_call_at: dict[str, float] = {}
_cooldown_until: dict[str, float] = {}


def _now() -> float:
    mono = getattr(time, "monotonic", None)
    return mono() if mono is not None else time.time()


def _pace(spec: str) -> None:
    """Reserve the next allowed start slot for this spec and wait for it."""
    with _PACE_LOCK:
        now = _now()
        wait = 0.0
        until = max(_cooldown_until.get(spec, 0.0), _cooldown_until.get("*", 0.0))
        if until > now:
            wait = max(wait, until - now)
        last = _last_call_at.get(spec)
        if last is not None and MIN_INTERVAL_S > 0:
            wait = max(wait, last + MIN_INTERVAL_S - now)
        _last_call_at[spec] = now + wait
    if wait > 0:
        time.sleep(wait)


def _retry_delay(err: str, attempt: int) -> float:
    m = re.search(r"retry in ([0-9]+(?:\.[0-9]+)?)s", err or "")
    if m:
        return min(float(m.group(1)) + 1.0, 65.0)
    return min(15.0 * (2 ** attempt), 60.0)


def is_rate_limit_text(text: str) -> bool:
    t = (text or "").lower()
    return "429" in t or "rate limit" in t or "quota exceeded" in t


def note_rate_limit(text: str, spec: str = "*") -> float:
    """Record a cooldown from a provider/executor 429 text; returns seconds set."""
    delay = _retry_delay(text or "", 0)
    with _PACE_LOCK:
        _cooldown_until[spec] = _now() + delay
        if spec != "*":
            _cooldown_until["*"] = max(_cooldown_until.get("*", 0.0), _now() + delay)
    return delay


def cooldown_remaining(spec: str | None = None) -> float:
    """Seconds until calls may resume (0 when clear)."""
    with _PACE_LOCK:
        now = _now()
        if spec is None:
            vals = list(_cooldown_until.values())
        else:
            vals = [_cooldown_until.get(spec, 0.0), _cooldown_until.get("*", 0.0)]
    return max(0.0, max(vals) - now) if vals else 0.0

PROVIDERS = {
    "gemini": {
        "label": "Google Gemini",
        "default_model": "gemini-3.6-flash",
        "models": ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"],
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "default_model": "claude-sonnet-4-20250514",
        "models": ["claude-sonnet-4-20250514", "claude-3-5-haiku-latest"],
    },
    "openrouter": {
        "label": "OpenRouter",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "default_model": "openai/gpt-4o-mini",
        "models": ["openai/gpt-4o-mini", "google/gemini-2.5-flash"],
    },
    "groq": {
        "label": "Groq",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "default_model": "llama-3.3-70b-versatile",
        "models": ["llama-3.3-70b-versatile"],
    },
    "xai": {
        "label": "xAI Grok",
        "url": "https://api.x.ai/v1/chat/completions",
        "default_model": "grok-3-mini",
        "models": ["grok-3-mini"],
    },
    "openai": {
        "label": "OpenAI",
        "url": "https://api.openai.com/v1/chat/completions",
        "default_model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4.1-mini"],
    },
}


def clean_key(api_key: str) -> str:
    k = (api_key or "").strip().strip('"').strip("'")
    if "=" in k and k.split("=", 1)[0].strip().isupper():
        k = k.split("=", 1)[1].strip().strip('"').strip("'")
    if k.lower().startswith("bearer "):
        k = k[7:].strip()
    return k


def detect_provider(api_key: str) -> str | None:
    k = clean_key(api_key)
    if k.startswith("AIza") or k.startswith("AQ."):
        return "gemini"
    if k.startswith("sk-ant-"):
        return "anthropic"
    if k.startswith("sk-or-"):
        return "openrouter"
    if k.startswith("gsk_"):
        return "groq"
    if k.startswith("xai-"):
        return "xai"
    if k.startswith("sk-"):
        return "openai"
    return None


def _load_keys() -> dict:
    try:
        if KEYS_PATH.exists():
            data = json.loads(KEYS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_keys(data: dict) -> None:
    KEYS_PATH.parent.mkdir(parents=True, exist_ok=True)
    KEYS_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(KEYS_PATH, 0o600)
    except Exception:
        pass


def mask_key(k: str) -> str:
    k = (k or "").strip()
    if len(k) <= 8:
        return "••••"
    return k[:6] + "••••" + k[-4:]


def add_key(api_key: str) -> dict:
    cleaned = clean_key(api_key)
    prov = detect_provider(cleaned)
    if not prov:
        return {"ok": False, "error": "Unrecognized API key prefix (expected AIza..., sk-ant-..., sk-or-..., gsk_..., xai-..., or sk-...)."}
    data = _load_keys()
    data[prov] = cleaned
    _save_keys(data)
    info = PROVIDERS[prov]
    return {"ok": True, "provider": prov, "label": info["label"], "default_model": f"api:{prov}:{info['default_model']}"}


def remove_key(provider: str) -> dict:
    data = _load_keys()
    data.pop(str(provider), None)
    _save_keys(data)
    return {"ok": True, "provider": provider}


def list_configured() -> list[dict]:
    data = _load_keys()
    out = []
    for prov, key in data.items():
        if prov in PROVIDERS and key:
            info = PROVIDERS[prov]
            out.append({
                "provider": prov,
                "label": info["label"],
                "masked": mask_key(key),
                "models": [f"api:{prov}:{m}" for m in info["models"]],
            })
    return out


def _generate_once(spec: str, user_text: str, system_prompt: str = "", max_tokens: int = 1024, temperature: float = 0.7) -> dict:
    """Call cloud API for spec 'api:<provider>:<model>'."""
    parts = (spec or "").split(":", 2)
    if len(parts) != 3 or parts[0] != "api":
        return {"ok": False, "error": f"Invalid cloud model spec: {spec}"}
    _, prov, model = parts
    key = _load_keys().get(prov, "").strip()
    if not key:
        return {"ok": False, "error": f"No API key configured for {prov}."}

    try:
        if prov == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            body = {
                "contents": [{"role": "user", "parts": [{"text": user_text}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": int(max_tokens)},
            }
            if system_prompt:
                body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
            req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            cands = data.get("candidates") or []
            parts_out = (cands[0].get("content") or {}).get("parts") or [] if cands else []
            text = "".join(p.get("text", "") for p in parts_out if isinstance(p, dict)).strip()
            if not text:
                return {"ok": False, "error": "Gemini returned empty content."}
            return {"ok": True, "text": text, "backend": "cloud_api", "model": spec}

        if prov == "anthropic":
            url = "https://api.anthropic.com/v1/messages"
            body = {
                "model": model,
                "max_tokens": int(max_tokens),
                "temperature": temperature,
                "messages": [{"role": "user", "content": user_text}],
            }
            if system_prompt:
                body["system"] = system_prompt
            headers = {
                "Content-Type": "application/json",
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
            }
            req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            blocks = data.get("content") or []
            text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
            if not text:
                return {"ok": False, "error": "Anthropic returned empty content."}
            return {"ok": True, "text": text, "backend": "cloud_api", "model": spec}

        # OpenAI-compatible (openai, openrouter, groq, xai)
        info = PROVIDERS.get(prov)
        if not info or "url" not in info:
            return {"ok": False, "error": f"Unsupported provider: {prov}"}
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": user_text})
        body = {"model": model, "messages": msgs, "temperature": temperature, "max_tokens": int(max_tokens)}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        req = urllib.request.Request(info["url"], data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        text = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
        if not text:
            return {"ok": False, "error": f"{info['label']} returned empty content."}
        return {"ok": True, "text": text, "backend": "cloud_api", "model": spec}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return {"ok": False, "error": f"{prov} API HTTP {e.code}: {detail}"}
    except Exception as exc:
        return {"ok": False, "error": f"{prov} API error: {exc}"}


def generate(spec: str, user_text: str, system_prompt: str = "", max_tokens: int = 1024, temperature: float = 0.7) -> dict:
    """generate() with pacing and retries on provider rate limits (HTTP 429).

    Call starts are paced per model (MIN_INTERVAL_S) so bursts stay under
    the free-tier ~15/min limit. On a 429 the provider-suggested delay
    (capped at 65s) is waited out and the call retried up to MAX_RETRIES
    times; a cooldown is recorded so every other caller in this process
    waits too. If still limited, the technical error is kept under
    "error" for logs and a plain Polish "user_message" is attached for
    display — raw provider dumps never reach the owner as the reply."""
    result: dict = {}
    for attempt in range(MAX_RETRIES + 1):
        _pace(spec)
        result = _generate_once(spec, user_text, system_prompt=system_prompt,
                                max_tokens=max_tokens, temperature=temperature)
        if result.get("ok"):
            return result
        err = str(result.get("error") or "")
        if not is_rate_limit_text(err):
            return result
        delay = _retry_delay(err, attempt)
        with _PACE_LOCK:
            _cooldown_until[spec] = _now() + delay
            _cooldown_until["*"] = max(_cooldown_until.get("*", 0.0), _now() + delay)
        if attempt >= MAX_RETRIES:
            result = dict(result)
            result["error_kind"] = "rate_limit"
            result["user_message"] = RATE_LIMIT_USER_MESSAGE
            return result
        time.sleep(delay)
    return result
