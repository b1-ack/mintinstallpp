"""Shared PackageKit preview and execution for the UI and authorized worker."""
import gettext
import os
import re

import gi
gi.require_version("PackageKitGlib", "1.0")
from gi.repository import PackageKitGlib as pk


_ = gettext.gettext

KINDS = {pk.InfoEnum.INSTALLING: "to_install", pk.InfoEnum.REMOVING: "to_remove",
         pk.InfoEnum.OBSOLETING: "to_remove", pk.InfoEnum.UPDATING: "to_update",
         pk.InfoEnum.DOWNGRADING: "to_downgrade", pk.InfoEnum.REINSTALLING: "to_reinstall"}


def checked(result):
    error = result.get_error_code()
    if error:
        raise RuntimeError(error.get_details())
    if result.get_exit_code() != pk.ExitEnum.SUCCESS:
        raise RuntimeError(_("PackageKit did not complete the operation"))
    return result


def inspect_plan(result):
    return [(KINDS[p.get_info()], p.get_name()) for p in checked(result).get_package_array()
            if p.get_info() in KINDS]


def transaction(action, targets, execute_progress=None, cancellable=None):
    """Preview only unless the authorized worker supplies a progress callback."""
    if (not isinstance(targets, list) or not targets or
            not all(isinstance(t, str) and t and "\x00" not in t for t in targets)):
        raise ValueError(_("Invalid package list"))
    if action == "deb-install":
        if len(targets) != 1 or not (os.path.isabs(targets[0]) and targets[0].endswith(".deb")
                                    and os.path.isfile(targets[0])):
            raise ValueError(_("Invalid local package"))
    elif action == "deb-remove":
        if len(targets) != 1 or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?", targets[0]):
            raise ValueError(_("Invalid package name"))
    elif action not in ("install", "remove", "update") or not all(map(pk.Package.id_check, targets)):
        raise ValueError(_("Invalid PackageKit request"))

    client = pk.Client()
    client.set_interactive(False)
    remote = False

    def preview_progress(info, kind, data):
        nonlocal remote
        if kind == pk.ProgressType.DOWNLOAD_SIZE_REMAINING and info.get_download_size_remaining() > 0:
            remote = True

    if action == "deb-remove":
        name, separator, arch = targets[0].partition(":")
        result = checked(client.resolve(1 << pk.FilterEnum.INSTALLED, [name], None, preview_progress, None))
        targets = [p.get_id() for p in result.get_package_array()
                   if p.get_name() == name and (not arch or p.get_arch() == arch)]
        if len(targets) != 1:
            raise RuntimeError(_("Cannot identify installed package: %s") % name)

    def submit(flags, progress):
        if action == "deb-install":
            return client.install_files(flags, targets, cancellable, progress, None)
        if action in ("remove", "deb-remove"):
            return client.remove_packages(flags, targets, True, True, cancellable, progress, None)
        if action == "install":
            return client.install_packages(flags, targets, cancellable, progress, None)
        return client.update_packages(flags, targets, cancellable, progress, None)

    # A file selected by the user need not be signed by a repository.
    flags = 0 if action == "deb-install" else 1 << pk.TransactionFlagEnum.ONLY_TRUSTED
    if execute_progress is not None:
        checked(submit(flags, execute_progress))
        return
    changes = inspect_plan(submit(flags | (1 << pk.TransactionFlagEnum.SIMULATE), preview_progress))
    return changes, remote
