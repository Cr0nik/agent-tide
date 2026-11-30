"""Git safety guard for local changes and failover stashes."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any


class GitGuard:
    """Executes safe, shell=False Git operations on the target project directory."""

    def __init__(self) -> None:
        self.git_bin = shutil.which("git") or "git"

    def _run(self, project_dir: str | Path, args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.git_bin, *args],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )

    def is_git_repo(self, project_dir: str | Path) -> bool:
        p = Path(project_dir)
        if not p.exists():
            return False
        try:
            res = self._run(p, ["rev-parse", "--is-inside-work-tree"], timeout=10)
            return res.returncode == 0 and res.stdout.strip().lower() == "true"
        except Exception:
            return False

    def has_changes(self, project_dir: str | Path) -> bool:
        if not self.is_git_repo(project_dir):
            return False
        res = self._run(project_dir, ["status", "--porcelain"])
        return res.returncode == 0 and bool(res.stdout.strip())

    def changed_files(self, project_dir: str | Path) -> list[str]:
        if not self.is_git_repo(project_dir):
            return []
        res = self._run(project_dir, ["status", "--porcelain"])
        if res.returncode != 0:
            return []
        files: list[str] = []
        for line in res.stdout.splitlines():
            if len(line) >= 4:
                files.append(line[3:].strip())
        return files

    def stash_partial_work(
        self, project_dir: str | Path, run_id: str, checkpoint_id: str, provider: str
    ) -> dict[str, Any]:
        if not self.is_git_repo(project_dir):
            return {"stashed": False, "reason": "not_a_git_repo", "stash_ref": ""}
        if not self.has_changes(project_dir):
            return {"stashed": False, "reason": "clean_tree", "stash_ref": ""}

        label = f"agent-tide:failover:{run_id}:{checkpoint_id}:{provider}"
        res = self._run(project_dir, ["stash", "push", "-u", "-m", label])
        if res.returncode != 0:
            return {"stashed": False, "reason": res.stderr.strip(), "stash_ref": ""}

        ref = self._stash_hash(project_dir, label)
        return {"stashed": True, "reason": "ok", "stash_ref": ref or label, "label": label}

    def _stash_hash(self, project_dir: str | Path, label: str) -> str:
        listed = self._run(project_dir, ["stash", "list", "--format=%H%x09%gs"])
        for line in listed.stdout.splitlines():
            commit, _, subject = line.partition("\t")
            if subject.endswith(": " + label):
                return commit
        return ""

    def restore_stash(self, project_dir: str | Path, reference: str) -> str:
        # Old checkpoints stored a formatted stash line with a moving stash@{n} index.
        marker = "agent-tide:failover:"
        commit = reference
        if marker in reference:
            commit = self._stash_hash(project_dir, marker + reference.split(marker, 1)[1])
        if len(commit) not in (40, 64) or any(char not in "0123456789abcdef" for char in commit):
            return "A cópia de segurança do checkpoint não foi localizada."
        result = self._run(project_dir, ["stash", "apply", "--index", commit])
        return "" if result.returncode == 0 else result.stderr.strip() or result.stdout.strip() or "Falha ao restaurar os arquivos."

    def get_diff_summary(self, project_dir: str | Path, max_chars: int = 12000) -> dict[str, Any]:
        if not self.is_git_repo(project_dir):
            return {"is_git_repo": False, "status": "", "stat": "", "diff": "", "stashes": []}
        status = self._run(project_dir, ["status", "--short"]).stdout.strip()
        stat = self._run(project_dir, ["diff", "--stat"]).stdout.strip()
        raw_diff = self._run(project_dir, ["diff"]).stdout
        truncated = False
        if len(raw_diff) > max_chars:
            raw_diff = raw_diff[:max_chars] + "\n... [diff truncado para economia de contexto]"
            truncated = True
        stashes_out = self._run(project_dir, ["stash", "list", "-n", "5"]).stdout.strip()
        stashes = stashes_out.splitlines() if stashes_out else []
        return {
            "is_git_repo": True,
            "status": status,
            "stat": stat,
            "diff": raw_diff,
            "truncated": truncated,
            "stashes": stashes,
        }
