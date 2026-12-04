"""Setup, step 1: the search on Windows, with the Store stub, the tool cache and the pythonw twin (design section 8, Python)."""

import shutil
import unittest

from python_search import PythonSearchCase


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
