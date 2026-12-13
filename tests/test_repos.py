import subprocess
import tempfile
import unittest
from pathlib import Path

from lurker.repos import mask_secrets, sync_all

EXCLUDE = [".env*", "*credentials*", "*secret*"]


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src, self.ws = Path(tmp.name).resolve() / "src", Path(tmp.name).resolve() / "ws"
        files = {"a.py": "x = 1", "pkg/b.py": "y", "pkg/credentials.py": "k", "Secrets/c.py": "k",
                 ".env": "k", "env.zip": "k", "new.py": "untracked", ".gitignore": "env.zip\n.env\n"}
        for rel, text in files.items():
            (self.src / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.src / rel).write_text(text)
        (self.src / "link.py").symlink_to(self.src / ".env")
        subprocess.run(["git", "init", "-q", str(self.src)], check=True)
        subprocess.run(["git", "-C", str(self.src), "add", "a.py", "pkg", "Secrets", "link.py"], check=True)

    def copied(self):
        sync_all({"r": self.src}, EXCLUDE, self.ws)
        return {str(p.relative_to(self.ws / "r")) for p in (self.ws / "r").rglob("*") if p.is_file()}

    def test_only_safe_files_are_copied(self):
        self.assertEqual(self.copied(), {"a.py", "pkg/b.py", "new.py", ".gitignore"})

    def test_edits_and_deletions_are_picked_up(self):
        self.copied()
        (self.src / "a.py").write_text("x = 2")
        (self.src / "new.py").unlink()
        self.assertNotIn("new.py", self.copied())
        self.assertEqual((self.ws / "r/a.py").read_text(), "x = 2")

    def test_removed_repo_is_deleted(self):
        self.copied()
        sync_all({}, EXCLUDE, self.ws)
        self.assertEqual(list(self.ws.iterdir()), [])


class MaskTest(unittest.TestCase):
    def test_masks_literals_only(self):
        for text, want in [
            (b'API_KEY = "abcdef1234567890"', b'API_KEY = "<hidden>"'),
            (b'"token": "abcdef1234567890"', b'"token": "<hidden>"'),
            (b"mongodb://bob:hunter2hunter2@host", b"mongodb://bob:<hidden>@host"),
            (b"https://discord.com/api/webhooks/123/abc-D", b"https://discord.com/api/webhooks/<hidden>"),
            (b'api_key = os.environ["API_KEY"]', b'api_key = os.environ["API_KEY"]'),
            (b'f"https://{c.user}:{c.password}@{c.url}"', b'f"https://{c.user}:{c.password}@{c.url}"'),
        ]:
            self.assertEqual(mask_secrets(text), want)


if __name__ == "__main__":
    unittest.main()
