import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "sla_clock_audit.py"
DEMO = ROOT / "examples" / "snapshot.json"


def run_file(path, *args):
    return subprocess.run([sys.executable, str(SCRIPT), str(path), *args],
                          capture_output=True, text=True, check=False)


def run_data(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return run_file(path)


class AuditCLI(unittest.TestCase):
    def demo(self):
        return json.loads(DEMO.read_text(encoding="utf-8"))

    def test_demo_results_and_stable_order(self):
        run = run_file(DEMO)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["summary"], {"met": 1, "within_target": 1, "at_limit": 1, "breached": 1})
        rows = result["tickets"]
        self.assertEqual([row["id"] for row in rows], sorted(row["id"] for row in rows))
        self.assertEqual([(x["elapsed_minutes"], x["overdue_minutes"]) for x in rows],
                         [(210, 30), (120, 0), (30, 0), (60, 0)])

    def test_ci_gate_reports_breach(self):
        run = run_file(DEMO, "--fail-on-breach")
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stderr, "")
        self.assertEqual(json.loads(run.stdout)["summary"]["breached"], 1)

    def test_pause_over_break_and_resolve_while_paused(self):
        data = self.demo()
        data["as_of"] = "2027-01-12T17:00Z"
        data["tickets"] = [{"id": "case", "opened": "2027-01-12T11:30Z", "target_minutes": 60,
                            "events": [{"kind": "pause", "at": "2027-01-12T12:15Z"},
                                       {"kind": "resume", "at": "2027-01-12T12:45Z"},
                                       {"kind": "pause", "at": "2027-01-12T13:15Z"},
                                       {"kind": "resolve", "at": "2027-01-12T16:00Z"}]}]
        run = run_data(data)
        self.assertEqual(run.returncode, 0, run.stderr)
        row = json.loads(run.stdout)["tickets"][0]
        self.assertEqual((row["elapsed_minutes"], row["state"]), (45, "resolved"))

    def test_midnight_boundary_and_adjacent_shifts(self):
        data = {"as_of": "2027-01-12T00:30Z", "calendar": {"weekly": {
            "mon": [["22:00", "23:00"], ["23:00", "24:00"]], "tue": [["00:00", "01:00"]]}},
            "tickets": [{"id": "case", "opened": "2027-01-11T22:30Z", "target_minutes": 120}]}
        run = run_data(data)
        self.assertEqual(run.returncode, 0, run.stderr)
        row = json.loads(run.stdout)["tickets"][0]
        self.assertEqual((row["elapsed_minutes"], row["result"]), (120, "at_limit"))

    def test_overlap_is_input_error(self):
        data = self.demo()
        data["calendar"]["weekly"]["tue"] += [["11:00", "13:00"]]
        run = run_data(data)
        self.assertEqual(run.returncode, 2)
        self.assertIn("weekly.tue: overlapping shifts", run.stderr)
        self.assertEqual(run.stdout, "")

    def test_invalid_transition_is_input_error(self):
        data = self.demo()
        data["tickets"][0]["events"][0]["kind"] = "resume"
        run = run_data(data)
        self.assertEqual(run.returncode, 2)
        self.assertIn("invalid 'resume' event while open", run.stderr)

    def test_duplicate_and_out_of_order_are_errors(self):
        duplicate = self.demo()
        duplicate["tickets"].append(duplicate["tickets"][0])
        self.assertIn("duplicate ticket ID", run_data(duplicate).stderr)
        reversed_events = self.demo()
        reversed_events["tickets"][0]["events"][0]["at"] = "2027-01-12T11:30Z"
        self.assertIn("chronologically ordered", run_data(reversed_events).stderr)

    def test_offset_timestamps_rejected(self):
        data = self.demo()
        data["as_of"] = "2027-01-12T12:00+00:00"
        run = run_data(data)
        self.assertEqual(run.returncode, 2)
        self.assertIn("minute-aligned UTC", run.stderr)


if __name__ == "__main__":
    unittest.main()
