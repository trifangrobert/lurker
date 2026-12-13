import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from lurker import repo_tools as rt
from lurker.repos import RepoStore


class RepoToolsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.repo = self.dir / "app"
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.dir)
        for rel, text in {"a.py": "x = 1\n", ".env": "PASS=topsecret\n", "my_credentials.py": "k = 'topsecret'\n",
                          "data/dump.csv": "topsecret\n", "b.py": 'API_KEY = "topsecret12345678"\n'}.items():
            (self.repo / rel).parent.mkdir(exist_ok=True)
            (self.repo / rel).write_text(text)
        self.commit("first")
        (self.repo / ".gitignore").write_text("data/\n")
        self.git("mv", "my_credentials.py", "plain.py")
        self.commit("second")
        rt.config = SimpleNamespace(repos_file=self.dir / "repos.yaml", projects_dir=self.dir,
                                    exclude=[".env*", "*credentials*"])
        RepoStore(rt.config.repos_file, self.dir).add("app")

    def git(self, *args, cwd=None):
        subprocess.run(["git", "-c", "user.name=Ana", "-c", "user.email=a@b.c", *args], cwd=cwd or self.repo, check=True,
                       capture_output=True)

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-qm", msg)

    def test_history_hides_secrets(self):
        first, second = rt.show_commit("app", "HEAD~1"), rt.show_commit("app", "HEAD")
        self.assertIn("+x = 1", first)
        self.assertIn("Ana", first)
        self.assertNotIn("topsecret", first + second)  # excluded, now ignored, masked, and renamed files

    def test_log_and_blame(self):
        self.assertEqual(len(rt.local_commits("app").splitlines()), 2)
        self.assertEqual(len(rt.local_commits("app", file="a.py").splitlines()), 1)
        self.assertIn("Ana", rt.blame("app", "a.py", 1, 1))

    def test_refuses_unsafe_input(self):
        target = self.dir / "written"
        for call in [lambda: rt.show_commit("app", f"--output={target}"),
                     lambda: rt.local_commits("app", ref=f"--output={target}"),
                     lambda: rt.local_commits("app", file="../x"),
                     lambda: rt.show_commit("app", "HEAD:.env"),
                     lambda: rt.blame("app", ".env", 1, 1),
                     lambda: rt.blame("app", "/etc/passwd", 1, 1),
                     lambda: rt.local_commits("other")]:
            with self.assertRaises(ValueError):
                call()
        self.assertFalse(target.exists())

    def test_removed_repo_is_gone_at_once(self):
        RepoStore(rt.config.repos_file, self.dir).remove("app")
        with self.assertRaises(ValueError):
            rt.local_commits("app")

    def test_non_github_repo_says_so(self):
        self.git("remote", "add", "origin", "https://gitlab.com/a/b.git")
        with self.assertRaisesRegex(ValueError, "isn't on GitHub"):
            rt.pull_requests("app")
