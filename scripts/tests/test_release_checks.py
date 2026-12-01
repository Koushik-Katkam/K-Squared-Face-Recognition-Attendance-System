"""Regression coverage for NEW-64, including check providers and legacy statuses."""
import unittest

from scripts.verify_release_checks import verify


class ReleaseChecksTest(unittest.TestCase):
    def test_required_context_must_have_success_from_its_configured_app(self):
        def run(id_, app, status, conclusion):
            return dict(name="review", id=id_, app={"id": app}, status=status, conclusion=conclusion)

        ok = run(1, 42, "completed", "success")
        verify({("review", 42)}, [ok], [])
        for runs in ([], [run(1, 7, "completed", "success")],
                     [ok, run(2, 42, "in_progress", None)],
                     [run(1, 42, "completed", "skipped")]):
            with self.subTest(runs=runs), self.assertRaises(SystemExit):
                verify({("review", 42)}, runs, [dict(context="review", id=8, state="success")])

    def test_latest_status_and_check_must_both_pass_when_names_overlap(self):
        run = dict(name="review", id=1, app={"id": 7}, status="completed", conclusion="success")
        ok = dict(context="review", id=2, state="success")
        verify({("review", None)}, [run], [ok])
        with self.assertRaises(SystemExit):
            verify({("review", None)}, [run], [ok, dict(context="review", id=3, state="failure")])
