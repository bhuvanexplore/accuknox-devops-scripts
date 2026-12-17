import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from log_analyzer import analyze, text_report

ROOT = Path(__file__).resolve().parents[1]


class LogAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = (ROOT / "samples/access.log").read_text().splitlines()

    def test_sample_totals(self):
        result = analyze(self.fixture)
        self.assertEqual(result["total_lines"], 14)
        self.assertEqual(result["valid_requests"], 13)
        self.assertEqual(result["malformed_lines"], 1)
        self.assertEqual(result["not_found_404"], 3)
        self.assertEqual(result["client_errors_4xx"], 5)
        self.assertEqual(result["server_errors_5xx"], 2)
        self.assertEqual(result["server_error_rate_percent"], 15.38)

    def test_query_grouping(self):
        result = analyze(self.fixture)
        self.assertEqual(result["top_endpoints"][0], {"value": "/api/items", "requests": 4})

    def test_client_ranking_and_ipv6(self):
        result = analyze(self.fixture)
        self.assertEqual(result["unique_clients"], 4)
        self.assertEqual(result["top_clients"][0], {"value": "192.0.2.10", "requests": 5})
        self.assertIn({"value": "2001:db8::1", "requests": 2}, result["top_clients"])

    def test_missing_request_is_counted(self):
        result = analyze(self.fixture)
        self.assertEqual(result["requests_without_endpoint"], 1)
        self.assertEqual(result["status_codes"]["400"], 1)

    def test_common_log_format(self):
        result = analyze(['192.0.2.1 - - [17/Dec/2026:10:00:00 +0000] "GET / HTTP/1.0" 200 0'])
        self.assertEqual(result["valid_requests"], 1)
        self.assertEqual(result["top_endpoints"], [{"value": "/", "requests": 1}])

    def test_empty_and_malformed_input(self):
        empty = analyze([])
        self.assertEqual(empty["server_error_rate_percent"], 0.0)
        self.assertEqual(empty["top_endpoints"], [])
        result = analyze(["garbage", "", '192.0.2.1 - - [now] "GET / HTTP/1.1" 999 12'])
        self.assertEqual(result["malformed_lines"], 3)
        self.assertEqual(result["valid_requests"], 0)

    def test_top_limit_and_deterministic_ties(self):
        result = analyze(self.fixture, limit=2)
        self.assertEqual(len(result["top_clients"]), 2)
        self.assertEqual(result["top_clients"][1]["value"], "198.51.100.20")
        self.assertIn("404 errors:", text_report(result))

    def test_gzip_json_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "access.log.gz"
            with gzip.open(path, "wt", encoding="utf-8") as file:
                file.write("\n".join(self.fixture))
            run = subprocess.run(
                [sys.executable, str(ROOT / "log_analyzer.py"), str(path), "--format", "json"],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["valid_requests"], 13)

    def test_missing_file_and_invalid_top(self):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run(
                [sys.executable, str(ROOT / "log_analyzer.py"), str(Path(directory) / "absent.log")],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 1)
            self.assertIn("ERROR:", run.stderr)
        run = subprocess.run(
            [sys.executable, str(ROOT / "log_analyzer.py"), str(ROOT / "samples/access.log"), "--top", "0"],
            capture_output=True, text=True,
        )
        self.assertEqual(run.returncode, 2)


if __name__ == "__main__":
    unittest.main()
