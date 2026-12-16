import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / "usr/lib/linuxmint/mintinstall"
sys.path.insert(0, str(LIB))

import debfile
from operations import OperationQueue, changes_for


class QueueTests(unittest.TestCase):
    def setUp(self):
        worker = patch("apt_session.subprocess.Popen")
        self.spawn = worker.start()
        self.addCleanup(worker.stop)
        self.events = []
        self.errors = []
        self.queue = OperationQueue(lambda: None, self.errors.append)
        self.a = SimpleNamespace(pkg_hash="apt:a")
        self.b = SimpleNamespace(pkg_hash="fp:flathub:b")

    def start(self, job, done):
        self.events.append((job.current, done))

    def test_fifo_and_late_callback(self):
        self.assertTrue(self.queue.add([self.a], self.start))
        self.assertTrue(self.queue.add([self.b], self.start))
        self.assertFalse(self.queue.add([self.b], self.start))
        self.assertEqual(self.queue.packages(), [self.a, self.b])
        self.assertEqual(len(self.events), 1)
        done = self.events[0][1]
        done()
        done()
        self.assertEqual(self.queue.packages(), [self.b])
        self.assertEqual(self.events[1][0], self.b)
        self.events[1][1]()
        self.assertFalse(self.queue.jobs)

    def test_reopen_authorizes_immediately_but_runs_later(self):
        self.queue.add([self.a], self.start)
        old = self.queue.session
        self.queue.add([self.b], self.start)
        self.assertEqual(self.spawn.call_count, 1)
        self.queue.detach()
        c = SimpleNamespace(pkg_hash="apt:c")
        self.queue.add([c], self.start)
        self.assertEqual(self.spawn.call_count, 2)
        self.assertEqual(len(self.events), 1)
        self.assertIsNot(self.queue.session, old)
        self.events[0][1]()
        self.assertFalse(old.closed)
        self.assertEqual(self.events[-1][0], self.b)
        self.events[1][1]()
        self.assertTrue(old.closed)
        self.assertEqual(self.events[-1][0], c)
        self.events[2][1]()
        self.queue.add([self.a], self.start)
        self.assertEqual(self.spawn.call_count, 3)
        self.events[3][1]()

    def test_flatpak_never_starts_worker(self):
        self.queue.add([self.b], self.start)
        self.events[0][1]()
        self.spawn.assert_not_called()

    def test_two_system_actions_share_worker(self):
        self.queue.add([self.a], self.start)
        self.queue.add([SimpleNamespace(pkg_hash="apt:c")], self.start)
        self.events[0][1]()
        self.spawn.return_value.stdin.close.assert_not_called()
        self.events[1][1]()
        self.spawn.assert_called_once()
        self.spawn.return_value.stdin.close.assert_called_once()

    def test_start_error_advances_queue(self):
        def fail(job, done):
            raise RuntimeError("failed")

        self.queue.add([self.a], self.start)
        self.queue.add([self.b], fail)
        self.events[0][1]()
        self.assertEqual(len(self.errors), 1)
        self.assertFalse(self.queue.jobs)

    def test_mixed_changes(self):
        task = SimpleNamespace(to_install=[SimpleNamespace(get_name=lambda: "app")],
                               to_remove=[SimpleNamespace(get_name=lambda: "old")])
        self.assertEqual(changes_for(task), [("to_install", "app"), ("to_remove", "old")])

    @patch("debfile.subprocess.run")
    def test_local_download(self, run):
        for uri, expected in [("", False), ("'file:/media/a.deb'", False),
                              ("'https://example.org/a.deb'", True)]:
            run.side_effect = [SimpleNamespace(returncode=0, stdout="Inst local (1)\nInst dep [1] (2)\nRemv old [1]"),
                               SimpleNamespace(returncode=0, stdout=uri)]
            changes, remote = debfile.plan_action("/tmp/local.deb", "local")
            self.assertEqual(changes, [("to_install", "local"), ("to_update", "dep"), ("to_remove", "old")])
            self.assertEqual(remote, expected)

    def test_bidirectional_mapping(self):
        def unique(pairs):
            self.assertEqual(len(pairs), len(dict(pairs)))
            return dict(pairs)

        data = json.loads((LIB / "apt_flatpak_match_data.info").read_text(), object_pairs_hook=unique)
        pairs = data["apt_flatpak_matches"]
        self.assertEqual(len(pairs), len(set(pairs.values())))
        self.assertEqual(pairs["brave-browser"], "com.brave.Browser")
        self.assertEqual(pairs["avidemux"], "org.avidemux.Avidemux")
        self.assertEqual(pairs["planify"], "io.github.alainm23.planify")
