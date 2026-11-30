"""Create the disposable Windows 11 test VM (VirtualBox unattended install).

  python vm/windows/create_vm.py --iso D:/VMs/images/Win11_26H2_English_x64.iso \\
                                 --setup D:/VMs/images/win-setup

Builds VM "eq-win" under --base, installs Windows from the ISO with
VirtualBox's unattended installer, provisions it (provision.ps1) and leaves a
snapshot named "provisioned". run_tests.py restores that snapshot before every
run. If this script is interrupted after the install has started, run it again
with --resume to pick up from there.

The guest:
  * Runs unactivated: nothing here needs activation, and the VM is thrown
    away rather than kept.
  * Has one local administrator, "eq", whose password is generated into
    <vm folder>/guest-password.txt and only ever passed to VBoxManage as a
    file. UAC is off and the account logs on automatically: the tests need an
    interactive desktop (UI automation, the user's audio session) and
    unattended admin rights (APO registration, restarting audiosrv).
  * Has an Intel HDA controller on VirtualBox's *null* host audio driver.
    Windows sees an ordinary speaker endpoint (Microsoft's inbox HD Audio
    driver, no OEM APOs) and its audio engine runs normally, but nothing
    reaches the host's speakers. WASAPI loopback taps that engine, which is
    all the tests measure.
  * Has no shared folders, clipboard or drag-and-drop; files go in and out
    through guestcontrol only.

--setup must hold the installers provision.ps1 expects (see its header).
"""
import argparse
import re
import secrets
import string
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vbox import (Guest, guest_property, keep_host_awake, pause_reason, power_off, recover_hung_reset,  # noqa: E402
                  require_free, vbox, vm_exists, vm_state)

HERE = Path(__file__).resolve().parent
SETUP_FILES = ["python-3.12.10-amd64.exe", "vc_redist.x64.exe", "EqualizerAPO-x64-1.4.2.exe"]

# Runs once, elevated, at the end of the first logon (VirtualBox's
# VBOXPOST.CMD). Only what needs elevation *before* guestcontrol can get it:
# guestcontrol logs the user on with a UAC-filtered token while UAC is on.
# Autologon: Setup's AutoLogon is for a single logon; making it permanent
# here, while the password Setup stored is still present, keeps it.
# Last, a shutdown. VBOXPOST.CMD installs the Guest Additions, but on
# Windows 11 26H2 their VBoxService is left stopped until the next boot
# (exit code 1077, "no attempt to start it since the last boot"), and until it
# runs the host can neither see the guest nor reach it. wait_installed()
# starts the VM again cold (a warm restart can hang; see
# vbox.stuck_after_reset). The 30 s let VBOXPOST.CMD finish first.
POST_INSTALL = " & ".join([
    r'reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System /v EnableLUA /t REG_DWORD /d 0 /f',
    r'reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v AutoAdminLogon /t REG_SZ /d 1 /f',
    r'reg delete "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v AutoLogonCount /f',
    r'echo done> C:\eq-postinstall.txt',
    r'shutdown /s /t 30 /f',
])


def make_password(path: Path):
    if not path.exists():
        alphabet = string.ascii_letters + string.digits
        pw = "Eq-" + "".join(secrets.choice(alphabet) for _ in range(20)) + "-9a"
        path.write_text(pw)   # no trailing newline: VBoxManage reads the file verbatim
    return path


def pick_image(iso, wanted):
    """Index of the edition named `wanted` (e.g. "Windows 11 Pro") on the ISO."""
    out = vbox("unattended", "detect", f"--iso={iso}", "--machine-readable",
               capture=True, quiet=True).stdout
    # ImageIndex6="Windows 11 Pro (10.0.26300.9457 / x64 / en-US)"
    names = dict(re.findall(r'^ImageIndex(\d+)="(.*)"\s*$', out, re.M))
    for idx, name in names.items():
        if name.split(" (")[0].strip().lower() == wanted.lower():
            return int(idx), names
    raise SystemExit(f"no {wanted!r} image on the ISO; it has {names}")


def wait_installed(name, vmdir, timeout):
    """Wait for Windows Setup to finish: Guest Additions up and a user logged on."""
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        ga = guest_property(name, "/VirtualBox/GuestAdd/Version")
        users = guest_property(name, "/VirtualBox/GuestInfo/OS/LoggedInUsers")
        state = f"additions={ga or '-'} users={users or '-'}"
        if state != last:
            print(f"  [{(time.time() - t0) / 60:5.1f} min] {state}", flush=True)
            last = state
        if ga and users and users != "0":
            return True
        # Setup restarts the guest several times, and a warm reset can hang it.
        recover_hung_reset(name)
        if vm_state(name) == "poweroff":      # POST_INSTALL's shutdown
            print("  guest shut down after its post-install step; starting it again", flush=True)
            vbox("startvm", name, "--type", "headless", quiet=True)
        why = pause_reason(name, vmdir)
        if why:
            raise SystemExit(why)
        # A periodic screenshot is the only window into a headless install.
        vbox("controlvm", name, "screenshotpng", vmdir / "progress.png", check=False, quiet=True)
        time.sleep(30)
    return False


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--iso", required=True, help="Windows 11 x64 ISO")
    p.add_argument("--setup", required=True, help="Folder with the installers provision.ps1 needs")
    p.add_argument("--edition", default="Windows 11 Pro")
    p.add_argument("--name", default="eq-win")
    p.add_argument("--base", default="D:/VMs")
    p.add_argument("--cpus", type=int, default=2)
    p.add_argument("--memory", type=int, default=4096, help="MB")
    p.add_argument("--disk-gb", type=int, default=64)
    p.add_argument("--recreate", action="store_true")
    p.add_argument("--resume", action="store_true",
                   help="The VM exists and its unattended install is under way or done: "
                        "wait for it, then provision and snapshot")
    a = p.parse_args()

    # Installed Windows is ~20-25 GB on the dynamic disk; the snapshot, test
    # runs and host pagefile growth while it all runs need the rest.
    require_free(a.base, 45, "building the Windows VM")
    keep_host_awake()
    setup = Path(a.setup)
    missing = [f for f in SETUP_FILES if not (setup / f).exists()]
    if missing:
        raise SystemExit(f"missing from --setup: {missing}")

    vmdir = Path(a.base) / a.name
    if a.resume:
        resume(a, vmdir, setup)
        return
    if vm_exists(a.name):
        if not a.recreate:
            raise SystemExit(f"VM {a.name!r} exists; pass --recreate to rebuild it")
        power_off(a.name)
        vbox("unregistervm", a.name, "--delete")
    vmdir.mkdir(parents=True, exist_ok=True)
    pw = make_password(vmdir / "guest-password.txt")

    print("[1/6] VM")
    vbox("createvm", "--name", a.name, "--ostype", "Windows11_64",
         "--basefolder", a.base, "--register")
    vbox("modifyvm", a.name, "--memory", a.memory, "--cpus", a.cpus,
         "--firmware", "efi", "--tpm-type", "2.0", "--rtc-use-utc", "on",
         "--graphicscontroller", "vboxsvga", "--vram", 128,
         "--audio-enabled", "on", "--audio-controller", "hda", "--audio-driver", "null",
         "--audio-out", "on", "--audio-in", "off",
         "--nic1", "nat", "--usb-xhci", "on", "--mouse", "usbtablet",
         "--clipboard-mode", "disabled", "--drag-and-drop", "disabled")
    vdi = vmdir / f"{a.name}.vdi"
    vbox("createmedium", "disk", "--filename", vdi, "--size", a.disk_gb * 1024, "--format", "VDI")
    vbox("storagectl", a.name, "--name", "SATA", "--add", "sata",
         "--controller", "IntelAhci", "--portcount", 4)
    vbox("storageattach", a.name, "--storagectl", "SATA", "--port", 0, "--device", 0,
         "--type", "hdd", "--medium", vdi)

    print("[2/6] Unattended Windows install (an hour or more under Hyper-V)")
    index, names = pick_image(a.iso, a.edition)
    print(f"  image {index}: {names[str(index)]}")
    vbox("unattended", "install", a.name, f"--iso={a.iso}", "--user=eq",
         f"--user-password-file={pw}", "--full-user-name=Equalizer Test",
         "--install-additions", "--locale=en_US", "--country=US", "--time-zone=UTC",
         "--hostname=eq-win.local", f"--image-index={index}",
         f"--post-install-command={POST_INSTALL}")
    vbox("startvm", a.name, "--type", "headless")
    finish(a, vmdir, setup, pw)


def resume(a, vmdir, setup):
    pw = vmdir / "guest-password.txt"
    if not vm_exists(a.name) or not pw.exists():
        raise SystemExit(f"--resume: no VM {a.name!r} with {pw}")
    print("[1-2/6] Resuming: the VM exists, its install is under way or done")
    if vm_state(a.name) != "running":
        vbox("startvm", a.name, "--type", "headless")
    finish(a, vmdir, setup, pw)


def finish(a, vmdir, setup, pw):
    """From the running unattended install to snapshot "provisioned"."""
    if not wait_installed(a.name, vmdir, 4 * 3600):
        raise SystemExit(f"install did not finish; last screen: {vmdir / 'progress.png'}")

    guest = Guest(a.name, "eq", pw)
    if not guest.wait_ready(1800):
        raise SystemExit("guestcontrol never answered")
    marker = guest.ps(r"Test-Path C:\eq-postinstall.txt", capture=True, quiet=True).stdout.strip()
    if marker != "True":
        raise SystemExit("the post-install command did not run (no C:\\eq-postinstall.txt)")

    print("[3/6] Reboot (UAC off takes effect)")
    if not guest.reboot(1800):
        raise SystemExit("guest did not come back after the reboot")

    print("[4/6] Provision")
    guest.copyto([setup / f for f in SETUP_FILES], r"C:\eq\setup")
    guest.copyto([HERE / "provision.ps1", HERE / "as_task.ps1", pw], r"C:\eq\setup")
    r = guest.ps(r"& C:\eq\setup\provision.ps1 -PasswordFile C:\eq\setup\guest-password.txt",
                 check=False, timeout=7200)
    if r.returncode != 0:
        raise SystemExit(f"provision.ps1 failed ({r.returncode})")

    print("[5/6] Reboot and check autologon")
    if not guest.reboot(1800):
        raise SystemExit("guest did not log on by itself after provisioning")

    print("[6/6] Snapshot")
    guest.shutdown()
    # The installer ISO and the unattended aux media stay attached otherwise.
    for port in range(1, 4):
        vbox("storageattach", a.name, "--storagectl", "SATA", "--port", port, "--device", 0,
             "--medium", "none", check=False, quiet=True)
    vbox("snapshot", a.name, "take", "provisioned",
         "--description", "Windows 11 + Guest Additions, Python 3.12, VC++ runtime, "
                          "Equalizer APO 1.4.2 installed but attached to no device")
    print(f"\nReady: VM {a.name!r}, snapshot 'provisioned'. Run vm/windows/run_tests.py.")


if __name__ == "__main__":
    main()
