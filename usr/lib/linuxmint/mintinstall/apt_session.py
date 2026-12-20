"""One pkexec child per window's uninterrupted queue of system changes."""
import gettext
import json
import subprocess
import threading


_ = gettext.gettext

HELPER = "/usr/lib/linuxmint/mintinstall/mintinstall-apt-worker.py"


class AuthorizationCancelled(Exception):
    pass


class DownloadCancelled(Exception):
    pass


class AptSession:
    def __init__(self, previous=None):
        self.previous = previous
        self.process = None
        self.closed = False
        self.ready = False
        self._write_lock = threading.Lock()
        self._active = False
        self._authorizing = False
        self._authorization_cancelled = False

    def _read(self):
        line = self.process.stdout.readline()
        if not line:
            status = self.process.wait()
            if not self.ready and status == 126:
                raise AuthorizationCancelled()
            if not self.ready and status == 127:
                raise PermissionError(_("Authorization failed"))
            raise RuntimeError(_("APT worker stopped (exit %d)") % status)
        return json.loads(line)

    def _authorize(self, progress):
        if self.process is None:
            with self._write_lock:
                self.process = subprocess.Popen(
                    ["/usr/bin/pkexec", "--disable-internal-agent", HELPER],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True)
                self._authorizing = True

        try:
            if self._authorizing and progress:
                progress(None, -1, "authorize", True)
            if self._read() != {"ready": True}:
                raise RuntimeError(_("Unexpected APT worker response"))
        finally:
            with self._write_lock:
                self._authorizing = False
                cancelled = self._authorization_cancelled
                self._authorization_cancelled = False
            if cancelled:
                # The helper may have started just as Cancel was pressed.
                # Close its pipe without sending a package command.
                process, self.process = self.process, None
                process.stdin.close()
                process.stdout.close()
                process.wait()
                raise AuthorizationCancelled() from None
        self.ready = True

    def cancel_authorization(self):
        with self._write_lock:
            if self._authorizing:
                self._authorization_cancelled = True
                try:
                    self.process.terminate()
                except (ProcessLookupError, PermissionError):
                    pass

    def run(self, action, targets, progress=None):
        """Blocking. Only the job at the head of the FIFO may send a request."""
        if self.closed:
            raise RuntimeError(_("APT session is closed"))
        if self.previous:
            self.previous.join()
            self.previous = None
        if not self.ready:
            self._authorize(progress)

        request = json.dumps([action, targets]).encode("ascii") + b"\n"
        with self._write_lock:
            self.process.stdin.write(request)
            self.process.stdin.flush()
            self._active = True
        try:
            while True:
                reply = self._read()
                if "progress" in reply:
                    if progress:
                        progress(*reply["progress"])
                    continue
                if reply == {"cancelled": True}:
                    raise DownloadCancelled()
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                if reply != {"done": True}:
                    raise RuntimeError(_("Invalid APT worker response"))
                return
        finally:
            with self._write_lock:
                self._active = False

    def cancel_download(self):
        with self._write_lock:
            if self._active:
                try:
                    self.process.stdin.write(b'"cancel"\n')
                    self.process.stdin.flush()
                except BrokenPipeError:
                    pass

    def close(self):
        self.closed = True
        process, self.process = self.process, None
        if process is None:
            return self.previous
        # EOF ends the worker. Never wait on GTK for an outstanding prompt.
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
        process.stdout.close()

        def reap():
            if self.previous:
                self.previous.join()
            process.wait()

        waiter = threading.Thread(target=reap, daemon=True)
        waiter.start()
        return waiter
