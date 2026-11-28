"""Verifica la coordinación declarada del PR con PyYAML, sin ejecutar Actions."""
from graphlib import TopologicalSorter
from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
CONTROLS = {
    'build_test', 'sonar_analysis', 'sonar_gate', 'ghas_sast', 'ghas_sca',
    'supply_chain', 'integration', 'performance', 'dast', 'e2e',
}
COMMENT_PERMISSIONS = {'actions': 'read', 'pull-requests': 'write'}


def workflow(filename):
    return yaml.load((ROOT / '.github/workflows' / filename).read_text(encoding='utf-8'),
                     Loader=yaml.BaseLoader)


def dependencies(job):
    needs = job.get('needs', [])
    return set(needs if isinstance(needs, list) else [needs])


class TestPrWorkflow(unittest.TestCase):
    def setUp(self):
        self.jobs = workflow('workflow-pr-analysis.yml')['jobs']
        self.publisher = workflow('workflow-pr-job-comment.yml')

    def test_plan_precedes_controls_and_graph_has_no_cycles(self):
        graph = {name: dependencies(job) for name, job in self.jobs.items()}
        self.assertTrue(set.union(*graph.values()) <= set(graph))
        tuple(TopologicalSorter(graph).static_order())
        steps = self.jobs['policy']['steps']
        select = next(i for i, step in enumerate(steps) if step.get('id') == 'policy')
        self.assertEqual(steps[select + 1]['with']['mode'], 'plan')
        self.assertIn("github.event_name == 'pull_request'", steps[select + 1]['if'])
        self.assertEqual(steps[select + 1]['continue-on-error'], 'true')
        for control in CONTROLS:
            self.assertIn('policy', graph[control])

    def test_publishers_only_wait_for_their_control_and_close_waits_for_all(self):
        self.assertEqual(dependencies(self.jobs['pr-gate']), CONTROLS | {'policy'})
        status = self.jobs['status']
        self.assertEqual(status['if'], 'always()')
        self.assertEqual(dependencies(status),
                         CONTROLS | {'policy', 'pr-gate'} | {f'comment_{name}' for name in CONTROLS})
        for step in status['steps'][1:]:
            self.assertEqual(step['if'], 'always()')
            self.assertEqual(step['continue-on-error'], 'true')
        for control in CONTROLS:
            with self.subTest(control=control):
                runner = self.jobs[control]
                comment = self.jobs[f'comment_{control}']
                self.assertEqual(dependencies(comment), {control})
                self.assertEqual(comment['with']['job_name'], runner['name'])
                self.assertEqual(comment['with']['result'], '${{ toJSON(needs.' + control + ') }}')
                self.assertIn(f"needs.{control}.result != 'skipped'", comment['if'])
                self.assertIn("github.event_name == 'pull_request'", comment['if'])
                self.assertEqual(comment['permissions'], COMMENT_PERMISSIONS)
                self.assertNotIn('pull-requests', runner.get('permissions', {}))

    def test_reusable_comment_workflow_has_no_checkout_and_exports_verified_evidence(self):
        self.assertEqual(self.publisher['permissions'], COMMENT_PERMISSIONS)
        job = self.publisher['jobs']['publish']
        self.assertEqual(job['if'], "github.event_name == 'pull_request'")
        self.assertEqual(len(job['steps']), 1)
        self.assertEqual(job['steps'][0]['with']['mode'], 'comment-job')
        self.assertEqual(job['steps'][0]['continue-on-error'], 'true')
        for key in ('job_id', 'attempt'):
            self.assertEqual(job['outputs'][key], '${{ steps.comment.outputs.' + key + ' }}')
            self.assertEqual(self.publisher['on']['workflow_call']['outputs'][key]['value'],
                             '${{ jobs.publish.outputs.' + key + ' }}')


if __name__ == '__main__':
    unittest.main()
