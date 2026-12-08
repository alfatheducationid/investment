import unittest
from engine.smoke import run
class StageIntegration(unittest.TestCase):
    def test_stages(self):
        for stage in ("universe","collect-market","collect-financial","collect-news","screen","analyze"):
            with self.subTest(stage=stage):
                self.assertIsInstance(run(stage),dict)
