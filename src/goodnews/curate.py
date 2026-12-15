"""Claude wählt positive, belegte Meldungen aus und schreibt Slide-Texte und Caption.

Strukturierte Ausgabe über ein erzwungenes Tool, damit das Ergebnis immer gültiges JSON ist.
URLs kommen nie vom Modell, sondern werden über die ID aus den Feed-Daten zugeordnet.
"""
from __future__ import annotations

import json
import logging

from .feeds import NewsItem
from .llm import LLM

log = logging.getLogger(__name__)

CATEGORIES = ["Gesundheit", "Wissenschaft", "Umwelt", "Energie", "Gesellschaft", "Technik"]

POST_TOOL = {
    "name": "submit_post",
    "description": "Gibt den fertigen Instagram-Post mit den ausgewählten Meldungen zurück.",
    "input_schema": {
        "type": "object",
        "properties": {
            "cover_title": {"type": "string", "description": "Titel fürs Cover, max. 45 Zeichen"},
            "cover_subtitle": {"type": "string", "description": "Unterzeile fürs Cover, max. 80 Zeichen"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source_id": {"type": "string"},
                        "category": {"type": "string", "enum": CATEGORIES},
                        "headline": {"type": "string", "description": "max. 42 Zeichen"},
                        "text": {"type": "string", "description": "1–2 Sätze, max. 160 Zeichen"},
                        "emoji": {"type": "string", "description": "ein passendes Emoji für die Caption"},
                        "key_fact": {"type": "string", "description": "Kernzahl oder Kernbegriff aus der Quelle, max. 10 Zeichen (z. B. '6 GW', '3,8 Mio.', 'Nr. 35'). Leer lassen, wenn es keine gibt."},
                    },
                    "required": ["source_id", "category", "headline", "text", "emoji"],
                },
            },
            "caption_intro": {"type": "string", "description": "1 Satz Einstieg für die Caption"},
            "caption_question": {"type": "string", "description": "Frage an die Community"},
            "alt_text": {"type": "string", "description": "Alt-Text für das Karussell, max. 200 Zeichen"},
        },
        "required": ["cover_title", "cover_subtitle", "items", "caption_intro", "caption_question", "alt_text"],
    },
}


def _system_prompt(cfg: dict) -> str:
    excluded = "\n".join(f"- {t}" for t in cfg["exclude_topics"])
    focus = f"\n\nSchwerpunkt: {cfg['focus']}" if cfg.get("focus") else ""
    return f"""Du bist Redakteur:in eines seriösen Good-News-Accounts auf Instagram. Sprache: Deutsch.

Aufgabe: Wähle aus den gelieferten Feed-Einträgen {cfg['min_items']}–{cfg['max_items']} Meldungen, die
echte, belegte Fortschritte zeigen, und schreibe die Texte für ein Karussell.

Harte Regeln:
1. Verwende ausschließlich Fakten, die im jeweiligen Eintrag (Titel/Summary) stehen. Nichts ergänzen, nichts schätzen.
2. Keine Übertreibung: „könnte“, „erste Studie“, „bei Mäusen“ bleiben erhalten. Kein „Durchbruch“, wenn die Quelle das nicht sagt.
3. Ausgeschlossene Themen:
{excluded}
4. Einträge mit trust=curated nur nehmen, wenn sie eine konkrete, überprüfbare Tatsache enthalten (Zahl, Institution, Ort).
5. Lieber weniger Meldungen als schwache. Wenn weniger als {cfg['min_items']} gute dabei sind, gib nur die guten zurück.
6. Mische Kategorien, wenn möglich. Keine zwei Meldungen zum selben Ereignis.
7. Headlines kurz und konkret (max. 42 Zeichen), Text sachlich und warm, ohne Ausrufezeichen-Flut.
8. key_fact nur, wenn die Zahl wörtlich in der Quelle steht. Sonst leerer String.
9. source_id muss exakt eine id aus den Daten sein.
10. Allgemeine Nachrichtenfeeds enthalten viele negative Meldungen. Nimm nur Meldungen, deren Kern eindeutig positiv ist.{focus}"""


def curate(llm: LLM, cfg: dict, items: list[NewsItem]) -> dict:
    candidates = items[: cfg["max_candidates"]]
    by_id = {i.id: i for i in candidates}
    payload = json.dumps([i.for_prompt() for i in candidates], ensure_ascii=False, indent=1)

    data = llm.structured(_system_prompt(cfg), f"Feed-Einträge der letzten Tage:\n\n{payload}", POST_TOOL)

    selected = []
    for it in data.get("items", []):
        src = by_id.get(it.get("source_id"))
        if not src:
            log.warning("Unbekannte source_id verworfen: %s", it.get("source_id"))
            continue
        if any(s["source_id"] == src.id for s in selected):
            continue
        selected.append(
            {
                "source_id": src.id,
                "category": it["category"] if it.get("category") in CATEGORIES else "Gesellschaft",
                "headline": it["headline"].strip(),
                "text": it["text"].strip(),
                "emoji": it.get("emoji", "✅").strip() or "✅",
                "key_fact": (it.get("key_fact") or "").strip()[:12],
                "source_name": src.source,
                "source_url": src.url,
                "published": src.published.strftime("%d.%m.%Y"),
                "original_title": src.title,
                "original_summary": src.summary,
                "verified": None,
                "note": "",
            }
        )

    data["items"] = selected[: cfg["max_items"]]
    log.info("Modell hat %d Meldungen ausgewählt", len(data["items"]))
    return data
