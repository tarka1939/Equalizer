"""Small VirtualBox + SSH helpers shared by the VM scripts (stdlib only).

Everything goes through VBoxManage and the OpenSSH client that ships with
Windows 10/11, so the host needs nothing beyond VirtualBox itself.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def vboxmanage():
    cand = [shutil.which("VBoxManage")]
    if os.environ.get("VBOX_MSI_INSTALL_PATH"):
        cand.append(os.path.join(os.environ["VBOX_MSI_INSTALL_PATH"], "VBoxManage.exe"))
    cand.append(r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe")
    for c in cand:
        if c and os.path.exists(c):
            return c
    raise SystemExit("VBoxManage not found; install VirtualBox 7.x")


def vbox(*args, check=True, capture=False, quiet=False):
    cmd = [vboxmanage(), *map(str, args)]
    if not quiet:
        print("  $ VBoxManage " + " ".join(map(str, args)), flush=True)
    r = subprocess.run(cmd, text=True, capture_output=capture or quiet,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        if capture or quiet:
            sys.stderr.write((r.stdout or "") + (r.stderr or ""))
        raise SystemExit(f"VBoxManage {args[0]} failed ({r.returncode})")
    return r


def vm_exists(name):
    out = vbox("list", "vms", capture=True, quiet=True).stdout
    return f'"{name}"' in out


def vm_state(name):
    """VMState as VBoxManage prints it, or "unknown".

    check=False: while a VM's session closes, showvminfo fails for a moment
    with VBOX_E_INVALID_OBJECT_STATE, and this is polled across exactly that
    moment. It once ended an eq-win run in the middle of a guest reboot.
    """
    out = vbox("showvminfo", name, "--machinereadable", check=False, capture=True, quiet=True).stdout or ""
    for line in out.splitlines():
        if line.startswith("VMState="):
            return line.split("=", 1)[1].strip('"')
    return "unknown"


def wait_state(name, wanted, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if vm_state(name) in wanted:
            return True
        time.sleep(2)
    return False


def require_free(path, gb, what):
    """Refuse to start when the disk holding `path` is short of space.

    VirtualBox does not fail a guest write when the host disk fills up: it
    *pauses* the VM, which from outside looks exactly like a hung guest (SSH
    and guestcontrol just time out). Checking up front is far cheaper than
    diagnosing that afterwards. The host pagefile can grow onto the same disk
    while a VM runs, so leave headroom beyond the VM's own needs.
    """
    drive = Path(path).resolve().anchor
    free = shutil.disk_usage(drive).free / 2**30
    if free < gb:
        raise SystemExit(f"{what} needs about {gb} GB free on {drive}; only {free:.1f} GB is")
    return free


def host_memory():
    """(RAM, commit) the host has left, in GB, or None off Windows."""
    if sys.platform != "win32":
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                              "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                              "ullAvailExtendedVirtual")]
    s = Status(dwLength=ctypes.sizeof(Status))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
        return None
    return s.ullAvailPhys / 2**30, s.ullAvailPageFile / 2**30


def require_memory(gb, what):
    """Refuse to start when the host is short of RAM or of commit.

    A starved host does not fail the VM either: it freezes it for minutes, or
    hangs it for good (LIVE_TEST_PLAN.md F14, F21).
    """
    left = host_memory()
    if left and min(left) < gb:
        raise SystemExit(f"{what} needs about {gb} GB of free host memory; there are "
                         f"{left[0]:.1f} GB of RAM and {left[1]:.1f} GB of commit")
    return left


def keep_host_awake():
    """Ask Windows not to idle-sleep the host while this process runs.

    A sleeping host suspends the VM with it ("HostSuspend" in VBox.log), and
    a step in progress then dies with a guestcontrol timeout, possibly before
    it could undo its changes (LIVE_TEST_PLAN.md F18). This is the request a
    media player makes: it changes no setting and ends with the process. A
    closed lid or a manual sleep still sleeps. No-op off Windows.
    """
    if sys.platform != "win32":
        return False
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))


def pause_reason(name, vmdir):
    """Why VirtualBox paused the VM, or None if it is not paused."""
    if vm_state(name) != "paused":
        return None
    log = Path(vmdir) / "Logs" / "VBox.log"
    reason = f"see {log}"
    try:
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if "VM runtime error" in line:
                reason = line.split("message=", 1)[-1].strip('"')
    except OSError:
        pass
    return f"VirtualBox paused {name}: {reason}"


def vm_log(name):
    """Path of the VM's current VBox.log."""
    out = vbox("showvminfo", name, "--machinereadable", capture=True, quiet=True).stdout
    for line in out.splitlines():
        if line.startswith("LogFldr="):
            return Path(line.split("=", 1)[1].strip('"')) / "VBox.log"
    return None


def stuck_after_reset(name, quiet_sec=60):
    """True if the guest hung in its firmware after a warm reset.

    VirtualBox 7.2 on a Hyper-V host (NEM) cannot warm-reset a 2-vCPU EFI
    guest. After the reset, VBox.log shows the firmware loading its drivers
    up to PciHostBridgeDxe.efi. At that point a cold boot wakes the second
    CPU ("debug point DXE_AP") and loads its boot manager, BdsDxe.efi. After
    a reset neither happens: the log goes silent while one host core spins
    indefinitely. A cold start gets through fine. So every restart, including
    the ones Windows Setup does on its own, has to become a power cycle.
    """
    log = vm_log(name)
    try:
        if time.time() - log.stat().st_mtime < quiet_sec:
            return False
        text = log.read_text(encoding="utf-8", errors="replace")
    except (OSError, AttributeError):
        return False
    r = text.rfind("to 'RESETTING'")
    return r >= 0 and "BdsDxe.efi" not in text[r:]


def recover_hung_reset(name):
    """Power-cycle the VM if a warm reset hung it (see stuck_after_reset)."""
    if not stuck_after_reset(name):
        return False
    print(f"  {name} hung in its firmware after a warm reset; power-cycling it", flush=True)
    vbox("controlvm", name, "poweroff", check=False, quiet=True)
    wait_state(name, ("poweroff", "aborted"), 60)
    vbox("startvm", name, "--type", "headless", quiet=True)
    return True


def power_off(name, graceful_timeout=120):
    """ACPI shutdown, then hard power-off if the guest ignores it."""
    state = vm_state(name)
    if state not in ("running", "paused"):
        return
    if state == "paused":          # a paused VM cannot take the ACPI button
        vbox("controlvm", name, "poweroff", check=False)
        wait_state(name, ("poweroff", "aborted"), 60)
        reap_vm_process(name)
        return
    vbox("controlvm", name, "acpipowerbutton", check=False)
    if not wait_state(name, ("poweroff", "aborted", "saved"), graceful_timeout):
        vbox("controlvm", name, "poweroff", check=False)
        wait_state(name, ("poweroff", "aborted"), 60)
        reap_vm_process(name)


def vm_processes(name):
    """PIDs of the VirtualBox processes running VM `name` (Windows hosts only)."""
    if sys.platform != "win32":
        return []
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='VBoxHeadless.exe' or Name='VirtualBoxVM.exe'\" | "
          f"Where-Object {{ $_.CommandLine -match ('--comment ' + [regex]::Escape('{name}') + ' ') }} | "
          "ForEach-Object ProcessId")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split() if x.isdigit()]


def reap_vm_process(name, timeout=90):
    """After a hard power-off, wait for the VM's process to go; end it if it won't.

    Powering off a hung eq-win guest left its VBoxHeadless processes alive,
    idle and holding the guest's 4 GB for minutes, although VirtualBox already
    reported "poweroff"; the next `startvm` then failed with "The VM session
    was closed before any attempt to power it on". They are this VM's own
    processes and it is off, so ending them loses nothing.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not vm_processes(name):
            return
        time.sleep(3)
    pids = vm_processes(name)
    if pids:
        print(f"  {name}: VirtualBox process(es) {pids} still running {timeout} s after power-off; ending them",
              flush=True)
        for pid in pids:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


class Ssh:
    """Key-based SSH to a guest behind a NAT port forward on 127.0.0.1."""

    def __init__(self, key, port, user, known_hosts):
        self.base = ["-i", str(key), "-p", str(port),
                     "-o", "StrictHostKeyChecking=accept-new",
                     "-o", f"UserKnownHostsFile={known_hosts}",
                     "-o", "ConnectTimeout=5", "-o", "BatchMode=yes",
                     "-o", "ServerAliveInterval=15"]
        self.port, self.user = port, user
        self.dest = f"{user}@127.0.0.1"

    def run(self, command, check=True, capture=False, timeout=None):
        r = subprocess.run(["ssh", *self.base, self.dest, command], text=True,
                           capture_output=capture, timeout=timeout,
                           encoding="utf-8", errors="replace")
        if check and r.returncode != 0:
            raise SystemExit(f"guest command failed ({r.returncode}): {command}")
        return r

    def put(self, local, remote):
        scp = ["scp", *[a if a != "-p" else "-P" for a in self.base]]
        subprocess.run([*scp, "-r", str(local), f"{self.dest}:{remote}"], check=True)

    def get(self, remote, local):
        scp = ["scp", *[a if a != "-p" else "-P" for a in self.base]]
        subprocess.run([*scp, "-r", f"{self.dest}:{remote}", str(local)], check=True)

    def wait(self, timeout=600):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if self.run("true", check=False, capture=True, timeout=20).returncode == 0:
                    return True
            except subprocess.TimeoutExpired:
                pass
            time.sleep(5)
        return False


def ssh_keygen(path: Path, comment):
    if not path.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment,
                        "-f", str(path)], check=True)
    return path.with_suffix(".pub").read_text().strip()


def guest_property(name, prop):
    out = vbox("guestproperty", "get", name, prop, check=False, quiet=True).stdout or ""
    return out.split("Value:", 1)[1].strip() if "Value:" in out else None


class Guest:
    """Commands and file copies into a Windows guest through Guest Additions.

    Windows guests have no SSH server; VBoxService runs the process as the
    given local user instead. The password comes from a file and is never put
    on a command line or printed.

    A process started this way runs in session 0, not on the user's desktop.
    Anything that needs the desktop (UI automation) or should run as SYSTEM
    goes through vm/windows/as_task.ps1, which wraps it in a scheduled task.
    """

    def __init__(self, vm, user, password_file):
        self.vm, self.user, self.pw = vm, user, str(password_file)

    def _gc(self, sub, *args, check=True, capture=False, quiet=False):
        return vbox("guestcontrol", self.vm, sub, f"--username={self.user}",
                    f"--passwordfile={self.pw}", *args,
                    check=check, capture=capture, quiet=quiet)

    def run(self, exe, *args, timeout=None, check=True, capture=False, quiet=False):
        opts = [f"--exe={exe}", "--wait-stdout", "--wait-stderr"]
        if timeout:
            opts.append(f"--timeout={int(timeout * 1000)}")
        return self._gc("run", *opts, "--", *args, check=check, capture=capture, quiet=quiet)

    def ps(self, command, **kw):
        exe = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        return self.run(exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", command, **kw)

    def copyto(self, sources, target_dir, recursive=False):
        self.mkdir(target_dir)
        flags = ["--recursive"] if recursive else []
        # VirtualBox 7.2 refuses a --target-directory that exists ("already
        # exists and is a directory") unless it ends in a separator.
        target = target_dir.rstrip("\\") + "\\"
        return self._gc("copyto", *flags, f"--target-directory={target}", *map(str, sources))

    def copyfrom(self, sources, target_dir, recursive=False):
        Path(target_dir).mkdir(parents=True, exist_ok=True)
        flags = ["--recursive"] if recursive else []
        return self._gc("copyfrom", *flags, f"--target-directory={target_dir}", *map(str, sources))

    def mkdir(self, path):
        return self._gc("mkdir", "--parents", path, quiet=True)

    def shutdown(self, timeout=600):
        """Shut Windows down from inside, hard power-off as a last resort.

        Not the ACPI power button: the freshly installed guest ignored it
        for five minutes, while `shutdown /s` took under four.
        """
        self.run(r"C:\Windows\System32\shutdown.exe", "/s", "/t", "3", "/f",
                 check=False, quiet=True)
        if not wait_state(self.vm, ("poweroff",), timeout):
            print(f"  {self.vm} did not shut down in {timeout} s; powering it off", flush=True)
            vbox("controlvm", self.vm, "poweroff", check=False, quiet=True)
            wait_state(self.vm, ("poweroff", "aborted"), 60)

    def reboot(self, timeout=1800):
        """Restart the guest as a power cycle; a warm reset can hang it
        (see stuck_after_reset)."""
        self.shutdown()
        vbox("startvm", self.vm, "--type", "headless", quiet=True)
        time.sleep(30)
        return self.wait_ready(timeout)

    def wait_ready(self, timeout=1800):
        """Guest Additions up, the user logged on, and guestcontrol working."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            recover_hung_reset(self.vm)
            users = guest_property(self.vm, "/VirtualBox/GuestInfo/OS/LoggedInUsers")
            if users and users != "0":
                try:
                    if self.ps("exit 0", check=False, quiet=True, timeout=60).returncode == 0:
                        return True
                except subprocess.TimeoutExpired:
                    pass
            time.sleep(10)
        return False
