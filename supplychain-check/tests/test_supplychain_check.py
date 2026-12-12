#!/usr/bin/env python3
"""supplychain_check 的离线单测：全部用固定文本，不打网络。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import supplychain_check as sc  # noqa: E402

SHA = "a" * 40
WF_PINNED = """
name: ci
on: [push]
jobs:
  t:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@%s
      - uses: actions/setup-go@%s # comment
""" % (SHA, SHA)

WF_FLOAT = """
name: ci
on: [push]
jobs:
  t:
    steps:
      - uses: actions/checkout@v4
      - uses: some/action@main
      - uses: ./local-action
"""

WF_RELEASE_UNSIGNED = """
on:
  release:
    types: [published]
jobs:
  r:
    steps:
      - uses: softprops/action-gh-release@v2
"""

WF_RELEASE_SIGNED = """
on:
  release:
    types: [published]
jobs:
  r:
    steps:
      - uses: sigstore/cosign-installer@v3
      - run: cosign sign-blob --yes dist/app
      - uses: softprops/action-gh-release@v2
"""

WF_WRITE_ALL = """
on: [push]
permissions: write-all
jobs:
  t:
    steps:
      - run: echo hi
"""

WF_PR_TARGET_OIDC = """
on: pull_request_target
jobs:
  t:
    permissions:
      id-token: write
    steps:
      - run: echo ${{ github.event.pull_request.head.sha }}
"""

WF_LITERAL_SECRET = """
jobs:
  t:
    steps:
      - run: deploy
    env:
      API_TOKEN: abcdef1234567890xyz
      DB_PASSWORD: ${{ secrets.DB_PASSWORD }}
"""

LOCK_OK = """
provider "registry.terraform.io/hashicorp/aws" {
  version     = "5.60.0"
  constraints = "5.60.0"
  hashes = [
    "h1:abc123=",
  ]
}
"""


class TestPin(unittest.TestCase):
    def test_pinned_all(self):
        r = sc.check_actions_pin({"w.yml": WF_PINNED})
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(r["counts"]["pinned"], 2)

    def test_float_fails(self):
        r = sc.check_actions_pin({"w.yml": WF_FLOAT})
        self.assertEqual(r["verdict"], "fail")
        self.assertEqual(r["counts"]["floating"], 1)
        self.assertEqual(r["counts"]["uses_total"], 2)  # ./local-action 跳过

    def test_no_workflows(self):
        self.assertEqual(sc.check_actions_pin({})["verdict"], "na")


class TestSecrets(unittest.TestCase):
    def test_literal_fails(self):
        r = sc.check_secret_hygiene({"w.yml": WF_LITERAL_SECRET}, [])
        self.assertEqual(r["verdict"], "fail")
        self.assertEqual(r["counts"]["literal_secrets"], 1)

    def test_env_commit_fails(self):
        env = "DB_PASSWORD=hunter2-real-long-value-123\n"
        r = sc.check_secret_hygiene({"w.yml": WF_PINNED}, [".env", "src/app.py"],
                                    {".env": env})
        self.assertEqual(r["verdict"], "fail")
        self.assertEqual(r["counts"]["committed_sensitive"], 1)

    def test_env_placeholder_passes(self):
        env = "API_TOKEN=your_token_here\nSECRET_KEY=${{ secrets.SECRET_KEY }}\n"
        r = sc.check_secret_hygiene({"w.yml": WF_PINNED}, [".env"], {".env": env})
        self.assertEqual(r["verdict"], "pass")

    def test_env_unread_passes(self):
        # 拿不到内容就不判 fail —— 宁可漏报，也不要把「读不到」写成「有秘密」
        r = sc.check_secret_hygiene({"w.yml": WF_PINNED}, [".env"], {})
        self.assertEqual(r["verdict"], "pass")

    def test_clean_passes(self):
        r = sc.check_secret_hygiene({"w.yml": WF_PINNED}, ["src/app.py"])
        self.assertEqual(r["verdict"], "pass")

    def test_testdata_pem_ignored(self):
        # kubernetes 实测：37 个 testdata/*.pem 是公开测试证书，不是秘密
        r = sc.check_secret_hygiene({"w.yml": WF_PINNED},
                                    ["cmd/kubeadm/testdata/ca-cert.pem", "testdata/a.pem"])
        self.assertEqual(r["verdict"], "pass")

    def test_env_example_ignored(self):
        r = sc.check_secret_hygiene({"w.yml": WF_PINNED}, [".env.example", ".env.sample"])
        self.assertEqual(r["verdict"], "pass")

    def test_private_key_file_fails(self):
        r = sc.check_secret_hygiene({}, ["deploy/id_rsa"])
        self.assertEqual(r["verdict"], "fail")


class TestPinEdge(unittest.TestCase):
    def test_local_reusable_workflow_skipped(self):
        wf = """
jobs:
  a:
    uses: $/.github/workflows/fuzzing.yml
  b:
    uses: ./.github/workflows/local.yml
  c:
    uses: actions/checkout@%s
""" % SHA
        r = sc.check_actions_pin({"w.yml": wf})
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(r["counts"]["uses_total"], 1)


class TestOidc(unittest.TestCase):
    def test_write_all_fails(self):
        self.assertEqual(sc.check_oidc_scope({"w.yml": WF_WRITE_ALL})["verdict"], "fail")

    def test_pr_target_with_idtoken_fails(self):
        self.assertEqual(sc.check_oidc_scope({"w.yml": WF_PR_TARGET_OIDC})["verdict"], "fail")

    def test_plain_passes(self):
        self.assertEqual(sc.check_oidc_scope({"w.yml": WF_PINNED})["verdict"], "pass")


class TestSigning(unittest.TestCase):
    def test_unsigned_release_fails(self):
        self.assertEqual(sc.check_artifact_signed({"r.yml": WF_RELEASE_UNSIGNED})["verdict"], "fail")

    def test_signed_release_passes(self):
        self.assertEqual(sc.check_artifact_signed({"r.yml": WF_RELEASE_SIGNED})["verdict"], "pass")

    def test_no_release_is_na(self):
        self.assertEqual(sc.check_artifact_signed({"w.yml": WF_PINNED})["verdict"], "na")


class TestTerraform(unittest.TestCase):
    def test_missing_lock_fails(self):
        r = sc.check_terraform(["main.tf"], {})
        self.assertEqual(r["verdict"], "fail")

    def test_lock_ok_passes(self):
        r = sc.check_terraform(["main.tf", "terraform.lock.hcl"],
                               {"terraform.lock.hcl": LOCK_OK})
        self.assertEqual(r["verdict"], "pass")

    def test_init_upgrade_fails(self):
        r = sc.check_terraform(["main.tf", "terraform.lock.hcl"],
                               {"terraform.lock.hcl": LOCK_OK,
                                ".github/workflows/ci.yml": "run: terraform init -upgrade"})
        self.assertEqual(r["verdict"], "fail")

    def test_lock_without_hash_fails(self):
        r = sc.check_terraform(["main.tf", "terraform.lock.hcl"],
                               {"terraform.lock.hcl": 'version = "5.0.0"'})
        self.assertEqual(r["verdict"], "fail")

    def test_non_terraform_na(self):
        self.assertEqual(sc.check_terraform(["README.md"], {})["verdict"], "na")


class TestGrade(unittest.TestCase):
    def _row(self, **kw):
        base = {k: {"verdict": "pass"} for k in
                ("action_pin", "secret_hygiene", "oidc_scope", "artifact_signed", "terraform_lock")}
        base.update(kw)
        return base

    def test_green(self):
        self.assertEqual(sc.grade(self._row()), "GREEN")

    def test_critical_is_red(self):
        self.assertEqual(sc.grade(self._row(action_pin={"verdict": "fail"})), "RED")

    def test_single_minor_is_yellow(self):
        self.assertEqual(sc.grade(self._row(artifact_signed={"verdict": "fail"})), "YELLOW")

    def test_two_minor_is_red(self):
        self.assertEqual(sc.grade(self._row(artifact_signed={"verdict": "fail"},
                                            terraform_lock={"verdict": "fail"})), "RED")

    def test_summary_fail_rate(self):
        rows = [
            {"repo": "a/a", "grade": "RED", "checks": self._row(action_pin={"verdict": "fail"})},
            {"repo": "b/b", "grade": "GREEN", "checks": self._row()},
            {"repo": "c/c", "grade": "GREEN", "checks": self._row(action_pin={"verdict": "na"})},
        ]
        s = sc.summarize(rows)
        self.assertEqual(s["by_check"]["action_pin"]["applicable"], 2)
        self.assertEqual(s["by_check"]["action_pin"]["failed"], 1)
        self.assertEqual(s["by_check"]["action_pin"]["fail_rate"], 0.5)
        self.assertEqual(s["grades"]["GREEN"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
