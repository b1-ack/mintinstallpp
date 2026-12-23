import importlib.util
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

LIB = Path(__file__).resolve().parents[1] / "usr/lib/linuxmint/mintinstall"
sys.path.insert(0, str(LIB))
from apt_session import AptSession, AuthorizationCancelled, DownloadCancelled, HELPER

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
        self.assertEqual(progress.call_args_list, [
            unittest.mock.call(None, -1, "authorize", True),
            unittest.mock.call("a", 25),
        ])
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

    @patch("apt_session.subprocess.Popen")
    def test_download_can_cancel_without_closing_session(self, spawn):
        process = spawn.return_value
        process.stdin = io.BytesIO()
        process.stdout = io.BytesIO(b'{"ready":true}\n{"progress":["a",32,"download",true]}\n'
                                    b'{"cancelled":true}\n{"done":true}\n')
        session = AptSession()
        with self.assertRaises(DownloadCancelled):
            session.run("install", ["a;1;amd64;repo"], lambda *args: session.cancel_download())
        session.run("deb-remove", ["b"])
        self.assertEqual([json.loads(line) for line in process.stdin.getvalue().splitlines()],
                         [["install", ["a;1;amd64;repo"]], "cancel", ["deb-remove", ["b"]]])
        spawn.assert_called_once()
        session.close().join()

    @patch.object(worker, "transaction")
    @patch.object(worker, "send")
    def test_worker_accepts_cancel_during_download(self, send, transaction):
        def busy(action, targets, execute_progress, cancellable):
            context = worker.GLib.MainContext.new()
            context.push_thread_default()
            try:
                loop = worker.GLib.MainLoop.new(context, False)
                info = Mock()
                info.get_status.return_value = worker.pk.StatusEnum.DOWNLOAD
                info.get_allow_cancel.return_value = True
                info.get_package_id.return_value = "a"
                info.get_percentage.return_value = 25
                execute_progress(info, worker.pk.ProgressType.PERCENTAGE, None)
                cancellable.connect(loop.quit)
                timeout = worker.GLib.timeout_source_new(1000)
                timeout.set_callback(lambda: (loop.quit(), worker.GLib.SOURCE_REMOVE)[1])
                timeout.attach(context)
                loop.run()
                timeout.destroy()
            finally:
                context.pop_thread_default()

        transaction.side_effect = busy
        fd, writer = os.pipe()
        with os.fdopen(writer, "wb") as commands:
            commands.write(b'"cancel"\n')
        with os.fdopen(fd, "rb", buffering=0) as commands:
            self.assertFalse(worker.execute("install", ["a;1;amd64;repo"], commands))
        send.assert_called_once_with({"progress": ["a", 25, "download", True]})

    @patch.object(worker, "send")
    @patch.object(worker.pk, "Client")
    def test_repair_after_failed_or_interrupted_install(self, client, send):
        pk = client.return_value
        pk.install_packages.return_value.get_error_code.return_value.get_details.return_value = "broken"
        pk.update_packages.side_effect = RuntimeError("interrupted")
        pk.install_files.side_effect = RuntimeError("interrupted")
        pk.repair_system.return_value.get_error_code.return_value = None
        pk.repair_system.return_value.get_exit_code.return_value = worker.pk.ExitEnum.SUCCESS
        for action in ("install", "update", "deb-install"):
            targets = ["/tmp/local.deb"] if action == "deb-install" else ["a;1;amd64;repo"]
            with patch("pk_transaction.os.path.isfile", return_value=True):
                with self.assertRaisesRegex(RuntimeError, "^broken$|^interrupted$"):
                    worker.execute(action, targets)
            pk.repair_system.assert_called_once()
            send.assert_called_once_with({"progress": [None, -1, "repair", False]})
            pk.repair_system.reset_mock()
            send.reset_mock()

    @patch.object(worker, "send")
    @patch.object(worker.pk, "Client")
    def test_repair_failure_preserves_install_error(self, client, send):
        pk = client.return_value
        pk.install_packages.side_effect = RuntimeError("install failed")
        pk.repair_system.return_value.get_error_code.return_value.get_details.return_value = "repair failed"
        with self.assertRaisesRegex(RuntimeError, "install failed\n.*repair failed"):
            worker.execute("install", ["a;1;amd64;repo"])
        pk.repair_system.assert_called_once()

    @patch.object(worker.pk, "Client")
    def test_failed_preview_and_removal_do_not_repair(self, client):
        pk = client.return_value
        pk.install_packages.side_effect = pk.remove_packages.side_effect = RuntimeError("failed")
        with self.assertRaises(RuntimeError):
            worker.transaction("install", ["a;1;amd64;repo"])
        with self.assertRaises(RuntimeError):
            worker.execute("remove", ["a;1;amd64;repo"])
        pk.repair_system.assert_not_called()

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

    @patch.object(worker.pk, "Client")
    def test_local_removal_includes_unused_dependencies_in_preview_and_execution(self, client):
        package = Mock()
        package.get_name.return_value = "local"
        package.get_id.return_value = "local;1;amd64;installed"
        resolved = client.return_value.resolve.return_value
        resolved.get_error_code.return_value = None
        resolved.get_exit_code.return_value = worker.pk.ExitEnum.SUCCESS
        resolved.get_package_array.return_value = [package]
        remove = client.return_value.remove_packages
        remove.return_value.get_error_code.return_value = None
        remove.return_value.get_exit_code.return_value = worker.pk.ExitEnum.SUCCESS
        remove.return_value.get_package_array.return_value = []

        worker.transaction("deb-remove", ["local"])
        worker.execute("deb-remove", ["local"])
        self.assertEqual(len(remove.call_args_list), 2)
        for call in remove.call_args_list:
            self.assertEqual(call.args[1:4], (["local;1;amd64;installed"], True, True))
