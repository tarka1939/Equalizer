"""Run the Windows audio-engine tests in the eq-win VM, from a clean snapshot.

  python vm/windows/run_tests.py                       # both suites, committed HEAD
  python vm/windows/run_tests.py --worktree --suite inrepo

Each suite restores snapshot "provisioned" first, so the two never see each
other's registry changes:

  eqapo   Equalizer APO applying CurveGen output in the live engine
          (LIVE_TEST_PLAN.md L2.1-L2.5): attach through Device Selector,
          reboot, then measure each config by WASAPI loopback.
  inrepo  This repo's Equalizer.dll in the live engine (L4), one FxProperties
          layout per variant, each measured against "bypass", "the curve
          once" and "the curve twice"; then its preset file, loaded while
          audio runs (L4.5, step inrepo_preset).

The source goes in as a `git archive` of one commit; Equalizer.dll is built on
the host (MSVC, Release|x64) and copied in -- the guest has no compiler.
Every step's output is saved to <results>/windows-<stamp>/<suite>/<step>.log
and its verdict to summary.tsv.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import REPO, archive, commit_under_test  # noqa: E402
from vbox import (Guest, keep_host_awake, pause_reason, power_off, require_free,  # noqa: E402
                  require_memory, vbox, wait_state)

TASK = r"C:\eq\src\vm\windows\as_task.ps1"
TESTS = r"C:\eq\src\vm\windows\guest_tests.ps1"
# Measurement steps each leave the VM as they found it, so one failing does
# not skip the others: a silent config says nothing about the next one, and
# an in-repo layout that does not load is exactly when the other layouts
# matter. Every other step's failure skips the rest, since later steps build
# on it. guest_tests.ps1 exits 3 when a measurement could not undo its
# changes; that one does skip the rest.
MEASUREMENTS = {"eqapo", "inrepo", "inrepo_preset"}
NOT_RESTORED = 3

# (step, variant, informational) -- informational steps are logged, never FAIL.
# "reboot" is handled on the host.
SUITES = {
    "eqapo": [
        ("setup", "", False), ("pytest", "", False), ("inventory", "", True),
        ("baseline", "", False), ("eqapo_attach", "", False), ("reboot", "", False),
        ("inventory", "", True), ("eqapo_check", "", False),
        ("eqapo", "synthetic", False), ("eqapo", "param", False), ("eqapo", "perch", False),
        ("eqapo", "leak", False), ("eqapo", "fullscale", False),
        # L2.5: GraphicEQ (the curve layer) against fir.curve_db's model of
        # Equalizer APO's interpolation; the steep one is informational until
        # it has been seen to hold.
        ("eqapo", "graphiceq", False), ("eqapo", "graphiceq_steep", True),
        # L2.5: autoeq --mode hybrid ("fir" before 2026-12-10; wide bells + a dense GraphicEQ line, plus a
        # curve layer's line); informational until it has been seen to hold.
        ("eqapo", "autoeq_fir", True),
    ],
    "inrepo": [
        ("setup", "", False), ("inventory", "", True), ("baseline", "", False),
        ("inrepo_register", "", False),
        ("inrepo", "sfx", False), ("inrepo", "csfx", True), ("inrepo", "sfx_mfx", True),
        # Whether an unsigned APO needs DisableProtectedAudioDG (F5): the same
        # layout with the value forced each way, whatever the snapshot holds.
        ("inrepo", "sfx_dpadg0", True), ("inrepo", "sfx_dpadg1", True),
        ("inrepo_preset", "", False),
    ],
}


def reboot(guest):
    # A power cycle, not shutdown /r: see vbox.stuck_after_reset.
    if not guest.reboot(1800):
        raise SystemExit("guest did not come back after the reboot")


def run_suite(a, suite, guest, srczip, dll, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    power_off(a.name)
    vbox("snapshot", a.name, "restore", "provisioned")
    vbox("startvm", a.name, "--type", "headless")
    rows = []
    try:
        if not guest.wait_ready(1800):
            raise SystemExit("guest did not come up")
        guest.copyto([srczip, dll], r"C:\eq")
        r = guest.ps(r"Expand-Archive C:\eq\src.zip C:\eq\src -Force", check=False)
        if r.returncode:
            raise SystemExit("could not unpack the source in the guest")
        gated = set()   # failed steps that skip everything after them
        for step, variant, informational in SUITES[suite]:
            label = step + (f"-{variant}" if variant else "")
            t0 = time.time()
            if step == "reboot":
                reboot(guest)
                verdict, log = "PASS", "rebooted\n"
            elif gated and step != "inventory":
                verdict, log = "SKIP", f"skipped after {sorted(gated)}\n"
            else:
                cmd = f"& {TESTS} -Step {step}" + (f" -Variant {variant}" if variant else "")
                r = guest.ps(f"& {TASK} -As User -TimeoutSec 1800 -Command '{cmd}'",
                             check=False, capture=True, quiet=True, timeout=2400)
                log = (r.stdout or "") + (r.stderr or "")
                ok = r.returncode == 0
                verdict = "PASS" if ok else ("INFO" if informational else "FAIL")
                # guestcontrol reports a guest exit code N as 32 + N; below 32
                # it is VBoxManage's own failure (e.g. VERR_TIMEOUT after the
                # host slept), so the step's restore may never have run.
                not_restored = r.returncode in (NOT_RESTORED, 32 + NOT_RESTORED)
                rig_failed = 0 < r.returncode < 32
                if rig_failed:
                    log += f"\n[run_tests] guestcontrol failed (exit {r.returncode}); the guest's state is unknown\n"
                if not ok and (step not in MEASUREMENTS or not_restored or rig_failed):
                    gated.add(label)
            if verdict == "FAIL":   # what the guest's screen shows, e.g. a dialog in the way
                vbox("controlvm", a.name, "screenshotpng",
                     str(out / f"{len(rows):02d}-{label}.png"), check=False, quiet=True)
            (out / f"{len(rows):02d}-{label}.log").write_text(log, encoding="utf-8")
            row = f"{label}\t{verdict}\t{time.time() - t0:.0f}s"
            rows.append(row)
            print(f"  {suite}: {row}", flush=True)
    except SystemExit:
        why = pause_reason(a.name, Path(a.base) / a.name)
        if why:
            raise SystemExit(why)
        raise
    finally:
        (out / "summary.tsv").write_text("".join(r + "\n" for r in rows))
        if not a.keep_running:
            power_off(a.name, graceful_timeout=300)
            wait_state(a.name, ("poweroff", "aborted"))
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--suite", choices=["eqapo", "inrepo", "all"], default="all")
    p.add_argument("--name", default="eq-win")
    p.add_argument("--base", default="D:/VMs")
    p.add_argument("--results", default="D:/VMs/results")
    p.add_argument("--dll", default=str(REPO / "Equalizer" / "x64" / "Release" / "Equalizer.dll"),
                   help="Equalizer.dll built from the commit under test")
    p.add_argument("--worktree", action="store_true", help="Test uncommitted changes too")
    p.add_argument("--keep-running", action="store_true")
    a = p.parse_args()

    require_free(a.base, 10, "a Windows test run")
    require_memory(6.5, "a Windows test run")   # the VM takes 4 GB and VirtualBox some more
    keep_host_awake()
    dll = Path(a.dll)
    if not dll.exists():
        raise SystemExit(f"{dll} not found; build Equalizer.vcxproj Release|x64 first")
    sha = commit_under_test(a.worktree)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    res = Path(a.results) / f"windows-{stamp}"
    res.mkdir(parents=True)
    srczip = res / "src.zip"
    archive(sha, srczip)
    (res / "commit.txt").write_text(sha + ("  (working tree)\n" if a.worktree else "\n"))
    print(f"Testing {sha[:12]}{' (working tree)' if a.worktree else ''} -> {res}")
    print(f"  Equalizer.dll: {dll} ({time.ctime(dll.stat().st_mtime)})")

    guest = Guest(a.name, "eq", Path(a.base) / a.name / "guest-password.txt")
    suites = ["eqapo", "inrepo"] if a.suite == "all" else [a.suite]
    rows = []
    for s in suites:
        rows += [f"{s}\t{r}" for r in run_suite(a, s, guest, srczip, dll, res / s)]
    (res / "summary.tsv").write_text("".join(r + "\n" for r in rows))
    print(f"\nResults: {res}\n" + "\n".join(rows))
    return 0 if all("\tFAIL\t" not in r and "\tSKIP\t" not in r for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
