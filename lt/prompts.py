"""Saved prompts ("recipes") the student writes, and what they produce. Everything is a small file in the notes folder, on this computer only."""
import json
import re
import secrets
from datetime import datetime

from . import config
from .store import _atomic_write

DEFAULT_RECIPES = [
    {"id": "revision-pack", "name": "Revision pack",
     "prompt": "Write a one-page revision pack: the key points grouped by topic, every definition, every formula with a one-line example, and the points most likely to be examined. Keep it short."},
    {"id": "formulas", "name": "Formulas and journal entries",
     "prompt": "List every formula, ratio, calculation method and journal entry. For each one give the formula or entry itself and one line on when to use it."},
    {"id": "glossary", "name": "Glossary",
     "prompt": "Make a glossary of every technical term, accounting standard and acronym, each with a plain one-line meaning."},
]
MAX_RECIPES, MAX_NAME, MAX_PROMPT = 30, 80, 4000


def _read():
    try:
        d = json.loads((config.DATA_DIR / "prompts.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _atomic_write(config.DATA_DIR / "prompts.json", json.dumps(d, indent=2, ensure_ascii=False))


def recipes():
    """The student's saved prompts. Until they change them, the starter examples."""
    saved = _read().get("recipes")
    return saved if isinstance(saved, list) else [dict(r) for r in DEFAULT_RECIPES]


def save_recipes(items):
    """Keep what the student sent, tidied: needs a name and a prompt, gets an id if new. Returns the saved list."""
    out, seen = [], set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        name, prompt = str(it.get("name") or "").strip()[:MAX_NAME], str(it.get("prompt") or "").strip()[:MAX_PROMPT]
        if not name or not prompt:
            continue
        rid = str(it.get("id") or "")
        if not re.fullmatch(r"[a-z0-9-]{1,40}", rid) or rid in seen:
            rid = secrets.token_hex(4)
        seen.add(rid)
        out.append({"id": rid, "name": name, "prompt": prompt})
    out = out[:MAX_RECIPES]
    d = _read()
    d["recipes"] = out
    _write(d)
    return out


# ---- what a saved prompt produced
RESULT_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")


def _results_dir():
    return config.DATA_DIR / "results"


def save_result(recipe_name, scope, target, title, text):
    """scope is 'note' (target = the note's folder name) or 'module' (target = the module name)."""
    now = datetime.now()
    rid = f"{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    rec = {"id": rid, "recipe": recipe_name, "scope": scope, "target": target, "title": title,
           "created": now.isoformat(timespec="seconds"), "text": text}
    _results_dir().mkdir(parents=True, exist_ok=True)
    _atomic_write(_results_dir() / f"{rid}.json", json.dumps(rec, ensure_ascii=False))
    return rec


def list_results(scope, target):
    out = []
    for f in sorted(_results_dir().glob("*.json"), reverse=True) if _results_dir().exists() else []:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("scope") == scope and rec.get("target") == target:
            out.append(rec)
    return out


def delete_result(rid):
    f = _results_dir() / f"{rid}.json"
    if not RESULT_ID.fullmatch(rid) or not f.exists():
        raise ValueError("That result is already gone.")
    f.unlink()
