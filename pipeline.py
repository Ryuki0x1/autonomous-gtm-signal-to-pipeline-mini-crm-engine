"""Fictional-first signal intake and durable human-review state."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SIGNAL_TYPES = {'github_release', 'funding_round', 'hiring_spike'}
DOMAIN_LABEL = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')


class InputError(ValueError):
    pass


class EventConflict(InputError):
    pass


def normalize_domain(value: object) -> str:
    if not isinstance(value, str) or len(value) > 253 or not value or value != value.strip():
        raise InputError('domain must be a hostname without whitespace')
    # Do not accept URLs, paths, ports, IP literals, wildcards or credentials.
    try:
        domain = value.encode('idna').decode('ascii').lower()
    except UnicodeError as exc:
        raise InputError('domain is not a valid hostname') from exc
    labels = domain.split('.')
    if len(domain) > 253 or len(labels) < 2 or any(not DOMAIN_LABEL.fullmatch(label) for label in labels) or labels[-1].isdigit():
        raise InputError('domain must be a hostname, not a URL or IP address')
    return domain


def validate_signal(payload: object) -> dict:
    if not isinstance(payload, dict) or set(payload) != {'source', 'event_id', 'domain', 'signal_type', 'text'}:
        raise InputError('signal requires source, event_id, domain, signal_type and text')
    out = dict(payload)
    for name, limit in (('source', 80), ('event_id', 160), ('text', 2000)):
        value = out[name]
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise InputError(f'{name} must be a nonempty string up to {limit} characters')
        try:
            value.encode('utf-8')
        except UnicodeError as exc:
            raise InputError(f'{name} must be valid UTF-8 text') from exc
        out[name] = value.strip()
    if not isinstance(out['signal_type'], str) or out['signal_type'] not in SIGNAL_TYPES:
        raise InputError('unsupported signal type')
    out['domain'] = normalize_domain(out['domain'])
    return out


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript('''
      CREATE TABLE IF NOT EXISTS accounts (
        domain TEXT PRIMARY KEY, stage TEXT NOT NULL DEFAULT 'INGESTED',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS signals (
        source TEXT NOT NULL, event_id TEXT NOT NULL, domain TEXT NOT NULL REFERENCES accounts(domain),
        signal_type TEXT NOT NULL, text TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(source, event_id)
      );
      CREATE TABLE IF NOT EXISTS dead_letters (
        id INTEGER PRIMARY KEY, reason TEXT NOT NULL, created_at TEXT NOT NULL
      );
    ''')
    return db


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def load_signal(path: Path) -> object:
    try:
        with path.open('rb') as source:
            data = source.read(8193)
        if len(data) > 8192:
            raise InputError('signal file exceeds 8192 bytes')
        return json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InputError('signal file must contain valid UTF-8 JSON') from exc


def record_rejection(db: sqlite3.Connection, reason: str) -> None:
    with db:
        db.execute('INSERT INTO dead_letters(reason,created_at) VALUES(?,?)', (reason[:240], now()))


def ingest(db: sqlite3.Connection, payload: object, *, fictional_only: bool = False) -> dict:
    if db.in_transaction:
        raise InputError('ingest requires a connection without an active transaction')
    try:
        event = validate_signal(payload)
        if fictional_only and not event['domain'].endswith('.example'):
            raise InputError('offline intake requires a fictional .example domain')
    except (InputError, TypeError) as exc:
        record_rejection(db, str(exc))
        raise InputError(str(exc)) from exc
    fingerprint = hashlib.sha256(json.dumps(event, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    timestamp = now()
    with db:
        # BEGIN IMMEDIATE serializes competing deliveries for the same event key.
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT fingerprint FROM signals WHERE source=? AND event_id=?', (event['source'], event['event_id'])).fetchone()
        if existing:
            if existing['fingerprint'] != fingerprint:
                raise EventConflict('event key already exists with different content')
            return {'status': 'duplicate', 'domain': event['domain']}
        db.execute('INSERT INTO accounts(domain,created_at,updated_at) VALUES(?,?,?) ON CONFLICT(domain) DO UPDATE SET updated_at=excluded.updated_at', (event['domain'], timestamp, timestamp))
        db.execute('INSERT INTO signals(source,event_id,domain,signal_type,text,fingerprint,created_at) VALUES(?,?,?,?,?,?,?)', (event['source'], event['event_id'], event['domain'], event['signal_type'], event['text'], fingerprint, timestamp))
    return {'status': 'ingested', 'domain': event['domain']}


def main() -> None:
    parser = argparse.ArgumentParser(description='Local signal intake; no outreach is sent.')
    parser.add_argument('--db', default='pipeline.sqlite3')
    sub = parser.add_subparsers(dest='command', required=True)
    incoming = sub.add_parser('ingest', help='Ingest one JSON object from a file')
    incoming.add_argument('path', type=Path)
    sub.add_parser('list', help='List account stages and signal counts')
    args = parser.parse_args()
    db = connect(args.db)
    try:
        if args.command == 'ingest':
            try:
                try:
                    payload = load_signal(args.path)
                except InputError as exc:
                    record_rejection(db, str(exc))
                    raise
                print(json.dumps(ingest(db, payload)))
            except (InputError, OSError, json.JSONDecodeError) as exc:
                parser.exit(2, f'Input rejected: {exc}\n')
        else:
            rows = db.execute('SELECT a.domain,a.stage,COUNT(s.event_id) AS signals FROM accounts a LEFT JOIN signals s ON s.domain=a.domain GROUP BY a.domain ORDER BY a.domain').fetchall()
            print(json.dumps([dict(row) for row in rows], indent=2))
    finally:
        db.close()


if __name__ == '__main__':
    main()
