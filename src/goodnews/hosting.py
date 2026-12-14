"""Bilder öffentlich hosten, weil die Instagram-API sie per URL abholt."""
from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

import requests

log = logging.getLogger(__name__)


class GitHubHost:
    """Legt Bilder in einem eigenen Branch des (öffentlichen) Repos ab und nutzt raw-URLs."""

    def __init__(self, repo: str, token: str, branch: str = "media"):
        self.repo, self.branch = repo, branch
        self.api = f"https://api.github.com/repos/{repo}"
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        self._ensure_branch()

    def _ensure_branch(self) -> None:
        if self.s.get(f"{self.api}/git/ref/heads/{self.branch}", timeout=20).status_code == 200:
            return
        default = self.s.get(self.api, timeout=20).json()["default_branch"]
        sha = self.s.get(f"{self.api}/git/ref/heads/{default}", timeout=20).json()["object"]["sha"]
        r = self.s.post(f"{self.api}/git/refs", json={"ref": f"refs/heads/{self.branch}", "sha": sha}, timeout=20)
        r.raise_for_status()
        log.info("Branch %s angelegt", self.branch)

    def upload(self, path: Path, key: str) -> str:
        url = f"{self.api}/contents/{key}"
        existing = self.s.get(url, params={"ref": self.branch}, timeout=20)
        body = {"message": f"media: {key}", "branch": self.branch,
                "content": base64.b64encode(path.read_bytes()).decode()}
        if existing.status_code == 200:
            body["sha"] = existing.json()["sha"]
        self.s.put(url, json=body, timeout=60).raise_for_status()
        return f"https://raw.githubusercontent.com/{self.repo}/{self.branch}/{key}"


class S3Host:
    """S3-kompatibler Speicher, z. B. Cloudflare R2 (kostenloses Kontingent) oder AWS S3."""

    def __init__(self, prefix: str):
        import boto3

        self.bucket = os.environ["S3_BUCKET"]
        self.public = os.environ["S3_PUBLIC_BASE_URL"].rstrip("/")
        self.prefix = prefix
        self.client = boto3.client(
            "s3",
            endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None,
            aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
        )

    def upload(self, path: Path, key: str) -> str:
        full = self.prefix + key
        self.client.upload_file(str(path), self.bucket, full, ExtraArgs={"ContentType": "image/jpeg"})
        return f"{self.public}/{full}"


def make_host(cfg: dict):
    h = cfg["hosting"]
    if h["backend"] == "s3":
        return S3Host(h.get("s3_prefix", ""))
    return GitHubHost(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"], h.get("github_branch", "media"))


def upload_all(host, paths: list[Path], folder: str) -> list[str]:
    urls = [host.upload(p, f"posts/{folder}/{p.name}") for p in paths]
    log.info("%d Bilder hochgeladen", len(urls))
    return urls
