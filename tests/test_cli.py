import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli


class TestCLI(unittest.TestCase):
    def test_version(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["version"])
        self.assertEqual(rc, 0)
        self.assertIn("1.0.0", buf.getvalue())

    def test_no_args(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([])
        self.assertEqual(rc, 1)
        self.assertIn("Commands:", buf.getvalue())

    def test_unknown_command(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["nope"])
        self.assertEqual(rc, 2)
        self.assertIn("Unknown command", buf.getvalue())

    def test_help_lists_commands(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--help"])
        self.assertEqual(rc, 0)
        for c in ("analyze", "score", "zero-export", "generate-markers", "separate", "restore", "gui"):
            self.assertIn(c, buf.getvalue())

    def test_analyze_help_delegates(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["analyze", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("--write-sidecars", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
