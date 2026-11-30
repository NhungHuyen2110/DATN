"""Offline safety checks; no Docker, database, model, or network access."""
import importlib.util
from decimal import Decimal as D
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('prices',ROOT/'scripts/price_update_dry_run.py')
prices=importlib.util.module_from_spec(spec);spec.loader.exec_module(prices)

class PriceSafety(unittest.TestCase):
    def test_price_formula_ignores_missing_or_wrong_cache(self):
        normal=prices.Workbook(prices.EXCEL);expected=normal.cell('500 sản phẩm','K2')
        for cache in (None,D('1')):
            changed=prices.Workbook(prices.EXCEL)
            changed.cells['500 sản phẩm']['K2']['cache']=cache
            self.assertEqual(changed.cell('500 sản phẩm','K2'),expected)

    def test_excel_round_is_half_away_from_zero(self):
        w=prices.Workbook(prices.EXCEL)
        self.assertEqual(w.formula('Tham số','ROUND(2.5,0)'),D(3))
        self.assertEqual(w.formula('Tham số','ROUND(-2.5,0)'),D(-3))

    def test_unknown_functions_and_python_code_fail_closed(self):
        w=prices.Workbook(prices.EXCEL)
        for expression in ('INDIRECT("B4")','__import__("os").system("anything")'):
            with self.assertRaises((ValueError,KeyError)):
                w.formula('Tham số',expression)

    def test_cycle_is_rejected(self):
        w=prices.Workbook(prices.EXCEL);w.cells['Tham số']['B4']['formula']='B4+1'
        with self.assertRaises(ValueError):w.cell('Tham số','B4')

    def test_apply_and_rollback_stop_before_docker_without_approval(self):
        for mode in ('apply','rollback'):
            result=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/apply_approved_prices.py'),'--mode',mode],capture_output=True,text=True)
            self.assertEqual(result.returncode,2)
            self.assertIn('User approval required; no write performed',result.stderr)

    def test_embedded_programs_compile(self):
        spec=importlib.util.spec_from_file_location('apply_prices',ROOT/'scripts/apply_approved_prices.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        for code in (module.PG,module.GRAPH,module.VECTOR):compile(code,'<remote-program>','exec')

if __name__=='__main__':unittest.main()
