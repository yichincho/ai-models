#!/usr/bin/env python3
"""Checks every model in models.json and writes the results back.

For each provider whose API key is set (see its "keyEnv"), this
  1. lists the models the key can see,
  2. sends a one-word chat to each listed candidate and records ok / busy / fail,
  3. sets "recommended" to the first candidate that answered (the list order is the preference),
  4. puts listed models that match "discover" but are not candidates yet into "discovered",
     so an agent can decide whether to add them.
Providers without a key are left exactly as they were, except those with "publicCheck": true
(NVIDIA): their model list is public, and a chat sent without a key answers 401 for a live model
but 410 (end of life) or 404 for a retired one. That marks retired models "fail" and leaves live
ones "unknown" (still selectable in the apps), without spending any key.
With "freeCatalogUrl" (NVIDIA's public NGC catalog of "Free Endpoint" models, no key needed), every
candidate also gets "free": true/false; a live model that is no longer free is marked "fail", and
"discovered" lists only new free chat models.

Only the standard library is used, so it runs anywhere Python 3.9+ runs.

    python3 scripts/probe.py [path/to/models.json]
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

TIMEOUT_SEC = 45
# NVIDIA's free tier allows about 40 requests a minute; stay well below that.
PAUSE_SEC = 2.0
RETRY_CODES = {429, 500, 502, 503, 504}
GEMINI_UNWANTED = ("image", "tts", "live", "audio", "embedding", "robotics", "computer", "native", "transcribe", "decision", "translate")
MAX_DISCOVERED = 30
NOT_CHAT = ("embed", "rerank", "safety", "guard", "parse", "pii", "translate", "cosmos", "vision", "-vl-",
            "speaker", "pose", "proteina", "detector", "studiovoice", "bnr", "kumo", "ising", "decider")


class ApiError(Exception):
    def __init__(self, message, code=0):
        super().__init__(message)
        self.code = code


def request(url, headers, body=None, timeout=TIMEOUT_SEC):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={**headers, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        try:
            o = json.loads(text)
            err = o.get("error")
            text = (err.get("message") if isinstance(err, dict) else err) or o.get("detail") or text
        except (ValueError, AttributeError):
            pass
        raise ApiError(f"HTTP {e.code}: {str(text)[:160]}", e.code)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ApiError(f"no answer: {getattr(e, 'reason', e)}"[:160])


def list_models(p, key):
    if p["format"] == "gemini":
        o = request(f"{p['baseUrl']}/v1beta/models?pageSize=1000", {"x-goog-api-key": key})
        return [m["name"].removeprefix("models/") for m in o.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]
    o = request(f"{p['baseUrl']}/models", {"Authorization": f"Bearer {key}"} if key else {})
    return sorted(m["id"] for m in o.get("data", []) if m.get("id"))


def chat(p, key, model):
    """One tiny chat. Any HTTP 200 counts: thinking models may spend the few tokens and say nothing."""
    if p["format"] == "gemini":
        request(f"{p['baseUrl']}/v1beta/models/{model}:generateContent", {"x-goog-api-key": key},
                {"contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}]})
    else:
        request(f"{p['baseUrl']}/chat/completions", {"Authorization": f"Bearer {key}"},
                {"model": model, "max_tokens": 16, "temperature": 0,
                 "messages": [{"role": "user", "content": "Reply with OK."}]})


def probe(p, key, model):
    """Returns (status, reason, latencyMs). A rate limit or overload is "busy", not "fail"."""
    for attempt in range(2):
        start = time.monotonic()
        try:
            chat(p, key, model)
            return "ok", "", int((time.monotonic() - start) * 1000)
        except ApiError as e:
            temporary = e.code in RETRY_CODES or e.code == 0
            if temporary and attempt == 0:
                time.sleep(5)
                continue
            return ("busy" if temporary else "fail"), str(e), None
    return "fail", "unreachable", None


def slug(model_id):
    """NGC names "glm-5-3-flash" / "kimi-k3_1-pro" for API ids "z-ai/glm-5.3-flash" / "moonshotai/kimi-k3.1-pro"."""
    return model_id.rsplit("/", 1)[-1].lower().replace(".", "-").replace("_", "-")


def free_catalog(p):
    """Slugs of models NVIDIA marks "Free Endpoint" in its public catalog, or None if it could not be read."""
    url = p.get("freeCatalogUrl")
    if not url:
        return None
    try:
        o = request(url, {})
    except ApiError as e:
        print(f"free catalog unavailable: {e}")
        return None
    found = set()

    def walk(x):
        if isinstance(x, dict):
            if x.get("resourceId") and x.get("name"):
                labels = json.dumps(x.get("labels", ""))
                if "Free Endpoint" in labels or "nim_type_preview" in labels:
                    found.add(slug(x["name"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(o)
    return found or None


def mark_free(p, free):
    """Records "free" per model; a live model that left the free list cannot be used with a free key."""
    if free is None:
        return
    for m in p["models"]:
        m["free"] = slug(m["id"]) in free
        if not m["free"] and m.get("status") != "fail":
            m.update(status="fail", reason="已不是 NVIDIA 免費端點（Free Endpoint）")


def discover(name, p, listed, free=None):
    known = {m["id"] for m in p["models"]}
    found = [m for m in listed if m not in known and any(d in m for d in p.get("discover", []))]
    if free is not None:
        found = [m for m in listed if m not in known and slug(m) in free and not any(b in m for b in NOT_CHAT)]
    if p["format"] == "gemini":
        found = [m for m in found if not any(u in m for u in GEMINI_UNWANTED)]
    return sorted(found)[:MAX_DISCOVERED]


def keyless_status(p, model, listed):
    """(status, reason) from a chat without a key: 401/403 means the model is still served."""
    try:
        request(f"{p['baseUrl']}/chat/completions", {},
                {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "OK"}]})
        return "unknown", "未用金鑰檢查：模型仍在線上"
    except ApiError as e:
        if e.code in (401, 403):
            if model in listed:
                return "unknown", "未用金鑰檢查：模型仍在線上（需設定金鑰才能實測）"
            return "fail", "不在 NVIDIA 模型清單中，型號可能拼錯"
        if e.code in (404, 410):
            return "fail", str(e)
        return None, str(e)


def run_keyless(name, p, now):
    try:
        listed = list_models(p, "")
    except ApiError as e:
        p["lastRun"] = {"at": now, "result": f"keyless: could not list models: {e}"}
        return f"{name}: keyless check could not list models ({e})"
    for m in p["models"]:
        status, reason = keyless_status(p, m["id"], listed)
        if status:
            m.update(status=status, reason=reason, listed=m["id"] in listed, checkedAt=now)
        time.sleep(PAUSE_SEC)
    free = free_catalog(p)
    mark_free(p, free)
    alive = [m["id"] for m in p["models"] if m.get("status") != "fail" and m.get("listed")]
    if alive and not any(m.get("status") == "ok" for m in p["models"]):
        p["recommended"] = alive[0]
    p["discovered"] = discover(name, p, listed, free)
    gone = sum(m.get("status") == "fail" for m in p["models"])
    p["lastRun"] = {"at": now, "result": f"keyless: {len(alive)} live, {gone} retired or wrong"}
    return f"{name}: keyless check, {len(alive)} live, {gone} retired or wrong, recommended {p['recommended']}"


def run_provider(name, p, now):
    key = os.environ.get(p["keyEnv"], "").strip()
    if not key:
        if p.get("publicCheck"):
            return run_keyless(name, p, now)
        return f"{name}: skipped, {p['keyEnv']} is not set"
    try:
        listed = list_models(p, key)
    except ApiError as e:
        p["lastRun"] = {"at": now, "result": f"could not list models: {e}"}
        return f"{name}: could not list models ({e})"

    for m in p["models"]:
        status, reason, latency = probe(p, key, m["id"])
        m.update(status=status, reason=reason, latencyMs=latency, listed=m["id"] in listed, checkedAt=now)
        time.sleep(PAUSE_SEC)

    free = free_catalog(p)
    mark_free(p, free)
    ok = [m["id"] for m in p["models"] if m["status"] == "ok"]
    if ok:
        p["recommended"] = ok[0]
    p["discovered"] = discover(name, p, listed, free)
    p["lastRun"] = {"at": now, "result": f"{len(ok)}/{len(p['models'])} ok"}
    return f"{name}: {len(ok)}/{len(p['models'])} ok, recommended {p['recommended']}"


def summary_table(catalog):
    icon = {"ok": "✅", "busy": "⏳", "fail": "❌"}
    rows = ["| Provider | Model | Status | ms | Reason |", "| --- | --- | --- | --- | --- |"]
    for name, p in catalog["providers"].items():
        for m in p["models"]:
            mark = icon.get(m.get("status"), "·")
            star = " ⭐" if m["id"] == p.get("recommended") else ""
            rows.append(f"| {name} | `{m['id']}`{star} | {mark} {m.get('status', '')} | "
                        f"{m.get('latencyMs') or ''} | {(m.get('reason') or '').replace('|', '/')[:80]} |")
        if p.get("discovered"):
            rows.append(f"| {name} | new, not yet candidates: {', '.join(f'`{d}`' for d in p['discovered'])} | | | |")
    return "\n".join(rows)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "models.json")
    with open(path, encoding="utf-8") as f:
        catalog = json.load(f)
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [run_provider(name, p, now) for name, p in catalog["providers"].items()]
    if any("skipped" not in line and "could not" not in line for line in lines):
        catalog["updatedAt"] = now[:10]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write("\n")

    report = "\n".join(lines) + "\n\n" + summary_table(catalog)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Model check\n\n" + report + "\n")


if __name__ == "__main__":
    main()
