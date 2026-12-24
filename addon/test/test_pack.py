"""The file you download, and the rules for the workflows that make it."""
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ADDON / "tools"))
import pack  # noqa: E402

GUID = "pc-watcher-tabs@tealamore"


class Packing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "a.zip"

    def manifest(self, build):
        self.assertEqual(pack.pack(self.file, build), json.loads(zipfile.ZipFile(self.file).read("manifest.json"))["version"])
        return json.loads(zipfile.ZipFile(self.file).read("manifest.json"))

    def test_everything_the_add_on_uses_and_nothing_else(self):
        pack.pack(self.file)
        inside = set(zipfile.ZipFile(self.file).namelist())
        own = {path.name for path in ADDON.iterdir() if path.suffix in (".js", ".html", ".css", ".json")}
        self.assertEqual(inside, own)

    def test_the_build_number_ends_the_version_and_changes_nothing_else(self):
        source = json.loads((ADDON / "manifest.json").read_text())
        packed = self.manifest(12)
        self.assertEqual(packed["version"], source["version"].rsplit(".", 1)[0] + ".12")
        self.assertEqual(packed | {"version": 0}, source | {"version": 0})

    def test_a_newer_build_replaces_an_older_one(self):
        # Firefox does that only when the ID stays the same and the version is higher.
        versions = []
        for build in (9, 10, 123):
            packed = self.manifest(build)
            self.assertEqual(packed["browser_specific_settings"]["gecko"]["id"], GUID)
            versions.append(tuple(int(number) for number in packed["version"].split(".")))
        self.assertEqual(versions, sorted(set(versions)))

    def test_the_update_address(self):
        address = "https://home.example.ts.net/updates/addon.json"
        pack.pack(self.file, 3, address)
        packed = json.loads(zipfile.ZipFile(self.file).read("manifest.json"))
        self.assertEqual(packed["browser_specific_settings"]["gecko"].pop("update_url"), address)
        self.assertEqual(packed, self.manifest(3))   # and nothing else is different
        for wrong in ("http://home.example.ts.net/updates/addon.json", "https://home.example.ts.net/", "https://home/updates/addon.json",
                      "https://me@home.example.ts.net/updates/addon.json", address + "?x", address + "\n", "https://192.168.0.1"):
            with self.assertRaises(ValueError, msg=wrong):
                pack.pack(self.file, 3, wrong)

    def test_the_same_code_gives_the_same_file(self):
        pack.pack(self.file, 3)
        first = self.file.read_bytes()
        pack.pack(self.file, 3)
        self.assertEqual(self.file.read_bytes(), first)


class Workflows(unittest.TestCase):
    """Only what's on main may make a release, and a pull request can't get more rights."""

    def test_the_rules(self):
        folder = ADDON.parent / ".github" / "workflows"
        for path in folder.glob("*.yml"):
            text = path.read_text()
            self.assertNotIn("pull_request_target", text)
            self.assertRegex(text, r"\npermissions:(\n  contents: read| \{\})\n")
            for used in re.findall(r"uses: (\S+)", text):
                self.assertRegex(used, r"@[0-9a-f]{40}$")
            # Every job that can change something runs on main only.
            for job in re.split(r"\n  (?=\w+:\n)", text.partition("\njobs:")[2]):
                if ": write" in job:
                    self.assertRegex(job, r"\n    if: [^\n]*github\.ref == 'refs/heads/main'")
                    self.assertNotIn("||", job)


if __name__ == "__main__":
    unittest.main()
