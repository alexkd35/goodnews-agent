"""Einheitlicher Zugang zu verschiedenen LLM-Anbietern mit strukturierter JSON-Ausgabe.

provider (config.yaml → llm.provider):
  anthropic  – Claude (bezahlt, beste Qualität)
  gemini     – Google Gemini über die OpenAI-kompatible API (kostenloses Kontingent)
  ollama     – lokales Modell auf deinem Rechner (kostenlos, offline)
  openai     – jeder andere OpenAI-kompatible Endpunkt (base_url + api_key_env angeben)
"""
from __future__ import annotations

import json
import logging
import os
import re
import time

log = logging.getLogger(__name__)

PRESETS = {
    "anthropic": {"model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY"},
    "gemini": {"model": "gemini-3.8-flash", "api_key_env": "GEMINI_API_KEY",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "fallback_models": ["gemini-3.6-flash", "gemini-3.5-flash-lite"]},
    "ollama": {"model": "llama3.1:8b", "api_key_env": None, "base_url": "http://localhost:11434/v1"},
    "openai": {"model": "", "api_key_env": "OPENAI_API_KEY", "base_url": None},
}


def _parse_json(text: str) -> dict:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


class LLM:
    def __init__(self, cfg: dict):
        conf = dict(cfg.get("llm") or {})
        provider = conf.get("provider", "anthropic")
        if provider not in PRESETS:
            raise ValueError(f"Unbekannter llm.provider '{provider}'")
        preset = PRESETS[provider]
        self.provider = provider
        self.model = conf.get("model") or cfg.get("model") or preset["model"]
        # Ersatzmodelle, falls das Hauptmodell überlastet ist (gleicher Anbieter, gleicher Key)
        fallbacks = conf.get("fallback_models", preset.get("fallback_models")) or []
        self.models = list(dict.fromkeys([self.model, *fallbacks]))
        key_env = conf.get("api_key_env", preset["api_key_env"])
        api_key = os.environ.get(key_env) if key_env else "ollama"
        if key_env and not api_key:
            raise RuntimeError(f"{key_env} fehlt in der .env")

        self.max_output_tokens = int(conf.get("max_output_tokens", 16000))
        # Gemini "denkt" vor der Antwort; die Denk-Tokens zählen zum Limit. "low" spart Zeit und Tokens.
        self.reasoning_effort = conf.get("reasoning_effort", "low" if provider == "gemini" else None)
        self.retry_waits = conf.get("retry_waits", [15, 30, 60, 120, 180])

        if provider == "anthropic":
            import anthropic
            self.client = anthropic.Anthropic(api_key=api_key, max_retries=6)
        else:
            from openai import OpenAI
            self.client = OpenAI(api_key=api_key, base_url=conf.get("base_url") or preset["base_url"],
                                 max_retries=0, timeout=300)
        log.info("LLM: %s / %s", provider, self.model)

    def structured(self, system: str, user: str, tool: dict, max_tokens: int = 4000) -> dict:
        """Ruft das Modell auf und gibt die Argumente des Tools als dict zurück."""
        if self.provider == "anthropic":
            msg = self.client.messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                tools=[tool], tool_choice={"type": "tool", "name": tool["name"]},
                messages=[{"role": "user", "content": user}],
            )
            return next(b.input for b in msg.content if b.type == "tool_use")
        return self._openai_structured(system, user, tool)

    def _create(self, **kwargs):
        """API-Aufruf; bei Überlastung (429/5xx) erst Ersatzmodelle probieren, dann warten."""
        kwargs.setdefault("max_tokens", self.max_output_tokens)
        if self.reasoning_effort:
            kwargs["extra_body"] = {"reasoning_effort": self.reasoning_effort}
        last_exc = None
        for attempt, wait in enumerate([0, *self.retry_waits]):
            if wait:
                log.warning("Alle Modelle überlastet, warte %d s (Versuch %d/%d)", wait, attempt + 1,
                            len(self.retry_waits) + 1)
                time.sleep(wait)
            for model in list(self.models):
                try:
                    resp = self.client.chat.completions.create(model=model, **kwargs)
                    if model != self.model:
                        log.info("Antwort kam vom Ersatzmodell %s", model)
                    return resp
                except Exception as exc:
                    status = getattr(exc, "status_code", None)
                    transient = status in (429, 500, 502, 503, 504) or "timed out" in str(exc).lower() \
                        or "connection" in type(exc).__name__.lower()
                    if transient:
                        last_exc = exc
                        log.info("%s: vorübergehender Fehler: %s", model, exc)
                    elif model != self.model:
                        log.warning("Ersatzmodell %s nicht nutzbar, wird übersprungen: %s", model, exc)
                        self.models.remove(model)
                    else:
                        raise
        raise last_exc

    def _openai_structured(self, system: str, user: str, tool: dict) -> dict:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        fn = {"type": "function", "function": {"name": tool["name"], "description": tool["description"],
                                                "parameters": tool["input_schema"]}}
        # 1. Versuch: Function Calling
        try:
            resp = self._create(messages=messages, tools=[fn], tool_choice="required")
            choice = resp.choices[0]
            msg = choice.message
            if choice.finish_reason == "length":
                log.warning("Antwort wurde abgeschnitten (Token-Limit), versuche JSON-Modus")
            elif msg.tool_calls:
                return json.loads(msg.tool_calls[0].function.arguments)
            elif msg.content:
                return _parse_json(msg.content)
        except json.JSONDecodeError as exc:
            log.warning("Function-Calling-Antwort war kein gültiges JSON (%s), versuche JSON-Modus", exc)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            if status in (429, 500, 502, 503, 504):
                raise  # Überlastung trotz Wartezeiten: JSON-Modus würde genauso scheitern
            log.info("Function Calling nicht verfügbar (%s), weiter mit JSON-Modus", exc)

        # 2. Versuch: JSON-Modus mit Schema im Prompt (für Modelle ohne Tool-Support)
        schema = json.dumps(tool["input_schema"], ensure_ascii=False)
        messages[0]["content"] = f"{system}\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem Schema:\n{schema}"
        resp = self._create(messages=messages, response_format={"type": "json_object"})
        try:
            return _parse_json(resp.choices[0].message.content or "")
        except (json.JSONDecodeError, ValueError) as exc:
            raise RuntimeError(f"Modell lieferte kein gültiges JSON: {exc}") from exc