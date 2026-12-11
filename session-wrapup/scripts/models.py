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
    """The models.dev entry for exactly this provider + model, or None. No guessing across providers."""
    if not provider or not model:
        return None
    entry = (cat.get(provider) or {}).get("models", {}).get(model)
    return dict(entry, provider=provider) if entry else None


def provider_name(cat, pid):
    return (cat.get(pid) or {}).get("name") or pid


PRICED = (("input", "input"), ("output", "output"), ("cache_read", "cache_read"), ("cache_write", "cache_write"))


def request_cost(spec, r):
    """USD for one request from per-million prices, or None when any used token kind has no price."""
    c = (spec or {}).get("cost")
    if not c:
        return None
    total = 0.0
    for tokens_key, price_key in PRICED:
        if r[tokens_key]:
            if c.get(price_key) is None:
                return None
            total += r[tokens_key] * c[price_key]
    return total / 1_000_000
