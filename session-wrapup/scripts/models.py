"""Model specs and prices from models.dev, cached for 7 days."""
import json
import os
import time
import urllib.request

from util import cache_dir, read_json, write_json

URL = "https://models.dev/api.json"
MAX_AGE = 7 * 24 * 3600


def _slim(api):
    out = {}
    for pid, prov in api.items():
        if not isinstance(prov, dict):
            continue
        models = {}
        for mid, m in (prov.get("models") or {}).items():
            models[mid] = {k: m.get(k) for k in ("name", "limit", "cost", "open_weights", "reasoning")}
        out[pid] = {"name": prov.get("name"), "models": models}
    return out


def catalogue(path=None, offline=False):
    """Return (catalogue, note). Refreshes the cache when older than 7 days."""
    path = path or os.path.join(cache_dir(), "models.json")
    cached = read_json(path)
    fresh = cached and time.time() - cached.get("fetched", 0) < MAX_AGE
    if fresh or offline:
        return (cached or {}).get("providers", {}), None if cached else "models.dev not cached"
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "session-wrapup"})
        with urllib.request.urlopen(req, timeout=20) as r:
            providers = _slim(json.load(r))
        write_json(path, {"fetched": time.time(), "providers": providers})
        return providers, None
    except (OSError, ValueError) as e:
        if cached:
            return cached.get("providers", {}), "models.dev unreachable, using cache"
        return {}, "models.dev unreachable (%s)" % e.__class__.__name__


def find(cat, provider, model):
    """Look up a model: exact provider first, then any provider by id or id suffix."""
    if not model:
        return None
    if provider in cat and model in cat[provider]["models"]:
        return dict(cat[provider]["models"][model], provider=provider)
    short = model.split("/")[-1]
    for pref in ("anthropic", "openai", "google", "openrouter"):
        if pref in cat:
            for mid in (model, short):
                if mid in cat[pref]["models"]:
                    return dict(cat[pref]["models"][mid], provider=pref)
    for pid, prov in cat.items():
        for mid, m in prov["models"].items():
            if mid == model or mid.split("/")[-1] == short:
                return dict(m, provider=pid)
    return None


def provider_name(cat, pid):
    return (cat.get(pid) or {}).get("name") or pid


def request_cost(spec, r):
    """USD for one request from per-million prices, or None if unpriced."""
    c = (spec or {}).get("cost")
    if not c:
        return None
    return (r["input"] * (c.get("input") or 0) + r["output"] * (c.get("output") or 0)
            + r["cache_read"] * (c.get("cache_read") or c.get("input") or 0)
            + r["cache_write"] * (c.get("cache_write") or c.get("input") or 0)) / 1_000_000
