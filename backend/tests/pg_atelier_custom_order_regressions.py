"""Existing Pricing/Review cases unchanged, on actual schema0020 fixtures."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from pg_atelier_custom_orders import CustomOrderPG, PricingReviewPG, COUNTERS


class PricingCompatibility(PricingReviewPG):
    setUp=CustomOrderPG.setUp


if __name__=='__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PricingCompatibility))
    evidence=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),guards=COUNTERS)
    (Path(__file__).resolve().parents[2]/'.local-tmp/atelier-custom-order/pricing-pg-result.json').write_text(json.dumps(evidence,indent=2))
    sys.exit(not result.wasSuccessful())
