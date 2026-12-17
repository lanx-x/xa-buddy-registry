#!/usr/bin/env python3
"""Validate skills/*.json manifests and build xa-buddy Skill Registry v1 index.json.

Supports two asset declaration modes per skill manifest:
1. Direct `assets`:
   {
     "linux-x86_64-musl": {
       "url": "https://...",
       "sha256": "<optional-64-hex>",
       "size": 123456
     }
   }
2. GitHub `release` auto-resolution:
   {
     "repo": "owner/repo",
     "tag": "v0.1.0",        # or "latest"
     "asset_map": {
       "linux-x86_64-musl": "my-skill-linux-x86_64-musl.zip"
     }
   }
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REGISTRY_NAME = "xa-buddy 官方技能仓库"
REGISTRY_DESCRIPTION = "面向 xa-buddy 的扩展与社区技能集合"

VALID_PLATFORMS = {
    "linux-x86_64-musl",
    "linux-aarch64-musl",
    "linux-x86_64-gnu",
    "linux-aarch64-gnu",
    "darwin-aarch64",
    "darwin-x86_64",
    "windows-x86_64",
    "any",
}

RESERVED_BUILTIN_IDS = {
    "echo",
    "webhook",
}

SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
CHECKSUM_NAMES = {"checksums.txt", "sha256sums", "sha256sums.txt", "checksums.sha256"}


def http_headers(accept: str | None = None) -> dict[str, str]:
    headers = {"User-Agent": "xa-buddy-registry-builder/1.0"}
    if accept:
        headers["Accept"] = accept
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def http_get_bytes(url: str, accept: str | None = None, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers=http_headers(accept))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_get_json(url: str) -> dict[str, Any]:
    raw = http_get_bytes(url, accept="application/vnd.github+json")
    return json.loads(raw.decode("utf-8"))


def parse_checksum_file(text: str) -> dict[str, str]:
    """Parse standard sha256sum output (`<64-hex>  <filename>`)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].strip().lower(), parts[1].strip().lstrip("*")
        if SHA256_RE.match(digest):
            out[Path(fname).name] = digest
    return out


def compute_url_sha256_and_size(url: str) -> tuple[str, int]:
    req = urllib.request.Request(url, headers=http_headers())
    h = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=120) as resp:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total


def resolve_github_release(
    release_cfg: dict[str, Any],
    resolve_remote: bool,
    compute_missing_sha256: bool,
) -> tuple[str | None, dict[str, dict[str, Any]]]:
    repo = str(release_cfg.get("repo", "")).strip()
    tag = str(release_cfg.get("tag", "")).strip()
    asset_map = release_cfg.get("asset_map")

    if not repo or "/" not in repo:
        raise ValueError("release.repo must be in `owner/repo` format")
    if not tag:
        raise ValueError("release.tag is required (e.g. `v0.1.0` or `latest`)")
    if not isinstance(asset_map, dict) or not asset_map:
        raise ValueError("release.asset_map must be a non-empty object")

    for platform, fname in asset_map.items():
        if platform not in VALID_PLATFORMS:
            raise ValueError(f"unsupported platform key `{platform}`")
        if not isinstance(fname, str) or not fname.strip():
            raise ValueError(f"release.asset_map[{platform}] must be a non-empty filename")

    if not resolve_remote:
        # Offline schema validation mode: synthesize placeholder URLs without hitting GitHub API
        out_assets: dict[str, dict[str, Any]] = {}
        effective_tag = tag if tag != "latest" else "v0.0.0"
        for platform, fname in sorted(asset_map.items()):
            out_assets[platform] = {
                "url": f"https://github.com/{repo}/releases/download/{effective_tag}/{fname}",
            }
        return (effective_tag.lstrip("v") if tag != "latest" else None), out_assets

    api_url = (
        f"https://api.github.com/repos/{repo}/releases/latest"
        if tag == "latest"
        else f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    )
    rel = http_get_json(api_url)
    resolved_tag = str(rel.get("tag_name") or tag).strip()
    rel_assets = {a["name"]: a for a in rel.get("assets", []) if isinstance(a, dict) and "name" in a}

    checksums: dict[str, str] = {}
    for name, meta in rel_assets.items():
        if name.lower() in CHECKSUM_NAMES:
            try:
                raw = http_get_bytes(meta["browser_download_url"]).decode("utf-8", errors="replace")
                checksums.update(parse_checksum_file(raw))
            except Exception as exc:
                print(f"warning: failed to fetch checksum file {name}: {exc}", file=sys.stderr)

    out_assets = {}
    for platform, fname in sorted(asset_map.items()):
        meta = rel_assets.get(fname)
        if not meta:
            raise ValueError(f"asset `{fname}` not found in GitHub release {repo}@{resolved_tag}")
        url = str(meta["browser_download_url"])
        size = int(meta.get("size") or 0)
        digest = checksums.get(fname)
        # GitHub API may also expose `digest: "sha256:..."` on newer responses
        if not digest and isinstance(meta.get("digest"), str):
            raw_digest = meta["digest"].removeprefix("sha256:").strip().lower()
            if SHA256_RE.match(raw_digest):
                digest = raw_digest
        if not digest and compute_missing_sha256:
            digest, computed_size = compute_url_sha256_and_size(url)
            if not size:
                size = computed_size
        entry: dict[str, Any] = {"url": url}
        if digest:
            entry["sha256"] = digest
        if size > 0:
            entry["size"] = size
        out_assets[platform] = entry

    return resolved_tag.lstrip("v"), out_assets


def validate_and_build_skill(
    path: Path,
    resolve_remote: bool,
    compute_missing_sha256: bool,
) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("manifest root must be a JSON object")

    skill_id = str(raw.get("id", "")).strip()
    if not SKILL_ID_RE.match(skill_id):
        raise ValueError(f"invalid skill id `{skill_id}` (must match {SKILL_ID_RE.pattern})")
    if path.stem != skill_id:
        raise ValueError(f"filename `{path.name}` must match skill id `{skill_id}.json`")
    if skill_id in RESERVED_BUILTIN_IDS:
        raise ValueError(f"skill id `{skill_id}` is reserved by a built-in xa-buddy skill")

    name = str(raw.get("name", "")).strip()
    if not name:
        raise ValueError("`name` is required")

    version = str(raw.get("version", "")).strip()
    description = str(raw.get("description", "")).strip()
    author = raw.get("author")
    icon = raw.get("icon")
    homepage = raw.get("homepage")
    keywords = raw.get("keywords", [])
    min_server_version = raw.get("min_server_version")

    if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
        raise ValueError("`keywords` must be a list of strings")

    assets: dict[str, dict[str, Any]] = {}
    if "release" in raw and raw["release"] is not None:
        if not isinstance(raw["release"], dict):
            raise ValueError("`release` must be an object")
        rel_version, rel_assets = resolve_github_release(
            raw["release"],
            resolve_remote=resolve_remote,
            compute_missing_sha256=compute_missing_sha256,
        )
        assets.update(rel_assets)
        if not version and rel_version:
            version = rel_version

    if "assets" in raw and raw["assets"] is not None:
        if not isinstance(raw["assets"], dict):
            raise ValueError("`assets` must be an object")
        for platform, info in raw["assets"].items():
            if platform not in VALID_PLATFORMS:
                raise ValueError(f"unsupported platform key `{platform}`")
            if not isinstance(info, dict):
                raise ValueError(f"assets[{platform}] must be an object")
            url = str(info.get("url", "")).strip()
            if not (url.startswith("https://") or url.startswith("http://")):
                raise ValueError(f"assets[{platform}].url must start with http:// or https://")
            entry: dict[str, Any] = {"url": url}
            sha = info.get("sha256")
            if sha is not None:
                sha_str = str(sha).strip().lower()
                if not SHA256_RE.match(sha_str):
                    raise ValueError(f"assets[{platform}].sha256 must be 64 hex chars")
                entry["sha256"] = sha_str
            size = info.get("size")
            if size is not None:
                if not isinstance(size, int) or size < 0:
                    raise ValueError(f"assets[{platform}].size must be a non-negative integer")
                entry["size"] = size
            if compute_missing_sha256 and resolve_remote and ("sha256" not in entry or "size" not in entry):
                digest, computed_size = compute_url_sha256_and_size(url)
                entry.setdefault("sha256", digest)
                entry.setdefault("size", computed_size)
            assets[platform] = entry

    if not assets:
        raise ValueError("manifest must declare at least one asset via `assets` or `release`")
    if not version:
        raise ValueError("`version` is required")

    skill_obj: dict[str, Any] = {
        "id": skill_id,
        "name": name,
        "version": version,
        "description": description,
        "keywords": keywords,
        "assets": dict(sorted(assets.items())),
    }
    if "runtime" in raw:
        if raw["runtime"] not in ("python", "python-uv"):
            raise ValueError("runtime must be python or python-uv")
        skill_obj["runtime"] = raw["runtime"]
    if author:
        skill_obj["author"] = str(author).strip()
    if icon:
        skill_obj["icon"] = str(icon).strip()
    if homepage:
        skill_obj["homepage"] = str(homepage).strip()
    if min_server_version:
        skill_obj["min_server_version"] = str(min_server_version).strip()
    return skill_obj


def main() -> int:
    parser = argparse.ArgumentParser(description="Build xa-buddy Skill Registry index.json")
    parser.add_argument("--skills-dir", default="skills", help="Directory containing skill JSON manifests")
    parser.add_argument("--out", default="dist/index.json", help="Output path for generated index.json")
    parser.add_argument("--check", action="store_true", help="Offline validation mode (skip GitHub API calls)")
    parser.add_argument(
        "--compute-sha256",
        action="store_true",
        help="Download assets without sha256 to compute their checksums",
    )
    args = parser.parse_args()

    skills_dir = Path(args.skills_dir)
    if not skills_dir.is_dir():
        print(f"error: skills directory not found: {skills_dir}", file=sys.stderr)
        return 1

    manifest_files = sorted(
        p for p in skills_dir.glob("*.json") if not p.name.startswith("_")
    )

    skills: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    errors: list[str] = []

    for path in manifest_files:
        try:
            skill = validate_and_build_skill(
                path,
                resolve_remote=not args.check,
                compute_missing_sha256=args.compute_sha256,
            )
            if skill["id"] in seen_ids:
                raise ValueError(f"duplicate skill id `{skill['id']}`")
            seen_ids.add(skill["id"])
            skills.append(skill)
        except Exception as exc:
            errors.append(f"{path}: {exc}")

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    index_doc = {
        "schema_version": 1,
        "name": REGISTRY_NAME,
        "description": REGISTRY_DESCRIPTION,
        "updated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "skills": skills,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(index_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Built {out_path} with {len(skills)} skill(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
