#!/usr/bin/env python3
"""发布链体检：只读检查一个公开 GitHub 仓库把「发布权」交给了谁。

来源：情报 #27690 / #27467 / #27471（HashiCorp HCSEC-2026-64 之后的现成买家）。
只读 GitHub 公开 API 与 raw 文件，不写、不改、不提交任何东西。

五项检查（每项 pass / fail / na，判据写死在代码里，方便别人复核）：
  C1 action_pin        所有 `uses:` 是否 pin 到 40 位 commit SHA（tag/branch 都算 fail）
  C2 secret_hygiene    .env 是否入库；workflow 里是否写死凭据（非 ${{ secrets }} 引用）
  C3 oidc_scope        permissions: write-all；或 pull_request_target 与 id-token: write 同时出现
  C4 artifact_signed   有发布 workflow 却没有任何签名/证明步骤（cosign/sigstore/slsa/attest）
  C5 terraform_lock    有 .tf 但无 terraform.lock.hcl；lock 里无 h1: 哈希；CI 跑 init -upgrade

用法：
  python3 supplychain_check.py --repos owner/a,owner/b --json out.json --csv out.csv
  python3 supplychain_check.py --repos-file repos.txt --json out.json
  python3 supplychain_check.py --artifact-mode terraform 1.9.8   # 校验官方 SHA256SUMS
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sys
import urllib.error
import urllib.request

UA = "supplychain-check/0.1 (read-only; contact: jamking168)"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"


def load_token() -> str:
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    for path in ("/home/jam/.hermes/shared/accounts.env",
                 "/home/jam/.hermes/profiles/alpha-scout/.env"):
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("GITHUB_TOKEN="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            continue
    return ""


def http_get(url: str, token: str = "", timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if token and url.startswith(API):
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Accept", "application/vnd.github+json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_json(url: str, token: str = "") -> dict:
    return json.loads(http_get(url, token).decode("utf-8", "replace"))


# ---------------------------------------------------------------- 规则引擎（纯函数，可离线测）

USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
SECRET_ASSIGN_RE = re.compile(
    r"(?i)^\s*(?:[A-Z0-9_]*_)?(TOKEN|PASSWORD|PASSWD|SECRET|API_KEY|ACCESS_KEY|PRIVATE_KEY)"
    r"\s*[:=]\s*[\"']?([A-Za-z0-9_\-./+=]{12,})[\"']?\s*$")
SIGN_HINTS = ("cosign", "sigstore", "slsa-framework", "attest-build-provenance",
              "actions/attest", "in-toto", "gpg --verify", "gpg --detach-sign")
FLOAT_REFS = {"main", "master", "head", "latest", "release", "dev", "develop"}
SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
FIXTURE_MARKERS = ("testdata/", "/test/", "/tests/", "fixtures/", "/examples/", "example/")
ENV_OK_SUFFIX = (".example", ".sample", ".template", ".dist", ".schema")


def is_fixture_path(path: str) -> bool:
    """测试夹具/示例目录里的文件不能算生产证据（实测：kubernetes 37 个 testdata/*.pem 假阳性）。"""
    p = path.lstrip("./")
    return any(m in p or p.startswith(m.strip("/") + "/") for m in FIXTURE_MARKERS)


STRONG_SECRET_RE = re.compile(r"(sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|"
                              r"xox[bap]-[A-Za-z0-9-]{10,}|BEGIN [A-Z ]*PRIVATE KEY)")
ENV_ASSIGN_RE = re.compile(
    r"(?i)^\s*(?:export\s+)?([A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|API_KEY|ACCESS_KEY|"
    r"PRIVATE_KEY)[A-Z0-9_]*)\s*=\s*(.+?)\s*$")
PLACEHOLDER_RE = re.compile(r"(?i)example|changeme|your[_-]|placeholder|^<|^\$\{|^x{3,}$|^none$")


def env_has_secret(text: str) -> bool:
    """.env 里是否真有凭据。空值、模板占位符、$VAR 引用都不算。"""
    if STRONG_SECRET_RE.search(text):
        return True
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = ENV_ASSIGN_RE.match(line)
        if not m:
            continue
        val = m.group(2).strip().strip('"').strip("'")
        if len(val) >= 16 and not PLACEHOLDER_RE.search(val):
            return True
    return False


def _lines(text: str):
    for raw_line in text.splitlines():
        line = raw_line.split(" #")[0].rstrip()
        if line.strip() and not line.lstrip().startswith("#"):
            yield line


def check_actions_pin(files: dict) -> dict:
    """files: path -> text（仅 workflow 文件）"""
    if not files:
        return {"verdict": "na", "detail": "无 workflow", "counts": {}}
    total = pinned = floating = 0
    bad_refs = []
    for path, text in files.items():
        for line in _lines(text):
            m = USES_RE.match(line)
            if not m:
                continue
            uses = m.group(1).strip("\"'")
            if uses.startswith(("./", "$/", "docker://")):
                continue
            if "@" not in uses:
                total += 1
                bad_refs.append(uses + "@<none>")
                continue
            ref = uses.rsplit("@", 1)[1]
            total += 1
            if SHA40_RE.match(ref):
                pinned += 1
            else:
                bad_refs.append(uses)
                if ref.lower() in FLOAT_REFS:
                    floating += 1
    if total == 0:
        return {"verdict": "na", "detail": "workflow 里没有 uses", "counts": {}}
    ok = pinned == total
    return {
        "verdict": "pass" if ok else "fail",
        "detail": "%d/%d pin 到 SHA" % (pinned, total) + (
            "，浮动引用 %d" % floating if floating else ""),
        "counts": {"uses_total": total, "pinned": pinned, "floating": floating},
        "examples": bad_refs[:5],
    }


def check_secret_hygiene(files: dict, tree: list, env_files: dict | None = None) -> dict:
    """只判能证实的：读到内容且确有凭据的 .env；workflow 里写死凭据；私钥文件名。
    公钥证书（.pem/.crt）不判 fail —— 证书本身是公开的。"""
    env_files = env_files or {}
    committed = []
    for p in tree:
        base = p.rsplit("/", 1)[-1]
        if is_fixture_path(p):
            continue
        if base == ".env" or (base.startswith(".env.") and not base.endswith(ENV_OK_SUFFIX)):
            text = env_files.get(p)
            if text is not None and env_has_secret(text):
                committed.append(p)
        elif re.match(r"^(id_rsa|id_ecdsa|id_ed25519)$", base) or base.endswith(
                (".key", ".p12", ".pfx")):
            committed.append(p)
    literals = []
    for path, text in files.items():
        for line in _lines(text):
            if "${{" in line:
                continue
            m = SECRET_ASSIGN_RE.match(line)
            if m and "secrets." not in line.lower():
                literals.append("%s: %s=***" % (path, m.group(1)))
    verdict = "fail" if (committed or literals) else "pass"
    if not files and not committed:
        verdict = "na"
    bits = []
    if committed:
        bits.append("入库敏感文件 %d 个" % len(committed))
    if literals:
        bits.append("workflow 写死凭据 %d 处" % len(literals))
    return {
        "verdict": verdict,
        "detail": "；".join(bits) or "未见明文凭据",
        "counts": {"committed_sensitive": len(committed), "literal_secrets": len(literals)},
        "examples": (committed[:3] + literals[:3])[:5],
    }


def check_oidc_scope(files: dict) -> dict:
    """只有同一个 workflow 里同时出现「PR 可控代码目标」与「id-token: write / write-all」
    才算 OIDC 信任过宽 —— 分开出现在两个文件里是正常的。"""
    if not files:
        return {"verdict": "na", "detail": "无 workflow", "counts": {}}
    write_all = []
    risky = []
    idtoken = []
    for path, text in files.items():
        low = text.lower()
        has_id = bool(re.search(r"id-token:\s*write", low))
        has_wa = bool(re.search(r"permissions:\s*write-all", low))
        has_pr = ("pull_request_target" in low
                  or "${{ github.event.pull_request.head" in low)
        if has_wa:
            write_all.append(path)
        if has_id:
            idtoken.append(path)
        if has_pr and (has_id or has_wa):
            risky.append(path)
    bits = []
    if risky:
        bits.append("PR 目标 + id-token/write-all 同文件 %d 个" % len(risky))
    if write_all:
        bits.append("write-all %d" % len(write_all))
    if idtoken:
        bits.append("id-token:write %d（单独出现不算缺陷）" % len(idtoken))
    return {
        "verdict": "fail" if (risky or write_all) else "pass",
        "detail": "，".join(bits) or "未见 PR 目标注入 + OIDC 组合",
        "counts": {"write_all": len(write_all), "risky_combo": len(risky),
                   "id_token": len(idtoken)},
        "examples": (risky + write_all)[:3],
    }


def check_artifact_signed(files: dict) -> dict:
    if not files:
        return {"verdict": "na", "detail": "无 workflow", "counts": {}}
    publishes = []
    signs = []
    for path, text in files.items():
        low = text.lower()
        if re.search(r"upload-release-asset|softprops/action-gh-release|gh release create|"
                     r"twine upload|npm publish|docker push|goreleaser", low):
            publishes.append(path)
        if any(h in low for h in SIGN_HINTS):
            signs.append(path)
    if not publishes:
        return {"verdict": "na", "detail": "无发布 workflow", "counts": {}}
    return {
        "verdict": "pass" if signs else "fail",
        "detail": ("发布 %d 个 workflow，签名 %d 个" % (len(publishes), len(signs))),
        "counts": {"publish_workflows": len(publishes), "signed_workflows": len(signs)},
        "examples": publishes[:5],
    }


def check_terraform(tree: list, files: dict) -> dict:
    """只判「根模块」：根目录有 .tf 就必须有 terraform.lock.hcl 且含 h1 哈希。
    子目录不判 —— 那是可复用 module，按 Terraform 惯例本来就不提交 lock。"""
    tree = [p for p in tree if not is_fixture_path(p)]
    root_tf = [p for p in tree if p.endswith(".tf") and "/" not in p]
    if not root_tf:
        return {"verdict": "na", "detail": "根目录无 .tf（非 Terraform 根模块）", "counts": {}}
    root_lock = "terraform.lock.hcl" in tree
    ci_upgrade = [p for p, t in files.items() if "terraform init" in t and "-upgrade" in t]
    probs = []
    if not root_lock:
        probs.append("根模块有 .tf 无 terraform.lock.hcl")
    else:
        text = files.get("terraform.lock.hcl", "")
        if text and "h1:" not in text:
            probs.append("terraform.lock.hcl 无 h1 哈希")
    if ci_upgrade:
        probs.append("CI 跑 terraform init -upgrade: " + ", ".join(ci_upgrade[:3]))
    return {
        "verdict": "fail" if probs else "pass",
        "detail": "；".join(probs) or "根模块 lock 在、含 h1 哈希，CI 无 -upgrade",
        "counts": {"root_tf": len(root_tf), "root_lock": int(root_lock)},
        "examples": probs[:3],
    }


def grade(results: dict) -> str:
    fails = [k for k, v in results.items() if v.get("verdict") == "fail"]
    critical = [f for f in fails if f in ("action_pin", "secret_hygiene", "oidc_scope")]
    if critical or len(fails) >= 2:
        return "RED"
    if fails:
        return "YELLOW"
    return "GREEN"


def summarize(rows: list) -> dict:
    keys = ("action_pin", "secret_hygiene", "oidc_scope", "artifact_signed", "terraform_lock")
    rows_all = rows
    errors = [r["repo"] for r in rows_all if r.get("grade") == "ERROR"]
    rows = [r for r in rows_all if r.get("checks")]
    out = {}
    for k in keys:
        applicable = [r for r in rows if r.get("checks", {}).get(k, {}).get("verdict") not in (None, "na")]
        failed = [r for r in applicable if r["checks"][k]["verdict"] == "fail"]
        out[k] = {
            "applicable": len(applicable),
            "failed": len(failed),
            "fail_rate": round(len(failed) / len(applicable), 4) if applicable else None,
            "repo_examples": [r["repo"] for r in failed[:5]],
        }
    grades = {}
    for r in rows:
        grades[r["grade"]] = grades.get(r["grade"], 0) + 1
    return {"by_check": out, "grades": grades, "repos": len(rows_all),
            "errors": errors}


# ---------------------------------------------------------------- 网络层

def repo_files(owner: str, name: str, token: str) -> tuple[list, dict, str]:
    try:
        tree = http_json("%s/repos/%s/%s/git/trees/HEAD?recursive=1" % (API, owner, name), token)
    except urllib.error.HTTPError as e:
        if e.code == 409:
            raise RuntimeError("EMPTY_REPO") from e
        raise
    if "tree" not in tree:
        raise RuntimeError("tree 获取失败: %s" % str(tree)[:120])
    paths = [n["path"] for n in tree["tree"] if n.get("type") == "blob"]
    wanted = [p for p in paths if p.startswith(".github/workflows/")
              and p.endswith((".yml", ".yaml"))]
    wanted += [p for p in paths if p.endswith("terraform.lock.hcl")]
    env_candidates = [p for p in paths
                      if p.rsplit("/", 1)[-1] in (".env", ".env.dev", ".env.prod", ".env.local")
                      and not is_fixture_path(p)][:5]
    texts = {}
    for p in wanted[:12] + env_candidates:
        url = "%s/%s/%s/HEAD/%s" % (RAW, owner, name, p)
        try:
            texts[p] = http_get(url, "").decode("utf-8", "replace")
        except Exception:
            continue
    workflows = {p: t for p, t in texts.items() if p.startswith(".github/workflows/")}
    env_files = {p: t for p, t in texts.items() if p in env_candidates}
    return paths, {"workflows": workflows, "all": texts, "env": env_files}, tree.get("sha", "")


def check_repo(spec: str, token: str) -> dict:
    owner, _, name = spec.partition("/")
    try:
        tree, files, sha = repo_files(owner, name, token)
    except Exception as e:
        empty = "EMPTY_REPO" in str(e)
        return {"repo": spec, "grade": "SKIP" if empty else "ERROR",
                "error": "空仓库（无 commit）" if empty else str(e)[:160], "checks": {}}
    wf = files["workflows"]
    checks = {
        "action_pin": check_actions_pin(wf),
        "secret_hygiene": check_secret_hygiene(wf, tree, files.get("env", {})),
        "oidc_scope": check_oidc_scope(wf),
        "artifact_signed": check_artifact_signed(wf),
        "terraform_lock": check_terraform(tree, files["all"]),
    }
    return {"repo": spec, "head": sha[:12], "grade": grade(checks),
            "workflow_count": len(wf), "checks": checks}


def cmd_check(args) -> int:
    specs = args.repos.split(",") if args.repos else []
    if args.repos_file:
        with open(args.repos_file, encoding="utf-8") as f:
            specs += [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if not specs:
        print("no repos", file=sys.stderr)
        return 2
    token = load_token()
    if not token:
        print("warning: 无 GITHUB_TOKEN，走未认证 60 次/小时", file=sys.stderr)
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for row in ex.map(lambda s: check_repo(s, token), specs):
            rows.append(row)
            print("%-40s %-6s %s" % (row["repo"], row["grade"],
                                     row.get("error") or ",".join(
                                         k for k, v in row["checks"].items()
                                         if v["verdict"] == "fail")))
    payload = {"generated_at": __import__("datetime").datetime.now().astimezone().isoformat(
        timespec="seconds"), "rows": rows, "summary": summarize(rows)}
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("json ->", args.json)
    if args.csv:
        import csv
        keys = ("action_pin", "secret_hygiene", "oidc_scope", "artifact_signed", "terraform_lock")
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["repo", "grade"] + [k + "_verdict" for k in keys] + [k + "_detail" for k in keys])
            for r in rows:
                w.writerow([r["repo"], r["grade"]] +
                           [r["checks"].get(k, {}).get("verdict", "") for k in keys] +
                           [r["checks"].get(k, {}).get("detail", "") for k in keys])
        print("csv ->", args.csv)
    print(json.dumps(payload["summary"], ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- 制品校验（HashiCorp SHA256SUMS）

def cmd_artifact(args) -> int:
    """校验 releases.hashicorp.com 上任意制品的 SHA256SUMS，输出 pass/fail 两态。"""
    import hashlib
    base = "https://releases.hashicorp.com/%s/%s/" % (args.product, args.version)
    sums = http_get(base + "%s_%s_SHA256SUMS" % (args.product, args.version), "").decode()
    name = args.file or "%s_%s_linux_amd64.zip" % (args.product, args.version)
    expected = None
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            expected = parts[0].lower()
    if not expected:
        print("FAIL: %s 不在 SHA256SUMS 里" % name)
        return 1
    data = http_get(base + name, "", timeout=120)
    actual = hashlib.sha256(data).hexdigest()
    ok = actual == expected
    print("%s: %s sha256=%s expected=%s bytes=%d" %
          ("PASS" if ok else "FAIL", name, actual, expected, len(data)))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos")
    ap.add_argument("--repos-file")
    ap.add_argument("--json")
    ap.add_argument("--csv")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--artifact-mode", choices=["hashicorp"], help="校验官方制品校验和")
    ap.add_argument("--product", default="terraform")
    ap.add_argument("--version", default="1.9.8")
    ap.add_argument("--file")
    a = ap.parse_args()
    if a.artifact_mode:
        return cmd_artifact(a)
    return cmd_check(a)


if __name__ == "__main__":
    sys.exit(main())
