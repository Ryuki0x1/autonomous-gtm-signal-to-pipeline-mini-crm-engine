import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from intake_server import IntakeServer
from pipeline import connect

FIXTURE = json.loads(Path(__file__).with_name('fixtures').joinpath('signal.json').read_text(encoding='utf-8'))


class IntakeTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.db = str(Path(folder) / 'pipeline.sqlite3')
        checkpoints = str(Path(folder) / 'checkpoints.sqlite3')
        self.server = self.enterContext(IntakeServer(self.db, checkpoints, 0))
        worker = Thread(target=self.server.serve_forever)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def post(self, payload):
        return self.request('/signals', payload)

    def request(self, path, payload=None, headers=None):
        headers = headers or {}
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        with closing(HTTPConnection('127.0.0.1', self.server.server_port, timeout=45)) as client:
            if payload is None:
                client.request('GET', path, headers=headers)
            else:
                client.request('POST', path, data, {'Content-Type': 'application/json', **headers})
            response = client.getresponse()
            return response.status, json.loads(response.read())

    def test_concurrent_duplicate_and_conflict(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = sorted(workers.map(self.post, [FIXTURE, FIXTURE]))
        self.assertEqual((first[0], first[1]['status']), (200, 'duplicate'))
        self.assertEqual((second[0], second[1]['status']), (201, 'ingested'))
        self.assertEqual(first[1]['thread'], second[1]['thread'])
        self.assertEqual(first[1]['review'], 'awaiting_review')
        self.assertEqual(second[1]['review'], 'awaiting_review')
        status, body = self.post({**FIXTURE, 'text': 'Changed fictional text'})
        self.assertEqual((status, body['status']), (409, 'conflict'))
        with closing(connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM signals').fetchone()[0], 1)

    def test_rejected_requests_only_store_reasons(self):
        for payload in (b'{', b'x' * 8193, b'1' * 5000, {**FIXTURE, 'domain': 'juniper.com'}, {**FIXTURE, 'text': 12}):
            with self.subTest(payload_type=type(payload)):
                status, body = self.post(payload)
                self.assertEqual((status, body['status']), (400, 'rejected'))
        with closing(connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM signals').fetchone()[0], 0)
            reasons = db.execute('SELECT reason FROM dead_letters').fetchall()
            self.assertEqual(len(reasons), 5)
            self.assertNotIn('juniper.com', str([row['reason'] for row in reasons]))

    def test_retry_after_graph_failure_resumes_same_review(self):
        with patch('workflow.use_fictional_toolkit', side_effect=TimeoutError('private detail')):
            with self.assertLogs(level='ERROR') as captured:
                self.assertEqual(self.post(FIXTURE), (503, {'status': 'unavailable', 'retryable': True}))
            self.assertNotIn('private detail', str(captured.output))
        _, failed = self.request('/api/dashboard')
        self.assertEqual(failed['signals'][0]['stage'], 'needs_retry')
        status, body = self.post(FIXTURE)
        self.assertEqual((status, body['status'], body['review']), (200, 'duplicate', 'awaiting_review'))
        self.assertEqual(self.post(FIXTURE), (status, body))
        _, dashboard = self.request('/api/dashboard')
        failures = [event for event in dashboard['activity'] if event['outcome'] == 'unavailable']
        self.assertEqual(failures[0]['thread'], body['thread'])
        self.assertNotIn('private detail', json.dumps(dashboard))

    def test_crm_decisions_require_valid_origin_and_preserve_review(self):
        _, incoming = self.request('/signals', FIXTURE, {'X-N8n-Execution-Id': '123'})
        room = f"/api/reviews/{incoming['thread']}"
        _, pending = self.request(room)
        self.assertEqual(pending['stage'], 'awaiting_review')
        self.assertEqual(self.request(room, {'decision': 'approve'}, {'Origin': 'https://other.example'})[0], 403)
        self.assertEqual(self.request(room, headers={'Host': 'other.example'})[0], 403)
        self.assertEqual(self.request(room, {'decision': 'approve', 'notes': '\ud800'})[0], 400)
        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(workers.map(lambda decision: self.request(room, {'decision': decision}), ['approve', 'reject']))
        self.assertEqual(sorted(status for status, _ in outcomes), [200, 409])
        _, final = self.request(room)
        self.assertIn(final['stage'], ('approved', 'rejected'))
        self.assertEqual(final['draft'], pending['draft'])
        _, dashboard = self.request('/api/dashboard')
        self.assertEqual(dashboard['signals'][0]['stage'], final['stage'])
        self.assertEqual(dashboard['intake_counts'], {'ingested': 1})
        self.assertEqual(dashboard['activity'][-1]['n8n_execution'], '123')
        self.assertEqual(dashboard['activity'][-1]['thread'], incoming['thread'])
        self.assertNotIn('draft', json.dumps(dashboard))

    def test_crm_refuses_checkpoint_from_different_signal_content(self):
        _, incoming = self.post(FIXTURE)
        with closing(connect(self.db)) as db, db:
            db.execute('UPDATE signals SET text = ?', ('Different fictional content',))
        room = f"/api/reviews/{incoming['thread']}"
        self.assertEqual(self.request(room)[0], 409)
        self.assertEqual(self.request(room, {'decision': 'approve'})[0], 409)
        _, dashboard = self.request('/api/dashboard')
        self.assertEqual(dashboard['signals'][0]['stage'], 'state_conflict')
        self.assertIsNone(dashboard['signals'][0]['score'])


if __name__ == '__main__':
    unittest.main()
