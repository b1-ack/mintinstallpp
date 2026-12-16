import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "usr/lib/linuxmint/mintinstall"))
import debfile


@unittest.skipUnless(shutil.which("dpkg-deb"), "requires dpkg-deb")
class DebContentsTests(unittest.TestCase):
    def test_separate_archives(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control = root / "pkg/DEBIAN"
            control.mkdir(parents=True)
            (control / "control").write_text(
                "Package: example\nVersion: 1\nArchitecture: all\n"
                "Maintainer: Test <test@example.org>\nDescription: Test\n")
            script = control / "postinst"
            script.write_text("#!/bin/sh\nexit 1\n")
            script.chmod(0o755)
            data = root / "pkg/usr/share/example"
            (data / "empty folder").mkdir(parents=True)
            (data / "postinst").write_text("payload")
            package = root / "test.deb"
            subprocess.run(["dpkg-deb", "--root-owner-group", "-b", root / "pkg", package],
                           check=True, stdout=subprocess.DEVNULL)
            contents = {parts: name for parts, name, _, _ in debfile.list_contents(package)}
            meta = {parts: name for parts, name, _, _ in debfile.list_contents(package, True)}
            self.assertIn(("usr", "share", "example", "empty folder"), contents)
            self.assertIn(("control",), meta)
            self.assertNotIn(("control",), contents)
            copy = Path(debfile.extract_to_directory(package, meta[("postinst",)], root, True))
            self.assertEqual(copy.suffix, ".txt")
            self.assertEqual(copy.read_bytes(), script.read_bytes())
            self.assertEqual(copy.stat().st_mode & 0o777, 0o444)
            member = contents[("usr", "share", "example", "postinst")]
            self.assertEqual(Path(debfile.extract_to_directory(package, member, root)).read_text(), "payload")
