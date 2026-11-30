#!/usr/bin/env bash
# Test run inside eq-linux, as user eq, from a fresh clone at ~/src.
# Usage: guest_tests.sh <results-dir>
# Each step logs to <results-dir>/<step>.log; the verdicts go to summary.tsv.
# A step whose prerequisite failed is recorded as SKIP, not run.
set -uo pipefail
OUT=${1:?results dir}
SRC=~/src
BUILD=~/build
VENV=~/venv
mkdir -p "$OUT"
SUMMARY=$OUT/summary.tsv
: > "$SUMMARY"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
declare -A RESULT

step() {  # step <name> <prerequisite|-> <command...>
    local name=$1 need=$2; shift 2
    if [[ $need != - && ${RESULT[$need]:-} != PASS ]]; then
        RESULT[$name]=SKIP
        printf '%s\tSKIP\t-\t(needs %s)\n' "$name" "$need" | tee -a "$SUMMARY"
        return
    fi
    local t0=$SECONDS
    echo "== $name"
    if ( set -e; "$@" ) > "$OUT/$name.log" 2>&1; then RESULT[$name]=PASS; else RESULT[$name]=FAIL; fi
    printf '%s\t%s\t%ss\n' "$name" "${RESULT[$name]}" $((SECONDS - t0)) | tee -a "$SUMMARY"
}

env_info() {
    uname -a; cat /etc/os-release | head -4
    git -C "$SRC" log -1 --format='commit %H%n%s'
    gcc --version | head -1; cmake --version | head -1
    pkg-config --modversion libpipewire-0.3; pipewire --version
    wireplumber --version 2>/dev/null | head -2 || true
    dotnet --version; python3 --version
    systemctl --user is-active pipewire.service wireplumber.service
}

configure() { cmake -S "$SRC" -B "$BUILD" -G Ninja -DCMAKE_BUILD_TYPE=Release; }
build()     { cmake --build "$BUILD"; test -x "$BUILD/daemon/eq-daemon"; }
unit()      { ctest --test-dir "$BUILD" --output-on-failure; }
venv()      { python3 -m venv "$VENV" && "$VENV/bin/pip" install -q -e "$SRC/CurveGen[dev]" JACK-Client; }
pytests()   { cd "$SRC/CurveGen" && "$VENV/bin/pytest" tests/ -q; }
gui()       { dotnet build "$SRC/GUI/GUI.csproj" -c Release; }
ipc_only() {
    # --no-audio mode: IPC server up, answers get_state, exits on SIGINT.
    "$BUILD/daemon/eq-daemon" --no-audio & local pid=$!
    for _ in $(seq 50); do [[ -S /tmp/eq-daemon.sock ]] && break; sleep 0.1; done
    "$VENV/bin/python" - <<'EOF'
import json, socket
s = socket.socket(socket.AF_UNIX); s.connect("/tmp/eq-daemon.sock")
s.sendall(b'{"cmd":"get_state"}\n'); print(s.recv(4096).decode().strip())
s.sendall(b'{"cmd":"set_bands","gains_db":[1,2,3,4,5,6,7,8,9,"x"]}\n'); r = s.recv(4096).decode().strip(); print(r)
assert json.loads(r)["ok"] is False, "a non-numeric gain must be rejected"
EOF
    kill -INT $pid; wait $pid
}
live() {
    systemctl --user start pipewire.service wireplumber.service
    "$VENV/bin/python" "$SRC/vm/linux/pw_live_test.py" --daemon "$BUILD/daemon/eq-daemon" --out "$OUT/live"
}

step env        -          env_info
step configure  -          configure
step build      configure  build
step ctest      build      unit
step venv       -          venv
step pytest     venv       pytests
step gui_build  -          gui
step ipc_noaudio build     ipc_only
step pipewire_live build   live

grep -qv $'\tPASS\t' "$SUMMARY" && exit 1 || exit 0
