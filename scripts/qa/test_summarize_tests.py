import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


spec = importlib.util.spec_from_file_location('summarize_tests', Path(__file__).with_name('summarize-tests.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class TestSummaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.evidence = self.root / 'retail-pr-tests.json'

    def write(self, file, contents):
        path = self.root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding='utf-8')

    def report(self, category):
        text = module.summarize(self.root, category, self.evidence)
        return text, json.loads(self.evidence.read_text(encoding='utf-8'))

    def test_junit_separates_databases_and_shortens_failure_messages(self):
        self.write('target/integration-reports/TEST-VentaCobroCorteZIntegrationTest.xml', '''
          <testsuite>
            <testcase classname="VentaCobroCorteZIntegrationTest" name="ventasDelTurnoComputanEnCorteZ" time="0.012"/>
            <testcase classname="VentaCobroCorteZIntegrationTest" name="reintentoNoDuplicaElCobro"/>
          </testsuite>''')
        self.write('target/postgres-reports/TEST-PosDependenciasIntegrationTest.xml', '''
          <testsuite>
            <testcase classname="PosDependenciasIntegrationTest" name="calculoHttpRespetaDesgloseDeIgv">
              <failure message="expected: &lt;200&gt; but was: &lt;500&gt;">private stack trace</failure>
            </testcase>
            <testcase classname="PosDependenciasIntegrationTest" name="consultaPedidoConPerfilPersistidoYTokenDeServicio">
              <error message="Connection refused with password=do-not-publish"/>
            </testcase>
            <testcase classname="PosDependenciasIntegrationTest" name="sinAutenticacionNoConsultaDependencias"><skipped/></testcase>
          </testsuite>''')
        text, evidence = self.report('integration')
        self.assertIn('fallidas: 1; errores: 1; omitidas: 1', text)
        self.assertIn('0.012 s', text)
        groups = evidence['groups']
        self.assertEqual(groups['H2']['counts']['passed'], 2)
        self.assertEqual(groups['PostgreSQL']['counts'], dict(executed=2, passed=0, failed=1, errors=1, skipped=1))
        self.assertEqual(groups['PostgreSQL']['failures'][0]['reason'], 'Se esperaba 200 y se obtuvo 500.')
        self.assertNotIn('do-not-publish', json.dumps(evidence))
        self.assertNotIn('private stack trace', text)

    def test_vitest_and_lcov_keep_real_suite_and_case_counts(self):
        self.write('reports/vitest.xml', '''
          <testsuites><testsuite name="POS">
            <testcase classname="src/pages/PosPage.test.tsx" name="busca por nombre &amp; código"/>
            <testcase classname="src/pages/PosPage.test.tsx" name="no muestra más resultados"><skipped/></testcase>
          </testsuite></testsuites>''')
        self.write('coverage/lcov.info', 'LF:4\nLH:3\nLF:6\nLH:5\n')
        _, evidence = self.report('unit')
        self.assertEqual(evidence['coverage'], 80.0)
        self.assertEqual(evidence['groups']['Unitarias']['suites'][0]['cases'], 2)
        self.assertEqual(evidence['groups']['Unitarias']['suites'][0]['example'], 'busca por nombre & código')

    def test_jacoco_and_missing_junit_remain_distinct(self):
        self.write('target/site/jacoco/jacoco.xml', '<report><counter type="LINE" missed="1" covered="9"/></report>')
        text, evidence = self.report('unit')
        self.assertEqual(evidence['coverage'], 90.0)
        self.assertEqual(evidence['groups']['Unitarias']['reports'], 0)
        self.assertIn('SIN EVIDENCIA', text)

    def test_invalid_xml_does_not_discard_valid_reports(self):
        self.write('target/integration-reports/TEST-broken.xml', '<testsuite')
        self.write('target/integration-reports/TEST-valid.xml', '<testsuite><testcase name="healthExento"/></testsuite>')
        _, evidence = self.report('integration')
        group = evidence['groups']['H2']
        self.assertEqual(group['invalid'], 1)
        self.assertEqual(group['counts']['passed'], 1)
        self.assertEqual(evidence['groups']['PostgreSQL']['reports'], 0)


if __name__ == '__main__':
    unittest.main()
