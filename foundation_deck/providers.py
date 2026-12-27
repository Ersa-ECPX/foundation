"""Pages that other packages add to Deck, the way modules add to YaST.

A package drops `<data dir>/foundation/pages.d/<name>.json`:

    {"name": "intelligence", "title": "Intelligence", "icon": "starred-symbolic", "section": "System",
     "description": "One line under the title.", "search": "words the sidebar search finds it by",
     "bus_name": "org.example.Thing1", "object_path": "/org/example/Thing"}

and serves `org.ersa.Deck.Provider1` at that name on the session bus: `Describe() -> s` (the page as JSON), `Set(s id, v value)`,
`Run(s id)`, the signal `Changed` and, while something
runs, `Progress(s id, d fraction, s text)` (a fraction below zero is unknown) which moves a progress row without redrawing. The page is {"message": "", "description": "", "groups": [{"title", "rows": [row]}]}; a row
is {"kind": "switch" | "choice" | "entry" | "action" | "file" | "progress", "id", "title", "subtitle", "value", "choices": [[id, label]],
"label", "sensitive", "destructive", "confirm", "patterns"}. Deck draws the rows and passes changes back; it decides nothing.
No GTK here."""

import json
import os
import re

INTERFACE = "org.ersa.Deck.Provider1"
KINDS = ("switch", "choice", "entry", "action", "file", "progress")


def directories(environ=os.environ):
    home = environ.get("XDG_DATA_HOME") or os.path.join(environ.get("HOME", "/"), ".local/share")
    system = (environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return [os.path.join(base, "foundation", "pages.d") for base in [home, *system] if base]


def valid(manifest):
    return (isinstance(manifest, dict)
            and all(isinstance(manifest.get(key), str) and manifest[key] for key in ("name", "title", "bus_name", "object_path"))
            and re.fullmatch(r"[a-z][a-z0-9-]*", manifest["name"]) is not None
            and re.fullmatch(r"[A-Za-z_][\w-]*(\.[A-Za-z_][\w-]*)+", manifest["bus_name"]) is not None
            and re.fullmatch(r"(/\w+)+", manifest["object_path"]) is not None)


def installed(taken=(), paths=None):
    """The manifests, by name. The first directory wins; a broken file or a name Deck already uses is left out."""
    found = {}
    for directory in directories() if paths is None else paths:
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(directory, name), encoding="utf-8") as handle:
                    manifest = json.load(handle)
            except (OSError, ValueError):
                continue
            if valid(manifest) and manifest["name"] not in taken:
                found.setdefault(manifest["name"], manifest)
    return found


def parse(text):
    """A Describe() answer as groups of rows Deck can draw; anything else in it is dropped."""
    try:
        page = json.loads(text)
    except ValueError:
        page = None
    if not isinstance(page, dict):
        page = {}
    groups = []
    for group in page.get("groups") or []:
        rows = [row for row in (group.get("rows") or []) if isinstance(row, dict) and row.get("kind") in KINDS
                and isinstance(row.get("id"), str)]
        groups.append({"title": str(group.get("title") or ""), "rows": rows})
    return {"message": str(page.get("message") or ""), "description": str(page.get("description") or ""), "groups": groups}
