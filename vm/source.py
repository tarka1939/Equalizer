"""Pin the code a VM test run uses to one commit (stdlib only)."""
import os
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def git(*args, env=None):
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, text=True,
                          capture_output=True, env=env).stdout.strip()


def worktree_commit():
    """Commit object of the whole working tree; no ref, index or stash touched."""
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(d) / "index"))
        git("read-tree", "HEAD", env=env)
        git("add", "-A", env=env)
        tree = git("write-tree", env=env)
    return git("commit-tree", tree, "-p", "HEAD", "-m", "vm test snapshot of the working tree")


def commit_under_test(worktree: bool):
    return worktree_commit() if worktree else git("rev-parse", "HEAD")


def bundle(sha, path: Path, stamp):
    """A git bundle holding `sha` (for guests that have git)."""
    ref = f"refs/eq-vm/{stamp}"
    git("update-ref", ref, sha)
    try:
        git("bundle", "create", str(path), ref)
    finally:
        git("update-ref", "-d", ref)


def archive(sha, path: Path):
    """A zip of the tree at `sha` (for guests without git)."""
    git("archive", "--format=zip", "-o", str(path), sha)
