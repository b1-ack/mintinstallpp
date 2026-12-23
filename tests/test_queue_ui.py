"""Run under Xvfb. PackageKit and the privileged process are simulated."""
import os
import sys
import time
import tempfile
import gettext
import threading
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
        import pk_transaction
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("GTK display unavailable")
        import mintinstall
        cls.m = mintinstall
        cls.app = mintinstall.Application()
        cls.app.create_window(cls.app.PAGE_LOADING)
        cls.app.build_deb_page()
        cls.app.main_window.show()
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
            (app, "download_blocked", Mock(return_value=False)),
            (app, "confirm_changes", Mock(return_value=True)),
            (self.m, "apt_preview", Mock(side_effect=lambda action, names:
                 ([("to_install" if action == "install" else "to_remove", names[0]),
                   ("to_install", "dep")], False))),
            (sys.modules["pk_transaction"], "transaction", Mock(return_value=([], False))),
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

    def test_install_and_remove_confirm_while_backend_busy(self):
        for first in ["remove", "install"]:
            with self.subTest(first=first):
                self.installed.clear()
                self.actions.clear()
                self.app.confirm_changes.reset_mock()
                self.click(self.info[0], first)
                self.click(self.info[1], "install")
                self.click(self.info[2], "remove")
                self.assertEqual(self.app.operations.packages(), self.info)
                self.assertFalse(self.pending)
                self.wait_for(lambda: not self.app.operations.jobs)
                self.assertEqual(self.app.confirm_changes.call_count, 3)
                self.assertEqual(self.actions, [first, "install", "remove"])

    @patch("apt.cache.ProblemResolver")
    @patch("apt.Cache")
    def test_queued_install_confirms_only_once_for_same_dependencies(self, cache, resolver):
        from operations import apt_preview

        app = self.app
        cache.return_value.required_download = 0
        cache.return_value.__getitem__.return_value.is_installed = False
        packages = [
            SimpleNamespace(shortname=name, is_installed=installed, marked_delete=False,
                            marked_install=not installed, marked_upgrade=True,
                            marked_downgrade=False, marked_reinstall=False)
            for name, installed in [("second", False), ("dep", False), ("lib", True)]
        ]
        # APT 3 can initially mark only the target, without its Recommends.
        cache.return_value.get_changes.return_value = packages[:1]

        def resolve():
            cache.return_value.get_changes.return_value = packages

        resolver.return_value.resolve.side_effect = resolve
        changes = [("to_install", "second"), ("to_install", "dep"), ("to_update", "lib")]
        app.operations.add([self.info[0]], lambda job, done: None)
        with patch.object(self.m, "apt_preview", apt_preview), \
                patch("pk_transaction.transaction", return_value=(changes, False)):
            self.click(self.info[1], "install")
            self.wait_for(lambda: app.confirm_changes.called)
            app.operations.head().finish()
            self.wait_for(lambda: not app.operations.jobs)
        resolver.return_value.protect.assert_called_once_with(cache.return_value["second"])
        app.confirm_changes.assert_called_once_with(changes)
        self.assertEqual(self.actions, ["install"])

    @patch("apt_session.subprocess.Popen")
    def test_cancel_download_keeps_apt_session_during_flatpak_install(self, spawn):
        from apt_session import AptSession

        app = self.app
        code, discord = self.package("code"), self.package("discord")
        flatpak = SimpleNamespace(pkg_hash="fp:flathub:com.discordapp.Discord",
                                  name="com.discordapp.Discord", refid="app/com.discordapp.Discord/x86_64/stable")
        cancelled = threading.Event()
        process = spawn.return_value

        def replies():
            yield b'{"ready":true}'
            yield b'{"progress":["code;1;amd64;repo",20,"download",true]}'
            if not cancelled.wait(5):
                raise RuntimeError("Expected download cancellation")
            yield b'{"cancelled":true}'
            yield b'{"done":true}'

        process.stdout.readline.side_effect = replies()
        process.stdin.write.side_effect = lambda data: cancelled.set() if data == b'"cancel"\n' else None
        changes = [("to_install", "discord"), ("to_install", "dep")]
        with patch("operations.AptSession", AptSession), \
                patch("pk_transaction.transaction", return_value=(changes, False)):
            app.operations.add([code], lambda job, done: app.run_apt_job(job, ["code;1;amd64;repo"], done, Mock()))
            self.wait_for(lambda: app.operations.head().cancel)
            self.click(discord, "install")
            self.wait_for(lambda: app.operations.find(discord.pkg_hash).ready)
            app.operations.add([flatpak], lambda job, done: None)
            app.operations.head().request_cancel()
            self.wait_for(lambda: app.operations.head() is None)
            self.assertIs(app.operations.head(True).current, flatpak)
            app.operations.head(True).finish()

        spawn.assert_called_once()
        app.confirm_changes.assert_called_once_with(changes)
        self.assertTrue(cancelled.is_set())
        self.assertIn(b"discord;", process.stdin.write.call_args.args[0])
        self.m.dialogs.show_error.assert_not_called()

    def test_queued_install_rechecks_new_dependencies(self):
        app = self.app
        app.operations.add([self.info[0]], lambda job, done: None)
        app.confirm_changes.side_effect = [True, False]
        changes = [("to_install", name) for name in ("second", "dep", "new-dep")]
        with patch("pk_transaction.transaction", return_value=(changes, False)):
            self.click(self.info[1], "install")
            self.wait_for(lambda: app.confirm_changes.called)
            app.operations.head().finish()
            self.wait_for(lambda: not app.operations.jobs)
        self.assertEqual(app.confirm_changes.call_count, 2)
        app.confirm_changes.assert_called_with(changes)
        self.worker.run.assert_not_called()

    def test_single_change_skips_confirmation(self):
        confirm = type(self.app).confirm_changes.__get__(self.app)
        with patch.object(self.m.dialogs, "ChangesConfirmDialog") as dialog:
            self.assertTrue(confirm([("to_install", "app")]))
            self.assertTrue(confirm([("to_remove", "app")]))
            dialog.assert_not_called()

    def test_dependency_confirmation_precedes_apt_worker(self):
        app = self.app
        package = self.info[0]
        confirm = type(app).confirm_changes.__get__(app)
        order = []

        def answer(dialog):
            self.worker.run.assert_not_called()
            order.append("confirm")
            return self.m.Gtk.ResponseType.OK

        self.worker.run.side_effect = lambda *args: order.append("execute")
        app.current_pkginfo = package
        with patch.object(app, "confirm_changes", confirm), patch.object(self.m.dialogs.ChangesConfirmDialog, "run", answer):
            for action, changes in (("install", "to_install"), ("remove", "to_remove")):
                with self.subTest(action=action):
                    if action == "remove":
                        self.installed.add(package.name)
                    task = self.m.installer.InstallerTask(package, app.installer, None, None,
                                                         None, None, None, None)
                    task.type = action
                    task.info_ready_status = task.STATUS_OK
                    setattr(task, changes, [self.m.DebChangeEntry(package.name), self.m.DebChangeEntry("dep")])
                    self.assertTrue(app.queue_task(task))
                    self.wait_for(lambda: not app.operations.jobs)
                    self.assertEqual(order, ["confirm", "execute"])
                    self.worker.run.reset_mock()
                    order.clear()
        app.current_pkginfo = None

    def test_declining_flatpak_dependencies_does_not_execute(self):
        app = self.app
        info = SimpleNamespace(pkg_hash="fp:test", name="app", refid="app/test/x86_64/stable",
                               branch="stable", arch="x86_64", remote="flathub")
        confirm = type(app).confirm_changes.__get__(app)
        task = self.m.installer.InstallerTask(info, app.installer, None, None, None, None, None, None)
        task.to_install = [self.m.DebChangeEntry(info.name), self.m.DebChangeEntry("runtime")]
        task.info_ready_status = task.STATUS_OK
        with patch.object(app, "confirm_changes", confirm), \
             patch.object(self.m.dialogs.ChangesConfirmDialog, "run",
                          return_value=self.m.Gtk.ResponseType.CANCEL) as dialog, \
             patch.object(app.installer, "execute_task") as execute:
            self.assertFalse(app.queue_task(task))
            dialog.assert_called_once()
            execute.assert_not_called()

    def test_changed_state_never_reverses_requested_action(self):
        end = []
        self.app.operations.add([self.info[0]], lambda job, done: end.append(done))
        self.click(self.info[1], "install")
        self.wait_for(lambda: self.app.confirm_changes.called)
        self.installed.add(self.info[1].name)
        end[0]()
        self.assertFalse(self.actions)
        self.assertFalse(self.app.operations.jobs)

    def test_cancel_button_keeps_details_progress_visible(self):
        app = self.app
        info = self.info[0]
        cancel = Mock()
        app.current_pkginfo = info
        app.page_stack.set_visible_child_name(app.PAGE_DETAILS)
        app.operations.add([info], lambda job, done: None)
        job = app.operations.head()
        bar = app.builder.get_object("application_progress")
        action_stack = app.builder.get_object("action_stack")

        app.set_operation_progress(job, -1, "prepare", None)
        self.assertEqual(app.progress_label.get_text(), gettext.gettext("Waiting"))
        app.set_operation_progress(job, -1, "authorize", None)
        self.assertFalse(app.download_cancel_button.get_child_visible())
        self.assertEqual(app.progress_label.get_text(), gettext.gettext("Waiting"))
        app.set_operation_progress(job, 42, "download", cancel)
        self.assertEqual(action_stack.get_visible_child_name(), "progress")
        self.assertTrue(app.download_cancel_button.get_child_visible())
        self.assertTrue(bar.is_visible())
        self.assertEqual(bar.get_fraction(), .21)
        app.download_cancel_button.clicked()
        cancel.assert_called_once()
        self.assertFalse(app.download_cancel_button.get_sensitive())
        self.assertTrue(bar.is_visible())

        app.set_operation_progress(job, 0, "apply", None)
        self.assertEqual(bar.get_fraction(), .50)
        app.set_operation_progress(job, 78, "apply", None)
        self.assertFalse(app.download_cancel_button.get_child_visible())
        self.assertTrue(bar.is_visible())
        self.assertEqual(bar.get_fraction(), .89)
        self.assertEqual(app.progress_label.get_text(), gettext.gettext("Installing"))
        app.set_operation_progress(job, -1, "repair", None)
        self.assertEqual(app.progress_label.get_text(), gettext.gettext("Repairing packages"))
        self.assertEqual(job.percentage, -1)
        job.finish()
        app.current_pkginfo = None

    def test_waiting_stays_visible_until_removal_starts(self):
        app = self.app
        info = self.info[0]
        app.current_pkginfo = info
        app.page_stack.set_visible_child_name(app.PAGE_DETAILS)
        app.operations.add([info], lambda job, done: None, "remove")
        job = app.operations.head()
        bar = app.builder.get_object("application_progress")

        for phase in ("authorize", "prepare"):
            app.set_operation_progress(job, -1, phase, None)
            self.assertEqual(app.progress_label.get_text(), gettext.gettext("Waiting"))
            self.assertFalse(app.download_cancel_button.get_child_visible())
            self.assertTrue(bar.is_visible())

        app.set_operation_progress(job, 15, "apply", None)
        self.assertEqual(app.progress_label.get_text(), gettext.gettext("Removing"))
        self.assertTrue(bar.is_visible())
        self.assertEqual(bar.get_fraction(), .15)
        job.finish()
        app.current_pkginfo = None

    def test_local_download_uses_button_and_progress_together(self):
        app = self.app
        info = self.info[0]
        app.current_deb_package = info.name
        app.current_deb_path = "/tmp/package.deb"
        app.page_stack.set_visible_child_name(app.PAGE_DEB)
        row = app.deb_action_box
        allocation = self.m.Gdk.Rectangle()
        allocation.width, allocation.height = 620, 64
        app.deb_install_button.show()
        row.size_allocate(allocation)
        install_width = app.deb_install_button.get_allocated_width()
        cancel = Mock()
        app.operations.add([info], lambda job, done: None, "deb-install")
        job = app.operations.head()
        job.deb_path = app.current_deb_path

        app.set_operation_progress(job, -1, "authorize", None)
        self.assertEqual(app.deb_progress_label.get_text(), gettext.gettext("Waiting"))
        self.assertIs(app.deb_progress_status.get_visible_child(), app.deb_progress_label)
        app.set_operation_progress(job, 35, "download", cancel)
        self.assertIs(app.deb_progress_status.get_visible_child(), app.deb_cancel_button)
        self.assertEqual(app.deb_progress_label.get_text(), "")
        self.assertTrue(app.deb_progress.get_visible())
        self.assertEqual(app.deb_progress.get_fraction(), .17)
        row.size_allocate(allocation)
        self.assertGreater(install_width, 1)
        self.assertEqual(app.deb_cancel_button.get_allocated_width(), install_width)
        self.assertEqual(app.deb_progress.get_allocated_width(), install_width)
        app.deb_cancel_button.clicked()
        cancel.assert_called_once()
        app.set_operation_progress(job, -1, "download", None)
        self.assertIs(app.deb_progress_status.get_visible_child(), app.deb_progress_label)
        self.assertEqual(app.deb_progress_label.get_text(), gettext.gettext("Waiting"))
        self.assertTrue(app.deb_progress.get_visible())
        self.assertEqual(app.deb_progress.get_fraction(), .17)

        app.set_operation_progress(job, 90, "apply", None)
        self.assertIs(app.deb_progress_status.get_visible_child(), app.deb_progress_label)
        self.assertEqual(app.deb_progress_label.get_text(), gettext.gettext("Installing"))
        self.assertFalse(app.deb_status_label.get_visible())
        self.assertTrue(app.deb_progress.get_visible())
        row.size_allocate(allocation)
        self.assertEqual(app.deb_progress.get_allocated_width(), install_width)
        header = app.deb_progress_status.get_allocation()
        self.assertLessEqual(header.y + header.height, app.deb_progress.get_allocation().y)
        job.action = "deb-remove"
        app.set_operation_progress(job, 90, "apply", None)
        self.assertEqual(app.deb_progress_label.get_text(), gettext.gettext("Removing"))
        job.finish()
        app.current_deb_path = None
        app.current_deb_package = None

    def test_flatpak_download_progress_and_cancel(self):
        app = self.app
        info = SimpleNamespace(pkg_hash="fp:test", name="app", refid="app/test/x86_64/stable")
        tx = Mock()
        task = SimpleNamespace(
            transaction=SimpleNamespace(transaction=tx, current_count=0, item_count=2),
            client_progress_cb=None, cancel=Mock(),
        )
        progress = Mock()
        progress.get_progress.return_value = 60
        progress.get_is_estimating.return_value = False
        progress.get_status.return_value = "Downloading files: 6/10 5 MB"
        operation = Mock()
        operation.get_ref.return_value = info.refid
        app.current_pkginfo = info
        app.page_stack.set_visible_child_name(app.PAGE_DETAILS)
        with patch.object(app.installer, "execute_task"):
            app.operations.add([info], lambda job, done: app.run_flatpak_job(job, task, done, Mock()))
        new_operation = tx.connect.call_args_list[0][0][1]
        new_operation(tx, operation, progress)
        self.wait_for(lambda: app.download_cancel_button.get_child_visible())
        self.assertEqual(app.builder.get_object("application_progress").get_fraction(), .30)
        app.download_cancel_button.clicked()
        task.cancel.assert_called_once()
        task.client_finished_cb(task)
        app.current_pkginfo = None

    def test_source_controls_stay_aligned_during_operations(self):
        app = self.app
        get = app.builder.get_object
        app.page_stack.set_visible_child_name(app.PAGE_DETAILS)
        header = get("box_application_header")
        stack = get("action_stack")
        positions = []
        for state in ("action", "spinner", "progress", "action"):
            stack.set_visible_child_name(state)
            allocation = self.m.Gdk.Rectangle()
            allocation.width = 800
            allocation.height = header.get_preferred_height_for_width(800)[1]
            header.size_allocate(allocation)
            positions.append(tuple(get(name).get_allocation().y for name in
                                   ("package_help_button", "package_type_combo_container")))
        self.assertEqual(len(set(positions)), 1)
        self.assertEqual(*positions[0])

    def test_outgoing_page_is_painted_after_late_resize(self):
        Gtk = self.m.Gtk
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT)
        stack.connect("draw", self.m.allocate_outgoing_page)
        window.add(stack)
        old = Gtk.Label(label="First")
        stack.add_named(old, "first")
        stack.add_named(Gtk.Label(label="Second"), "second")
        window.show_all()
        self.wait_for(lambda: old.get_allocated_width() > 1)
        painted = []
        old.connect("draw", lambda *_: painted.append(True))
        window.connect("draw", lambda *_: old.queue_resize())
        stack.set_visible_child_name("second")
        if not stack.get_transition_running():
            self.skipTest("GTK animations disabled")
        self.wait_for(lambda: not stack.get_transition_running())
        self.assertTrue(painted)

    def test_screenshots_wait_for_decode_and_skip_failed_image(self):
        app = self.app
        app.page_stack.set_visible_child_name(app.PAGE_DETAILS)
        info = app.current_pkginfo = self.info[0]
        stack = app.screenshot_stack
        stack.last = 0
        stack.add_named(self.m.Gtk.Spinner(visible=True), "spinner")
        images = [self.m.imaging.AsyncImage() for _ in range(3)]
        with patch.object(self.m.imaging, "get_image_for_screenshot", side_effect=images):
            for index in range(3):
                app.add_screenshot(info, str(index), index)
        images[2].emit("image-loaded")
        images[1].emit("image-failed")
        self.assertEqual(stack.get_visible_child_name(), "spinner")
        images[0].emit("image-loaded")
        self.assertEqual(stack.get_children(), [images[0], images[2]])
        self.assertEqual(stack.last, 2)
        app.navigate_screenshot(None, self.m.Gtk.DirectionType.TAB_FORWARD)
        self.assertIs(stack.get_visible_child(), images[2])
        for child in stack.get_children():
            child.destroy()
        app.current_pkginfo = None

    def test_image_ignores_result_from_previous_card(self):
        imaging = self.m.imaging
        with tempfile.TemporaryDirectory() as directory:
            filename = str(Path(directory) / "icon.png")
            pixbuf = self.m.GdkPixbuf.Pixbuf.new(self.m.GdkPixbuf.Colorspace.RGB, False, 8, 12, 12)
            pixbuf.fill(0xff5500ff)
            pixbuf.savev(filename, "png", [], [])
            image = imaging.AsyncImage(filename, 12, 12)
            old_request = image.cancellable
            image.set_icon_string(filename, 12, 12)
            self.assertTrue(old_request.is_cancelled())
            image._display(None, filename, 12, 1, old_request)
            self.wait_for(lambda: image.get_storage_type() == self.m.Gtk.ImageType.SURFACE)
            image.destroy()

    def test_local_success_clears_progress_and_status(self):
        app = self.app
        app.deb_progress_box.show()
        app.deb_status_label.show()

        with patch.object(app, "refresh_deb_state") as refresh:
            app.on_deb_action_finished(None)
            refresh.assert_called_once_with()

        self.assertFalse(app.deb_progress_box.get_visible())
        self.assertFalse(app.deb_status_label.get_visible())

    def test_local_removal_confirms_dependencies_before_start(self):
        app = self.app
        name = self.info[0].name
        app.current_deb_package = name
        app.current_deb_path = "/tmp/package.deb"
        changes = [("to_remove", "unused-dependency")]
        app.confirm_changes.return_value = False
        with patch.object(app, "apt_info", return_value=self.info[0]), \
             patch.object(app, "refresh_deb_state"), \
             patch.object(self.m.debfile, "plan_action", return_value=(changes, False)):
            app.start_deb_action(remove=True)
            self.wait_for(lambda: not app.operations.jobs)
            app.confirm_changes.assert_called_once_with([("to_remove", name), *changes])
            self.worker.run.assert_not_called()
        app.current_deb_package = None
        app.current_deb_path = None

    def test_progress_tiles_lead_both_queues_when_batch_package_changes(self):
        app = self.app
        first, second, queued = self.info
        flatpak = SimpleNamespace(pkg_hash="fp:test", name="app", refid="app/test/x86_64/stable")
        for packages in ([first, second], [queued], [flatpak]):
            app.operations.add(packages, lambda job, done: None)

        def make_tile(info, *args, **kwargs):
            tile = self.m.Gtk.FlowBoxChild()
            tile.pkginfo = info
            tile.builder = self.m.load_builder("package-tile.glade")
            tile.installed_mark = tile.builder.get_object("installed_mark")
            return tile

        def order():
            return [tile.pkginfo for tile in app.flowbox_applications.get_children()]

        category = SimpleNamespace(pkginfos=app.operations.packages())
        with patch.object(app, "active_tasks_category", category), patch.object(app, "current_category", category), \
                patch.object(self.m, "PackageTile", make_tile):
            app.show_packages(category.pkginfos)
            self.wait_for(lambda: not app.one_package_idle_timer)
            self.assertEqual(order(), [first, flatpak, second, queued])
            app.set_operation_progress(app.operations.head(), 50, "apply", None, second.name)
            self.assertEqual(order(), [second, flatpak, first, queued])
            self.assertEqual([tile.builder.get_object("activity_progress").get_visible()
                              for tile in app.flowbox_applications.get_children()], [True, True, False, False])

            app.current_category = None
            app.show_packages([])
            self.wait_for(lambda: not app.one_package_idle_timer)

    def test_tile_progress_stops_before_rating(self):
        app = self.app
        info = self.info[0]
        builder = self.m.load_builder("package-tile.glade")
        tile = SimpleNamespace(pkginfo=info, builder=builder, installed_mark=builder.get_object("installed_mark"))
        rating = builder.get_object("review_info_box")
        rating.show()
        app.operations.add([info], lambda job, done: None)
        job = app.operations.head()
        job.percentage = 100
        app.mark_activity_tile(tile)

        row = builder.get_object("bottom_row")
        allocation = self.m.Gdk.Rectangle()
        allocation.width, allocation.height = 400, 48
        row.size_allocate(allocation)
        bar = builder.get_object("activity_progress")
        self.assertEqual(bar.get_fraction(), 1)
        bar_bounds, rating_bounds = bar.get_allocation(), rating.get_allocation()
        self.assertGreater(bar_bounds.width, 1)
        self.assertLessEqual(bar_bounds.x + bar_bounds.width, rating_bounds.x)
        job.finish()

    def test_other_source_does_not_reserve_progress_height(self):
        app = self.app
        apt_info = self.info[0]
        flatpak_info = SimpleNamespace(pkg_hash="fp:test", name="app", refid="app/test/x86_64/stable",
                                       branch="stable", arch="x86_64", remote="flathub")
        app.current_pkginfo = apt_info
        app.page_stack.set_visible_child_name(app.PAGE_DETAILS)
        app.operations.add([apt_info], lambda job, done: None)
        job = app.operations.head()
        app.set_operation_progress(job, 40, "download", Mock())

        stack = app.builder.get_object("action_stack")
        progress_height = stack.get_preferred_height()[1]
        app.current_pkginfo = flatpak_info
        app.prepare_package_actions(flatpak_info)
        self.resolve("install")

        self.assertEqual(stack.get_visible_child_name(), "action")
        self.assertEqual(stack.get_preferred_height(), app.builder.get_object("button_box").get_preferred_height())
        self.assertLess(stack.get_preferred_height()[1], progress_height)
        job.finish()
        app.current_pkginfo = None
