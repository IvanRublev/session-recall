"""Setup, step 1: the search for the freshest Python from 3.9 on (design section 8, Python), driven through scripts/find_python.sh."""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from harness import REPO

FIND = REPO / "scripts" / "find_python.sh"


class PythonSearchCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="session-recall-py-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def folder(self, name, mode=0o755):
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(mode)
        return path

    def fake(self, folder, name, minor="9", body=None):
        """A python 3.<minor> that passes the version probe (3.9 or newer, printing its version) or fails it, and answers `--version`."""
        path = Path(folder) / name
        path.write_text(
            body
            if body is not None
            else (
                "#!/bin/sh\n"
                'case "$*" in *sys.exit*) echo 3.%s; exit %s;; esac\n'
                "echo Python 3.%s.0\n" % (minor, "0" if int(minor) >= 9 else "1", minor)
            )
        )
        path.chmod(0o755)
        return path

    def bash(self, script, path=(), **env):
        """Runs `script` after sourcing the search; returns the CompletedProcess."""
        full = dict(os.environ, SR_PATH=os.pathsep.join(map(str, path)))
        for key in [k for k in full if k.startswith("SESSION_RECALL")]:
            del full[key]
        full.update({k: str(v) for k, v in env.items()})
        script = ". %s\n%s" % (FIND, script)
        return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, env=full, cwd=str(self.root))

    def search(self, path=(), fixed=(), pre="", **env):
        """(chosen interpreter words or None, output) of sr_find_python."""
        out = self.bash(
            "SR_FIXED=(%s)\n%s\nsr_find_python; rc=$?\nsr_print_tried all\n"
            'echo "PY=${SR_PY[*]-}"; exit $rc' % (" ".join(map(str, fixed)), pre),
            path,
            **env,
        )
        chosen = [line[3:] for line in out.stdout.splitlines() if line.startswith("PY=")][0]
        return (chosen or None), out.stdout


class WalkTest(PythonSearchCase):
    def test_a_versioned_name_is_tried_before_python3_and_python_across_all_entries_when_versions_tie(self):
        first, second, third = self.folder("a"), self.folder("b"), self.folder("c")
        self.fake(first, "python")
        self.fake(first, "python3")
        want = self.fake(second, "python3.9")
        self.fake(third, "python3.9", minor="8")
        chosen, _ = self.search([first, second, third])
        self.assertEqual(chosen, str(want))

    def test_the_freshest_version_wins_whatever_its_name_or_entry(self):
        first, second, third = self.folder("a"), self.folder("b"), self.folder("c")
        self.fake(first, "python3")
        self.fake(first, "python3.9")
        self.fake(second, "python3.10", minor="10")
        want = self.fake(third, "python3.14", minor="14")
        self.fake(third, "python", minor="12")
        self.assertEqual(self.search([first, second, third])[0], str(want))
        self.assertEqual(
            self.search([first, second])[0], str(second / "python3.10")
        )  # 3.10 is newer than 3.9, not older

    def test_python3_wins_when_it_is_the_freshest(self):
        first, second = self.folder("a"), self.folder("b")
        self.fake(first, "python3.12", minor="12")
        want = self.fake(second, "python3", minor="13")
        self.assertEqual(self.search([first, second])[0], str(want))

    def test_every_passing_candidate_is_kept_freshest_first_and_one_install_is_listed_once(self):
        first, second = self.folder("a"), self.folder("b")
        self.fake(first, "python3.9")
        self.fake(second, "python3.13", minor="13")
        (second / "python3").symlink_to(second / "python3.13")
        out = self.bash(
            'SR_FIXED=()\nsr_find_python\nfor c in "${SR_CANDS[@]}"; do echo "${c%%$\'\\x1f\'*}"; done', [first, second]
        )
        self.assertEqual(out.stdout.split(), ["3.13", "3.9"])

    def test_python3_comes_before_python(self):
        first, second = self.folder("a"), self.folder("b")
        self.fake(first, "python")
        want = self.fake(second, "python3")
        self.assertEqual(self.search([first, second])[0], str(want))

    def test_fixed_paths_come_last_and_in_order(self):
        walked, one, two = self.folder("walked"), self.folder("one"), self.folder("two")
        self.fake(walked, "python", minor="8")
        self.fake(one, "python3", minor="8")
        want = self.fake(two, "python3")
        chosen, out = self.search([walked], fixed=[one / "python3", two / "python3"])
        self.assertEqual(chosen, str(want))
        self.assertIn("rejected %s/python3: not Python 3.9 or newer" % one, out)

    def test_empty_and_relative_path_entries_are_skipped(self):
        here = self.folder("cwd")
        self.fake(here, "python3")
        out = self.bash("SR_FIXED=()\nsr_find_python; echo rc=$?", [".", "", "cwd", "./cwd"])
        self.assertIn("rc=1", out.stdout)

    def test_a_rejected_candidate_does_not_end_the_search(self):
        bad, good = self.folder("bad"), self.folder("good")
        self.fake(bad, "python3.9", minor="8")
        want = self.fake(good, "python3.9")
        self.assertEqual(self.search([bad, good])[0], str(want))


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


class OverrideTest(PythonSearchCase):
    def test_override_skips_only_the_location_check(self):
        planted = self.folder("planted", mode=0o777)
        want = self.fake(planted, "mine")
        other = self.folder("other")
        self.fake(other, "python3", minor="14")
        chosen, out = self.search([other], SESSION_RECALL_PYTHON=want)
        self.assertEqual(chosen, str(want))
        self.assertNotIn("ignoring", out)

    def test_wrong_version_override_is_ignored_and_the_search_goes_on(self):
        planted, other = self.folder("planted"), self.folder("other")
        wrong = self.fake(planted, "mine", minor="8")
        want = self.fake(other, "python3")
        chosen, out = self.search([other], SESSION_RECALL_PYTHON=wrong)
        self.assertEqual(chosen, str(want))
        self.assertIn("SESSION_RECALL_PYTHON=%s is not Python 3.9 or newer, ignoring it" % wrong, out)

    def test_dotdot_override_is_ignored(self):
        self.folder("x/sub")
        self.fake(self.folder("x/bin"), "mine")
        value = "%s/x/sub/../bin/mine" % self.root
        chosen, out = self.search([], SESSION_RECALL_PYTHON=value)
        self.assertIsNone(chosen)
        self.assertIn("SESSION_RECALL_PYTHON=%s is not Python 3.9 or newer, ignoring it" % value, out)

    def test_missing_and_empty_overrides(self):
        other = self.folder("other")
        want = self.fake(other, "python3")
        chosen, out = self.search([other], SESSION_RECALL_PYTHON=self.root / "missing")
        self.assertEqual(chosen, str(want))
        self.assertIn("ignoring it", out)
        chosen, out = self.search([other], SESSION_RECALL_PYTHON="")
        self.assertEqual(chosen, str(want))
        self.assertNotIn("ignoring", out)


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


class WindowsTest(PythonSearchCase):
    ACCEPT = [
        "/c/Program Files/Python39/python.exe",
        "/d/Program Files (x86)/Python310/python.exe",
        "/c/Python39/python.exe",
        "/c/Users/bob/AppData/Local/Programs/Python/Python39/python.exe",
        "/c/Users/bob/AppData/Local/Microsoft/WindowsApps/python3.exe",
        "/c/Users/bob/AppData/Local/mise/shims/python.exe",
        "/c/Users/bob/.pyenv/pyenv-win/shims/python.bat",
        "/c/Windows/py.exe",
        "/c/Windows/pyw.exe",
        "/c/x/WindowsApps/PythonSoftwareFoundation/python.exe",
        "/c/x/WINDOWSAPPS/python.exe",
    ]
    REJECT = [
        "/c/Program Files/Python3-evil/python.exe",
        "/c/Program Files/Pythonx/python.exe",
        "/c/Program Files/Python1/python.exe",
        "/c/Python3x/python.exe",
        "/c/Windows/evil/py.exe",
        "/c/Users/bob/Downloads/python.exe",
        "/tmp/python3",
        "/c/hostedtoolcache/windows/Python/3.9.13/x64/python.exe",
    ]
    TOOL_CACHE = ["Python/3.9.13/x64/python.exe", "Python/3.12.7/x64/python.exe", "Python/3.14.0/x64/python.exe"]

    def trusted(self, path, **env):
        return (
            self.bash("SR_SYSTEM=windows sr_trusted '%s' && echo yes || echo no" % path, **env).stdout.strip() == "yes"
        )

    def test_trusted_windows_locations(self):
        for path in self.ACCEPT:
            self.assertTrue(self.trusted(path), path)
        for path in self.REJECT:
            self.assertFalse(self.trusted(path), path)

    def test_every_python_3_in_the_runner_tool_cache_is_trusted(self):
        for path in self.TOOL_CACHE:
            self.assertTrue(self.trusted("/c/cache/" + path, RUNNER_TOOL_CACHE="/c/cache"), path)
        self.assertFalse(self.trusted("/c/cache/Python/2.7.18/x64/python.exe", RUNNER_TOOL_CACHE="/c/cache"))

    def test_system_comes_from_ostype_or_uname(self):
        script = "SR_SYSTEM=\nOSTYPE=%s\nsr_system"
        self.assertEqual(self.bash(script % "msys").stdout.strip(), "windows")
        self.assertEqual(self.bash(script % "cygwin").stdout.strip(), "windows")
        out = self.bash("SR_SYSTEM=\nOSTYPE=linux-gnu\nuname() { echo MINGW64_NT-10.0; }\nsr_system")
        self.assertEqual(out.stdout.strip(), "windows")
        out = self.bash("SR_SYSTEM=\nOSTYPE=linux-gnu\nuname() { echo Linux; }\nsr_system")
        self.assertEqual(out.stdout.strip(), "linux")

    def toolcache(self):
        python = self.folder("cache/Python/3.9.13/x64") / "python.exe"
        self.fake(python.parent, "python.exe")
        return python

    def test_toolcache_path_is_trusted_only_when_runner_tool_cache_is_set(self):
        python = self.toolcache()
        chosen, out = self.search([python.parent], pre="SR_SYSTEM=windows; SR_TTY=1")
        self.assertIsNone(chosen)
        self.assertIn("rejected %s: not in a trusted location" % python, out)
        chosen, _ = self.search(
            [python.parent], pre="SR_SYSTEM=windows; SR_TTY=1", RUNNER_TOOL_CACHE=self.root / "cache"
        )
        self.assertEqual(chosen, str(python))

    def test_each_path_entry_is_tried_with_exe_bat_and_cmd(self):
        out = self.bash('SR_SYSTEM=windows; sr_try() { echo "$1"; return 1; }\nsr_walk python3.9', [self.root])
        self.assertEqual(out.stdout.split(), ["%s/python3.9%s" % (self.root, s) for s in ("", ".exe", ".bat", ".cmd")])

    def test_py_launcher_runs_with_3_in_front(self):
        folder = self.folder("launcher")
        self.fake(
            folder, "py", body='#!/bin/sh\n[ "$1" = -3 ] || exit 1\ncase "$*" in *sys.exit*) echo 3.13; exit 0;; esac\n'
        )
        chosen, _ = self.search([folder], pre="SR_SYSTEM=windows; SR_TTY=1; sr_trusted_win() { return 0; }")
        self.assertEqual(chosen, "%s/py -3" % folder)

    def test_microsoft_store_stub_is_rejected_and_a_real_install_accepted(self):
        apps = self.folder("WindowsApps")
        shim = self.folder("shim")
        timeout = shim / "timeout"
        timeout.write_text('#!/bin/sh\nshift 3\nexec "$@"\n')  # timeout -k 1 2 CMD...
        timeout.chmod(0o755)
        stub = self.fake(
            apps,
            "python3.exe",
            body="#!/bin/sh\necho 'Python was not found; run without arguments to install from the Microsoft Store'\n",
        )
        pre = "SR_SYSTEM=windows; SR_TTY=1"
        chosen, out = self.search([apps, shim], pre=pre)
        self.assertIsNone(chosen)
        self.assertIn("rejected %s: Microsoft Store stub" % stub, out)

        real = self.fake(
            apps,
            "python3.exe",
            body="#!/bin/sh\n"
            'case "$*" in *sys.exit*) echo 3.9; exit 0;; *open*) echo ok > "$3"; exit 0;; esac\necho Python 3.9.13\n',
        )
        chosen, _ = self.search([apps, shim], pre=pre)
        self.assertEqual(chosen, str(real))

        by_version = self.fake(
            apps,
            "python3.exe",
            body='#!/bin/sh\ncase "$*" in *sys.exit*) echo 3.9; exit 0;; *open*) exit 0;; esac\necho Python 3.9.13\n',
        )
        chosen, _ = self.search([apps, shim], pre=pre)
        self.assertEqual(chosen, str(by_version))

    @unittest.skipIf(shutil.which("timeout", path="/usr/bin:/bin"), "this system has a timeout command")
    def test_store_check_needs_a_timeout_command(self):
        apps = self.folder("WindowsApps")
        self.fake(
            apps,
            "python3.exe",
            body='#!/bin/sh\ncase "$*" in *sys.exit*) echo 3.9; exit 0;; esac\necho Python 3.9.13\n',
        )
        chosen, out = self.search([apps], pre="SR_SYSTEM=windows; SR_TTY=1; PATH=/usr/bin:/bin")
        self.assertIsNone(chosen)
        self.assertIn("Microsoft Store stub", out)

    def test_pythonw_replaces_python_when_stdout_is_not_a_terminal(self):
        python = self.toolcache()
        pythonw = self.fake(python.parent, "pythonw.exe")
        chosen, _ = self.search([python.parent], pre="SR_SYSTEM=windows; sr_trusted_win() { return 0; }")
        self.assertEqual(chosen, str(pythonw))
        chosen, _ = self.search([python.parent], pre="SR_SYSTEM=windows; SR_TTY=1; sr_trusted_win() { return 0; }")
        self.assertEqual(chosen, str(python))

    def test_the_twin_must_run_and_be_non_empty(self):
        python = self.toolcache()
        twin = self.fake(python.parent, "pythonw.exe", body="#!/bin/sh\nexit 3\n")
        self.assertEqual(
            self.search([python.parent], pre="SR_SYSTEM=windows; sr_trusted_win() { return 0; }")[0], str(python)
        )
        twin.write_text("")
        self.assertEqual(
            self.search([python.parent], pre="SR_SYSTEM=windows; sr_trusted_win() { return 0; }")[0], str(python)
        )

    def test_twin_inside_windowsapps_is_never_used(self):
        apps = self.folder("WindowsApps")
        out = self.bash("SR_SYSTEM=windows; sr_windowed '%s/python.exe'; echo rc=$?" % apps)
        self.assertIn("rc=1", out.stdout)


if __name__ == "__main__":
    unittest.main()
