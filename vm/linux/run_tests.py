"""Run the Linux test suite in the eq-linux VM, from a clean snapshot.

  python vm/linux/run_tests.py                 # test the committed HEAD
  python vm/linux/run_tests.py --worktree      # test the working tree as it is now

Restores snapshot "provisioned", boots the VM headless, ships the code in as a
git bundle (so the guest builds exactly one commit), runs guest_tests.sh, then
copies the results to <--results>/linux-<timestamp> and powers the VM off.
--worktree snapshots uncommitted and untracked files into a throwaway commit
first, without touching your index, branch or stash.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import bundle, commit_under_test  # noqa: E402
from vbox import Ssh, keep_host_awake, pause_reason, power_off, require_free, vbox, wait_state  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", default="eq-linux")
    p.add_argument("--base", default="D:/VMs")
    p.add_argument("--ssh-port", type=int, default=2222)
    p.add_argument("--results", default="D:/VMs/results")
    p.add_argument("--worktree", action="store_true", help="Test uncommitted changes too")
    p.add_argument("--keep-running", action="store_true", help="Leave the VM up afterwards")
    a = p.parse_args()

    vmdir = Path(a.base) / a.name
    require_free(a.base, 6, "a Linux test run")
    keep_host_awake()
    sha = commit_under_test(a.worktree)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    res = Path(a.results) / f"linux-{stamp}"
    res.mkdir(parents=True)
    print(f"Testing {sha[:12]}{' (working tree)' if a.worktree else ''} -> {res}")

    src = res / "src.bundle"
    bundle(sha, src, stamp)

    power_off(a.name)
    vbox("snapshot", a.name, "restore", "provisioned")
    vbox("startvm", a.name, "--type", "headless")
    ssh = Ssh(vmdir / "id_ed25519", a.ssh_port, "eq", vmdir / "known_hosts")
    try:
        if not ssh.wait(300):
            raise SystemExit("guest did not come up")
        ssh.put(src, "/tmp/src.bundle")
        # The bundle's one ref lives outside refs/heads (so the host repo
        # never grows a branch), which `git clone` would skip: fetch it.
        ssh.run("git init -q ~/src && git -C ~/src fetch -q /tmp/src.bundle "
                f"'+refs/eq-vm/*:refs/eq-vm/*' && git -C ~/src checkout -q --detach {sha}")
        rc = ssh.run("bash ~/src/vm/linux/guest_tests.sh ~/results", check=False).returncode
        ssh.get("~/results/.", str(res))
    except (SystemExit, subprocess.CalledProcessError):
        why = pause_reason(a.name, vmdir)
        if why:
            raise SystemExit(why)
        raise
    finally:
        if not a.keep_running:
            power_off(a.name)
            wait_state(a.name, ("poweroff", "aborted"))
    (res / "commit.txt").write_text(sha + ("  (working tree)\n" if a.worktree else "\n"))
    print(f"\nResults: {res}\n" + (res / "summary.tsv").read_text())
    return rc


if __name__ == "__main__":
    sys.exit(main())
