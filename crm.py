"""Local CRM read model and bounded operational activity."""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing

from langgraph.checkpoint.sqlite import SqliteSaver
from langsmith import tracing_context

from pipeline import connect, now
from workflow import ReviewConflict, config_for, decide_review, graph_for, review_status, signal_state, store_lock

SIGNAL_LIMIT = 100
ACTIVITY_LIMIT = 1000
THREAD_PATTERN = re.compile(r'n8n-[a-f0-9]{64}')
EXECUTION_PATTERN = re.compile(r'[0-9]{1,32}')


def thread_for(source: str, event_id: str) -> str:
    key = json.dumps([source, event_id]).encode()
    return 'n8n-' + hashlib.sha256(key).hexdigest()


def activity_table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crm_activity (
        id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL, action TEXT NOT NULL,
        outcome TEXT NOT NULL, http_status INTEGER NOT NULL, elapsed_ms INTEGER NOT NULL,
        thread TEXT, n8n_execution TEXT
    )''')


def record_activity(db_path, action, outcome, http_status, elapsed_ms, thread=None, n8n_execution=None):
    with closing(connect(db_path)) as db, db:
        activity_table(db)
        db.execute('''INSERT INTO crm_activity
            (occurred_at, action, outcome, http_status, elapsed_ms, thread, n8n_execution)
            VALUES (?, ?, ?, ?, ?, ?, ?)''', (now(), action, outcome, http_status, elapsed_ms, thread, n8n_execution))
        db.execute('DELETE FROM crm_activity WHERE id <= (SELECT MAX(id) - ? FROM crm_activity)', (ACTIVITY_LIMIT,))


def stage(snapshot):
    if not snapshot.values and not snapshot.next:
        return 'received'
    status = review_status(snapshot)
    if status == 'complete':
        return {'approve': 'approved', 'reject': 'rejected'}.get(snapshot.values.get('decision'), 'complete')
    return status


def matches_signal(snapshot, signal):
    return all(snapshot.values.get(key) == value for key, value in signal.items())


def dashboard(db_path, checkpoints):
    with closing(connect(db_path)) as db:
        activity_table(db)
        rows = db.execute('''SELECT domain, source, event_id, signal_type, text AS signal_text, created_at FROM signals
            WHERE domain LIKE '%.example' ORDER BY rowid DESC LIMIT ?''', (SIGNAL_LIMIT,)).fetchall()
        activity = db.execute('SELECT * FROM crm_activity ORDER BY id DESC LIMIT 50').fetchall()
        stats = db.execute('''SELECT outcome, COUNT(*) AS count FROM crm_activity
            WHERE action = 'intake' GROUP BY outcome''').fetchall()
    signals = []
    with tracing_context(enabled=False), SqliteSaver.from_conn_string(checkpoints) as saver:
        graph = graph_for(saver)
        for row in rows:
            signal = dict(row)
            created_at = signal.pop('created_at')
            thread = thread_for(signal['source'], signal['event_id'])
            snapshot = graph.get_state(config_for(thread))
            current_stage = stage(snapshot)
            score = snapshot.values.get('score') or {}
            if current_stage != 'received' and not matches_signal(snapshot, signal):
                current_stage, score = 'state_conflict', {}
            signal.pop('signal_text')
            signals.append({**signal, 'created_at': created_at, 'thread': thread, 'stage': current_stage, 'score': score.get('total')})
    return {'signals': signals, 'activity': [dict(row) for row in activity],
            'intake_counts': {row['outcome']: row['count'] for row in stats}}


def packet(db_path, graph, config):
    snapshot = graph.get_state(config)
    state = snapshot.values
    if not state.get('domain', '').endswith('.example') or not isinstance(state.get('source'), str) or not isinstance(state.get('event_id'), str):
        raise LookupError('review not found')
    if thread_for(state['source'], state['event_id']) != config['configurable']['thread_id']:
        raise LookupError('review not found')
    with closing(connect(db_path)) as db:
        try:
            signal = signal_state(db, state['source'], state['event_id'])
        except ValueError as exc:
            raise LookupError('review not found') from exc
    if not matches_signal(snapshot, signal):
        raise ReviewConflict('Review checkpoint does not match the stored signal.')
    return {'stage': stage(snapshot), **{key: state.get(key) for key in (
        'domain', 'source', 'event_id', 'signal_type', 'evidence', 'score', 'draft', 'decision', 'notes',
    )}}


def read_review(db_path, checkpoints, thread):
    with tracing_context(enabled=False), SqliteSaver.from_conn_string(checkpoints) as saver:
        return packet(db_path, graph_for(saver), config_for(thread))


def save_decision(db_path, checkpoints, thread, answer):
    with tracing_context(enabled=False), store_lock(checkpoints), SqliteSaver.from_conn_string(checkpoints) as saver:
        graph = graph_for(saver)
        config = config_for(thread)
        packet(db_path, graph, config)
        decide_review(graph, config, answer)
        return packet(db_path, graph, config)
