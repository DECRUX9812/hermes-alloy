"""Hermes plugin-catalog access and intent search.

The catalog is public data, but Alloy still treats it as untrusted input: size is
capped, malformed entries are ignored, and cache writes are atomic.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import store

LIVE_CATALOG_URL = "https://hermes-agent.nousresearch.com/docs/api/plugin-catalog.json"
MAX_CATALOG_BYTES = 32 * 1024 * 1024
DEFAULT_TTL_SECONDS = 6 * 60 * 60
_TOKEN = re.compile(r"[a-z0-9][a-z0-9_-]{1,}")
_SHA40 = re.compile(r"^[0-9a-fA-F]{40}$")

_ALLOWED_REDIRECT_HOSTS = {
    "hermes-agent.nousresearch.com",
    "nousresearch.github.io",
}

_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you",
    "all", "any", "each", "every", "through", "agent", "agents", "hermes", "plugin",
    "plugins", "tool", "tools", "use", "uses", "using", "user", "users", "local",
    "disclosure", "server", "mcp", "api", "json", "package", "configuration",
}


def _tokens(text: str) -> list[str]:
    return [tok for tok in _TOKEN.findall((text or "").lower()) if len(tok) > 2 and tok not in _STOP]


def token_set(text: str) -> set[str]:
    return set(_tokens(text))


class _RedirectGuard(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        parsed = urllib.parse.urlparse(newurl)
        host = parsed.netloc.lower()
        if parsed.scheme != "https" or host not in _ALLOWED_REDIRECT_HOSTS:
            raise urllib.error.HTTPError(req.full_url, code, f"redirect to unallowed catalog URL {newurl}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_catalog(url: str = LIVE_CATALOG_URL, timeout: float = 20.0) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("catalog URL must be https")
    opener = urllib.request.build_opener(_RedirectGuard)
    request = urllib.request.Request(url, headers={"User-Agent": "hermes-alloy/0.1"})
    with opener.open(request, timeout=timeout) as response:
        payload = response.read(MAX_CATALOG_BYTES + 1)
    if len(payload) > MAX_CATALOG_BYTES:
        raise ValueError("catalog response is too large")
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError("catalog response has no entries list")
    return data


def _read_catalog_file(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError(f"{path} is not a plugin-catalog JSON file")
    return data


def cache_path() -> Path:
    return store.cache_dir() / "plugin-catalog.json"


def catalog_path_from(value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value).expanduser()
    return path if path.is_file() else None


def load_catalog(
    *,
    refresh: bool = False,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    url: str = LIVE_CATALOG_URL,
    catalog_path: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load catalog entries plus provenance metadata.

    A local file wins when supplied (tests and offline review). Otherwise use a
    fresh cache, fetch the live catalog, and fall back to a stale cache.
    """
    local = catalog_path_from(catalog_path)
    if local is not None:
        data = _read_catalog_file(local)
        return _clean_entries(data.get("entries")), {
            "source": "file",
            "path": str(local),
            "stale": False,
            "generated_at": data.get("generated_at"),
            "entry_count": len(data.get("entries") or []),
        }

    path = cache_path()
    cached = None
    age = None
    if path.is_file():
        try:
            cached = _read_catalog_file(path)
            age = max(0, int(time.time() - path.stat().st_mtime))
        except Exception:
            cached = None
    if cached is not None and not refresh and age is not None and age <= ttl_seconds:
        return _clean_entries(cached.get("entries")), {
            "source": "cache",
            "path": str(path),
            "age_seconds": age,
            "stale": False,
            "generated_at": cached.get("generated_at"),
            "entry_count": len(cached.get("entries") or []),
        }

    fetch_error = None
    try:
        data = fetch_catalog(url)
        store.atomic_write_json(path, data)
        return _clean_entries(data.get("entries")), {
            "source": "live",
            "path": str(path),
            "url": url,
            "age_seconds": 0,
            "stale": False,
            "generated_at": data.get("generated_at"),
            "entry_count": len(data.get("entries") or []),
        }
    except Exception as exc:  # network/catalog failure; stale cache is better than nothing
        fetch_error = f"{type(exc).__name__}: {exc}"

    if cached is not None:
        return _clean_entries(cached.get("entries")), {
            "source": "stale-cache",
            "path": str(path),
            "age_seconds": age,
            "stale": True,
            "warning": fetch_error,
            "generated_at": cached.get("generated_at"),
            "entry_count": len(cached.get("entries") or []),
        }
    raise RuntimeError(f"could not load plugin catalog: {fetch_error}")


def _clean_entries(raw_entries: Iterable[Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        repo = str(raw.get("repo") or "").strip()
        if not name or not repo:
            continue
        entry = dict(raw)
        entry["name"] = name
        entry["repo"] = repo
        entry["description"] = str(entry.get("description") or "")
        entry["title"] = str(entry.get("title") or name)
        entry["category"] = str(entry.get("category") or "")
        entry["tier"] = str(entry.get("tier") or "community")
        entry["capabilities"] = entry.get("capabilities") if isinstance(entry.get("capabilities"), dict) else {}
        entries.append(entry)
    return entries


def by_name(entries: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(e.get("name")): dict(e) for e in entries if e.get("name")}


def entry_capability_list(entry: Mapping[str, Any], key: str) -> list[str]:
    capabilities = entry.get("capabilities") if isinstance(entry.get("capabilities"), Mapping) else {}
    value = capabilities.get(key) or entry.get(key) or []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _document_text(entry: Mapping[str, Any]) -> str:
    caps = entry.get("capabilities") or {}
    cap_text = " ".join(
        " ".join(entry_capability_list(entry, key))
        for key in ("provides_tools", "provides_hooks", "provides_middleware", "requires_env")
        if caps
    )
    return " ".join(
        str(entry.get(key) or "")
        for key in ("name", "title", "category", "description", "maintainer")
    ) + " " + cap_text


def _idf(entries: list[dict[str, Any]]) -> dict[str, float]:
    df: Counter[str] = Counter()
    for entry in entries:
        df.update(token_set(_document_text(entry)))
    total = max(1, len(entries))
    return {tok: math.log((total + 1) / (count + 0.5)) for tok, count in df.items()}


def score_entry(intent: str, entry: Mapping[str, Any], idf: Mapping[str, float]) -> tuple[float, list[str]]:
    query_tokens = token_set(intent)
    if not query_tokens:
        return 0.0, []
    name = str(entry.get("name") or "").lower()
    title = str(entry.get("title") or "").lower()
    category = str(entry.get("category") or "").lower()
    desc = str(entry.get("description") or "").lower()
    tools = [x.lower() for x in entry_capability_list(entry, "provides_tools")]
    hooks = [x.lower() for x in entry_capability_list(entry, "provides_hooks")]
    env = [x.lower() for x in entry_capability_list(entry, "requires_env")]
    doc_tokens = token_set(_document_text(entry))

    score = 0.0
    reasons: list[str] = []
    for tok in query_tokens:
        weight = idf.get(tok, 1.0)
        if tok not in doc_tokens:
            continue
        points = weight
        if tok in name.replace("-", "_") or tok in name:
            points += weight * 2.2
            reasons.append(f"name:{tok}")
        if tok in title:
            points += weight * 0.9
        if tok in category:
            points += weight * 0.8
            reasons.append(f"category:{category}")
        if any(tok in tool for tool in tools):
            points += weight * 1.4
            reasons.append("tool-match")
        if any(tok in hook for hook in hooks):
            points += weight * 0.7
        if any(tok in var for var in env):
            points += weight * 0.5
        score += points
    phrase = " ".join(sorted(query_tokens))
    normal_desc = " ".join(sorted(token_set(desc)))
    if len(query_tokens) > 1 and phrase and phrase in normal_desc:
        score += 4.0
        reasons.append("strong-phrase")
    coverage = len(query_tokens & doc_tokens) / len(query_tokens)
    score *= 0.35 + 0.65 * coverage
    if coverage >= 0.8:
        reasons.append("broad-coverage")
    elif coverage < 0.4:
        reasons.append("partial-coverage")
    if entry.get("tier") == "official":
        score += 0.25
        reasons.append("official")
    return round(score, 4), sorted(set(reasons))


def search_entries(
    entries: list[dict[str, Any]],
    intent: str,
    *,
    limit: int = 8,
    category: str = "",
    tier: str = "",
    installed: set[str] | None = None,
) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit or 8), 25))
    installed = installed or set()
    category_l = category.lower().strip()
    tier_l = tier.lower().strip()
    filtered = []
    for entry in entries:
        if category_l and str(entry.get("category") or "").lower() != category_l:
            continue
        if tier_l and str(entry.get("tier") or "").lower() != tier_l:
            continue
        filtered.append(entry)
    idf = _idf(filtered)
    ranked = []
    for entry in filtered:
        score, reasons = score_entry(intent, entry, idf)
        if score <= 0:
            continue
        caps = entry.get("capabilities") or {}
        ranked.append({
            "name": entry.get("name"),
            "title": entry.get("title"),
            "score": score,
            "reasons": reasons,
            "tier": entry.get("tier"),
            "category": entry.get("category"),
            "version": entry.get("version"),
            "repo": entry.get("repo"),
            "sha": entry.get("sha"),
            "subdir": entry.get("subdir") or "",
            "installed": entry.get("name") in installed,
            "provides_tools": caps.get("provides_tools") or [],
            "provides_hooks": caps.get("provides_hooks") or [],
            "requires_env": caps.get("requires_env") or [],
            "description": _compact(str(entry.get("description") or ""), 360),
        })
    ranked.sort(key=lambda item: (-float(item["score"]), str(item["name"])))
    return ranked[:limit]


def _compact(text: str, limit: int) -> str:
    compacted = re.sub(r"\s+", " ", text).strip()
    if len(compacted) <= limit:
        return compacted
    return compacted[: max(0, limit - 1)].rstrip() + "…"


def valid_sha(value: str) -> bool:
    return bool(_SHA40.match(value or ""))
