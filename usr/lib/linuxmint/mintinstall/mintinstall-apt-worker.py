#!/usr/bin/python3 -I
"""Run a fixed set of system package actions from the parent process's pipe."""
import gettext
import json
import os
import sys

import gi
gi.require_version("PackageKitGlib", "1.0")
from gi.repository import PackageKitGlib as pk

# Isolated mode excludes the installed helper directory.
sys.path.append(os.path.dirname(os.path.realpath(__file__)))
from pk_transaction import transaction


def send(message):
    print(json.dumps(message), flush=True)


def execute(action, targets):
    def progress(info, kind, data):
        if kind in (pk.ProgressType.PACKAGE_ID, pk.ProgressType.PERCENTAGE):
            send({"progress": [info.get_package_id(), info.get_percentage()]})

    transaction(action, targets, execute_progress=progress)


def main():
    gettext.bindtextdomain("mintinstallpp", "/usr/share/linuxmint/locale")
    gettext.textdomain("mintinstallpp")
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
