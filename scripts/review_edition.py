#!/usr/bin/env python3
"""Independent AI Editor-in-Chief review for Meridian's next N editions (default: 5).

- Runs right after qa_edition.py inside GitHub Actions.
- Reads data/latest.json + data/qa_report.json and asks Gemini to critique the edition
  candidly against Naveen's vision & past feedback.
- Saves reports/review-<edition_id>.md, appends to GITHUB_STEP_SUMMARY, and tracks count
  in data/review_counter.json (stops automatically once count >= max_reviews).
- Zero third-party Python dependencies (stdlib only).
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import qa_edition  # noqa: E402
import synthesize_brief  # noqa: E402

LATEST_PATH = ROOT / "data" / "latest.json"
COUNTER_PATH = ROOT / "data" / "review_counter.json"
REPORTS_DIR = ROOT / "reports"
MAX_REVIEWS = 5


def _load_counter() -> dict:
    if not COUNTER_PATH.exists():
        return {"completed": 0, "max_reviews": MAX_REVIEWS, "reviewed_editions": []}
    try:
        return json.loads(COUNTER_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"completed": 0, "max_reviews": MAX_REVIEWS, "reviewed_editions": []}


def _call_review(api_key: str, model_name: str, qa: dict, edition: dict) -> str:
    top = [a for a in (edition.get("articles") or []) if a.get("tier") == "top"][:24]
    compact = [
        {
            "rank": i,
            "topic": a.get("topic"),
            "source": a.get("source"),
            "title": a.get("title"),
            "ai": bool(a.get("aiSynthesized")),
            "dek_words": len((a.get("dek") or "").split()),
            "has_5w": bool((a.get("details") or {}).get("whoWhat")),
            "has_investment_lens": bool(a.get("investmentLens")),
            "image": a.get("image"),
            "segments": a.get("segments") or [],
            "alts": [
                {"source": x.get("source"), "title": x.get("title")}
                for x in (((a.get("perspectives") or {}).get("angles") or [])[1:])
            ],
            "analysis": ((a.get("perspectives") or {}).get("analysis") or "")[:220],
        }
        for i, a in enumerate(top, 1)
    ]

    prompt = (
        "You are Meridian's independent Editor-in-Chief & QA Reviewer. Be candid, specific, and evidence-driven.\n"
        "Audit this edition strictly against the reader's vision:\n"
        "1. Crisp, clutter-free Top 24 across ALL 8 pillars: India (Parliament debates, policy, Defence & Mil-Aviation), "
        "International (diplomacy, geo-strategy, trade), Economy (RBI, inflation, GDP, global consultant white papers), "
        "Industrial (semiconductor, pharma, data centre, steel, nuclear, oil & gas, power), Aviation & Travel "
        "(Boeing, Airbus, Embraer, COMAC, airlines, Indian rail), Markets (India & global + Investment Lens), Tech & Auto, Sci·Film·Sport.\n"
        "2. Zero repetition/duplicate storylines or unrelated alternate perspective matches.\n"
        "3. Strictly about the news (zero Meridian boilerplate, zero hallucinated years like 2023, zero factual mashups).\n"
        "4. Accurate classification & matching Meridian Studio visual.\n"
        "5. Delivery ready before 6:45 AM / 9:00 PM IST with high synthesis coverage (24/24 target).\n\n"
        "Write concise Markdown (< 600 words) with sections:\n"
        "### Executive Grade (X.X / 10)\n"
        "### Pillar Snapshot\n"
        "### Issues Found (Critical / Moderate / Polish — cite exact #ranks)\n"
        "### 3 Proactive Ideas Extending Reader Intent\n\n"
        f"QA TELEMETRY:\n{json.dumps(qa, ensure_ascii=False)}\n\n"
        f"TOP 24 STORIES:\n{json.dumps(compact, ensure_ascii=False)}"
    )

    body = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.25},
        }
    ).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    return ((candidates[0].get("content") or {}).get("parts") or [{}])[0].get("text", "").strip()


def run_review() -> None:
    qa = qa_edition.run_qa(save=True)
    edition = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    ed_id = str(edition.get("edition_id") or "unknown")

    counter = _load_counter()
    completed = int(counter.get("completed") or 0)
    max_r = int(counter.get("max_reviews") or MAX_REVIEWS)
    reviewed = list(counter.get("reviewed_editions") or [])

    if ed_id in reviewed:
        print(f"[review_edition] edition {ed_id} already reviewed — skipping duplicate.", flush=True)
        return
    if completed >= max_r:
        print(f"[review_edition] completed {completed}/{max_r} scheduled reviews — skipping AI review.", flush=True)
        return

    review_num = completed + 1
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    ai_body = ""
    if api_key:
        models = synthesize_brief._resolve_models(api_key)
        for m in models[:3]:
            try:
                ai_body = _call_review(api_key, m, qa, edition)
                if ai_body:
                    break
            except Exception as exc:
                print(f"[review_edition] {m} failed: {exc}", flush=True)

    header = (
        f"# Meridian Independent Edition Review ({review_num}/{max_r}) — `{ed_id}`\n\n"
        f"- **Generated:** {edition.get('generated_label_ist', '')}\n"
        f"- **Synthesis:** {qa['ai_synthesized_count']}/{qa['top_count']} "
        f"(failed: {qa['synthesis_failed_count']}, model: `{qa['synthesis_model'] or 'none'}`)\n"
        f"- **Topics (Top 24):** `{json.dumps(qa['topic_distribution_top'])}`\n"
        f"- **Defence / Mil-Aviation:** {qa['defence_mil_aviation_top']} · "
        f"**Research / White Papers:** {qa['research_white_papers_top']} · "
        f"**Deterministic QA flags:** {qa['issue_count']}\n\n"
    )
    if qa["issues"]:
        header += "### Automated QA Checks\n"
        for iss in qa["issues"]:
            sample = "; ".join(iss["items"][:4])
            header += f"- **{iss['sev'].upper()}** `{iss['check']}` ({iss['count']}): {sample}\n"
        header += "\n"

    full_md = header + (ai_body if ai_body else "_AI narrative unavailable this run; deterministic QA above completed._\n")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_file = REPORTS_DIR / f"review-{ed_id}.md"
    report_file.write_text(full_md + "\n", encoding="utf-8")

    # Append to GitHub Actions Job Summary when running in CI
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if summary_path:
        try:
            with open(summary_path, "a", encoding="utf-8") as sf:
                sf.write(full_md + "\n\n---\n")
        except Exception:
            pass

    reviewed.append(ed_id)
    counter = {
        "completed": review_num,
        "max_reviews": max_r,
        "last_report": f"reports/review-{ed_id}.md",
        "reviewed_editions": reviewed,
    }
    COUNTER_PATH.write_text(json.dumps(counter, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[review_edition] wrote {report_file.name} ({review_num}/{max_r})", flush=True)


if __name__ == "__main__":
    run_review()
