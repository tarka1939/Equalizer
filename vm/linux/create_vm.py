"""Create the disposable Linux test VM (VirtualBox, Ubuntu 24.04 cloud image).

  python vm/linux/create_vm.py --image D:/VMs/images/ubuntu-24.04-server-cloudimg-amd64.vmdk

Builds VM "eq-linux" under --base, provisions it (provision.sh) and leaves a
snapshot named "provisioned". run_tests.py restores that snapshot before every
run, so each run starts from the same machine state.

How the guest is configured, with no extra tools on the host:
  * cloud-init's NoCloud datasource is pointed at a one-shot HTTP server on the
    host's loopback through the SMBIOS serial number. VirtualBox NAT maps
    10.0.2.2 in the guest to 127.0.0.1 on the host, so nothing listens on a
    real network interface. VirtualBox 7 turned that mapping off by default;
    --nat-localhostreachable1 turns it back on. Without it the guest silently
    falls back to DataSourceNone: no user, no key, no SSH.
  * Login is key-only, as user "eq" (passwordless sudo, no password set).
    The key is generated into the VM folder.
  * SSH is forwarded to 127.0.0.1:<--ssh-port> only.
  * The serial console is logged to <vm folder>/serial.log, which is where to
    look if the guest never comes up.
  * The VM has no audio device. The daemon test runs entirely inside
    PipeWire's graph, clocked by PipeWire's dummy driver.

One vCPU by default. On a host where Hyper-V is active (WSL2, VBS, Memory
Integrity), VirtualBox cannot use AMD-V/VT-x itself and runs through the
Windows Hypervisor Platform ("NEM" in VBox.log). There, a 4-vCPU Ubuntu guest
logged RCU stalls and took several times longer to boot than a 1-vCPU one.
"""
import argparse
import http.server
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vbox import Ssh, keep_host_awake, power_off, require_free, ssh_keygen, vbox, vm_exists, wait_state  # noqa: E402

HERE = Path(__file__).resolve().parent
DMI_SERIAL = "VBoxInternal/Devices/pcbios/0/Config/DmiSystemSerial"


def serve_seed(port, files):
    """Serve cloud-init's NoCloud files from memory on 127.0.0.1:port."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            srv.hits += 1
            body = files.get(self.path.rstrip("/").rsplit("/", 1)[-1])
            if body is None:
                self.send_error(404)
                return
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            print("  [seed] " + fmt % args, flush=True)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.hits = 0
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--image", required=True, help="Ubuntu cloud image (.vmdk)")
    p.add_argument("--name", default="eq-linux")
    p.add_argument("--base", default="D:/VMs", help="Folder that holds the VM")
    p.add_argument("--cpus", type=int, default=1,
                   help="vCPUs (default 1: see the note on Hyper-V above)")
    p.add_argument("--memory", type=int, default=4096, help="MB")
    p.add_argument("--disk-gb", type=int, default=40)
    p.add_argument("--ssh-port", type=int, default=2222)
    p.add_argument("--seed-port", type=int, default=8642)
    p.add_argument("--recreate", action="store_true", help="Delete an existing VM of this name first")
    a = p.parse_args()
    require_free(a.base, 12, "building the Linux VM")
    keep_host_awake()

    vmdir = Path(a.base) / a.name
    if vm_exists(a.name):
        if not a.recreate:
            raise SystemExit(f"VM {a.name!r} exists; pass --recreate to rebuild it")
        power_off(a.name)
        vbox("unregistervm", a.name, "--delete")
    vmdir.mkdir(parents=True, exist_ok=True)
    (vmdir / "known_hosts").unlink(missing_ok=True)

    key = vmdir / "id_ed25519"
    pub = ssh_keygen(key, f"{a.name}-test")

    print("[1/5] Disk")
    vdi = vmdir / f"{a.name}.vdi"
    if vdi.exists():
        vbox("closemedium", "disk", vdi, "--delete", check=False)
        vdi.unlink(missing_ok=True)
    vbox("clonemedium", "disk", a.image, vdi, "--format", "VDI")
    vbox("modifymedium", "disk", vdi, "--resize", a.disk_gb * 1024)

    print("[2/5] VM")
    vbox("createvm", "--name", a.name, "--ostype", "Ubuntu24_LTS_64",
         "--basefolder", a.base, "--register")
    vbox("modifyvm", a.name, "--memory", a.memory, "--cpus", a.cpus,
         "--firmware", "bios", "--rtc-use-utc", "on",
         "--graphicscontroller", "vmsvga", "--vram", 16,
         "--audio-enabled", "off",
         "--nic1", "nat", "--nat-localhostreachable1", "on",
         "--natpf1", f"ssh,tcp,127.0.0.1,{a.ssh_port},,22",
         "--uart1", "0x3F8", 4, "--uart-mode1", "file", vmdir / "serial.log")
    vbox("storagectl", a.name, "--name", "SATA", "--add", "sata",
         "--controller", "IntelAhci", "--portcount", 1)
    vbox("storageattach", a.name, "--storagectl", "SATA", "--port", 0, "--device", 0,
         "--type", "hdd", "--medium", vdi)
    vbox("setextradata", a.name, DMI_SERIAL, f"ds=nocloud;s=http://10.0.2.2:{a.seed_port}/")

    print("[3/5] First boot (cloud-init)")
    user_data = (HERE / "user-data").read_text().replace("@SSH_PUBKEY@", pub)
    seed = serve_seed(a.seed_port, {
        "user-data": user_data,
        "meta-data": f"instance-id: {a.name}-{int(time.time())}\nlocal-hostname: {a.name}\n",
        "vendor-data": "",
    })
    vbox("startvm", a.name, "--type", "headless")
    ssh = Ssh(key, a.ssh_port, "eq", vmdir / "known_hosts")
    if not ssh.wait(900):
        why = ("the seed server was never contacted, so cloud-init fell back to "
               "DataSourceNone" if not seed.hits else f"the seed was fetched ({seed.hits} requests)")
        raise SystemExit(f"guest never answered on SSH; {why}. See {vmdir / 'serial.log'}")
    ssh.run("cloud-init status --wait >/dev/null; cloud-init status --long")
    seed.shutdown()

    print("[4/5] Provision")
    ssh.put(HERE / "provision.sh", "/tmp/provision.sh")
    ssh.run("sudo bash /tmp/provision.sh")

    print("[5/5] Snapshot")
    power_off(a.name)
    # cloud-init is disabled by provision.sh; drop the seed hint too, so later
    # boots don't wait on a seed server that is no longer there.
    vbox("setextradata", a.name, DMI_SERIAL)
    wait_state(a.name, ("poweroff",))
    vbox("snapshot", a.name, "take", "provisioned",
         "--description", "Ubuntu 24.04 + build/PipeWire/.NET toolchain, before any test run")
    print(f"\nReady: VM {a.name!r}, snapshot 'provisioned'. Run vm/linux/run_tests.py.")


if __name__ == "__main__":
    main()
