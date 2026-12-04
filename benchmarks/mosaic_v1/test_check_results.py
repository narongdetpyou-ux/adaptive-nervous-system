"""The verifier must reject inconsistent saved results with assertions disabled."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from check_results import EXPECTED, RESULT, ROOT


class VerificationTests(unittest.TestCase):
    def test_optimized_verifier_rejects_a_mismatched_decision(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            checker = root / 'check_results.py'
            shutil.copyfile(ROOT / checker.name, checker)
            for name in EXPECTED:
                shutil.copyfile(ROOT / name, root / name)
            shutil.copytree(RESULT, root / 'results')
            command = [sys.executable, '-O', str(checker)]
            verified = subprocess.run(command, capture_output=True, text=True, check=True)
            self.assertIn('360 live mosaics', verified.stdout)

            result = root / 'results' / 'official-size_600_0.03.json'
            decision = json.loads(result.read_text())
            decision['status'] = 'FAIL'
            result.write_text(json.dumps(decision))
            rejected = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertEqual(rejected.stdout, '')
            self.assertIn('reported decision differs', rejected.stderr)
