from collections import deque
from dataclasses import dataclass

from apt_session import AptSession


@dataclass
class Operation:
    packages: list
    start: object
    session: AptSession
    current: object = None


class OperationQueue:
    """Run one asynchronous transaction at a time on the UI thread."""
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

    def contains(self, key):
        return any(pkg.pkg_hash == key for pkg in self.packages())

    def add(self, packages, start):
        if any(self.contains(pkg.pkg_hash) for pkg in packages):
            return False
        if self.session is None:
            self.session = AptSession(self.previous_exit)
        if any(pkg.pkg_hash.startswith("apt:") for pkg in packages):
            try:
                self.session.authorize()
            except OSError as error:
                self.failed(error)
                return False
        self.jobs.append(Operation(packages, start, self.session))
        if len(self.jobs) == 1:
            self._start()
        else:
            self.changed()
        return True

    def _start(self):
        job = self.jobs[0]
        job.current = next(iter(job.packages), None)
        self.changed()

        def done():
            if self.jobs and self.jobs[0] is job:
                self.jobs.popleft()
                if not self.jobs or self.jobs[0].session is not job.session:
                    if self.session is job.session:
                        self.detach()
                    self.previous_exit = job.session.close()
                    if self.jobs:
                        self.jobs[0].session.previous = self.previous_exit
                if self.jobs:
                    self._start()
                else:
                    self.changed()

        try:
            job.start(job, done)
        except Exception as error:
            try:
                self.failed(error)
            finally:
                done()


CHANGE_TYPES = ("to_install", "to_reinstall", "to_remove", "to_purge",
                "to_update", "to_downgrade")


def changes_for(task):
    return [(kind, item.get_name()) for kind in CHANGE_TYPES
            for item in getattr(task, kind, ())]
