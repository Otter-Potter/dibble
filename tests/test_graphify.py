import importlib.util
import os
import subprocess
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / "tools/graphify/refresh.py"
spec = importlib.util.spec_from_file_location("graphify_refresh", script)
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


class Graphify(unittest.TestCase):
    def test_snapshot_only_reads_committed_source_blobs(self):
        def git(*args):
            return subprocess.check_output(["git", *args], text=True).strip()

        repo = self.enterContext(TemporaryDirectory())
        self.enterContext(chdir(repo))
        self.enterContext(patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))
        git("init", "-q", "--template=")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.invalid")
        sources = {"desk.py", "web/sample file.js", "schema.sql"}
        excluded = {".env", "app.pem", "data/backup.sql", "graphify-out/graph.html"}
        for name in sources | excluded:
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("committed")
        Path("link.py").symlink_to(".env")
        git("add", ".")
        git("commit", "-qm", "Fixture")
        revision = git("rev-parse", "HEAD")
        Path("desk.py").write_text("staged")
        git("add", "desk.py")
        Path("web/sample file.js").write_text("unstaged")
        Path("untracked.py").write_text("private")

        target = Path.cwd() / "snapshot"
        target.mkdir()
        refresh.snapshot(revision, target)
        files = {p.relative_to(target).as_posix(): p.read_text() for p in target.rglob("*") if p.is_file()}
        self.assertEqual(files, dict.fromkeys(sources, "committed"))
        self.assertFalse((target / "link.py").is_symlink())

    def test_freshness_requires_exact_revision_and_intact_outputs(self):
        output = Path(self.enterContext(TemporaryDirectory()))
        revision = "a" * 40
        artifacts = [output / name for name in ("graph.json", "graph.html", "GRAPH_REPORT.md")]
        for path in artifacts:
            path.write_text("{}")
        self.assertFalse(refresh.current(output, revision))
        refresh.write_stamp(output, revision)
        self.assertTrue(refresh.current(output, revision))
        self.assertFalse(refresh.current(output, "b" * 40))
        for path in artifacts:
            with self.subTest(artifact=path.name):
                path.write_text("[]")
                self.assertFalse(refresh.current(output, revision))
                path.unlink()
                self.assertFalse(refresh.current(output, revision))
                path.write_text("{}")
        stamp, = set(output.iterdir()).difference(artifacts)
        stamp.write_text("truncated {")
        self.assertFalse(refresh.current(output, revision))
