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

log = logging.getLogger(__name__)

PRESETS = {
    "anthropic": {"model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY"},
    "gemini": {"model": "gemini-3.8-flash", "api_key_env": "GEMINI_API_KEY",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/"},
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
        key_env = conf.get("api_key_env", preset["api_key_env"])
        api_key = os.environ.get(key_env) if key_env else "ollama"
        if key_env and not api_key:
            raise RuntimeError(f"{key_env} fehlt in der .env")

        if provider == "anthropic":
            import anthropic
            self.client = anthropic.Anthropic(api_key=api_key)
        else:
            from openai import OpenAI
            self.client = OpenAI(api_key=api_key, base_url=conf.get("base_url") or preset["base_url"])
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
        return self._openai_structured(system, user, tool, max_tokens)

    def _openai_structured(self, system: str, user: str, tool: dict, max_tokens: int) -> dict:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        fn = {"type": "function", "function": {"name": tool["name"], "description": tool["description"],
                                                "parameters": tool["input_schema"]}}
        # 1. Versuch: Function Calling
        try:
            resp = self.client.chat.completions.create(model=self.model, messages=messages, tools=[fn],
                                                       tool_choice="required", max_tokens=max_tokens)
            msg = resp.choices[0].message
            if msg.tool_calls:
                return json.loads(msg.tool_calls[0].function.arguments)
            if msg.content:
                return _parse_json(msg.content)
        except Exception as exc:
            log.info("Function Calling nicht verfügbar (%s), weiter mit JSON-Modus", exc)

        # 2. Versuch: JSON-Modus mit Schema im Prompt (für Modelle ohne Tool-Support)
        schema = json.dumps(tool["input_schema"], ensure_ascii=False)
        messages[0]["content"] = f"{system}\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem Schema:\n{schema}"
        last_err = None
        for _ in range(2):
            try:
                resp = self.client.chat.completions.create(model=self.model, messages=messages,
                                                           response_format={"type": "json_object"},
                                                           max_tokens=max_tokens)
                return _parse_json(resp.choices[0].message.content or "")
            except Exception as exc:
                last_err = exc
                log.warning("JSON-Antwort ungültig, neuer Versuch: %s", exc)
        raise RuntimeError(f"Modell lieferte kein gültiges JSON: {last_err}")
