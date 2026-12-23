import os
import sys
import tempfile
import unittest
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))

# Keep the test run independent of any user config file on the machine.
_cfg = Path(tempfile.gettempdir()) / "camelot_mashup_test_config.json"
try:
    _cfg.unlink()
except FileNotFoundError:
    pass
os.environ["CAMELOT_MASHUP_CONFIG"] = str(_cfg)

loader = unittest.TestLoader()
suite = loader.discover(str(here / "tests"))
runner = unittest.TextTestRunner(verbosity=2)
result = runner.run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
