#!/usr/bin/python3 -I
"""Run a fixed set of system package actions from the parent process's pipe."""
import json
import os
import re
import subprocess
import sys

import gi
gi.require_version("PackageKitGlib", "1.0")
from gi.repository import PackageKitGlib as pk


def send(message):
    print(json.dumps(message), flush=True)


def local_action(action, target):
    if action == "deb-install":
        if not (os.path.isabs(target) and target.endswith(".deb") and os.path.isfile(target)):
            raise ValueError("Invalid local package")
        verb = "install"
    else:
        if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?", target):
            raise ValueError("Invalid package name")
        verb = "remove"
    result = subprocess.run(
        ["/usr/bin/apt-get", verb, "-y", "--", target],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
    if result.returncode:
        raise RuntimeError(result.stdout[-4096:].decode("utf-8", "replace") or "APT failed")


def execute(action, targets):
    if (not isinstance(targets, list) or not targets
            or not all(isinstance(t, str) and t and "\x00" not in t for t in targets)):
        raise ValueError("Invalid package list")
    if action in ("deb-install", "deb-remove") and len(targets) == 1:
        return local_action(action, targets[0])
    if action not in ("install", "remove", "update") or not all(map(pk.Package.id_check, targets)):
        raise ValueError("Invalid PackageKit request")

    def progress(info, kind, data):
        if kind in (pk.ProgressType.PACKAGE_ID, pk.ProgressType.PERCENTAGE):
            send({"progress": [info.get_package_id(), info.get_percentage()]})

    client = pk.Client()
    client.set_interactive(False)
    flags = 1 << pk.TransactionFlagEnum.ONLY_TRUSTED
    if action == "install":
        result = client.install_packages(flags, targets, None, progress, None)
    elif action == "remove":
        result = client.remove_packages(flags, targets, True, True, None, progress, None)
    else:
        result = client.update_packages(flags, targets, None, progress, None)
    error = result.get_error_code()
    if error:
        raise RuntimeError(error.get_details())
    if result.get_exit_code() != pk.ExitEnum.SUCCESS:
        raise RuntimeError("PackageKit did not complete the operation")


def main():
    if os.geteuid() != 0 or "PKEXEC_UID" not in os.environ:
        return 1
    send({"ready": True})
    for line in sys.stdin.buffer:
        try:
            action, targets = json.loads(line)
            execute(action, targets)
        except Exception as error:
            send({"error": str(error)})
        else:
            send({"done": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
