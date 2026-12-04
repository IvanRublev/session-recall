"""Setup, step 1: the order in which the search walks the candidates and how SESSION_RECALL_PYTHON overrides it (design section 8, Python)."""

import unittest

from python_search import PythonSearchCase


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


if __name__ == "__main__":
    unittest.main()
