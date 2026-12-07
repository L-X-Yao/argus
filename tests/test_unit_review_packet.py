"""scripts/review_packet.py: packet, verdict, ledger and the pre-push policy."""

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from scripts.review_packet import main, packet_hash, verify_head


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    (root / ".gitignore").write_text("logs/\n", encoding="utf-8")
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    (root / "brief.md").write_text("review this\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "feat: initial")
    git(root, "branch", "-M", "main")
    git(root, "checkout", "-qb", "work")
    return root


def commit(repo: Path, message: str, path: str, text: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git(repo, "add", path)
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def packet(repo: Path, task: str = "argus-2026-12-07-test") -> tuple[str, Path]:
    assert (
        main(
            [
                "packet",
                "--repo",
                str(repo),
                "--task-id",
                task,
                "--base",
                "main",
                "--brief",
                str(repo / "brief.md"),
            ]
        )
        == 0
    )
    path = repo / ".git" / "review" / "packets" / (task + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return packet_hash(data), path


def findings_file(repo: Path, findings=()) -> Path:
    # Outside the repository: an untracked findings file would make the next
    # packet provisional.
    path = repo.parent / "findings.json"
    path.write_text(json.dumps({"findings": list(findings)}), encoding="utf-8")
    return path


def verdict(repo: Path, packet_path: Path, found: Path, value: str = "PASS") -> int:
    return main(
        [
            "verdict",
            "--repo",
            str(repo),
            "--packet",
            str(packet_path),
            "--verdict",
            value,
            "--model",
            "step-5",
            "--session",
            "argus-step",
            "--findings",
            str(found),
        ]
    )


def test_packet_is_canonical_and_clean(repo):
    digest, path = packet(repo)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert packet_hash(data) == digest
    assert data["packet_hash"] == digest
    assert data["schema"] == "review-packet/2"
    assert data["project"] == "argus"
    assert data["worktree"] == "clean"
    assert data["merge_base"] == git(repo, "rev-parse", "main")


def test_packet_ignores_gitignored_files(repo):
    _, first = packet(repo)
    before = json.loads(first.read_text(encoding="utf-8"))["worktree_hash"]
    (repo / "logs").mkdir()
    (repo / "logs" / "run.tlog").write_text("data", encoding="utf-8")
    _, second = packet(repo, task="argus-2026-12-07-test-2")
    after = json.loads(second.read_text(encoding="utf-8"))["worktree_hash"]
    assert before == after


def test_dirty_worktree_is_provisional_and_cannot_pass(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    (repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    _, path = packet(repo)
    assert json.loads(path.read_text(encoding="utf-8"))["worktree"] == "provisional"
    found = findings_file(repo)
    assert verdict(repo, path, found) == 2


def test_pass_verdict_verifies_and_stales_after_a_commit(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(repo)
    assert verdict(repo, path, found) == 0
    assert main(["verify", "--repo", str(repo), "--base", "main", "--head", "HEAD"]) == 0
    commit(repo, "fix: another thing", "src/a.py", "x = 3\n")
    assert main(["verify", "--repo", str(repo), "--base", "main", "--head", "HEAD"]) == 1


def test_no_data_verdict_does_not_verify(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(repo)
    assert verdict(repo, path, found, "NO_DATA") == 0
    assert main(["verify", "--repo", str(repo), "--base", "main", "--head", "HEAD"]) == 1


def test_file_verify_checks_the_binding(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(
        repo,
        [
            {
                "id": "M1",
                "tier": "must_fix",
                "severity": "high",
                "file": "src/a.py",
                "line": 1,
                "evidence": "needs a regression test",
                "status": "open",
            }
        ],
    )
    assert verdict(repo, path, found, "WARN") == 0
    verdict_path = next((repo / ".git" / "review" / "verdicts").rglob("*.json"))
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 0
    data = json.loads(path.read_text(encoding="utf-8"))
    data["head_sha"] = "0" * 40
    path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 1


def test_fixed_findings_need_a_fail_first_commit(repo):
    first = commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    base = {
        "id": "M1",
        "tier": "must_fix",
        "severity": "high",
        "file": "src/a.py",
        "line": 1,
        "evidence": "the test fails without the fix",
        "status": "fixed",
    }
    found = findings_file(repo, [base])
    assert verdict(repo, path, found) == 2
    found = findings_file(repo, [{**base, "fail_first_commit": "0" * 40}])
    assert verdict(repo, path, found) == 2
    found = findings_file(repo, [{**base, "fail_first_commit": first}])
    assert verdict(repo, path, found) == 0
    found = findings_file(repo, [{**base, "fixed_evidence": "regression run 2026-12-07"}])
    assert verdict(repo, path, found) == 0
    found = findings_file(repo, [{**base, "fail_first_commit": first, "fixed_evidence": True}])
    assert verdict(repo, path, found) == 2


def test_secret_like_content_refuses_the_packet(repo):
    commit(repo, "fix: add token", "src/token.txt", "a" + "0" * 47 + "\n")
    assert (
        main(
            [
                "packet",
                "--repo",
                str(repo),
                "--task-id",
                "argus-2026-12-07-secret",
                "--base",
                "main",
                "--brief",
                str(repo / "brief.md"),
            ]
        )
        == 2
    )


def test_check_push_requires_fix_or_fc_paths(repo):
    base = git(repo, "rev-parse", "main")
    docs_head = commit(repo, "docs: something", "docs/x.md", "x\n")
    assert main(["check-push", "--repo", str(repo), "--base", base, "--head", docs_head]) == 0
    fix_head = commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    assert main(["check-push", "--repo", str(repo), "--base", base, "--head", fix_head]) == 1
    fc_head = commit(repo, "feat: change commands", "backend/commands/x.py", "x = 1\n")
    assert main(["check-push", "--repo", str(repo), "--base", base, "--head", fc_head]) == 1
    _, path = packet(repo, task="argus-2026-12-07-push")
    found = findings_file(repo)
    assert verdict(repo, path, found) == 0
    assert main(["check-push", "--repo", str(repo), "--base", base, "--head", fc_head]) == 0


def test_bypass_is_recorded_but_does_not_verify(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    assert (
        main(
            [
                "bypass",
                "--repo",
                str(repo),
                "--task-id",
                "argus-2026-12-07-emergency",
                "--head",
                "HEAD",
                "--reason",
                "emergency",
                "--approved-by",
                "user",
            ]
        )
        == 0
    )
    assert main(["verify", "--repo", str(repo), "--base", "main", "--head", "HEAD"]) == 1
    ledger = repo / ".git" / "review-ledger.jsonl"
    entries = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert entries[-1]["verdict"] == "BYPASS"
    assert entries[-1]["approved_by"] == "user"


def test_ledger_is_private(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(repo)
    assert verdict(repo, path, found) == 0
    ledger = repo / ".git" / "review-ledger.jsonl"
    if os.name != "nt":
        # Windows has no POSIX mode bits; the file inherits the directory ACL.
        assert stat.S_IMODE(os.stat(ledger).st_mode) == 0o600


def test_verdict_refuses_a_tampered_packet(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["head_sha"] = "0" * 40
    path.write_text(json.dumps(data), encoding="utf-8")
    found = findings_file(repo)
    assert verdict(repo, path, found) == 2


def test_file_verify_rejects_malformed_findings_and_truthy_evidence(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(
        repo,
        [
            {
                "id": "M1",
                "tier": "suggestion",
                "severity": "low",
                "file": "src/a.py",
                "line": 1,
                "evidence": "x",
                "status": "open",
            }
        ],
    )
    assert verdict(repo, path, found, "WARN") == 0
    verdict_path = next((repo / ".git" / "review" / "verdicts").rglob("*.json"))
    data = json.loads(verdict_path.read_text(encoding="utf-8"))
    data["findings"] = [{"status": "open", "tier": "must-fix"}]
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 1
    data["findings"] = {}
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 1
    data["findings"] = [
        {
            "id": "M1",
            "tier": "must_fix",
            "severity": "high",
            "file": "src/a.py",
            "line": 1,
            "evidence": "x",
            "status": "fixed",
            "fixed_evidence": True,
        }
    ]
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 1
    bad = repo / "bad-json.json"
    bad.write_text("{", encoding="utf-8")
    assert main(["verify", "--packet", str(bad), "--verdict", str(verdict_path)]) == 1
    binary = repo / "bad.bin"
    binary.write_bytes(b"\xff\xfe\x00")
    assert main(["verify", "--packet", str(binary), "--verdict", str(verdict_path)]) == 1
    listjson = repo / "list.json"
    listjson.write_text("[]", encoding="utf-8")
    assert main(["verify", "--packet", str(listjson), "--verdict", str(verdict_path)]) == 1
    data["findings"] = [
        {
            "id": "M1",
            "tier": "must_fix",
            "severity": "high",
            "file": "",
            "line": 0,
            "status": "open",
        }
    ]
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 1
    data["findings"] = [
        {
            "id": "M1",
            "tier": "suggestion",
            "severity": "low",
            "file": "src/a.py",
            "line": True,
            "status": "open",
        }
    ]
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["verify", "--packet", str(path), "--verdict", str(verdict_path)]) == 1


def test_verify_head_rejects_a_swapped_verdict(repo):
    head_a = commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, packet_a = packet(repo, task="argus-2026-12-07-a")
    found = findings_file(repo)
    assert verdict(repo, packet_a, found) == 0
    commit(repo, "fix: another thing", "src/b.py", "y = 2\n")
    _, packet_b = packet(repo, task="argus-2026-12-07-b")
    assert verdict(repo, packet_b, found) == 0
    verdict_b = next((repo / ".git" / "review" / "verdicts" / "argus-2026-12-07-b").glob("*.json"))
    ledger = repo / ".git" / "review-ledger.jsonl"
    entries = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    for entry in entries:
        if entry.get("task_id") == "argus-2026-12-07-a":
            entry["verdict_path"] = str(verdict_b)
    ledger.write_text(
        "".join(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n" for entry in entries),
        encoding="utf-8",
    )
    assert verify_head(repo, "main", head_a)[0] is False


def test_findings_must_be_a_list(repo):
    commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    raw = repo.parent / "findings.json"
    raw.write_text(json.dumps({"findings": {}}), encoding="utf-8")
    assert verdict(repo, path, raw) == 2


def test_verify_head_rejects_malformed_findings(repo):
    head = commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(repo)
    assert verdict(repo, path, found) == 0
    verdict_path = next((repo / ".git" / "review" / "verdicts").rglob("*.json"))
    data = json.loads(verdict_path.read_text(encoding="utf-8"))
    data["findings"] = [{"status": "open", "tier": "must-fix"}]
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert verify_head(repo, "main", head)[0] is False


def test_file_verify_rejects_a_minimal_pair(repo):
    minimal = {
        "schema": "review-packet/2",
        "project": "argus",
        "worktree": "clean",
    }
    digest = packet_hash(minimal)
    minimal["packet_hash"] = digest
    packet_path = repo / "minimal-packet.json"
    packet_path.write_text(json.dumps(minimal), encoding="utf-8")
    verdict = {
        "schema": "review-verdict/2",
        "packet_hash": digest,
        "findings": [],
        "verdict": "WARN",
    }
    verdict_path = repo / "minimal-verdict.json"
    verdict_path.write_text(json.dumps(verdict), encoding="utf-8")
    assert main(["verify", "--packet", str(packet_path), "--verdict", str(verdict_path)]) == 1


def test_verify_head_rejects_a_verdict_schema_mismatch(repo):
    head = commit(repo, "fix: a thing", "src/a.py", "x = 1\n")
    _, path = packet(repo)
    found = findings_file(repo)
    assert verdict(repo, path, found) == 0
    verdict_path = next((repo / ".git" / "review" / "verdicts").rglob("*.json"))
    data = json.loads(verdict_path.read_text(encoding="utf-8"))
    data["schema"] = "review-verdict/1"
    verdict_path.write_text(json.dumps(data), encoding="utf-8")
    assert verify_head(repo, "main", head)[0] is False
