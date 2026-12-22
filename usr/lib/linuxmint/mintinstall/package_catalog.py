"""Use system package metadata without loading or saving mintcommon's JSON."""
import threading

from gi.repository import Gio, GLib
from mintcommon.installer import _apt, _flatpak, cache, installer
from mintcommon.installer.pkgInfo import AptPkgInfo, capitalize


def apt_entries(items):
    # Keep mintcommon's application filters without eagerly resolving two
    # icon sizes for every package on each launch.
    packages = _apt.get_apt_cache(full=True)
    sections = {}
    for pkg in packages:
        name = pkg.name
        if name.startswith("lib") and not name.startswith(
                ("libreoffice", "librecad", "librewolf", "libk3b7", "libimage-exiftool-perl")):
            continue
        if name.endswith(":i386") and name != "steam:i386":
            continue
        if (name.endswith(("-dev", "-dbg", "-doc", "-common", "-data", "-dbgsym", "l10n", "-perl"))
                or "-locale-" in name or "-l10n-" in name
                or name in ("snapd", "pepperflashplugin-nonfree")
                or name.startswith(("linux-headers-", "linux-tools-"))
                or (":" in name and name.split(":")[0] in packages)):
            continue
        candidate = pkg.candidate
        if not candidate or candidate.section.endswith("kernel"):
            continue
        summary = candidate.summary or ""
        if "transitional" in summary.lower():
            continue
        # Reuse the summary read for filtering, instead of looking up every
        # candidate again during the first search.
        info = AptPkgInfo("apt:" + name)
        info.name = name
        info.summary = capitalize(summary)
        items[info.pkg_hash] = info
        sections.setdefault(candidate.section.split("/")[-1], []).append(info.pkg_hash)
    return sections


class PackageIndex(cache.PkgCache):
    def _load_cache(self):
        return {}, {}, {}

    def _save_cache(self, data):
        pass

    def _generate_cache(self):
        items = {}
        remotes = {}
        self.pools = {}
        self.missing = []
        if self.have_flatpak:
            try:
                self._read_flatpaks(items, remotes)
            except GLib.Error as error:
                print("MintInstall: Flatpak unavailable:", error)
        return items, apt_entries(items), remotes

    def _read_flatpaks(self, items, remotes):
        from gi.repository import Flatpak
        system = _flatpak.get_fp_sys()
        arch = Flatpak.get_default_arch()
        installed = system.list_installed_refs(None)
        for remote in system.list_remotes():
            name = remote.get_name()
            remotes[name] = _flatpak.FlatpakRemoteInfo(remote)
            pool = _flatpak.appstream_pool.Pool(remote)
            self.pools[name] = pool
            refs = []
            if not remote.get_disabled() and not remote.get_noenumerate():
                try:
                    refs = system.list_remote_refs_sync_full(name, Flatpak.QueryFlags.ONLY_CACHED, None)
                except GLib.Error as error:
                    print("MintInstall: No cached Flatpak refs:", error)
                if not refs or pool.xmlb_silo is None:
                    self.missing.append(name)
            for ref in refs:
                if _flatpak._should_cache_ref(ref, arch):
                    _flatpak._add_package_to_cache(items, pool, ref, remote.get_url(), False)
            for ref in installed:
                if ref.get_origin() == name and _flatpak._should_cache_ref(ref, arch):
                    _flatpak._add_package_to_cache(items, pool, ref, remote.get_url(), True)


class CatalogInstaller(installer.Installer):
    def init(self, ready_callback=None):
        self.settings = Gio.Settings(schema_id="com.linuxmint.install")
        self.remotes_changed = self._fp_remotes_have_changed()
        self.backend_table = {}
        self.cache = PackageIndex(self.pkg_type, have_flatpak=self.have_flatpak)
        self._init_cb = ready_callback
        self.cache.force_new_cache_async(self._idle_cache_load_done)
        return self

    def initialize_appstream(self):
        if self.have_flatpak:
            _flatpak.pools = self.cache.pools
            self.generate_uncached_pkginfos()

    def refresh_remotes(self, names, callback=None):
        def worker():
            try:
                system = _flatpak.get_fp_sys()
                for name in names:
                    try:
                        system.update_appstream_sync(name, None, None)
                        system.list_remote_refs_sync(name, None)
                    except GLib.Error as error:
                        print("MintInstall: Cannot update", name, error)
            finally:
                if callback is not None:
                    GLib.idle_add(callback)

        threading.Thread(target=worker, daemon=True).start()

    def get_description(self, pkginfo, for_search=False):
        return super().get_description(pkginfo, for_search or pkginfo.pkg_hash.startswith("apt:"))
