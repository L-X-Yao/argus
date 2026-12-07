#!/usr/bin/env python3
"""Review packets for argus: freeze a candidate, bind a verdict, verify a push.

This is the v0.3 cross-project review-packet spec on argus terms. Packets and
verdicts are canonical JSON under the git common directory, next to an
append-only local ledger. The pre-push hook requires a PASS verdict for a push
that contains a `fix:` commit or touches an FC-coupled path; docs, CI, test and
chore commits (Dependabot included) stay free.

Layout under $(git rev-parse --git-common-dir) (never committed):
  review/packets/<task_id>.json
  review/verdicts/<task_id>/<model>__<session>.json
  review-ledger.jsonl   (0600, one JSON object per line)

Commands:
  packet   --task-id ID --base REV --brief PATH [--review-kind code|evidence]
  verdict  --packet PATH --verdict PASS --model M --session S --findings PATH
  verify   --repo PATH [--base REV] [--head REV]
  check-push --repo PATH --base SHA --head SHA
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

PROJECT = "argus"
PACKET_SCHEMA = "review-packet/2"
VERDICT_SCHEMA = "review-verdict/2"
LEDGER_SCHEMA = "review-ledger/1"
TOOL_VERSION = "argus-review-packet/1"

# A push with any of these commits or paths needs a review verdict. Keep the
# list narrow; every other class of change stays free.
FIX_COMMIT_RE = re.compile(r"^fix(\([^)]*\))?:")
SENSITIVE_PREFIXES = (
    "backend/commands/",
    "backend/mavlink_handlers.py",
    "backend/mavlink_dispatch.py",
    "backend/mavlink_frame.py",
    "backend/param_manager.py",
    "backend/drone_link.py",
    "backend/firmware_flash.py",
    "src/lib/fc/",
    "src/lib/mavlink/",
)
SECRET_PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token-48hex", re.compile(r"\b[0-9a-fA-F]{48}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
)
EVIDENCE_LEVELS = ("real_fc", "sitl", "simulator", "tests_only", "none")
TIERS = ("blocker", "must_fix", "suggestion")
SEVERITIES = ("high", "medium", "low")
STATUSES = ("open", "fixed", "declined")
VERDICTS = ("PASS", "WARN", "FAIL", "NO_GO", "NO_DATA", "STALE")


class ReviewError(Exception):
    pass


def _run(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True)
    if check and proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip() or "git %s failed" % " ".join(args)
        raise ReviewError(message)
    return proc


def git(repo: Path, *args: str) -> str:
    return _run(repo, *args).stdout.decode("utf-8", "replace").strip()


def git_bytes(repo: Path, *args: str) -> bytes:
    return _run(repo, *args).stdout


def repo_root(path: str | Path) -> Path:
    root = Path(path).resolve()
    top = git(root, "rev-parse", "--show-toplevel")
    return Path(top)


def common_dir(repo: Path) -> Path:
    raw = Path(git(repo, "rev-parse", "--git-common-dir"))
    return (repo / raw).resolve() if not raw.is_absolute() else raw.resolve()


def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def packet_hash(packet: dict) -> str:
    # The packet carries its own hash; the hash covers the canonical JSON
    # without that field, so tampering with any other field is visible.
    body = {key: value for key, value in packet.items() if key != "packet_hash"}
    return sha256(canonical_json(body))


PACKET_REQUIRED = (
    "project",
    "task_id",
    "review_kind",
    "merge_base",
    "base_tree",
    "head_sha",
    "diff_sha256",
    "packet_hash",
    "worktree",
)
VERDICT_REQUIRED = (
    "task_id",
    "packet_hash",
    "diff_sha256",
    "base_tree",
    "head_sha",
    "model",
    "session",
    "review_kind",
    "verdict",
)


def required_error(obj: dict, fields: tuple, label: str) -> str | None:
    missing = [name for name in fields if not isinstance(obj.get(name), str) or not obj.get(name)]
    if missing:
        return "%s lacks %s" % (label, ", ".join(missing))
    return None


def packet_required_error(packet: dict) -> str | None:
    error = required_error(packet, PACKET_REQUIRED, "packet")
    if error:
        return error
    if packet["review_kind"] not in ("code", "evidence"):
        return "packet review_kind %r is not code or evidence" % packet["review_kind"]
    return None


def verdict_required_error(verdict: dict) -> str | None:
    return required_error(verdict, VERDICT_REQUIRED, "verdict")


def file_sha(path: Path) -> str:
    return sha256(path.read_bytes())


def read_json(path: str | Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReviewError("cannot read %s: %s" % (path, exc)) from exc


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-") or "unknown"


def worktree_is_dirty(repo: Path) -> bool:
    # .gitignore and $GIT_COMMON_DIR/info/exclude already keep logs, node_modules
    # and the parameter pack out of this question.
    return bool(git(repo, "status", "--porcelain=v1", "--untracked-files=normal"))


def untracked_files(repo: Path) -> list[bytes]:
    raw = git_bytes(repo, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted(part for part in raw.split(b"\0") if part)


def worktree_hash(repo: Path, merge_base: str) -> str:
    digest = hashlib.sha256()
    digest.update(git_bytes(repo, "diff", "--binary", "--full-index", merge_base))
    for raw in untracked_files(repo):
        relative = raw.decode("utf-8", "replace")
        digest.update(b"\0" + raw + b"\0")
        path = repo / relative
        if path.is_symlink():
            digest.update(os.readlink(path).encode("utf-8", "replace"))
        elif path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def scan_text(text: str, label: str) -> list[str]:
    hits: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                hits.append("%s:%d: %s" % (label, lineno, name))
    return hits


def scan_packet_inputs(repo: Path, merge_base: str, provisional: bool, test_log: Path | None) -> list[str]:
    hits = scan_text(
        git(repo, "diff", "--text", "--no-color", "--unified=0", merge_base + "..HEAD"),
        "diff",
    )
    if test_log and test_log.is_file() and test_log.stat().st_size <= 1_000_000:
        hits += scan_text(test_log.read_text(errors="replace"), str(test_log))
    if provisional:
        for raw in untracked_files(repo):
            path = repo / raw.decode("utf-8", "replace")
            if path.is_file() and path.stat().st_size <= 1_000_000:
                hits += scan_text(path.read_text(errors="replace"), str(path.relative_to(repo)))
    return hits


def env_lock(repo: Path) -> dict:
    node = None
    try:
        node = (
            subprocess.run(["node", "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            .stdout.decode()
            .strip()
        )
    except FileNotFoundError:
        pass
    lock = repo / "package-lock.json"
    return {
        "python": platform.python_version(),
        "node": node,
        "package_lock_sha": file_sha(lock) if lock.is_file() else None,
        "toolchain": git(repo, "--version"),
        "model_version": None,
    }


def write_json(path: Path, value) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = canonical_json(value)
    path.write_bytes(data + b"\n")
    os.chmod(path, 0o600)
    return data


def make_packet(args) -> tuple[dict, Path, str]:
    repo = repo_root(args.repo)
    merge_base = git(repo, "merge-base", args.base, "HEAD")
    head_sha = git(repo, "rev-parse", "HEAD")
    head_tree = git(repo, "rev-parse", "HEAD^{tree}")
    base_tree = git(repo, "rev-parse", merge_base + "^{tree}")
    branch_proc = _run(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    branch = branch_proc.stdout.decode().strip() or "detached"
    diff_sha = sha256(git_bytes(repo, "diff", "--binary", "--full-index", merge_base + "..HEAD"))
    changed = [
        part
        for part in git_bytes(repo, "diff", "--name-only", "-z", merge_base + "..HEAD")
        .decode("utf-8", "replace")
        .split("\0")
        if part
    ]
    dirty = worktree_is_dirty(repo)
    worktree = "provisional" if dirty else "clean"
    if dirty:
        print("warning: worktree is dirty; the packet is provisional and cannot PASS", file=sys.stderr)

    brief = Path(args.brief).resolve()
    if not brief.is_file():
        raise ReviewError("brief not found: %s" % brief)

    test = {
        "command": args.test_command,
        "exit_code": args.test_exit,
        "passed": args.test_passed,
        "failed": args.test_failed,
        "skipped": args.test_skipped,
        "ran_by": args.ran_by,
        "evidence_level": args.evidence_level,
        "log_sha256": file_sha(Path(args.test_log)) if args.test_log else None,
    }

    artifacts = []
    for item in args.evidence or []:
        name, _, raw_path = item.partition("=")
        if not name or not raw_path:
            raise ReviewError("--evidence expects NAME=PATH, got %r" % item)
        path = Path(raw_path).resolve()
        if not path.is_file():
            raise ReviewError("evidence file not found: %s" % path)
        artifacts.append({"name": name, "sha256": file_sha(path), "run_id": None})

    if args.gate_json:
        gate = read_json(args.gate_json)
    else:
        gate = {
            "name": None,
            "sha": head_sha,
            "epoch": int(time.time()),
            "steps": [],
            "result": "NO_DATA",
            "expires_at": None,
            "acceptance": [],
        }

    hits = scan_packet_inputs(repo, merge_base, dirty, Path(args.test_log) if args.test_log else None)
    if hits:
        raise ReviewError("refusing to write the packet; secret-like content: " + "; ".join(hits[:10]))

    packet = {
        "schema": PACKET_SCHEMA,
        "project": PROJECT,
        "task_id": args.task_id,
        "review_kind": args.review_kind,
        "base_ref": args.base,
        "merge_base": merge_base,
        "base_tree": base_tree,
        "head_sha": head_sha,
        "head_tree": head_tree,
        "branch": branch,
        "freeze_mode": "branch",
        "worktree": worktree,
        "worktree_hash": worktree_hash(repo, merge_base),
        "diff_sha256": diff_sha,
        "changed_files": changed,
        "sensitive_paths": [p for p in changed if p.startswith(SENSITIVE_PREFIXES)],
        "brief": {"path": str(brief), "sha256": file_sha(brief)},
        "test": test,
        "env_lock": env_lock(repo),
        "gate": gate,
        "evidence": {"artifacts": artifacts},
        "blind": bool(args.blind),
        "created_at": utc_now(),
        "tool_version": TOOL_VERSION,
    }

    digest = packet_hash(packet)
    packet["packet_hash"] = digest
    if args.out:
        out = Path(args.out).resolve()
    else:
        out = common_dir(repo) / "review" / "packets" / (safe_name(args.task_id) + ".json")
    write_json(out, packet)
    return packet, out, digest


def load_findings(path: str | Path) -> tuple[list[dict], int, int]:
    data = read_json(path)
    if isinstance(data, list):
        findings, false_positives, rework = data, 0, 0
    elif isinstance(data, dict):
        findings = data.get("findings", [])
        false_positives = int(data.get("false_positives", 0))
        rework = int(data.get("rework", 0))
    else:
        raise ReviewError("findings must be a list or an object with a findings list")
    if not isinstance(findings, list):
        raise ReviewError("findings must be a list")
    return findings, false_positives, rework


def finding_error(finding) -> str | None:
    if not isinstance(finding, dict):
        return "each finding must be an object"
    for key in ("id", "tier", "severity", "status"):
        value = finding.get(key)
        if not isinstance(value, str) or not value:
            return "finding %r lacks a string %s" % (finding.get("id"), key)
    if finding["tier"] not in TIERS:
        return "finding %s: unknown tier %r" % (finding["id"], finding["tier"])
    if finding["severity"] not in SEVERITIES:
        return "finding %s: unknown severity %r" % (finding["id"], finding["severity"])
    if finding["status"] not in STATUSES:
        return "finding %s: unknown status %r" % (finding["id"], finding["status"])
    file = finding.get("file")
    line = finding.get("line")
    has_location = isinstance(file, str) and bool(file) and type(line) is int and line > 0
    has_evidence = isinstance(finding.get("evidence"), str) and bool(finding.get("evidence"))
    if file is not None or line is not None:
        if not has_location:
            return "finding %s: file must be a non-empty string and line a positive integer" % finding["id"]
    elif not has_evidence:
        return "finding %s needs file:line or evidence" % finding["id"]
    if finding["status"] == "fixed":
        commit = finding.get("fail_first_commit")
        fixed_evidence = finding.get("fixed_evidence")
        if commit is not None and not (isinstance(commit, str) and commit):
            return "finding %s: fail_first_commit must be a non-empty string" % finding["id"]
        if fixed_evidence is not None and not (isinstance(fixed_evidence, str) and fixed_evidence):
            return "finding %s: fixed_evidence must be a non-empty string" % finding["id"]
        if not commit and not fixed_evidence:
            return "finding %s: fixed needs fail_first_commit or fixed_evidence" % finding["id"]
    return None


def validate_findings(repo: Path, findings: list[dict], verdict: str) -> None:
    for finding in findings:
        error = finding_error(finding)
        if error:
            raise ReviewError(error)
        if finding["status"] == "fixed":
            commit = finding.get("fail_first_commit")
            if isinstance(commit, str) and commit:
                exists = _run(repo, "cat-file", "-e", commit + "^{commit}", check=False)
                if exists.returncode != 0:
                    raise ReviewError("finding %s: fail_first_commit %s not in this repo" % (finding["id"], commit))
    if verdict == "PASS":
        open_blockers = [f["id"] for f in findings if f["status"] == "open" and f["tier"] in ("blocker", "must_fix")]
        if open_blockers:
            raise ReviewError("PASS with open blocker/must_fix: " + ", ".join(open_blockers))


def append_ledger(repo: Path, entry: dict) -> Path:
    path = common_dir(repo) / "review-ledger.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, canonical_json(entry) + b"\n")
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return path


def make_verdict(args) -> tuple[dict, Path, str]:
    repo = repo_root(args.repo)
    packet_path = Path(args.packet).resolve()
    packet = read_json(packet_path)
    if not isinstance(packet, dict):
        raise ReviewError("the packet must be a JSON object")
    packet_digest = packet_hash(packet)
    if packet.get("schema") != PACKET_SCHEMA or packet.get("project") != PROJECT:
        raise ReviewError("not an argus review-packet/2 packet: %s" % packet_path)
    if packet.get("packet_hash") != packet_digest:
        raise ReviewError("packet hash mismatch; the packet was edited after it was frozen")
    error = packet_required_error(packet)
    if error:
        raise ReviewError(error)
    if args.verdict == "PASS" and packet.get("worktree") == "provisional":
        raise ReviewError("a provisional packet cannot PASS; commit the worktree first")
    findings, false_positives, rework = load_findings(args.findings)
    validate_findings(repo, findings, args.verdict)
    signed_at = args.signed_at or utc_now()
    verdict = {
        "schema": VERDICT_SCHEMA,
        "task_id": packet["task_id"],
        "packet_hash": packet_digest,
        "diff_sha256": packet["diff_sha256"],
        "base_tree": packet["base_tree"],
        "head_sha": packet["head_sha"],
        "model": args.model,
        "session": args.session,
        "review_kind": packet["review_kind"],
        "findings": findings,
        "false_positives": false_positives,
        "rework": rework,
        "verdict": args.verdict,
        "signed_at": signed_at,
    }
    if args.out:
        out = Path(args.out).resolve()
    else:
        out = (
            common_dir(repo)
            / "review"
            / "verdicts"
            / safe_name(packet["task_id"])
            / (safe_name(args.model) + "__" + safe_name(args.session) + ".json")
        )
    data = write_json(out, verdict)
    entry = {
        "schema": LEDGER_SCHEMA,
        "project": PROJECT,
        "task_id": packet["task_id"],
        "packet_hash": packet_digest,
        "packet_path": str(packet_path),
        "verdict_path": str(out),
        "diff_sha256": packet["diff_sha256"],
        "base_tree": packet["base_tree"],
        "head_sha": packet["head_sha"],
        "review_kind": packet["review_kind"],
        "model": args.model,
        "session": args.session,
        "verdict": args.verdict,
        "signed_at": signed_at,
        "brief_sha256": packet.get("brief", {}).get("sha256"),
        "toolchain_lock": packet.get("env_lock", {}).get("package_lock_sha"),
        "corpus_version": None,
    }
    append_ledger(repo, entry)
    return verdict, out, sha256(data)


def make_bypass(args) -> tuple[dict, Path]:
    repo = repo_root(args.repo)
    head_sha = git(repo, "rev-parse", args.head)
    entry = {
        "schema": LEDGER_SCHEMA,
        "project": PROJECT,
        "task_id": args.task_id,
        "packet_hash": None,
        "packet_path": None,
        "verdict_path": None,
        "diff_sha256": None,
        "base_tree": None,
        "head_sha": head_sha,
        "review_kind": "code",
        "model": None,
        "session": None,
        "verdict": "BYPASS",
        "reason": args.reason,
        "approved_by": args.approved_by,
        "signed_at": utc_now(),
        "brief_sha256": None,
        "toolchain_lock": None,
        "corpus_version": None,
    }
    return entry, append_ledger(repo, entry)


def read_ledger(repo: Path) -> list[dict]:
    path = common_dir(repo) / "review-ledger.jsonl"
    if not path.is_file():
        return []
    entries = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ReviewError("review-ledger.jsonl:%d is not JSON: %s" % (lineno, exc))
    return entries


def verify_files(packet_path: Path, verdict_path: Path) -> tuple[bool, str]:
    """Check one packet/verdict pair without a repository or the ledger.

    This is the cross-project conformance interface: `verify --packet --verdict`.
    It accepts any project, validates the self-hash and the verdict binding, and
    enforces the two content rules a file check can decide.
    """
    try:
        packet = read_json(packet_path)
        verdict = read_json(verdict_path)
    except ReviewError as exc:
        return False, str(exc)
    if not isinstance(packet, dict):
        return False, "the packet must be a JSON object"
    if not isinstance(verdict, dict):
        return False, "the verdict must be a JSON object"
    if packet.get("schema") != PACKET_SCHEMA:
        return False, "not a review-packet/2 packet"
    if verdict.get("schema") != VERDICT_SCHEMA:
        return False, "not a review-verdict/2 verdict"
    error = packet_required_error(packet)
    if error:
        return False, error
    error = verdict_required_error(verdict)
    if error:
        return False, error
    digest = packet_hash(packet)
    if packet.get("packet_hash") != digest:
        return False, "packet hash mismatch; the packet was edited after it was frozen"
    if verdict.get("packet_hash") != digest:
        return False, "verdict binds to a different packet"
    if verdict.get("task_id") != packet.get("task_id"):
        return False, "task_id mismatch"
    if verdict.get("review_kind") != packet.get("review_kind"):
        return False, "review_kind mismatch"
    for key in ("diff_sha256", "base_tree", "head_sha"):
        if verdict.get(key) != packet.get(key):
            return False, "%s mismatch" % key
    value = verdict.get("verdict")
    if value not in VERDICTS:
        return False, "unknown verdict %r" % value
    if value == "PASS" and packet.get("worktree") == "provisional":
        return False, "a provisional packet cannot PASS"
    findings = verdict.get("findings")
    if not isinstance(findings, list):
        return False, "findings must be a list"
    for finding in findings:
        error = finding_error(finding)
        if error:
            return False, error
    if value == "PASS" and any(f["status"] == "open" and f["tier"] in ("blocker", "must_fix") for f in findings):
        return False, "PASS with an open blocker or must_fix"
    return True, "packet and verdict agree"


def verify_head(repo: Path, base: str, head: str) -> tuple[bool, str]:
    merge_base = git(repo, "merge-base", base, head)
    head_sha = git(repo, "rev-parse", head)
    base_tree = git(repo, "rev-parse", merge_base + "^{tree}")
    diff_sha = sha256(git_bytes(repo, "diff", "--binary", "--full-index", merge_base + ".." + head))
    for entry in reversed(read_ledger(repo)):
        if entry.get("project") != PROJECT:
            continue
        if entry.get("head_sha") != head_sha or entry.get("diff_sha256") != diff_sha:
            continue
        if entry.get("base_tree") != base_tree or entry.get("verdict") != "PASS":
            continue
        if entry.get("review_kind") != "code":
            continue
        packet_path = Path(entry.get("packet_path", ""))
        verdict_path = Path(entry.get("verdict_path", ""))
        if not packet_path.is_file() or not verdict_path.is_file():
            continue
        try:
            packet = read_json(packet_path)
            verdict = read_json(verdict_path)
        except ReviewError:
            continue
        if not isinstance(packet, dict) or not isinstance(verdict, dict):
            continue
        if verdict.get("schema") != VERDICT_SCHEMA:
            continue
        if packet_required_error(packet) or verdict_required_error(verdict):
            continue
        digest = packet_hash(packet)
        if packet.get("packet_hash") != digest or entry.get("packet_hash") != digest:
            continue
        if packet.get("worktree") == "provisional":
            continue
        if (
            packet.get("head_sha") != head_sha
            or packet.get("diff_sha256") != diff_sha
            or packet.get("base_tree") != base_tree
        ):
            continue
        gate = packet.get("gate") or {}
        expires_at = gate.get("expires_at")
        if gate.get("result") == "PASS" and expires_at and int(expires_at) < int(time.time()):
            continue
        if verdict.get("packet_hash") != digest:
            continue
        if verdict.get("task_id") != packet.get("task_id"):
            continue
        if (
            verdict.get("diff_sha256") != diff_sha
            or verdict.get("head_sha") != head_sha
            or verdict.get("base_tree") != base_tree
            or verdict.get("review_kind") != "code"
        ):
            continue
        if verdict.get("verdict") != "PASS":
            continue
        findings = verdict.get("findings")
        if not isinstance(findings, list):
            continue
        if any(finding_error(f) for f in findings):
            continue
        if any(f.get("status") == "open" and f.get("tier") in ("blocker", "must_fix") for f in findings):
            continue
        return True, "review PASS: %s (%s/%s)" % (
            entry.get("task_id"),
            entry.get("model"),
            entry.get("session"),
        )
    return False, "no PASS verdict for %s (%s); create a packet and a verdict first" % (
        head_sha[:12],
        diff_sha[:12],
    )


def check_push(repo: Path, base: str, head: str) -> tuple[bool, str]:
    if not base or set(base) <= {"0"}:
        return True, "new branch; review check skipped"
    if _run(repo, "cat-file", "-e", base + "^{commit}", check=False).returncode != 0:
        return False, "cannot resolve the push base %s; fetch first" % base
    if _run(repo, "merge-base", "--is-ancestor", head, base, check=False).returncode == 0:
        return True, "no new commits"
    commits = [line for line in git(repo, "log", "--format=%s", base + ".." + head).splitlines() if line]
    changed = [
        part
        for part in git_bytes(repo, "diff", "--name-only", "-z", base + ".." + head)
        .decode("utf-8", "replace")
        .split("\0")
        if part
    ]
    sensitive = [p for p in changed if p.startswith(SENSITIVE_PREFIXES)]
    needs_review = any(FIX_COMMIT_RE.match(subject) for subject in commits) or bool(sensitive)
    if not needs_review:
        return True, "review not required (no fix or FC-coupled change)"
    return verify_head(repo, base, head)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    packet = sub.add_parser("packet", help="write a review packet for HEAD")
    packet.add_argument("--repo", default=".")
    packet.add_argument("--task-id", required=True)
    packet.add_argument("--base", default="origin/main")
    packet.add_argument("--brief", required=True)
    packet.add_argument("--review-kind", choices=("code", "evidence"), default="code")
    packet.add_argument("--out")
    packet.add_argument("--test-command")
    packet.add_argument("--test-exit", type=int)
    packet.add_argument("--test-passed", type=int)
    packet.add_argument("--test-failed", type=int)
    packet.add_argument("--test-skipped", type=int)
    packet.add_argument("--ran-by")
    packet.add_argument("--evidence-level", choices=EVIDENCE_LEVELS)
    packet.add_argument("--test-log")
    packet.add_argument("--evidence", action="append", metavar="NAME=PATH")
    packet.add_argument("--gate-json")
    packet.add_argument("--blind", action="store_true")

    verdict = sub.add_parser("verdict", help="write a verdict and append it to the ledger")
    verdict.add_argument("--repo", default=".")
    verdict.add_argument("--packet", required=True)
    verdict.add_argument("--verdict", required=True, choices=VERDICTS)
    verdict.add_argument("--model", required=True)
    verdict.add_argument("--session", required=True)
    verdict.add_argument("--findings", required=True)
    verdict.add_argument("--out")
    verdict.add_argument("--signed-at")

    verify = sub.add_parser("verify", help="require a PASS verdict for a commit")
    verify.add_argument("--repo", default=".")
    verify.add_argument("--base", default="origin/main")
    verify.add_argument("--head", default="HEAD")
    verify.add_argument("--packet", help="file-level check with --verdict")
    verify.add_argument("--verdict", help="file-level check with --packet")

    check = sub.add_parser("check-push", help="classify a push and verify when required")
    check.add_argument("--repo", default=".")
    check.add_argument("--base", required=True)
    check.add_argument("--head", required=True)

    bypass = sub.add_parser("bypass", help="record an approved emergency push in the ledger")
    bypass.add_argument("--repo", default=".")
    bypass.add_argument("--task-id", required=True)
    bypass.add_argument("--head", default="HEAD")
    bypass.add_argument("--reason", required=True)
    bypass.add_argument("--approved-by", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "verify" and (args.packet or args.verdict):
            if not (args.packet and args.verdict):
                raise ReviewError("--packet and --verdict go together")
            ok, message = verify_files(Path(args.packet), Path(args.verdict))
            print(message, file=sys.stdout if ok else sys.stderr)
            return 0 if ok else 1
        repo = repo_root(args.repo)
        if args.command == "packet":
            packet, out, digest = make_packet(args)
            print("%s packet %s %s" % (digest, packet["head_sha"][:12], out))
            return 0
        if args.command == "verdict":
            verdict, out, digest = make_verdict(args)
            print("%s verdict %s %s" % (digest[:12], verdict["verdict"], out))
            return 0
        if args.command == "verify":
            ok, message = verify_head(repo, args.base, args.head)
            print(message, file=sys.stdout if ok else sys.stderr)
            return 0 if ok else 1
        if args.command == "check-push":
            ok, message = check_push(repo, args.base, args.head)
            print("[review] " + message, file=sys.stdout if ok else sys.stderr)
            return 0 if ok else 1
        if args.command == "bypass":
            entry, path = make_bypass(args)
            print("BYPASS %s %s" % (entry["head_sha"][:12], path))
            return 0
    except ReviewError as exc:
        print("review_packet: %s" % exc, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
