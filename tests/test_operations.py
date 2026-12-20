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
        self.c = SimpleNamespace(pkg_hash="apt:c")

    def start(self, job, done):
        self.events.append((job.current, done))

    def test_independent_queues_and_late_callback(self):
        for first, second in [(self.a, self.b), (self.b, self.a)]:
            self.events.clear()
            self.assertTrue(self.queue.add([first], self.start))
            self.assertTrue(self.queue.add([second], self.start))
            self.assertTrue(self.queue.add([self.c], self.start))
            self.assertFalse(self.queue.add([second], self.start))
            self.assertEqual(self.queue.packages(), [first, second, self.c])
            self.assertEqual([info for info, _ in self.events], [first, second])
            apt_index = 0 if first is self.a else 1
            done = self.events[apt_index][1]
            done()
            done()
            self.assertEqual(self.events[2][0], self.c)
            self.events[1 - apt_index][1]()
            self.events[2][1]()
            self.assertFalse(self.queue.jobs)

    def test_waiting_operation_prepares_before_it_starts(self):
        self.queue.add([self.a], self.start)
        ready_callbacks = []
        self.queue.add([self.c], self.start,
                       prepare=lambda job, ready, done: ready_callbacks.append(ready))
        self.assertEqual(len(ready_callbacks), 1)
        self.assertEqual(len(self.events), 1)
        ready_callbacks[0]()
        self.assertEqual(len(self.events), 1)
        self.events[0][1]()
        self.assertEqual(self.events[1][0], self.c)
        self.events[1][1]()

    def execute(self, job, done):
        replies = [] if job.session.ready else [b'{"ready":true}']
        self.spawn.return_value.stdout.readline.side_effect = replies + [b'{"done":true}']
        job.session.run("install", [job.current.pkg_hash])
        self.start(job, done)

    def test_reopen_authorizes_only_when_new_job_executes(self):
        self.queue.add([self.a], self.execute)
        old = self.queue.session
        self.queue.add([self.c], self.start)
        self.assertEqual(self.spawn.call_count, 1)
        self.queue.detach()
        c = SimpleNamespace(pkg_hash="apt:new")
        self.queue.add([c], self.execute)
        self.assertEqual(self.spawn.call_count, 1)
        self.assertEqual(len(self.events), 1)
        self.assertIsNot(self.queue.session, old)
        self.events[0][1]()
        self.assertFalse(old.closed)
        self.assertEqual(self.events[-1][0], self.c)
        self.events[1][1]()
        self.assertTrue(old.closed)
        self.assertEqual(self.spawn.call_count, 2)
        self.assertEqual(self.events[-1][0], c)
        self.events[2][1]()
        self.queue.add([self.a], self.execute)
        self.assertEqual(self.spawn.call_count, 3)
        self.events[3][1]()

    def test_flatpak_never_starts_worker(self):
        self.queue.add([self.b], self.start)
        self.events[0][1]()
        self.spawn.assert_not_called()

    def test_two_system_actions_share_worker(self):
        self.queue.add([self.a], self.execute)
        self.queue.add([SimpleNamespace(pkg_hash="apt:c")], self.execute)
        self.events[0][1]()
        self.spawn.return_value.stdin.close.assert_not_called()
        self.events[1][1]()
        self.spawn.assert_called_once()
        self.spawn.return_value.stdin.close.assert_called_once()

    def test_start_error_advances_queue(self):
        def fail(job, done):
            raise RuntimeError("failed")

        self.queue.add([self.a], self.start)
        self.queue.add([self.c], fail)
        self.events[0][1]()
        self.assertEqual(len(self.errors), 1)
        self.assertFalse(self.queue.jobs)

    def test_mixed_changes(self):
        task = SimpleNamespace(to_install=[SimpleNamespace(get_name=lambda: "app")],
                               to_remove=[SimpleNamespace(get_name=lambda: "old")])
        self.assertEqual(changes_for(task), [("to_install", "app"), ("to_remove", "old")])

    @patch("pk_transaction.transaction")
    def test_local_preview(self, transaction):
        transaction.return_value = ([("to_install", "local"), ("to_update", "dep")], True)
        self.assertEqual(debfile.plan_action("/tmp/local.deb", "local"), transaction.return_value)
        transaction.assert_called_once_with("deb-install", ["/tmp/local.deb"])
        debfile.plan_action("/tmp/local.deb", "local", remove=True)
        transaction.assert_called_with("deb-remove", ["local"])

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
