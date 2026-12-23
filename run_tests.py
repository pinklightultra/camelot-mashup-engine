import sys
import unittest
from pathlib import Path

here = Path(__file__).resolve().parent
loader = unittest.TestLoader()
suite = loader.discover(str(here / "tests"))
runner = unittest.TextTestRunner(verbosity=2)
result = runner.run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
