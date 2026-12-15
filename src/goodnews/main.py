"""Einstiegspunkt.

  goodnews demo              Beispiel-Post ohne API-Keys rendern (zum Ausprobieren)
  goodnews run --dry-run     Feeds + Claude + Prüfung + Bilder, aber nichts posten
  goodnews run --preview     wie Dry-Run, schickt Slides + Caption per Telegram (du postest selbst)
  goodnews run               Kompletter Lauf mit Telegram-Freigabe und Instagram-Post
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date
from importlib import resources
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .render import build_caption, render

log = logging.getLogger("goodnews")
ROOT = Path.cwd()


def load_config(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_seen(path: Path) -> set[str]:
    if path.exists():
        return set(json.loads(path.read_text()).get("urls", []))
    return set()


def save_seen(path: Path, seen: set[str], new: list[str]) -> None:
    urls = (list(seen) + new)[-3000:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"urls": urls}, indent=0))


def report(post: dict) -> str:
    lines = []
    for it in post["items"]:
        mark = "✅" if it.get("verified") else ("⚠️" if it.get("verified") is False else "•")
        lines.append(f"{mark} {it['headline']}\n   {it['source_name']}: {it['source_url']}\n   {it.get('note', '')}".rstrip())
    return "\n".join(lines)


def write_outputs(out: Path, post: dict, caption: str) -> None:
    (out / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "caption.txt").write_text(caption + "\n\nAlt-Text: " + post.get("alt_text", ""), encoding="utf-8")


def cmd_demo(cfg: dict, out: Path) -> None:
    post = json.loads(resources.files("goodnews").joinpath("demo_post.json").read_text(encoding="utf-8"))
    paths = render(post, cfg, out, today=date(2026, 12, 14))
    caption = build_caption(post, cfg)
    write_outputs(out, post, caption)
    print(f"\n{len(paths)} Slides in {out}/\n\n{caption}")


def cmd_run(cfg: dict, out: Path, dry_run: bool, no_approval: bool, preview: bool = False) -> int:
    from .curate import curate
    from .llm import LLM
    from .feeds import fetch_feeds
    from .verify import verify

    seen_path = ROOT / "data" / "seen.json"
    seen = load_seen(seen_path)

    items = fetch_feeds(cfg["feeds"], cfg["max_age_days"], seen)
    log.info("%d Kandidaten insgesamt", len(items))

    tg = None
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        from .telegram import TelegramApprover
        tg = TelegramApprover(os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"])

    if len(items) < cfg["min_items"]:
        log.warning("Zu wenige Kandidaten, heute kein Post.")
        return 0

    llm = LLM(cfg)
    post = curate(llm, cfg, items)
    if cfg.get("verify_with_fulltext", True) and post["items"]:
        post = verify(llm, cfg, post)

    if len(post["items"]) < cfg["min_items"]:
        msg = f"Nur {len(post['items'])} geprüfte Meldungen, heute kein Post."
        log.warning(msg)
        if tg and not dry_run:
            tg.send("ℹ️ " + msg)
        return 0

    folder = date.today().isoformat()
    out = out / folder
    paths = render(post, cfg, out)
    caption = build_caption(post, cfg)
    write_outputs(out, post, caption)
    print(f"\n{caption}\n\n— Prüfbericht —\n{report(post)}\n")

    if dry_run:
        log.info("Dry-Run: nichts gepostet. Bilder in %s", out)
        return 0

    used = [it["source_url"] for it in post["items"]]
    if preview:
        if not tg:
            log.error("Preview braucht TELEGRAM_BOT_TOKEN und TELEGRAM_CHAT_ID.")
            return 1
        tg.send_preview(paths, caption, report(post))
        save_seen(seen_path, seen, used)
        log.info("Vorschau per Telegram gesendet.")
        return 0

    if cfg["approval"]["enabled"] and not no_approval:
        if not tg:
            log.error("Freigabe aktiv, aber TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID fehlen.")
            return 1
        approved = tg.request_approval(paths, caption, report(post), cfg["approval"]["timeout_minutes"])
        save_seen(seen_path, seen, used)
        if not approved:
            return 0

    from .hosting import make_host, upload_all
    from .instagram import InstagramPublisher

    urls = upload_all(make_host(cfg), paths, folder)
    ig = cfg["instagram"]
    result = InstagramPublisher(os.environ["IG_USER_ID"], os.environ["IG_ACCESS_TOKEN"],
                                ig["graph_base"], ig["api_version"]).publish(urls, caption)
    save_seen(seen_path, seen, used)
    if tg:
        tg.send(f"🎉 Online: {result.get('permalink') or result['id']}")
    return 0


def main(argv: list[str] | None = None) -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

    ap = argparse.ArgumentParser(prog="goodnews", description="Täglicher Good-News-Agent für Instagram")
    ap.add_argument("command", choices=["run", "demo"])
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--out", default="out")
    ap.add_argument("--dry-run", action="store_true", help="nur rendern, nicht posten")
    ap.add_argument("--preview", action="store_true", help="Slides + Caption per Telegram schicken, nicht posten")
    ap.add_argument("--style", choices=["zeitung", "poster", "classic"], help="Design überschreiben")
    ap.add_argument("--no-approval", action="store_true", help="ohne Telegram-Freigabe posten (nicht empfohlen)")
    args = ap.parse_args(argv)

    cfg = load_config(ROOT / args.config)
    if args.style:
        cfg["style"] = args.style
    out = ROOT / args.out
    if args.command == "demo":
        cmd_demo(cfg, out / "demo" / cfg.get("style", "zeitung"))
        return
    try:
        sys.exit(cmd_run(cfg, out, args.dry_run, args.no_approval, args.preview))
    except Exception:
        log.exception("Lauf fehlgeschlagen")
        token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
        if token and chat and not args.dry_run:
            from .telegram import TelegramApprover
            try:
                TelegramApprover(token, chat).send(f"❌ Good-News-Agent: Fehler beim Lauf. Details im Log.")
            except Exception:
                pass
        sys.exit(1)


if __name__ == "__main__":
    main()
