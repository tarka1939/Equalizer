# Test VMs

*English · [Polski](../pl/vm.md)*

Two disposable VirtualBox VMs that run the parts of [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md)
which should not touch the development machine's own audio setup. Every run
starts from the same snapshot, so a result never depends on what an earlier run
(or a person) left behind.

| VM | Guest | Runs | Plan phases |
|---|---|---|---|
| `eq-linux` | Ubuntu 24.04 cloud image, PipeWire 1.0, no audio hardware | first compile of `pipewire_backend.cpp`, ctest, CurveGen pytest, GUI build, the daemon inside a live PipeWire graph | L1, L5 |
| `eq-win` | Windows 11 (unactivated), VirtualBox HDA on the *null* host driver | CurveGen pytest, Equalizer APO applying CurveGen curves, the in-repo `Equalizer.dll` in `audiodg.exe` | L2.1–L2.4, L4 |

Neither VM plays anything through the host's speakers. Both measure digitally:
the Linux test records the daemon's output ports inside PipeWire's graph; the
Windows test records the endpoint's WASAPI loopback (the engine's mix *after*
the APOs). No microphone, room or noise floor is involved, so the pass bars are
tight (0.05 dB on Linux, 0.25 dB on Windows).

## Host requirements

- VirtualBox 7.x (tested with 7.2.8). Nothing else: the scripts use only the
  Python standard library, VBoxManage, and the OpenSSH client that ships with
  Windows.
- Free space under `--base` (default `D:/VMs`): about 12 GB to build
  `eq-linux` and 6 GB per run; about 45 GB to build `eq-win` and 10 GB per
  run. The scripts check before starting. **A full host disk does not fail
  the guest — VirtualBox *pauses* the VM**, so SSH and guestcontrol simply
  time out; the scripts now recognise that state and print VBox.log's reason.
  Watch the host pagefile too: on the development machine it lives on `D:`
  with an 8–32 GB range, and grew to 30.9 GB while a VM ran.
- **Hyper-V hosts are slow.** If Hyper-V is active (WSL2, VBS, Memory
  Integrity), VirtualBox runs through the Windows Hypervisor Platform
  (`NEM` in `VBox.log`). It works, but a 4-vCPU Linux guest logged RCU stalls,
  so `eq-linux` defaults to one vCPU. The Windows install takes over an hour.
  Turning Hyper-V off would make both faster, but that is a host security
  setting and these scripts never change it.
- **Under Hyper-V a warm reset can hang the 2-vCPU EFI guest.** When Windows
  restarts itself (Setup does this several times; `shutdown /r` too), the
  firmware may stop right after loading `PciHostBridgeDxe.efi`, never reach
  its boot manager (`BdsDxe.efi`), and spin one host core with a blank screen
  (`VBoxManage controlvm … screenshotpng` fails with "invalid size"). It is
  intermittent: during the first build, Setup's first restart and a
  `controlvm reset` both hung, while Setup's second restart went through.
  Cold starts never hung, so `Guest.reboot()` is a shutdown plus `startvm`.
  While Setup runs, and inside `Guest.wait_ready()`,
  `vbox.recover_hung_reset()` spots the hang in `VBox.log` and power-cycles
  the VM.
- **The host can freeze the whole VM for minutes.** On the development
  machine `eq-win` stopped dead three times in one evening: for 10 s, 553 s
  and 863 s. The host was short of memory at the time (31 GB, WSL2's VM
  holding 5.7 GB, under 2 GB free, 3 GB of commit left) and did not sleep,
  so memory pressure is the likely cause, though not a proven one. Nothing in the guest runs meanwhile, so a step simply takes that
  much longer, and a measurement in progress is corrupted. `VBox.log` shows
  it as `TM: Giving up catch-up attempt at a … ns lag` followed by
  `vmmDevHeartbeatFlatlinedTimer: Guest seems to be unresponsive. Last
  heartbeat received N seconds ago`, and the guest then resets its AHCI port.
  `loopback.py` discards a take whose capture stalled, and its two-take
  agreement catches the rest, so a freeze costs time rather than a wrong
  verdict. Closing other VMs (WSL included) before a run avoids it; these
  scripts never do that for you. `run_tests.py` refuses to start the Windows
  VM with less than 6.5 GB of RAM or of commit free. Under the same pressure a guest has also
  hung for good (`LIVE_TEST_PLAN.md` F21): six minutes after a boot its
  heartbeat stopped and neither vCPU moved again, with 3.3 GB of host RAM
  free. Nothing recovers from that but `VBoxManage controlvm eq-win
  poweroff`. Its `VBoxHeadless` processes then stayed behind, idle and
  holding the guest's 4 GB, and the next `startvm` failed ("The VM session
  was closed before any attempt to power it on"); `vbox.power_off()` now
  ends a VM's leftover processes after a hard power-off.

- **A host that sleeps suspends the VM.** During one `eq-win` run the
  development machine slept for almost five hours; the step in progress
  then failed with a guestcontrol timeout before it could undo its registry
  changes (`LIVE_TEST_PLAN.md` F18). The scripts now ask Windows not to
  idle-sleep while they run, the same request a media player makes; it
  changes no setting and ends with the script. A closed lid or a manual
  sleep still sleeps.

## Images (not in git)

| File | From | Check |
|---|---|---|
| `ubuntu-24.04-server-cloudimg-amd64.vmdk` | cloud-images.ubuntu.com/releases/24.04/release/ | `SHA256SUMS` from the same folder |
| `Win11_*_English_x64.iso` | microsoft.com/software-download/windows11 | SHA-256 listed on the download page |
| `win-setup/python-3.12.10-amd64.exe` | python.org | Authenticode: Python Software Foundation |
| `win-setup/vc_redist.x64.exe` | aka.ms/vs/17/release/vc_redist.x64.exe | Authenticode: Microsoft |
| `win-setup/EqualizerAPO-x64-1.4.2.exe` | sourceforge.net/projects/equalizerapo | unsigned upstream; MD5 `410aab9749ae4673b950bc29a4eb226f` per SourceForge's file listing |

## Build once

```bash
python vm/linux/create_vm.py --image D:/VMs/images/ubuntu-24.04-server-cloudimg-amd64.vmdk
```

```bash
python vm/windows/create_vm.py --iso D:/VMs/images/Win11_26H2_English_x64.iso --setup D:/VMs/images/win-setup
```

Each ends by taking a snapshot named `provisioned`. Rebuild with `--recreate`.
If the Windows build is interrupted once its install has started, run the same
command with `--resume`; provisioning is safe to repeat.

## Run

```bash
python vm/linux/run_tests.py --worktree
```

```bash
python vm/windows/run_tests.py --worktree
```

`--worktree` tests uncommitted changes too (a throwaway commit object; no
branch, index or stash is touched); without it, `HEAD` is tested. The Windows
run ships `Equalizer/x64/Release/Equalizer.dll`, so build it from the same
tree first (`Equalizer.vcxproj`, Release|x64). Results land in
`D:/VMs/results/{linux,windows}-<timestamp>/` with a `summary.tsv`, one log
per step and `commit.txt`.

## How it works

- **Linux:** cloud-init's NoCloud datasource is served from a one-shot HTTP
  server on the host's `127.0.0.1`, reached from the guest as `10.0.2.2`.
  VirtualBox 7 blocks that by default; `--nat-localhostreachable1 on`
  re-enables it, and without it the guest silently boots with
  `DataSourceNone` (no user, no SSH). Login is key-only over a NAT forward to
  `127.0.0.1:2222`. Code goes in as a git bundle of one commit.
  `pw_live_test.py` drives the daemon through two JACK clients
  (`pipewire-jack`) clocked by PipeWire's dummy driver. Those clients are
  Python on one vCPU and occasionally miss a graph cycle; a take that lost
  one is detected from their frame times and retaken, and the count is
  reported as `rig_retakes` (`LIVE_TEST_PLAN.md` F11). A scenario that still
  fails keeps what it played and recorded in `live/<id>-fail.npz`.
- **Windows:** `VBoxManage unattended install` with a generated password kept
  in `<vm folder>/guest-password.txt` (passed to VBoxManage only as a file).
  The install's post-install step ends in a shutdown: the Guest Additions it
  installs leave `VBoxService` stopped until the next boot (exit code 1077),
  and without it the host cannot see or reach the guest.
  Commands go through Guest Additions (`guestcontrol`), which starts them in
  session 0; `as_task.ps1` re-launches anything that needs the desktop or
  LocalSystem as a scheduled task. Equalizer APO's Device Selector has no
  command line, so `eqapo_attach.ps1` finds the device's row through UI
  Automation and ticks it with a real mouse click, as a user would. UIA's own
  `Toggle()` does not work there: on a Qt item-view cell it toggles the row's
  selection, not its check box. Device Selector must be started from its
  install folder: it finds its Qt plugins through the relative path `qt`.
  The in-repo APO goes in through `set_fx.ps1`. An endpoint's `FxProperties`
  key denies writes even to SYSTEM, so the script opens it with
  `REG_OPTION_BACKUP_RESTORE` under the backup and restore privileges, saves
  every value first and puts them back after each variant
  (`LIVE_TEST_PLAN.md` F16). A variant that cannot restore exits 3, and
  `run_tests.py` skips the rest of the suite, as it does when guestcontrol
  itself fails (exit code below 32) and the variant may not have restored
  anything. Otherwise one failed
  measurement does not skip the next: each leaves the VM as it found it.
  A test run needs no network. `provision.ps1` puts CurveGen's build backend
  (setuptools, wheel) in the venv, and each run installs CurveGen with
  `--no-build-isolation`. Before that, pip fetched setuptools from PyPI on
  every run, and pip hung in this guest three times, once for a test step's
  whole 30-minute limit. The one hang caught with `pip -v` started with pip's
  TLS check through the Windows certificate API (`truststore`) raising
  `access violation writing 0x…48`; the retry after it never returned. `provision.ps1` sets `PIP_USE_DEPRECATED=legacy-certs`, so pip
  uses its bundled CA list instead.
  Measurements are `CurveGen/tools/loopback.py`, as on a real machine. With
  soundcard's default 10 ms buffers its takes came back with silence spliced
  into the sweep in this VM, so it now uses whole-take buffers, checks every
  take and retakes a bad one; a step whose log says `RIG FAILURE` (exit 2)
  measured nothing (`LIVE_TEST_PLAN.md` F13). `python.exe` itself also
  died now and then (`0xC000070A` in `ntdll.dll`, about one take in eight,
  printing nothing), so `guest_tests.ps1` runs it unbuffered and retakes when
  it exits with anything but 0, 1 or 2 (F19). The guest is slow in general:
  PowerShell can take over a minute to start. `as_task.ps1` restarts a
  scheduled task that has no process after two minutes and says so in the
  step's log.
