"""Valida a comparação com históricos Git reais, sem rede ou código externo."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import compare_upstreams as review


class UpstreamReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Teste local")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.base = self.commit("base.txt", "base\n")
        self.remote = "refs/remotes/upstream-review/example/engine/main"
        self.git("update-ref", self.remote, self.base)
        self.config = {"schema_version": 1, "upstreams": [{"repository": "example/engine", "branch": "main",
                       "reviewed_head": self.base, "decisions": {}}]}

    def git(self, *args):
        return review.git(self.repo, *args)

    def commit(self, name, content, message="Alteração de teste"):
        file = self.repo / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def fork_commit(self):
        self.git("checkout", "-b", "fork", self.base)
        sha = self.commit("core/session_abi.h", "// exemplo\n", "Correção | <script>texto</script>")
        self.git("update-ref", self.remote, sha)
        self.git("checkout", "main")
        return sha

    def compare(self):
        return review.compare(self.repo, self.config, fetch=False)

    def test_unchanged_head_has_no_candidates(self):
        self.assertEqual(self.compare()["new_count"], 0)

    def test_new_commit_and_risk_preserve_worktree(self):
        sha = self.fork_commit()
        (self.repo / "user-work.txt").write_text("preservar", encoding="utf-8")
        before = self.git("status", "--porcelain")
        report = self.compare()
        row, = report["upstreams"][0]["commits"]
        self.assertEqual((row["sha"], row["status"], report["new_count"]), (sha, "novo", 1))
        self.assertIn("ABI, hooks ou compatibilidade por versão", row["risks"])
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertNotIn("<script>", review.markdown(report))
        self.assertIn("&#124;", review.markdown(report))

    def test_existing_ancestor_is_not_new(self):
        self.fork_commit()
        self.git("merge", "--ff-only", "fork")
        self.assertEqual(self.compare()["upstreams"][0]["commits"][0]["status"], "integrado")

    def test_cherry_pick_with_different_sha_is_equivalent(self):
        sha = self.fork_commit()
        self.commit("local.txt", "trabalho local\n")
        self.git("cherry-pick", sha)
        self.assertNotEqual(sha, self.git("rev-parse", "HEAD"))
        self.assertEqual(self.compare()["upstreams"][0]["commits"][0]["status"], "equivalente")

    def test_decision_remains_visible_after_advancing_baseline(self):
        sha = self.fork_commit()
        upstream = self.config["upstreams"][0]
        upstream["reviewed_head"] = sha
        upstream["decisions"][sha] = {"status": "adiado", "reason": "Faltam símbolos."}
        report = self.compare()
        self.assertEqual(report["new_count"], 0)
        self.assertIn("Faltam símbolos.", review.markdown(report))

    def test_rewritten_history_fails_instead_of_reporting_no_changes(self):
        sha = self.fork_commit()
        self.config["upstreams"][0]["reviewed_head"] = sha
        self.git("update-ref", self.remote, self.base)
        with self.assertRaisesRegex(ValueError, "reescrito"):
            self.compare()

    def test_merge_is_not_silently_removed_by_patch_equivalence(self):
        self.fork_commit()
        self.git("checkout", "-b", "other", self.base)
        self.commit("other.txt", "outra linha\n")
        self.git("merge", "--no-edit", "fork")
        merge = self.git("rev-parse", "HEAD")
        self.git("update-ref", self.remote, merge)
        self.git("checkout", "main")
        report = self.compare()
        self.assertEqual(report["new_count"], 3)
        self.assertEqual(report["upstreams"][0]["commits"][-1]["sha"], merge)

    def test_shallow_history_is_rejected(self):
        clone = self.root / "shallow"
        self.git("clone", "--depth", "1", self.repo.as_uri(), str(clone))
        with self.assertRaisesRegex(ValueError, "histórico completo"):
            review.compare(clone, self.config, fetch=False)

    def test_invalid_config_and_missing_reason_are_rejected(self):
        file = self.root / "config.json"
        upstream = self.config["upstreams"][0]
        for repository in ("https://example.invalid/code", "--upload-pack=cmd", "owner/name/extra"):
            upstream["repository"] = repository
            file.write_text(json.dumps(self.config), encoding="utf-8")
            with self.assertRaises(ValueError):
                review.load_config(file)
        upstream["repository"] = "example/engine"
        upstream["decisions"][self.base] = {"status": "integrado", "reason": ""}
        file.write_text(json.dumps(self.config), encoding="utf-8")
        with self.assertRaises(ValueError):
            review.load_config(file)

    def test_network_failure_is_not_reported_as_success(self):
        original = review.git

        def failing_fetch(repo, *args, **kwargs):
            if args[0] == "fetch":
                raise RuntimeError("rede indisponível")
            return original(repo, *args, **kwargs)

        with patch.object(review, "git", side_effect=failing_fetch):
            with self.assertRaisesRegex(RuntimeError, "rede indisponível"):
                review.compare(self.repo, self.config)


if __name__ == "__main__":
    unittest.main()
