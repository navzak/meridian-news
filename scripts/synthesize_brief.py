#!/usr/bin/env python3
"""Optional Gemini API editorial synthesis for Meridian's top ranked stories.

- Reads GEMINI_API_KEY from environment (never hardcoded).
- Synthesizes ONLY the top high-signal stories (default: 20) in small batches
  for fast, low-cost execution on Gemini 2.5 Flash.
- Produces strictly news-grounded:
    * 60–90 word essence (dek)
    * 5Ws (whoWhat, whenWhere, howWhy — empty if unsupported by sources)
    * Geopolitical vantage-point analysis (only when >= 2 distinct outlets exist)
    * Why it matters & impact (whyItMatters, 2–3 points, watchNext)
- Caches results in data/synthesis_cache.json keyed by story id + source signature.
- Zero third-party Python dependencies (stdlib only).
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE_PATH = ROOT / "data" / "synthesis_cache.json"
PREFERRED_MODEL = os.environ.get("GEMINI_MODEL", "").strip()
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


def _resolve_models(api_key: str) -> list[str]:
    if PREFERRED_MODEL:
        return [PREFERRED_MODEL, "gemini-3.5-flash-lite", "gemini-flash-latest"]
    try:
        req = urllib.request.Request(MODELS_URL, headers={"x-goog-api-key": api_key})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        available = [
            m["name"].split("/", 1)[-1]
            for m in (data.get("models") or [])
            if "generateContent" in (m.get("supportedGenerationMethods") or [])
            and "gemini" in m.get("name", "").lower()
        ]
        skip = ("tts", "image", "audio", "live", "embedding", "imagen", "veo", "aqa", "learnlm")
        flash = [m for m in available if "flash" in m and not any(s in m for s in skip)]
        print(f"[synthesize_brief] available flash models: {flash[:10]}", flush=True)
        ordered = []
        for pref in (
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-flash-latest",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-3-flash-preview",
        ):
            if pref in flash and pref not in ordered:
                ordered.append(pref)
        for m in sorted(flash, reverse=True):
            if m not in ordered and "2.5-flash" not in m:
                ordered.append(m)
        if ordered:
            return ordered
        if available:
            return available[:3]
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")[:300]
        print(f"[synthesize_brief] ListModels HTTP {exc.code}: {body}", flush=True)
    except Exception as exc:
        print(f"[synthesize_brief] ListModels failed: {exc}", flush=True)
    return ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-flash-latest"]


def _load_cache() -> dict:
    if not CACHE_PATH.exists():
        return {}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Trim cache to 250 most recent entries
    if len(cache) > 250:
        keys = list(cache.keys())[-250:]
        cache = {k: cache[k] for k in keys}
    CACHE_PATH.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def _signature(story: dict) -> str:
    angles = (story.get("perspectives") or {}).get("angles") or []
    blob = json.dumps(
        {
            "t": story.get("title", ""),
            "d": story.get("dek", ""),
            "a": [(x.get("source"), x.get("title")) for x in angles],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _call_gemini(api_key: str, model_name: str, batch: list[dict]) -> list[dict]:
    compact_inputs = []
    for s in batch:
        angles = (s.get("perspectives") or {}).get("angles") or []
        compact_inputs.append(
            {
                "id": s["id"],
                "topic": s.get("topic", ""),
                "primary_source": s.get("source", ""),
                "headline": s.get("title", ""),
                "snippet": s.get("dek", ""),
                "published": s.get("updatedSince", ""),
                "other_sources": [
                    {
                        "source": a.get("source", ""),
                        "vantage": a.get("region", "") or a.get("stance", ""),
                        "headline": a.get("title", ""),
                        "snippet": a.get("summary", ""),
                    }
                    for a in angles[1:]
                ],
            }
        )

    prompt = (
        "You are an executive news editor writing crisp, sober, deeply analytical briefs "
        "for an informed reader in India interested in geopolitics, defence, Indian policy, "
        "global economy, heavy industry (semiconductor, pharma, data centres, steel, nuclear, "
        "oil & gas, power), aviation/aerospace, markets, and tech.\n\n"
        "STRICT RULES:\n"
        "1. Rely ONLY on facts present in the input headlines/snippets. Never fabricate figures, quotes, or events.\n"
        "2. Write strictly about the NEWS — NEVER mention RSS, feeds, apps, Meridian, or 'check the source'.\n"
        "3. If a detail (e.g., how/why or impact) is not reasonably grounded in the facts, return an empty string.\n"
        "4. For 'perspectives_analysis': ONLY populate when 'other_sources' is non-empty. Explain HOW and WHY "
        "the framing differs across geographical vantage points & national/economic interests, and note key convergence/divergence.\n"
        "5. Keep 'essence' sharp and readable: 55–85 words summarizing the core story without repeating the headline verbatim.\n"
        "6. Return ONLY a JSON array matching the exact input 'id's, with keys:\n"
        "   id, essence, who_what, when_where, how_why, details_extra (array of 0-2 short factual paragraphs), "
        "perspectives_analysis, why_it_matters, impact_points (array of 0-3 {area, detail}), watch_next.\n\n"
        "INPUT STORIES:\n"
        + json.dumps(compact_inputs, ensure_ascii=False)
    )

    body = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.25,
                "responseMimeType": "application/json",
            },
        }
    ).encode("utf-8")

    api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    candidates = data.get("candidates") or []
    if not candidates:
        return []
    text = (candidates[0].get("content", {}).get("parts") or [{}])[0].get("text", "")
    parsed = json.loads(text)
    return parsed if isinstance(parsed, list) else []


def _apply_synthesis(story: dict, syn: dict) -> None:
    essence = (syn.get("essence") or "").strip()
    if essence:
        story["dek"] = essence
        story["bullets"] = [essence]

    who_what = (syn.get("who_what") or "").strip()
    when_where = (syn.get("when_where") or "").strip()
    how_why = (syn.get("how_why") or "").strip()
    extra = [str(p).strip() for p in (syn.get("details_extra") or []) if str(p).strip()]
    existing_when = (story.get("details") or {}).get("whenWhere", "")

    details_obj = {}
    if who_what:
        details_obj["whoWhat"] = who_what
    if when_where or existing_when:
        details_obj["whenWhere"] = when_where or existing_when
    if how_why:
        details_obj["howWhy"] = how_why
    paras = []
    if essence:
        paras.append(essence)
    for pg in extra:
        if pg not in paras:
            paras.append(pg)
    if paras:
        details_obj["paragraphs"] = paras
    if details_obj:
        story["details"] = details_obj

    p_analysis = (syn.get("perspectives_analysis") or "").strip()
    if story.get("perspectives") and len(story["perspectives"].get("angles") or []) >= 2:
        if p_analysis:
            story["perspectives"]["analysis"] = p_analysis

    why = (syn.get("why_it_matters") or "").strip()
    pts = [
        {"area": str(pt.get("area", "")).strip(), "detail": str(pt.get("detail", "")).strip()}
        for pt in (syn.get("impact_points") or [])
        if isinstance(pt, dict) and str(pt.get("detail", "")).strip()
    ]
    watch = (syn.get("watch_next") or "").strip()
    if why or pts or watch:
        story["impact"] = {
            "whyItMatters": why,
            "points": pts[:3],
            "watchNext": watch,
        }
        story["whyItMatters"] = why

    story["aiSynthesized"] = True


def synthesize_stories(articles: list[dict], max_stories: int = 20) -> int:
    """Enrich top-ranked stories in-place using Gemini API if GEMINI_API_KEY is configured."""
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        return 0

    cache = _load_cache()
    targets = articles[:max_stories]
    to_call: list[dict] = []
    applied = 0

    for s in targets:
        sig = _signature(s)
        cached = cache.get(sig)
        if cached:
            _apply_synthesis(s, cached)
            applied += 1
        else:
            s["_syn_sig"] = sig
            to_call.append(s)

    models = _resolve_models(api_key)
    print(f"[synthesize_brief] model order: {models[:3]}", flush=True)

    # Batch 4 stories per Gemini call with retry + fallback model on 503/429
    for i in range(0, len(to_call), 4):
        batch = to_call[i : i + 4]
        results = None
        last_err = ""
        for attempt, m_name in enumerate([models[0], models[0], *(models[1:3])]):
            try:
                results = _call_gemini(api_key, m_name, batch)
                if results:
                    break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="ignore")[:220]
                last_err = f"HTTP {exc.code} ({m_name}): {body}"
                if exc.code in (429, 500, 502, 503, 504):
                    time.sleep(2.5 * (attempt + 1))
                    continue
                break
            except Exception as exc:
                last_err = f"{m_name}: {exc}"
                time.sleep(2.0)
                continue
        if results:
            by_id = {str(r.get("id")): r for r in results if isinstance(r, dict)}
            for s in batch:
                sig = s.pop("_syn_sig", "")
                syn = by_id.get(str(s["id"]))
                if syn:
                    _apply_synthesis(s, syn)
                    if sig:
                        cache[sig] = syn
                    applied += 1
        else:
            print(f"[synthesize_brief] batch failed after retries: {last_err}", flush=True)
            for s in batch:
                s.pop("_syn_sig", None)

    _save_cache(cache)
    print(f"[synthesize_brief] synthesized {applied}/{len(targets)} top stories ({models[0]})", flush=True)
    return applied
