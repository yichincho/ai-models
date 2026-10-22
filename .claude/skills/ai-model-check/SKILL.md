---
name: ai-model-check
description: Check which Gemini / NVIDIA / DeepSeek models still work and update the shared list in yichincho/ai-models (models.json), then point projects at it. Use when the user says 檢查模型, 更新型號, 有新模型, 型號不能用, check models, or when an app's AI calls start failing with 404/410 "model not found". Also use when adding AI calls to a new project, to reuse the shared client instead of writing a new one.
---

# AI model check

`yichincho/ai-models` holds one list of models (`models.json`) that every project reads, a probe script that
tests each model with a real one-word chat, and a reusable Kotlin client. Keys never go in the repo: they are
GitHub Actions secrets `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `DEEPSEEK_API_KEY`.

If you are working in another project, attach and clone `yichincho/ai-models` first.

## A. Re-check models (the usual request)

1. **Research candidates.** Search the web for the current popular / free models of each provider
   (NVIDIA: build.nvidia.com "Free Endpoint"; Gemini: ai.google.dev changelog; DeepSeek: api-docs.deepseek.com).
   NVIDIA's free list changes almost weekly; sources disagree, so the probe is the judge, not the web page.
2. **Edit `models.json`.** For each provider, the `models` array is the preference order (best first). Add new
   candidates with `"status": "unknown"`, move good ones up, and remove entries that have been `fail` for two
   checks in a row. Also look at `discovered` from the last run: models the key can see that match `discover`
   but are not candidates yet. Keep each list to about 10.
   Model ids must be exact API ids (e.g. `z-ai/glm-5.3-flash`, `gemini-3.7-flash`).
3. **Validate and test locally:** `python3 -m unittest discover tests` (no network needed).
4. **Push to main**, then run the probe on GitHub (this container usually cannot reach the providers):
   `gh workflow run probe.yml --repo yichincho/ai-models`, wait for it, then `git pull`.
   The run's summary page has a table; the workflow commits the results to `models.json` itself.
5. **Read the results** in `models.json`: `status` is `ok`, `busy` (rate limited / overloaded, probably fine),
   `fail` (with `reason`), or `unknown` (no key for that provider: say which secret is missing).
   `recommended` is the first `ok` model in list order.
6. **Report** to the user as a short table: provider, model, status, reason. Then update projects that hard-code
   models (step C) if their defaults are now `fail`.

## B. Add AI calls to a project

- **Kotlin / Android:** copy `kotlin/src/main/kotlin/ai/models/AiCatalog.kt` and `AiClient.kt` into the project
  (keep the package or rename it). Needs okhttp 4.x and kotlinx-coroutines; Android already has `org.json`.
  Also copy `models.json` as a bundled asset/resource for offline fallback.
  ```kotlin
  val catalog = Catalog.load(File(filesDir, "models.json"), bundled = assets.open("models.json").reader().readText())
  val spec = catalog["NVIDIA"]!!
  val client = AiClient(spec, key)
  val reply = client.chat(model = settings.model ?: spec.recommended, system = "...", user = "...", json = true)
  val picker = spec.choices()            // working models first, failed ones hidden
  val fixed = suggestModel(spec, client.listModels(), current)  // when the saved model disappeared
  ```
  Call from `Dispatchers.IO`; wrap in `retrying { }` for 429/503.
- **Other languages:** port `AiClient.kt` faithfully. Keep these behaviors, they are why it works well:
  - Gemini: `POST {base}/v1beta/models/{model}:generateContent`, header `x-goog-api-key`, drop parts with
    `"thought": true`, JSON via `generationConfig.responseMimeType = application/json`.
  - OpenAI format (NVIDIA, DeepSeek): `POST {base}/chat/completions`, `Authorization: Bearer`,
    `response_format: json_object` only for DeepSeek's own API.
  - Strip `<think>…</think>` before parsing; then take the text between the first `{` and last `}`.
  - Errors become one readable line: HTTP code + hint (401/403 key or model wrong, 404/410 model retired,
    429 too fast / quota) + the provider's `error.message` or `detail`.
  - A per-call timeout, and retries only for 429/500/502/503.
  - Read the model list from `Catalog.DEFAULT_URL` with a cached copy and a bundled fallback; never crash
    because the list could not be downloaded.

## C. Keep a project in sync

A project that loads the catalog at runtime needs nothing: the next app start sees the new list.
A project with hard-coded defaults: change its default model to the provider's new `recommended`, update any
preset list, run that project's tests and build.
