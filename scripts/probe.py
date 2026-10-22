#!/usr/bin/env python3
"""Checks every model in models.json and writes the results back.

For each provider whose API key is set (see its "keyEnv"), this
  1. lists the models the key can see,
  2. sends a one-word chat to each listed candidate and records ok / busy / fail,
  3. sets "recommended" to the first candidate that answered (the list order is the preference),
  4. puts listed models that match "discover" but are not candidates yet into "discovered",
     so an agent can decide whether to add them.
Providers without a key are left exactly as they were.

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
GEMINI_UNWANTED = ("image", "tts", "live", "audio", "embedding", "robotics", "computer", "native")
MAX_DISCOVERED = 30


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
    o = request(f"{p['baseUrl']}/models", {"Authorization": f"Bearer {key}"})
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


def discover(name, p, listed):
    known = {m["id"] for m in p["models"]}
    found = [m for m in listed if m not in known and any(d in m for d in p.get("discover", []))]
    if p["format"] == "gemini":
        found = [m for m in found if not any(u in m for u in GEMINI_UNWANTED)]
    return sorted(found)[:MAX_DISCOVERED]


def run_provider(name, p, now):
    key = os.environ.get(p["keyEnv"], "").strip()
    if not key:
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

    ok = [m["id"] for m in p["models"] if m["status"] == "ok"]
    if ok:
        p["recommended"] = ok[0]
    p["discovered"] = discover(name, p, listed)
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
    if any("skipped" not in line for line in lines):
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
