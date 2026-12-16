"""Run under Xvfb. PackageKit and the privileged process are simulated."""
import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

LIB = Path(__file__).resolve().parents[1] / "usr/lib/linuxmint/mintinstall"


@unittest.skipUnless(os.environ.get("DISPLAY"), "GTK display required")
class QueueWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(LIB))
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("GTK display unavailable")
        import mintinstall
        cls.m = mintinstall
        cls.app = mintinstall.Application()
        cls.app.create_window(cls.app.PAGE_LOADING)
        cls.app.gui_ready = True

    @classmethod
    def tearDownClass(cls):
        cls.app.main_window.destroy()

    def setUp(self):
        app = self.app
        self.pending = []
        self.actions = []
        self.cache = {}
        self.installed = set()
        self.info = [self.package(name) for name in ("first", "second", "third")]
        self.worker = Mock()
        self.worker.run.side_effect = lambda action, ids, progress: self.actions.append(action)
        for target, name, value in [
            (app.installer, "get_version", Mock(return_value="1")),
            (app.installer, "pkginfo_is_installed", lambda p: p.name in self.installed),
            (app.installer, "select_pkginfo", self.select),
            (self.m.installer._apt, "get_apt_cache", lambda: self.cache),
            (self.m.installer._apt, "sync_cache_installed_states", lambda: None),
            (app, "finish_package_action", Mock()),
            (app, "confirm_changes", Mock(return_value=True)),
            (self.m.dialogs, "show_error", Mock()),
            (sys.modules["operations"], "AptSession", Mock(return_value=self.worker)),
        ]:
            change = patch.object(target, name, value)
            change.start()
            self.addCleanup(change.stop)
        app.operations = self.m.OperationQueue(app.update_activity_widgets, self.fail)

    def package(self, name):
        self.cache[name] = SimpleNamespace(shortname=name, architecture=lambda: "amd64")
        info = self.m.AptPkgInfo("apt:" + name)
        info.name = name
        return info

    def select(self, info, ready, error, *args, **kwargs):
        self.pending.append((info, ready, error))

    def resolve(self, action, status="ok"):
        info, ready, error = self.pending.pop(0)
        task = self.m.installer.InstallerTask(info, self.app.installer, None, None,
                                             None, None, None, None)
        task.type = action
        task.set_version(self.app.installer)
        task.info_ready_status = status
        task.to_install = [self.m.DebChangeEntry("second"), self.m.DebChangeEntry("dep")]
        (ready if status == task.STATUS_OK else error)(task)

    def wait_for(self, predicate):
        end = time.monotonic() + 4
        while not predicate():
            self.assertLess(time.monotonic(), end)
            self.m.GLib.MainContext.default().iteration(False)
            time.sleep(.001)

    def click(self, info, action):
        app = self.app
        if action == "remove":
            self.installed.add(info.name)
        app.current_pkginfo = info
        app.prepare_package_actions(info)
        if not app.operations.jobs:
            self.resolve(action)
        self.assertTrue(app.action_button.get_sensitive())
        self.assertEqual(app.current_task.type, action)
        app.action_button.clicked()
        app.discard_preview()
        app.current_pkginfo = None
        self.assertTrue(app.operations.contains(info.pkg_hash))

    def test_install_and_remove_while_backend_busy(self):
        for first in ["remove", "install"]:
            with self.subTest(first=first):
                self.installed.clear()
                self.actions.clear()
                self.click(self.info[0], first)
                self.click(self.info[1], "install")
                self.click(self.info[2], "remove")
                self.assertEqual(self.app.operations.packages(), self.info)
                self.assertFalse(self.pending)
                self.wait_for(lambda: self.pending)
                self.resolve("install")
                self.wait_for(lambda: self.pending)
                self.resolve("remove")
                self.wait_for(lambda: not self.app.operations.jobs)
                self.assertEqual(self.actions, [first, "install", "remove"])

    def test_changed_state_never_reverses_requested_action(self):
        end = []
        self.app.operations.add([self.info[0]], lambda job, done: end.append(done))
        self.click(self.info[1], "install")
        self.click(self.info[2], "remove")
        end[0]()
        self.resolve("remove")
        self.resolve("remove", "forbidden")
        self.m.dialogs.show_error.assert_called_once()
        self.assertFalse(self.actions)
        self.assertFalse(self.app.operations.jobs)
