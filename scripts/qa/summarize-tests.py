"""Summarize actual JUnit and coverage files without converting failures to success."""
from html import escape
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET


SOURCES = {
    'unit': {'Unitarias': ('target/surefire-reports/*.xml', 'reports/vitest.xml')},
    'integration': {'H2': ('target/integration-reports/*.xml',),
                    'PostgreSQL': ('target/postgres-reports/*.xml',)},
}


def diagnosis(element):
    """Extrae motivos conocidos sin publicar valores de aserciones ni trazas completas."""
    message = element.get('message', '')
    numeric = re.search(r'expected:\s*<([1-5]\d\d)>\s*but was:\s*<([1-5]\d\d)>', message, re.I)
    if numeric:
        return f'Se esperaba {numeric[1]} y se obtuvo {numeric[2]}.'
    for pattern, description in (
        (r'timed?\s*out|timeout', 'El caso excedió el tiempo de espera.'),
        (r'connection refused', 'La conexión fue rechazada.'),
        (r'failed to load applicationcontext', 'Spring no pudo iniciar el contexto de prueba.'),
        (r'expected|assert', 'La aserción del caso no se cumplió.'),
    ):
        if re.search(pattern, message, re.I):
            return description
    return 'El XML registra un error del caso.' if element.tag == 'error' else 'El XML registra un fallo de aserción.'


def suite_cases(element, name=None):
    if element.tag == 'testsuite':
        name = element.get('name') or name
    if element.tag == 'testcase':
        yield name, element
    elif element.tag in ('testsuite', 'testsuites'):
        for child in element:
            yield from suite_cases(child, name)


def read_cases(root, patterns):
    sources = sorted({p for pattern in patterns for p in root.glob(pattern)})
    reports, invalid, suites, details, failures = 0, 0, {}, [], []
    counts = Counter({key: 0 for key in ('passed', 'failed', 'errors', 'skipped')})
    for path in sources:
        try:
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError('report outside workspace')
            tree = ET.parse(path).getroot()
            if tree.tag not in ('testsuites', 'testsuite'):
                raise ValueError('not JUnit')
        except (ET.ParseError, OSError, ValueError):
            invalid += 1
            continue
        reports += 1
        details.append(f'<details><summary>{escape(str(path.relative_to(root)))}</summary>\n<pre>')
        for suite_name, case in suite_cases(tree):
            failure = case.find('error')
            status = 'errors'
            if failure is None:
                failure = case.find('failure')
                status = 'failed'
            if failure is None:
                status = 'skipped' if case.find('skipped') is not None else 'passed'
            suite = case.get('classname') or suite_name or path.stem
            name = case.get('name', '(sin nombre)')
            counts[status] += 1
            entry = suites.setdefault(suite, {'name': suite[:180], 'cases': 0, 'example': None, 'problems': 0})
            entry['cases'] += 1
            if status == 'passed' and entry['example'] is None:
                entry['example'] = name[:180]
            if failure is not None:
                entry['problems'] += 1
                if len(failures) < 3:
                    failures.append({'suite': suite[:180], 'case': name[:180], 'reason': diagnosis(failure)})
            duration = case.get('time')
            elapsed = f' · {duration} s' if duration else ''
            details.append(escape(f'  [{status}] {suite} · {name}{elapsed}'))
        details.append('</pre></details>')
    counts['executed'] = counts['passed'] + counts['failed'] + counts['errors']
    examples = sorted(suites.values(), key=lambda entry: (-entry['problems'], -entry['cases'], entry['name']))
    return dict(reports=reports, invalid=invalid, counts=dict(counts), suites=examples[:4], failures=failures), details


def line_coverage(root):
    jacoco = root / 'target/site/jacoco/jacoco.xml'
    lcov = root / 'coverage/lcov.info'
    try:
        if jacoco.is_file() and jacoco.resolve().is_relative_to(root):
            counter = next((c for c in ET.parse(jacoco).getroot().findall('counter') if c.get('type') == 'LINE'), None)
            if counter is not None:
                covered, missed = int(counter.get('covered')), int(counter.get('missed'))
                return 100 * covered / (covered + missed) if covered + missed else None
        if lcov.is_file() and lcov.resolve().is_relative_to(root):
            values = lcov.read_text(encoding='utf-8').splitlines()
            found = sum(int(v[3:]) for v in values if v.startswith('LF:'))
            hit = sum(int(v[3:]) for v in values if v.startswith('LH:'))
            return 100 * hit / found if found else None
    except (ET.ParseError, OSError, ValueError, TypeError):
        return None


def summarize(root, category, evidence_file=None):
    root = root.resolve()
    groups, counts, details, reports = {}, Counter(), [], 0
    for label, patterns in SOURCES[category].items():
        evidence, rows = read_cases(root, patterns)
        groups[label] = evidence
        counts.update(evidence['counts'])
        reports += evidence['reports']
        details.extend(rows)
    lines = [f'### Pruebas — {category}', '',
             f"Reportes: {reports}; ejecutadas: {counts['executed']}; aprobadas: {counts['passed']}; fallidas: {counts['failed']}; errores: {counts['errors']}; omitidas: {counts['skipped']}."]
    if not reports:
        lines.append('SIN EVIDENCIA: la ausencia de reportes no equivale a aprobación.')
        print('::warning::No se generaron reportes JUnit; revisar el paso de ejecución.')
    if any(group['invalid'] for group in groups.values()):
        lines.append('Algunos XML no pudieron leerse. Las cifras solo incluyen reportes válidos.')
    if category == 'integration':
        lines.append('BD: H2 y PostgreSQL efímero. G5/G6/G7: dobles HTTP locales; no valida servicios externos reales.')
    coverage = line_coverage(root) if category == 'unit' else None
    if category == 'unit':
        lines.append(f'Cobertura real de líneas: {coverage:.2f}%.' if coverage is not None else 'Cobertura: SIN EVIDENCIA.')
    if evidence_file:
        evidence_file.write_text(json.dumps({'groups': groups, 'coverage': coverage}), encoding='utf-8')
    return '\n'.join(lines + [''] + details) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--category', choices=['unit', 'integration'], required=True)
    parser.add_argument('--evidence-file', type=Path)
    args = parser.parse_args()
    result = summarize(Path.cwd(), args.category, args.evidence_file)
    print(result)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
            summary.write(result)
