"""Zweiter Durchgang: Jede Meldung wird gegen den Volltext des Originalartikels geprüft."""
from __future__ import annotations

import json
import logging

import requests
import trafilatura

from .feeds import UA
from .llm import LLM

log = logging.getLogger(__name__)

VERIFY_TOOL = {
    "name": "submit_verdicts",
    "description": "Gibt pro Meldung das Prüfergebnis zurück.",
    "input_schema": {
        "type": "object",
        "properties": {
            "verdicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source_id": {"type": "string"},
                        "status": {"type": "string", "enum": ["ok", "fix", "drop"]},
                        "headline": {"type": "string", "description": "ggf. korrigierte Headline, max. 42 Zeichen"},
                        "text": {"type": "string", "description": "ggf. korrigierter Text, max. 160 Zeichen"},
                        "key_fact": {"type": "string", "description": "Kernzahl, nur wenn wörtlich im Original, sonst leer"},
                        "note": {"type": "string", "description": "kurze Begründung"},
                    },
                    "required": ["source_id", "status", "headline", "text", "key_fact", "note"],
                },
            }
        },
        "required": ["verdicts"],
    },
}

SYSTEM = """Du bist Faktenprüfer:in. Vergleiche jede deutsche Meldung mit dem Originaltext.
- ok: alle Aussagen sind im Original gedeckt.
- fix: kleine Ungenauigkeit oder Übertreibung → korrigiere Headline/Text, gleiche Länge, nur gedeckte Fakten.
- drop: Kernaussage nicht gedeckt, eigentlich negativ, veraltet, Werbung oder nur Meinung.
Wenn kein Volltext vorliegt, prüfe gegen Titel und Summary und sei strenger."""


def _fulltext(url: str, limit: int = 6000) -> str:
    try:
        resp = requests.get(url, headers={"User-Agent": UA}, timeout=20)
        resp.raise_for_status()
        text = trafilatura.extract(resp.text, include_comments=False, include_tables=False) or ""
        return text[:limit]
    except Exception as exc:
        log.info("Volltext nicht abrufbar (%s): %s", url, exc)
        return ""


def verify(llm: LLM, cfg: dict, post: dict) -> dict:
    blocks, has_text = [], {}
    for it in post["items"]:
        text = _fulltext(it["source_url"])
        has_text[it["source_id"]] = bool(text)
        blocks.append(
            {
                "source_id": it["source_id"],
                "meldung": {"headline": it["headline"], "text": it["text"], "key_fact": it.get("key_fact", "")},
                "original_titel": it["original_title"],
                "original_summary": it["original_summary"],
                "original_volltext": text or "(nicht verfügbar)",
            }
        )

    try:
        result = llm.structured(SYSTEM, json.dumps(blocks, ensure_ascii=False), VERIFY_TOOL, max_tokens=3000)
    except Exception as exc:
        # Faktencheck nicht möglich: weitermachen, aber jede Meldung als ungeprüft markieren.
        # Du siehst das im Prüfbericht (⚠️) und entscheidest selbst.
        log.warning("Faktencheck fehlgeschlagen, Meldungen bleiben ungeprüft: %s", exc)
        for it in post["items"]:
            it["verified"], it["note"] = False, "Faktencheck fehlgeschlagen – bitte selbst prüfen"
        return post
    verdicts = {v["source_id"]: v for v in result.get("verdicts", [])}

    kept = []
    for it in post["items"]:
        v = verdicts.get(it["source_id"])
        if v is None:
            it["verified"], it["note"] = False, "nicht geprüft"
            kept.append(it)
            continue
        if v["status"] == "drop":
            log.info("Verworfen: %s (%s)", it["headline"], v["note"])
            continue
        if v["status"] == "fix":
            it["headline"], it["text"] = v["headline"].strip(), v["text"].strip()
            it["key_fact"] = (v.get("key_fact") or "").strip()[:12]
        it["verified"] = has_text[it["source_id"]]
        it["note"] = v["note"] if has_text[it["source_id"]] else "nur gegen Summary geprüft"
        kept.append(it)

    post["items"] = kept
    return post
