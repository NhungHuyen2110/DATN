"""Affected browser-module regressions, with every HTTP response intercepted."""
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT)]
OUT=ROOT/'.local-tmp/atelier-business-e2e'
OUT.mkdir(exist_ok=True)


def main():
    from test_atelier_review_ui import ReviewUI
    from test_atelier_rating_ui import RatingUITests
    from test_atelier_custom_order_ui import CustomOrderUI
    from test_atelier_image_ui import ImageUITests
    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c)
        for c in (ReviewUI,RatingUITests,CustomOrderUI,ImageUITests))
    with (OUT/'ui-output.txt').open('w',encoding='utf-8') as stream:
        result=unittest.TextTestRunner(stream=stream,verbosity=2,failfast=True).run(suite)
    report=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        failed_cases=[t.id() for t,_ in result.failures+result.errors],
        evidence_scope='Browser module regression; all URLs intercepted; synthetic responses',
        actual_authenticated_serving=False,provider_calls=0)
    (OUT/'ui-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report));return not result.wasSuccessful()


if __name__=='__main__':sys.exit(main())
