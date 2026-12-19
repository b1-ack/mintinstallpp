import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

LIB = Path(__file__).resolve().parents[1] / "usr/lib/linuxmint/mintinstall"
sys.path.insert(0, str(LIB))
from apt_session import AptSession, AuthorizationCancelled, HELPER

spec = importlib.util.spec_from_file_location("apt_worker", LIB / "mintinstall-apt-worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class SessionTests(unittest.TestCase):
    @patch("apt_session.subprocess.Popen")
    def test_one_handshake_for_multiple_commands(self, spawn):
        process = spawn.return_value
        process.stdin = io.BytesIO()
        process.stdout = io.BytesIO(b'{"ready":true}\n{"progress":["a",25]}\n'
                                    b'{"done":true}\n{"done":true}\n')
        previous = Mock()
        session = AptSession(previous)
        spawn.assert_not_called()
        previous.join.assert_not_called()
        progress = Mock()
        session.run("install", ["a;1;amd64;repo"], progress)
        self.assertEqual(spawn.call_args[0][0], ["/usr/bin/pkexec", "--disable-internal-agent", HELPER])
        session.run("deb-remove", ["b"])
        previous.join.assert_called_once()
        spawn.assert_called_once()
        progress.assert_called_once_with("a", 25)
        self.assertEqual([json.loads(line) for line in process.stdin.getvalue().splitlines()],
                         [["install", ["a;1;amd64;repo"]], ["deb-remove", ["b"]]])
        session.close().join()
        self.assertTrue(process.stdin.closed)
        with self.assertRaises(RuntimeError):
            session.run("deb-remove", ["b"])

    @patch("apt_session.subprocess.Popen")
    def test_cancel_never_writes_or_prompts_again(self, spawn):
        process = spawn.return_value
        process.stdout.readline.return_value = b""
        process.wait.return_value = 126
        session = AptSession()
        for name in ["a", "b"]:
            with self.assertRaises(AuthorizationCancelled):
                session.run("deb-remove", [name])
        process.stdin.write.assert_not_called()
        spawn.assert_called_once()
        session.close().join()

    @patch.object(worker.pk, "Client")
    def test_worker_rejects_other_actions(self, client):
        for action, args in [("flatpak", ["a"]), ("deb-remove", ["-y"]),
                             ("deb-install", ["relative.deb"]), ("remove", []),
                             ("install", ["not-an-id"]), ("update", ["app\0"])]:
            with self.assertRaises(ValueError):
                worker.execute(action, args)
        client.assert_not_called()

    @patch.object(worker.pk, "Client")
    def test_packagekit_dispatch(self, client):
        ids = ["example;1;amd64;repo"]
        for action in ["install", "update", "remove"]:
            method = getattr(client.return_value, action + "_packages")
            method.return_value.get_error_code.return_value = None
            method.return_value.get_exit_code.return_value = worker.pk.ExitEnum.SUCCESS
            method.return_value.get_package_array.return_value = []
            worker.execute(action, ids)
            method.assert_called_once()
            self.assertFalse(method.call_args[0][0] & (1 << worker.pk.TransactionFlagEnum.SIMULATE))
            self.assertEqual(method.call_args[0][1], ids)
