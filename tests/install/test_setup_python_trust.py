"""Setup, step 1: which interpreters the search rejects and which locations it trusts (design section 8, Python)."""

import time
import unittest
from pathlib import Path

from python_search import PythonSearchCase


class RejectionTest(PythonSearchCase):
    def rejected(self, entry, name, reason, *path):
        chosen, out = self.search([entry, *path])
        self.assertIsNone(chosen)
        self.assertIn("rejected %s/%s: %s" % (entry, name, reason), out)

    def test_not_executable(self):
        entry = self.folder("x")
        self.fake(entry, "python3").chmod(0o644)
        self.rejected(entry, "python3", "not an executable, non-empty file")

    def test_empty_file(self):
        entry = self.folder("x")
        self.fake(entry, "python3", body="")
        self.rejected(entry, "python3", "not an executable, non-empty file")

    def test_dotdot_component(self):
        self.folder("x/sub")
        real = self.folder("x/bin")
        self.fake(real, "python3")
        entry = "%s/x/sub/../bin" % self.root
        chosen, out = self.search([entry])
        self.assertIsNone(chosen)
        self.assertIn("rejected %s/python3: path has a .. component" % entry, out)

    def test_planted_python3_in_a_group_writable_folder(self):
        entry = self.folder("planted", mode=0o775)
        self.fake(entry, "python3")
        self.rejected(entry, "python3", "not in a trusted location")

    def test_planted_python3_in_an_other_writable_folder_and_a_group_writable_file(self):
        entry = self.folder("planted", mode=0o757)
        self.fake(entry, "python3")
        self.rejected(entry, "python3", "not in a trusted location")
        closed = self.folder("closed")
        self.fake(closed, "python3").chmod(0o775)
        self.rejected(closed, "python3", "not in a trusted location")

    def test_symlink_is_judged_by_its_real_file(self):
        shims, real = self.folder("shims"), self.folder("real", mode=0o777)
        self.fake(real, "python3")
        (shims / "python3").symlink_to(real / "python3")
        self.rejected(shims, "python3", "not in a trusted location")

    def test_other_owner_is_rejected(self):
        entry = self.folder("x")
        self.fake(entry, "python3")
        out = self.bash("[ -O %s/python3 ] && echo mine" % entry)
        self.assertIn("mine", out.stdout)
        out = self.bash("sr_owned_closed /usr/bin/true; echo rc=$?")  # root-owned, so not the user's
        self.assertIn("rc=1", out.stdout)

    def test_owned_and_closed_python_is_trusted(self):
        entry = self.folder("x")
        want = self.fake(entry, "python3")
        self.assertEqual(self.search([entry])[0], str(want))

    def test_probe_runs_with_a_timeout(self):
        entry = self.folder("slow")
        self.fake(entry, "python3", body="#!/bin/sh\nsleep 30\n")
        start = time.time()
        chosen, out = self.search([entry], pre="SR_PROBE_TIMEOUT=1")
        self.assertLess(time.time() - start, 10)
        self.assertIsNone(chosen)
        self.assertIn("rejected %s/python3: not Python 3.9 or newer" % entry, out)

    def test_probe_timeout_defaults_to_10_seconds(self):
        self.assertEqual(self.bash("echo $SR_PROBE_TIMEOUT").stdout.strip(), "10")

    def test_known_prefixes_need_no_ownership(self):
        out = self.bash("""for p in /usr/bin/python3 /usr/local/bin/python3 /opt/homebrew/bin/python3.9 /opt/homebrew/opt/python@3.9/bin/python3; do
          SR_SYSTEM=darwin sr_trusted $p && echo yes $p || echo no $p; done""")
        self.assertEqual(out.stdout.count("yes "), 4)
        self.assertEqual(self.bash("SR_SYSTEM=darwin sr_trusted /usr/binx/python3 || echo no").stdout.strip(), "no")


class LinuxTest(PythonSearchCase):
    def test_linuxbrew_prefix_is_trusted_on_linux_only(self):
        script = "SR_SYSTEM=%s sr_trusted /home/linuxbrew/.linuxbrew/bin/python3 && echo yes || echo no"
        self.assertEqual(self.bash(script % "linux").stdout.strip(), "yes")
        self.assertEqual(self.bash(script % "darwin").stdout.strip(), "no")

    def test_gnu_stat_modes_are_zero_padded_to_three_digits(self):
        entry = self.folder("x")
        out = self.bash('stat() { if [ "$1" = -c ]; then echo 2; else command stat "$@"; fi; }\nsr_mode %s' % entry)
        self.assertEqual(out.stdout.strip(), "002")
        out = self.bash('stat() { if [ "$1" = -c ]; then echo 2755; else command stat "$@"; fi; }\nsr_mode %s' % entry)
        self.assertEqual(out.stdout.strip(), "755")

    def test_gnu_stat_is_tried_first_and_bsd_stat_second(self):
        entry = self.folder("x", mode=0o750)
        out = self.bash(
            'stat() { if [ "$1" = -c ]; then echo gnu >&2; return 1; else command stat "$@"; fi; }\nsr_mode %s' % entry
        )
        self.assertEqual(out.stdout.strip(), "750")
        out = self.bash('stat() { if [ "$1" = -c ]; then echo 7; else echo wrong; fi; }\nsr_mode %s' % entry)
        self.assertEqual(out.stdout.strip(), "007")

    def test_a_mode_with_the_group_bit_writable_closes_the_check(self):
        entry = self.folder("x", mode=0o755)
        self.fake(entry, "python3")
        out = self.bash(
            'stat() { if [ "$1" = -c ]; then echo 2; else command stat "$@"; fi; }\nsr_owned_closed %s/python3; echo rc=$?'
            % entry
        )
        self.assertIn("rc=1", out.stdout)

    def test_symlinks_resolve_through_realpath_then_readlink_then_cd(self):
        real = self.folder("real")
        self.fake(real, "python3")
        link = self.root / "link"
        link.symlink_to(real)
        want = str(Path(real).resolve() / "python3")
        for hide in ("", "realpath() { return 127; }", "realpath() { return 127; }\nreadlink() { return 127; }"):
            out = self.bash("%s\nsr_realpath %s/python3" % (hide, link))
            self.assertEqual(out.stdout.strip(), want, hide)


if __name__ == "__main__":
    unittest.main()
