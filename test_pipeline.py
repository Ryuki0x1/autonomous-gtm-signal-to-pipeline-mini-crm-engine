import json
import tempfile
import unittest
from pathlib import Path

from pipeline import InputError, connect, ingest, load_signal, normalize_domain


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / 'test.sqlite3')
        self.db = connect(self.path)
        self.event = {'source': 'fixture', 'event_id': 'one', 'domain': 'Juniper.Example', 'signal_type': 'github_release', 'text': 'A fictional launch.'}

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_persistence_deduplication_and_conflict(self):
        self.assertEqual(ingest(self.db, self.event), {'status': 'ingested', 'domain': 'juniper.example'})
        self.assertEqual(ingest(self.db, self.event)['status'], 'duplicate')
        changed = {**self.event, 'text': 'Different content'}
        with self.assertRaises(InputError):
            ingest(self.db, changed)
        self.db.close()
        self.db = connect(self.path)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM signals').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT stage FROM accounts').fetchone()[0], 'INGESTED')

    def test_separate_events_share_account(self):
        ingest(self.db, self.event)
        ingest(self.db, {**self.event, 'event_id': 'two', 'signal_type': 'hiring_spike'})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM accounts').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM signals').fetchone()[0], 2)

    def test_invalid_inputs_record_reason_without_raw_payload(self):
        for payload in ({**self.event, 'text': 42}, {**self.event, 'signal_type': []}, {'secret': 'not-to-store'}, None):
            with self.assertRaises(InputError):
                ingest(self.db, payload)
        reasons = [r[0] for r in self.db.execute('SELECT reason FROM dead_letters')]
        self.assertEqual(len(reasons), 4)
        self.assertNotIn('not-to-store', json.dumps(reasons))

    def test_domain_boundaries(self):
        self.assertEqual(normalize_domain('Example.COM'), 'example.com')
        for domain in ('https://example.com', 'example.com:443', 'a@example.com', '127.0.0.1', 'example.com.', ' example.com', '-bad.example', 'a/b.example'):
            with self.subTest(domain=domain), self.assertRaises(InputError):
                normalize_domain(domain)

    def test_invalid_unicode_does_not_crash_or_store_raw(self):
        with self.assertRaises(InputError):
            ingest(self.db, {**self.event, 'text': '\ud800'})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM dead_letters').fetchone()[0], 1)

    def test_existing_transaction_is_not_rolled_back(self):
        self.db.execute("INSERT INTO dead_letters(reason, created_at) VALUES('pending', 'now')")
        with self.assertRaises(InputError):
            ingest(self.db, self.event)
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM dead_letters WHERE reason='pending'").fetchone()[0], 1)
        self.db.rollback()

    def test_domain_length_after_idna_conversion(self):
        long_idna = '.'.join(['é' * 57] * 4 + ['com'])
        with self.assertRaises(InputError):
            normalize_domain(long_idna)

    def test_bad_and_oversized_files_are_rejected(self):
        path = Path(self.tmp.name) / 'input.json'
        for content in (b'\xff', b'{', b'x' * 8193):
            path.write_bytes(content)
            with self.subTest(length=len(content)), self.assertRaises(InputError):
                load_signal(path)


if __name__ == '__main__':
    unittest.main()
