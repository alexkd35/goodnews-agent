"""Karussell über die Instagram Graph API veröffentlichen.

Ablauf: pro Bild ein Container (is_carousel_item) → Karussell-Container → warten bis FINISHED → publish.
"""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)


class InstagramError(RuntimeError):
    pass


class InstagramPublisher:
    def __init__(self, user_id: str, token: str, graph_base: str, api_version: str):
        self.user_id, self.token = user_id, token
        self.base = f"{graph_base.rstrip('/')}/{api_version}"

    def _call(self, method: str, path: str, **params) -> dict:
        params["access_token"] = self.token
        r = requests.request(method, f"{self.base}/{path}", params=params if method == "GET" else None,
                             data=params if method == "POST" else None, timeout=60)
        data = r.json()
        if r.status_code >= 400 or "error" in data:
            raise InstagramError(data.get("error", data))
        return data

    def _wait(self, container_id: str, timeout: int = 300) -> None:
        start = time.time()
        while time.time() - start < timeout:
            status = self._call("GET", container_id, fields="status_code").get("status_code")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise InstagramError(f"Container {container_id}: {status}")
            time.sleep(5)
        raise InstagramError(f"Container {container_id}: Timeout")

    def publish(self, image_urls: list[str], caption: str) -> dict:
        if len(image_urls) == 1:
            container = self._call("POST", f"{self.user_id}/media", image_url=image_urls[0], caption=caption)["id"]
        else:
            children = []
            for url in image_urls:
                cid = self._call("POST", f"{self.user_id}/media", image_url=url, is_carousel_item="true")["id"]
                children.append(cid)
            for cid in children:
                self._wait(cid)
            container = self._call("POST", f"{self.user_id}/media", media_type="CAROUSEL",
                                   children=",".join(children), caption=caption)["id"]
        self._wait(container)
        media_id = self._call("POST", f"{self.user_id}/media_publish", creation_id=container)["id"]
        permalink = self._call("GET", media_id, fields="permalink").get("permalink", "")
        log.info("Veröffentlicht: %s", permalink or media_id)
        return {"id": media_id, "permalink": permalink}
