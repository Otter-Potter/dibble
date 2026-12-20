import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy import update


class Deployment(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(update, "STATE", self.state))
        self.sha = "b" * 40

    def test_only_latest_successful_push_to_main(self):
        record = dict(id=1, head_sha=self.sha, head_branch="main", event="push",
                      head_repository={"full_name": update.REPO}, conclusion="success")
        with patch.object(update, "urlopen") as get:
            read = get.return_value.__enter__.return_value.read
            read.return_value = json.dumps({"workflow_runs": [record]})
            self.assertTrue(update.verified(self.sha))
            for change in [dict(conclusion=None), dict(conclusion="failure"), dict(event="pull_request"),
                           dict(head_branch="topic"), dict(head_sha="e"*40),
                           dict(head_repository={"full_name": "other/dibble"})]:
                read.return_value = json.dumps({"workflow_runs": [record, dict(record, id=2, **change)]})
                self.assertFalse(update.verified(self.sha))

    def test_only_exact_merged_pr_for_main(self):
        pr = dict(merged_at="timestamp", merge_commit_sha=self.sha,
                  base=dict(ref="main", repo=dict(full_name=update.REPO)))
        with patch.object(update, "urlopen") as get:
            read = get.return_value.__enter__.return_value.read
            for entries in ([], [dict(pr, merged_at=None)], [dict(pr, merge_commit_sha="c" * 40)],
                            [dict(pr, base=dict(pr["base"], ref="dev"))]):
                read.return_value = json.dumps(entries)
                self.assertFalse(update.merged(self.sha))
            read.return_value = json.dumps([pr])
            self.assertTrue(update.merged(self.sha))

    def test_failure_restores_previous_and_quarantines_revision(self):
        with (patch.object(update, "head", return_value=self.sha),
              patch.object(update, "verified", return_value=True),
              patch.object(update, "merged", return_value=True),
              patch.object(update, "run", side_effect=["cid", "", "REVIEW_URL=https://example.org",
                                                       "old-image", "cid", "", "cid", ""]),
              patch.object(update, "build") as build, patch.object(update, "backup") as backup,
              patch.object(update, "activate", side_effect=[RuntimeError("unhealthy"), None]) as switch):
            with self.assertRaisesRegex(RuntimeError, "unhealthy"):
                update.deploy()
            update.deploy()
            backup.assert_called_once_with("cid", self.sha)
            build.assert_called_once()
            self.assertEqual([call.args[0] for call in switch.call_args_list],
                             ["dibble-release:" + self.sha, "dibble-release:previous"])

    def test_unchanged_or_unverified_never_builds(self):
        with (patch.object(update, "head", return_value=self.sha),
              patch.object(update, "run", side_effect=["cid", self.sha, "cid", ""]),
              patch.object(update, "verified", return_value=False) as gate,
              patch.object(update, "build") as build):
            update.deploy()
            update.deploy()
            gate.assert_called_once()
            build.assert_not_called()
