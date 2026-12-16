"""Small Git CLI wrapper used by the dual-machine coordinator."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class GitError(RuntimeError):
    """A Git command needed by sync failed."""


class GitCommandError(GitError):
    def __init__(self, args: List[str], returncode: int, stdout: str, stderr: str):
        self.args_list = args
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        detail = (stderr or stdout or "").strip()
        super().__init__(f"git {' '.join(args)} failed ({returncode}): {detail}")


class GitRepo:
    def __init__(self, root: Path, *, remote: str = "origin", branch: str = "main"):
        self.root = Path(root)
        self.remote = remote
        self.branch = branch

    def run(
        self,
        args: List[str],
        *,
        check: bool = True,
        timeout: float = 120,
        extra_env: Optional[Dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GCM_INTERACTIVE": "Never"})
        if extra_env:
            env.update(extra_env)
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *args],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitError(f"git {' '.join(args)} timed out after {timeout}s") from exc
        if check and result.returncode != 0:
            raise GitCommandError(args, result.returncode, result.stdout, result.stderr)
        return result

    def rev_parse(self, ref: str) -> Optional[str]:
        result = self.run(["rev-parse", "--verify", "--quiet", ref], check=False, timeout=20)
        if result.returncode != 0:
            return None
        return result.stdout.strip() or None

    def status_porcelain(self) -> str:
        return self.run(["status", "--porcelain"], timeout=30).stdout.strip()

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        result = self.run(["merge-base", "--is-ancestor", ancestor, descendant], check=False, timeout=30)
        if result.returncode == 0:
            return True
        if result.returncode == 1:
            return False
        raise GitCommandError(["merge-base", "--is-ancestor", ancestor, descendant], result.returncode, result.stdout, result.stderr)

    def fetch_main(self, *, timeout: float = 120) -> str:
        self.run(
            [
                "fetch",
                "--quiet",
                "--prune",
                self.remote,
                f"+refs/heads/{self.branch}:refs/remotes/{self.remote}/{self.branch}",
            ],
            timeout=timeout,
        )
        sha = self.rev_parse(f"refs/remotes/{self.remote}/{self.branch}")
        if not sha:
            raise GitError(f"remote branch {self.branch} is missing")
        return sha

    def merge_fast_forward(self, ref: str) -> None:
        self.run(["merge", "--ff-only", "--quiet", ref], timeout=60)

    def reset_hard(self, ref: str) -> None:
        self.run(["reset", "--hard", "--quiet", ref], timeout=60)

    def file_at(self, ref: str, relative_path: str) -> Optional[str]:
        spec = f"{ref}:{relative_path}"
        exists = self.run(["cat-file", "-e", spec], check=False, timeout=20)
        if exists.returncode != 0:
            return None
        return self.run(["show", spec], timeout=30).stdout

    def commit_paths(self, paths: List[str], message: str) -> Optional[str]:
        """Stage and commit only the listed paths. Return new HEAD, or None if unchanged."""
        self.run(["add", "-A", "--", *paths], timeout=60)
        diff = self.run(["diff", "--cached", "--quiet", "--", *paths], check=False, timeout=30)
        if diff.returncode == 0:
            return None
        if diff.returncode != 1:
            raise GitCommandError(["diff", "--cached", "--quiet"], diff.returncode, diff.stdout, diff.stderr)
        self.run(["commit", "--quiet", "-m", message, "--", *paths], timeout=60)
        return self.rev_parse("HEAD")

    def push_main(self) -> subprocess.CompletedProcess:
        return self.run(
            ["push", "--porcelain", self.remote, f"HEAD:refs/heads/{self.branch}"],
            check=False,
            timeout=120,
        )

    # ---- remote claim branches ------------------------------------------------
    def _claim_ref(self, date_str: str, prefix: str) -> str:
        return f"refs/heads/{prefix}{date_str}"

    def make_claim_commit(
        self, base_sha: str, date_str: str, payload: Dict[str, Any]
    ) -> str:
        lines = [f"claim {date_str}", ""] + [f"{key}={value}" for key, value in sorted(payload.items())]
        message = "\n".join(lines) + "\n"
        timestamp = int(payload["createdEpoch"])
        result = self.run(
            ["commit-tree", f"{base_sha}^{{tree}}", "-p", base_sha, "-m", message],
            timeout=30,
            extra_env={"GIT_AUTHOR_DATE": f"{timestamp} +0000", "GIT_COMMITTER_DATE": f"{timestamp} +0000"},
        )
        return result.stdout.strip()

    def push_claim(
        self, claim_sha: str, date_str: str, prefix: str, *, expected_old: Optional[str] = None
    ) -> subprocess.CompletedProcess:
        ref = self._claim_ref(date_str, prefix)
        args = ["push", "--porcelain"]
        if expected_old is not None:
            args.append(f"--force-with-lease={ref}:{expected_old}")
        args.extend([self.remote, f"{claim_sha}:{ref}"])
        return self.run(args, check=False, timeout=60)

    def remote_claim_oid(self, date_str: str, prefix: str) -> Optional[str]:
        ref = self._claim_ref(date_str, prefix)
        listed = self.run(["ls-remote", self.remote, ref], timeout=60)
        line = listed.stdout.strip().splitlines()
        if not line:
            return None
        return line[0].split()[0]

    def read_claim(self, date_str: str, prefix: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        oid = self.remote_claim_oid(date_str, prefix)
        if not oid:
            return None, None
        ref = self._claim_ref(date_str, prefix)
        self.run(["fetch", "--quiet", "--force", self.remote, f"+{ref}:refs/remotes/{self.remote}/{ref}"], timeout=60)
        message = self.run(["log", "-1", "--format=%B", oid], timeout=20).stdout
        return oid, parse_claim_message(message)

    def delete_claim(self, date_str: str, prefix: str, expected_oid: Optional[str]) -> subprocess.CompletedProcess:
        ref = self._claim_ref(date_str, prefix)
        args = ["push", "--porcelain"]
        if expected_oid:
            args.append(f"--force-with-lease={ref}:{expected_oid}")
        args.extend([self.remote, f":{ref}"])
        return self.run(args, check=False, timeout=60)


def is_rejection(result: subprocess.CompletedProcess) -> bool:
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    markers = ("[rejected]", "non-fast-forward", "fetch first", "already exists", "failed to update ref", "stale info")
    return any(marker in output.lower() for marker in markers)


def parse_claim_message(message: str) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    for line in message.splitlines()[1:]:
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        payload[key.strip()] = value.strip()
    return payload

