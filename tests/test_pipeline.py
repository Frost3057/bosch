"""Small integration checks using fabricated OpenStack records."""
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import schemas

from agents.parser.agent import parse, classify
from agents.anomaly.agent import detect
from eval.score import score
from graph import build_graph
from store.evidence import get_raw_lines


class PipelineTests(unittest.TestCase):
    def test_parse_detect_and_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            failed = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
            (root / 'anomaly_labels.txt').write_text(failed + '\n')
            def record(minute, instance, msg):
                return f'nova-api.log.1 2017-05-16 00:{minute:02d}:00.000 123 INFO nova.api [req-bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb] [instance: {instance}] {msg}\n'
            normal = ''.join(record(i, f'{i+1:08x}-0000-0000-0000-000000000000', 'spawn complete') for i in range(12))
            (root / 'openstack_normal1.log').write_text(normal)
            (root / 'openstack_normal2.log').write_text(
                record(0, 'cccccccc-cccc-cccc-cccc-cccccccccccc', 'spawn complete')
                + record(1, 'cccccccc-cccc-cccc-cccc-cccccccccccc',
                         '"GET /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers HTTP/1.1" status: 200 time: 0.25'))
            (root / 'openstack_abnormal.log').write_text(record(0, failed, 'fatal exception timeout') + 'traceback detail\n')
            events, templates, instances = parse(root)
            self.assertEqual(len(events), 15)
            self.assertEqual(events.http_path.dropna().tolist(), ['/v2/<ID>/servers'])
            self.assertTrue(events.iloc[-1].is_failed_instance)
            self.assertEqual(events.iloc[-1].service, 'nova-api')
            self.assertIn('traceback detail', get_raw_lines(str(root), [15])[15])
            windows, anomalies = detect(events, instances)
            self.assertEqual(len(windows), 15)
            self.assertTrue((anomalies.detector == 'new_template').any())
            self.assertTrue(all(len(lines) > 0 for lines in anomalies.evidence_line_nos))
            out = root / 'processed'
            out.mkdir()
            state = build_graph().invoke({'dataset': 'OpenStack', 'input_dir': str(root), 'out_dir': str(out), 'log': []})
            self.assertEqual(len(pd.read_parquet(state['events_path'])), 15)
            self.assertTrue(Path(state['anomalies_path']).exists())
            result = score(anomalies, {failed})
            self.assertIn('recall', result)


    def test_baseline_is_not_changed_by_held_out_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'anomaly_labels.txt').write_text('')
            def record(message):
                return f'nova-api.log 2017-05-16 00:00:00.000 123 INFO nova.api [-] {message}\n'
            (root / 'openstack_normal1.log').write_text(record('normal baseline stable message'))
            (root / 'openstack_normal2.log').write_text(record('new previously unseen message'))
            (root / 'openstack_abnormal.log').write_text(record('new previously unseen message'))
            events, templates, _ = parse(root)
            ids = events.set_index('source').template_id
            self.assertNotEqual(ids['normal1'], ids['normal2'])
            self.assertNotEqual(ids['normal2'], ids['abnormal'])
            baseline_template = templates.set_index('template_id').loc[ids['normal1'], 'template']
            (root / 'openstack_abnormal.log').write_text(record('completely different held out data'))
            again, templates_again, _ = parse(root)
            self.assertEqual(again.set_index('source').loc['normal2', 'template_id'], ids['normal2'])
            self.assertEqual(templates_again.set_index('template_id').loc[ids['normal1'], 'template'], baseline_template)

    def test_lifecycle_inflections(self):
        self.assertEqual(classify('INFO', 'Creating image')[1], 'create')
        self.assertEqual(classify('INFO', 'Deletion complete')[1], 'delete')


    def test_window_detectors_and_evidence(self):
        rows = []
        base = pd.Timestamp('2017-01-01')
        for service in ('volume', 'latency'):
            for minute in range(13):
                count = 10 if service == 'volume' and minute >= 11 else 1
                for _ in range(count):
                    rows.append(dict(line_no=len(rows) + 1, source='normal2', service=service,
                        ts=base + pd.Timedelta(minutes=minute), tag='info', http_status=200,
                        resp_time=0.2 if service == 'latency' and minute >= 11 else 0.1,
                        template_id=1, instance_id=None))
        baseline = dict(rows[0], line_no=1000, source='normal1')
        windows, anomalies = detect(pd.DataFrame([baseline] + rows), schemas.empty_frame('instances'))
        self.assertEqual(set(anomalies.detector), {'zscore', 'latency'})
        self.assertTrue(all(len(x) > 0 for x in anomalies.evidence_line_nos))
        self.assertEqual(len(windows[windows.source.eq('normal2')]), 26)


    def test_scorecard_distinguishes_sessions_and_windows(self):
        anomalies = pd.DataFrame([
            {'scope': 'instance', 'source': 'abnormal', 'instance_id': 'failed'},
            {'scope': 'instance', 'source': 'normal2', 'instance_id': 'normal'},
            {'scope': 'window', 'source': 'normal2', 'instance_id': None},
        ])
        sessions = pd.DataFrame([{'source': 'abnormal', 'instance_id': 'failed'},
                                 {'source': 'normal2', 'instance_id': 'normal'},
                                 {'source': 'normal2', 'instance_id': 'other'}])
        result = score(anomalies, {'failed', 'missing'}, sessions)
        self.assertEqual(result['recall'], .5)
        self.assertEqual(result['normal2_instance_alert_rate'], .5)
        self.assertEqual(result['normal2_window_alerts'], 1)
        self.assertEqual(result['labeled_instances_without_session'], ['missing'])

    def test_missing_inputs_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError): parse(folder)

if __name__ == '__main__':
    unittest.main()
