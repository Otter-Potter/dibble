import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_reviews import SETTINGS

import review
from backup import backup
from desk import create
from model import connect


class Client(unittest.TestCase):
    def test_upgrade_adds_each_missing_section_once(self):
        previous = "Custom rules\n" + review.MARKER + "\nExisting review process"
        addition = review.missing_rules(previous)
        self.assertIn("Would you like to review this change in Dibble?", review.CONFIRM_RULES)
        self.assertNotIn(review.MARKER, addition)
        self.assertIn(review.PR_RULES, addition)
        self.assertIn(review.CONFIRM_RULES, addition)
        self.assertEqual(review.missing_rules(previous + review.CONFIRM_RULES + review.CHOICE_RULES), review.PR_RULES)
        self.assertEqual(review.missing_rules(previous + addition), "")

    def test_existing_confirmation_gets_only_the_interactive_question_guidance(self):
        existing = "\n".join((review.BASE_RULES, review.PR_RULES, review.CONFIRM_RULES))
        addition = review.missing_rules(existing)
        self.assertEqual(addition, review.CHOICE_RULES)
        self.assertIn("clickable “Yes” and “No”", addition)
        self.assertIn("plain text", addition)
        self.assertIn("dismissal or timeout never counts as consent", addition)
        self.assertEqual(review.missing_rules(existing + addition), "")

    def test_init_preserves_existing_project_instructions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            guide = root / "AGENTS.md"
            guide.write_text("Existing instructions")
            seen = []

            def post(req, **kwargs):
                seen.append(req)
                if req.data:
                    return io.BytesIO(b'{"slug":"example"}')
                return io.BytesIO(
                    b'{"projects":[]}'
                    if len(seen) == 1
                    else b'{"projects":[{"slug":"example","repo":""}]}'
                )

            def git(*args):
                return str(root) if args[0] == "rev-parse" else ""

            with (
                patch("review.build_opener") as client,
                patch("review.git", git),
                patch.dict(
                    "os.environ", REVIEW_TOKEN="private-test-key", REVIEW_URL="https://reviews.example"
                ),
                patch("sys.argv", ["review.py", "init", "--name", "Example", "--instructions"]),
                redirect_stdout(io.StringIO()),
            ):
                client.return_value.open.side_effect = post
                review.main()
                review.main()
            self.assertEqual(json.loads((root / ".dibble.json").read_text()), {"project": "example"})
            self.assertTrue(guide.read_text().startswith("Existing instructions"))
            self.assertEqual(guide.read_text().count("dibble:default"), 1)
            self.assertEqual(guide.read_text().count(review.PR_MARKER), 1)
            self.assertEqual(guide.read_text().count(review.CONFIRM_MARKER), 1)
            self.assertIn(review.CONFIRM_RULES, guide.read_text())
            self.assertNotIn("private-test-key", guide.read_text())
            self.assertEqual(len(seen), 3)

    def test_export_removes_credentials_from_copy_only(self):
        with TemporaryDirectory() as temp:
            app = create(temp, settings=SETTINGS)
            path = app.state.database
            db = connect(path)
            db.execute("INSERT INTO sessions VALUES ('token',123,'owner')")
            db.execute("INSERT INTO projects VALUES ('example','Example','','','api-key',100)")
            db.commit()
            out = Path(temp) / "backup.sqlite3"
            backup(path, out)
            copy = connect(out)
            self.assertIsNone(copy.execute("SELECT keyhash FROM projects").fetchone()[0])
            self.assertFalse(copy.execute("SELECT * FROM sessions").fetchall())
            self.assertEqual(db.execute("SELECT keyhash FROM projects").fetchone()[0], "api-key")
            self.assertTrue(db.execute("SELECT * FROM sessions").fetchall())
            copy.close()
            db.close()

    def test_agent_specific_files_and_skill(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            guide = root / ".github/copilot-instructions.md"
            guide.parent.mkdir()
            previous = (
                "# Existing rules\n<!-- dibble:default -->\nCustom reviews\n"
                "<!-- dibble:pull-requests -->\nCustom PRs"
            )
            guide.write_text(previous)
            with (
                patch("review.build_opener") as client,
                patch("review.git", side_effect=lambda *a: str(root) if a[0] == "rev-parse" else ""),
                patch.dict(
                    "os.environ", REVIEW_TOKEN="secret-test", REVIEW_URL="https://reviews.example"
                ),
                patch(
                    "sys.argv",
                    [
                        "review.py",
                        "--project",
                        "sample",
                        "init",
                        "--agent",
                        "copilot",
                        "--skill",
                        "--instructions",
                    ],
                ),
                redirect_stdout(io.StringIO()),
            ):
                client.return_value.open.side_effect = lambda *a, **kw: io.BytesIO(
                    b'{"projects":[{"slug":"sample","repo":""}]}'
                )
                review.main()
                review.main()
                self.assertFalse((root / "AGENTS.md").exists())
                upgraded = guide.read_text()
                self.assertTrue(upgraded.startswith(previous))
                expected = review.CONFIRM_RULES + "\n" + review.CHOICE_RULES
                self.assertEqual(upgraded[len(previous):].strip(), expected.strip())
                path = root / ".github/skills/dibble/SKILL.md"
                self.assertTrue(path.read_text().startswith("---\nname: dibble"))
                path.write_text("Owner modified instructions")
                with self.assertRaises(SystemExit):
                    review.main()
                self.assertEqual(path.read_text(), "Owner modified instructions")
                target = root / "unsafe"
                target.symlink_to(root / ".github", target_is_directory=True)
                with self.assertRaises(SystemExit):
                    review.safe_file(root, "unsafe/secret")
