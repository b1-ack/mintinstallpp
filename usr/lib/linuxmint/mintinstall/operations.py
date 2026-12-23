from collections import deque
from dataclasses import dataclass
from typing import Optional

from apt_session import AptSession


@dataclass(eq=False)
class Operation:
    packages: list
    start: object
    session: Optional[AptSession]
    action: str
    current: object = None
    ready: bool = False
    phase: str = ""
    had_download: bool = False
    percentage: int = -1
    cancel: object = None
    cancel_requested: bool = False
    confirmed_changes: Optional[set] = None
    deb_path: Optional[str] = None
    finish: object = None
    fail: object = None

    @property
    def flatpak(self):
        return self.session is None

    def request_cancel(self):
        if self.cancel and not self.cancel_requested:
            self.cancel_requested = True
            self.cancel()


class OperationQueue:
    """One FIFO per backend. APT alone owns an authorization session."""
    def __init__(self, changed, failed):
        self.jobs = deque()
        self.changed = changed
        self.failed = failed
        self.previous_exit = None
        self.session = None

    def detach(self):
        """Outstanding jobs retain their session. New submissions start another."""
        self.session = None

    def packages(self):
        return [pkg for job in self.jobs for pkg in job.packages]

    def find(self, key):
        return next((job for job in self.jobs
                     if any(pkg.pkg_hash == key for pkg in job.packages)), None)

    def contains(self, key):
        return self.find(key) is not None

    def head(self, flatpak=False):
        return next((job for job in self.jobs if job.flatpak == flatpak), None)

    def add(self, packages, start, action="install", prepare=None):
        if not packages or any(self.contains(pkg.pkg_hash) for pkg in packages):
            return False
        flatpak = packages[0].pkg_hash.startswith("fp:")
        if not flatpak and self.session is None:
            self.session = AptSession(self.previous_exit)
        job = Operation(packages, start, None if flatpak else self.session, action)
        self.jobs.append(job)
        self.changed()

        def done():
            if job not in self.jobs:
                return
            was_head = self.head(flatpak) is job
            self.jobs.remove(job)
            if job.session is not None and not any(other.session is job.session for other in self.jobs):
                if self.session is job.session:
                    self.detach()
                previous = job.session.close()
                if was_head:
                    self.previous_exit = previous
                    next_job = self.head()
                    if next_job:
                        next_job.session.previous = previous
            self.changed()
            if was_head:
                self._start(flatpak)

        def ready():
            if job in self.jobs:
                job.ready = True
                self._start(flatpak)

        def fail(error):
            try:
                self.failed(error)
            finally:
                done()

        job.finish = done
        job.fail = fail
        try:
            if prepare:
                prepare(job, ready, done)
            else:
                ready()
        except Exception as error:
            fail(error)
        return True

    def _start(self, flatpak):
        job = self.head(flatpak)
        if job is None or not job.ready or job.current is not None:
            return
        job.current = job.packages[0]
        self.changed()
        try:
            job.start(job, job.finish)
        except Exception as error:
            job.fail(error)


CHANGE_TYPES = ("to_install", "to_reinstall", "to_remove", "to_purge",
                "to_update", "to_downgrade")


def changes_for(task):
    return [(kind, item.get_name()) for kind in CHANGE_TYPES
            for item in getattr(task, kind, ())]


def apt_preview(action, names):
    """Resolve against a read-only snapshot while PackageKit is busy."""
    import apt
    from apt.debfile import DebPackage
    from mintcommon.installer._apt import CRITICAL_PACKAGES
    from gettext import gettext as _

    cache = apt.Cache()
    changes = []
    if action == "deb-install":
        deb = DebPackage(names[0], cache)
        if not deb.check():
            raise RuntimeError(deb._failure_string)
        changes.append(("to_install", deb.pkgname.split(":")[0]))
    else:
        requested = []
        for name in names:
            pkg = cache[name]
            if action in ("remove", "deb-remove"):
                if pkg.is_installed:
                    pkg.mark_delete()
            elif action == "update":
                if pkg.is_upgradable:
                    pkg.mark_upgrade()
                    requested.append(pkg)
            elif not pkg.is_installed:
                pkg.mark_install()
                requested.append(pkg)

        # With APT's 3.0 solver, mark_install can leave Recommends unresolved
        # when all hard dependencies are already satisfied.
        if requested:
            resolver = apt.cache.ProblemResolver(cache)
            for pkg in requested:
                resolver.protect(pkg)
            resolver.resolve()

    if action in ("remove", "deb-remove"):
        for pkg in [item for item in cache if item.is_auto_removable and not item.marked_delete]:
            pkg.mark_delete()

    for pkg in cache.get_changes():
        if pkg.marked_delete:
            if pkg.essential or pkg.installed.priority == "required" or pkg.name in CRITICAL_PACKAGES:
                raise RuntimeError(_("Removing this package could cause irreparable damage to your system."))
            kind = "to_remove"
        # python-apt can also set marked_upgrade for a fresh install.
        elif pkg.is_installed and pkg.marked_upgrade:
            kind = "to_update"
        elif pkg.marked_downgrade:
            kind = "to_downgrade"
        elif pkg.marked_reinstall:
            kind = "to_reinstall"
        else:
            kind = "to_install"
        changes.append((kind, pkg.shortname))
    return changes, cache.required_download > 0
