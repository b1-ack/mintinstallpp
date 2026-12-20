#!/usr/bin/python3 -I
"""Run a fixed set of system package actions from the parent process's pipe."""
import gettext
import json
import os
import select
import sys

import gi
gi.require_version("PackageKitGlib", "1.0")
from gi.repository import Gio, GLib, PackageKitGlib as pk

# Isolated mode excludes the installed helper directory.
sys.path.append(os.path.dirname(os.path.realpath(__file__)))
from pk_transaction import transaction


def send(message):
    print(json.dumps(message), flush=True)


def execute(action, targets, commands=None):
    cancellable = Gio.Cancellable()
    cancel_source = None
    can_cancel = False
    phase = "prepare"

    def check_cancel():
        if select.select([commands], [], [], 0)[0]:
            if commands.readline() == b'"cancel"\n' and can_cancel:
                cancellable.cancel()
                return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def progress(info, kind, data):
        nonlocal cancel_source, can_cancel, phase
        if cancel_source is None and commands is not None:
            # PackageKit's synchronous client runs a private main context.
            cancel_source = GLib.timeout_source_new(100)
            cancel_source.set_callback(check_cancel)
            cancel_source.attach(GLib.MainContext.get_thread_default())

        if kind in (pk.ProgressType.PACKAGE_ID, pk.ProgressType.PERCENTAGE,
                    pk.ProgressType.STATUS, pk.ProgressType.ALLOW_CANCEL):
            status = info.get_status()
            downloading = status == pk.StatusEnum.DOWNLOAD
            can_cancel = downloading and info.get_allow_cancel()
            if downloading:
                phase = "download"
            elif status in (pk.StatusEnum.INSTALL, pk.StatusEnum.UPDATE, pk.StatusEnum.REMOVE,
                            pk.StatusEnum.COMMIT, pk.StatusEnum.CLEANUP):
                phase = "apply"
            percentage = info.get_percentage() if kind == pk.ProgressType.PERCENTAGE else -1
            send({"progress": [info.get_package_id(), percentage, phase, can_cancel]})

    try:
        transaction(action, targets, execute_progress=progress, cancellable=cancellable)
    except Exception:
        if not cancellable.is_cancelled():
            raise
        return False
    finally:
        if cancel_source is not None:
            cancel_source.destroy()
    return not cancellable.is_cancelled()


def main():
    gettext.bindtextdomain("mintinstallpp", "/usr/share/linuxmint/locale")
    gettext.textdomain("mintinstallpp")
    if os.geteuid() != 0 or "PKEXEC_UID" not in os.environ:
        return 1
    send({"ready": True})
    commands = os.fdopen(sys.stdin.fileno(), "rb", buffering=0, closefd=False)
    for line in commands:
        try:
            request = json.loads(line)
            if request == "cancel":
                continue
            action, targets = request
            completed = execute(action, targets, commands)
        except Exception as error:
            send({"error": str(error)})
        else:
            send({"done": True} if completed else {"cancelled": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
