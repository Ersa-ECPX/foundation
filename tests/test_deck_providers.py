"""Pages other packages add to Deck: which manifests are taken, and what of a page description is drawn."""

import json
import os
import tempfile
import unittest

import support  # noqa: F401

from foundation_deck import providers

GOOD = {"name": "thing", "title": "Thing", "bus_name": "org.example.Thing1", "object_path": "/org/example/Thing"}


class Providers(unittest.TestCase):
    def test_broken_taken_and_unsafe_manifests_are_left_out(self):
        with tempfile.TemporaryDirectory() as directory:
            def write(name, content):
                with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
                    handle.write(content)
            write("a.json", json.dumps(GOOD))
            write("b.json", "{not json")
            write("c.json", json.dumps({**GOOD, "name": "overview"}))
            write("d.json", json.dumps({**GOOD, "name": "bad", "object_path": "no"}))
            self.assertEqual(list(providers.installed({"overview"}, [directory, "/nowhere"])), ["thing"])

    def test_only_known_rows_are_drawn(self):
        page = providers.parse(json.dumps({"groups": [{"title": "A", "rows": [
            {"kind": "switch", "id": "on"}, {"kind": "script", "id": "x"}, {"kind": "action"}]}]}))
        self.assertEqual(page["groups"][0]["rows"], [{"kind": "switch", "id": "on"}])
        self.assertEqual(providers.parse("nonsense")["groups"], [])


if __name__ == "__main__":
    unittest.main()
