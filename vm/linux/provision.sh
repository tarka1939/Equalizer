#!/usr/bin/env bash
# One-time guest setup for eq-linux, run as root by create_vm.py.
# Everything a test run needs is installed here, so run_tests.py only ever
# starts from the "provisioned" snapshot and installs nothing itself
# (apart from CurveGen's pip dependencies).
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build pkg-config git ca-certificates \
    libpipewire-0.3-dev pipewire pipewire-bin pipewire-jack wireplumber \
    dbus-user-session \
    python3-venv python3-pip python3-dev \
    dotnet-sdk-8.0

# PipeWire runs as the test user's systemd --user service. Lingering starts
# that user manager at boot, so it is up without anyone logging in.
loginctl enable-linger eq

# The seed server only exists while create_vm.py runs.
touch /etc/cloud/cloud-init.disabled

apt-get clean
echo "provision: done"
