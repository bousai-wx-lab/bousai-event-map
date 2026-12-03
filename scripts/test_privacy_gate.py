#!/usr/bin/env python3
"""Regression checks for the release privacy gate scanners."""

from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).with_name("privacy_gate.py")
SPEC = importlib.util.spec_from_file_location("release_privacy_gate", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise SystemExit("privacy gate module could not be loaded")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
SOURCE_ROOT = MODULE.ROOT


class GitObjectTests(unittest.TestCase):
    def setUp(self):
        # Outside the public tree, inside the owning tool's working directory.
        self.temp = tempfile.TemporaryDirectory(prefix=".privacy-regression-", dir=SOURCE_ROOT.parent)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(setattr, MODULE, "ROOT", SOURCE_ROOT)
        MODULE.ROOT = self.root
        self.git("init", "--quiet", "--initial-branch=main")
        email = "41898282+github-actions[bot]" + "@" + "users.noreply.github.com"
        self.identity = f"github-actions[bot] <{email}>"
        self.allow = {
            "allowed_git_identities": [{"name": "github-actions[bot]", "email": email}],
            "allowed_external_hosts": [], "allowed_remote_urls": [], "allowed_binary_assets": [],
            "allowed_historical_binary_assets": [],
            "allowed_files": ["safe.js", "large.json"], "large_text_files": {"large.json": 5000}, "max_file_bytes": 1000,
        }
        self.blob = self.object("blob", b"const safe = 1;\n")
        self.tree = self.tree_object("safe.js", self.blob)
        self.commit = self.commit_object(self.tree)
        self.git("update-ref", "refs/heads/main", self.commit)

    def git(self, *args, data=None):
        return subprocess.run(["git", "-C", str(self.root), *args], input=data, capture_output=True, check=True).stdout

    def object(self, kind, data):
        return self.git("hash-object", "-t", kind, "-w", "--stdin", data=data).decode().strip()

    def tree_object(self, name, child, mode="100644"):
        return self.object("tree", mode.encode() + b" " + name.encode() + b"\x00" + bytes.fromhex(child))

    def commit_object(self, tree, author=None, committer=None, message="Safe fixture"):
        data = f"tree {tree}\nauthor {author or self.identity} 1700000000 +0000\ncommitter {committer or self.identity} 1700000000 +0000\n\n{message}\n"
        return self.object("commit", data.encode())

    def findings(self):
        return MODULE.validate_git(self.allow)

    def test_safe_reachable_and_detached_objects_pass(self):
        self.commit_object(self.tree, message="Detached safe fixture")
        self.tree_object("独立.txt", self.object("blob", "検査用の公開文".encode()))
        self.assertEqual(self.findings(), [])

    def test_unreachable_author_with_allowed_email_but_unapproved_name(self):
        self.commit_object(self.tree, author=self.identity.replace("github-actions[bot]", "Unapproved", 1))
        self.assertTrue(any("author identity" in item for item in self.findings()))

    def test_unreachable_committer_with_allowed_email_but_unapproved_name(self):
        self.commit_object(self.tree, committer=self.identity.replace("github-actions[bot]", "Unapproved", 1))
        self.assertTrue(any("committer identity" in item for item in self.findings()))

    def test_unreachable_annotated_tagger(self):
        tagger = self.identity.replace("github-actions[bot]", "Unapproved", 1)
        self.object("tag", f"object {self.commit}\ntype commit\ntag fixture\ntagger {tagger} 1700000000 +0000\n\nSafe fixture\n".encode())
        self.assertTrue(any("tagger identity" in item for item in self.findings()))

    def test_safe_annotated_tagger(self):
        self.object("tag", f"object {self.commit}\ntype commit\ntag fixture\ntagger {self.identity} 1700000000 +0000\n\nSafe fixture\n".encode())
        self.assertEqual(self.findings(), [])

    def test_detached_tree_name_is_scanned_without_quoting(self):
        name = "検査_" + "person" + "@" + "example.com" + ".txt"
        self.tree_object(name, self.blob)
        findings = self.findings()
        self.assertTrue(any("unapproved email" in item for item in findings))
        self.assertNotIn(name, "\n".join(findings))

    def test_nested_detached_tree_path(self):
        nested = self.tree_object("file.txt", self.blob)
        nested = self.tree_object("sample", nested, "40000")
        self.tree_object("Us" + "ers", nested, "40000")
        self.assertTrue(any("local path" in item for item in self.findings()))

    def test_detached_browser_blob_keeps_extension(self):
        dangerous = self.object("blob", ("document." + "write('fixture');").encode())
        self.tree_object("removed.js", dangerous)
        self.assertTrue(any("dangerous browser API" in item for item in self.findings()))

    def test_standalone_browser_blob_is_conservative(self):
        self.object("blob", ("local" + "Storage.clear();").encode())
        self.assertTrue(any("dangerous browser API" in item for item in self.findings()))

    def test_standalone_secret_blob(self):
        self.object("blob", ("gh" + "p_" + "A" * 40).encode())
        self.assertTrue(any("secret pattern" in item for item in self.findings()))

    def test_symlink_mode(self):
        self.tree_object("link.txt", self.blob, "120000")
        self.assertTrue(any("tree mode" in item for item in self.findings()))

    def test_submodule_mode(self):
        self.tree_object("module", self.commit, "160000")
        self.assertTrue(any("tree mode" in item for item in self.findings()))

    def test_env_name_even_without_suffix(self):
        self.tree_object(".env", self.blob)
        self.assertTrue(any("forbidden file type" in item for item in self.findings()))

    def test_invalid_utf8_name_fails_closed(self):
        self.object("tree", b"100644 \xff\x00" + bytes.fromhex(self.blob))
        self.assertTrue(self.findings())

    def test_large_detached_approved_path_passes(self):
        large = self.object("blob", b" " * 1500)
        self.tree_object("large.json", large)
        self.assertEqual(self.findings(), [])

    def test_large_blob_at_unapproved_path_fails(self):
        large = self.object("blob", b" " * 1500)
        self.tree_object("large.json", large)
        self.tree_object("unapproved.json", large)
        self.assertTrue(any("approved path size" in item for item in self.findings()))

    def test_packed_unreachable_identity_is_checked(self):
        bad = self.commit_object(self.tree, author=self.identity.replace("github-actions[bot]", "Unapproved", 1))
        self.git("pack-objects", ".git/objects/pack/fixture", data=(bad + "\n").encode())
        # Remove only this disposable fixture's loose copy to prove pack-only
        # inspection, rather than accidentally reading the original loose data.
        loose = self.root / ".git/objects" / bad[:2] / bad[2:]
        loose.unlink()
        self.assertFalse(loose.exists())
        self.assertTrue(any("author identity" in item for item in self.findings()))

    def test_git_command_failures_cannot_pass(self):
        original = MODULE.run_git
        for marker in ("--batch-all-objects", "--batch", "for-each-ref", "fsck", "remote"):
            with self.subTest(marker=marker):
                def fail(args, **kwargs):
                    if marker in args:
                        raise subprocess.CalledProcessError(1, ["git"], stderr=b"not echoed")
                    return original(args, **kwargs)
                with patch.object(MODULE, "run_git", side_effect=fail):
                    self.assertEqual(self.findings(), ["Git inspection could not be completed; release blocked"])

    def test_truncated_batch_cannot_pass(self):
        original = MODULE.run_git
        def truncate(args, **kwargs):
            result = original(args, **kwargs)
            if "--batch" in args:
                result.stdout = result.stdout[:-1]
            return result
        with patch.object(MODULE, "run_git", side_effect=truncate):
            self.assertTrue(self.findings())

    def test_missing_repository_cannot_pass(self):
        with patch.object(MODULE, "ROOT", self.root / "missing"):
            self.assertTrue(self.findings())

    def test_shallow_history_cannot_pass(self):
        original = MODULE.run_git
        def shallow(args, **kwargs):
            result = original(args, **kwargs)
            if "--is-shallow-repository" in args:
                result.stdout = b"true\n"
            return result
        with patch.object(MODULE, "run_git", side_effect=shallow):
            self.assertTrue(self.findings())


class SurfaceTests(unittest.TestCase):
    def test_disallowed_browser_storage_local_paths_and_contact_details(self):
        for value in ("window." + "local" + "Storage", "/" + "Users" + "/sample/work/file", "person" + "@" + "example.com"):
            with self.subTest():
                self.assertTrue(MODULE.scan_text("fixture.js", value, set(), set()))

    def test_allowed_email_and_origin(self):
        email = "41898282+github-actions[bot]" + "@" + "users.noreply.github.com"
        text = f"{email} https://maps.gsi.go.jp/development/"
        self.assertEqual(MODULE.scan_text("fixture.md", text, {email}, {"maps.gsi.go.jp"}), [])


if __name__ == "__main__":
    unittest.main()
