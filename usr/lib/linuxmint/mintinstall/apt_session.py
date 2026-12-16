"""One pkexec child per window's uninterrupted queue of system changes."""
import json
import subprocess
import threading


HELPER = "/usr/lib/linuxmint/mintinstall/mintinstall-apt-worker.py"


class AuthorizationCancelled(Exception):
    pass


class AptSession:
    def __init__(self, previous=None):
        self.previous = previous
        self.process = None
        self.closed = False
        self.ready = False

    def authorize(self):
        """Start the graphical authorization now, without waiting on GTK."""
        if self.closed:
            raise RuntimeError("APT session is closed")
        if self.process is None:
            self.process = subprocess.Popen(
                ["/usr/bin/pkexec", "--disable-internal-agent", HELPER],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True)

    def _read(self):
        line = self.process.stdout.readline()
        if not line:
            status = self.process.wait()
            if not self.ready and status == 126:
                raise AuthorizationCancelled()
            if not self.ready and status == 127:
                raise PermissionError("Authorization failed")
            raise RuntimeError("APT worker stopped (exit %d)" % status)
        return json.loads(line)

    def run(self, action, targets, progress=None):
        """Blocking. Only the job at the head of the FIFO may send a request."""
        if self.closed or self.process is None:
            raise RuntimeError("No open APT session")
        if not self.ready:
            if self._read() != {"ready": True}:
                raise RuntimeError("Unexpected APT worker response")
            self.ready = True

        # Authorization may overlap an older window's work. Only dispatch
        # after that worker has exited, even if its last reply came earlier.
        if self.previous:
            self.previous.join()
            self.previous = None
        request = json.dumps([action, targets]).encode("ascii") + b"\n"
        self.process.stdin.write(request)
        self.process.stdin.flush()
        while True:
            reply = self._read()
            if "progress" in reply:
                if progress:
                    progress(*reply["progress"])
                continue
            if "error" in reply:
                raise RuntimeError(reply["error"])
            if reply != {"done": True}:
                raise RuntimeError("Invalid APT worker response")
            return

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
