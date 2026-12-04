"""Loopback-only bridge from the isolated n8n workflow to LangGraph."""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic

from langgraph.checkpoint.sqlite import SqliteSaver
from langsmith import tracing_context

from crm import EXECUTION_PATTERN, THREAD_PATTERN, dashboard, matches_signal, read_review, record_activity, save_decision, thread_for
from pipeline import EventConflict, InputError, connect, ingest, record_rejection
from workflow import ReviewConflict, config_for, graph_for, review_status, signal_state, store_lock, validate_decision

MAX_BODY = 8192
ASSETS = {'/': ('index.html', 'text/html'), '/crm.css': ('crm.css', 'text/css'),
          '/crm.js': ('crm.js', 'text/javascript')}


def start_or_recover(checkpoints: str, signal: dict) -> dict:
    thread = thread_for(signal['source'], signal['event_id'])
    config = config_for(thread)
    with tracing_context(enabled=False), store_lock(checkpoints), SqliteSaver.from_conn_string(checkpoints) as saver:
        graph = graph_for(saver)
        snapshot = graph.get_state(config)
        if not snapshot.values and not snapshot.next:
            graph.invoke(signal, config)
        elif not matches_signal(snapshot, signal):
            raise RuntimeError('checkpoint state does not match signal')
        elif review_status(snapshot) == 'needs_retry':
            graph.invoke(None, config)
        current = graph.get_state(config)
        return {'thread': thread, 'review': review_status(current)}


class IntakeServer(ThreadingHTTPServer):
    def __init__(self, db_path: str, checkpoints: str, port: int = 8788):
        self.db_path = db_path
        self.checkpoints = checkpoints
        super().__init__(('127.0.0.1', port), IntakeHandler)


class IntakeHandler(BaseHTTPRequestHandler):
    server: IntakeServer

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args):
        # Keep paths, headers and payloads out of bridge logs.
        pass

    def do_GET(self):
        if not self.check_origin():
            return
        try:
            thread = self.review_thread()
            if self.path == '/healthz':
                self.respond(200, {'status': 'ready'})
            elif self.path in ASSETS:
                filename, media_type = ASSETS[self.path]
                data = (Path(__file__).with_name('web') / filename).read_bytes()
                self.send_bytes(200, data, media_type + '; charset=utf-8')
            elif self.path == '/api/dashboard':
                self.respond(200, dashboard(self.server.db_path, self.server.checkpoints))
            elif thread:
                self.respond(200, read_review(self.server.db_path, self.server.checkpoints, thread))
            else:
                self.respond(404, {'status': 'not_found'})
        except LookupError:
            self.respond(404, {'status': 'not_found'})
        except ReviewConflict as exc:
            self.respond(409, {'status': 'conflict', 'reason': str(exc)})
        except (OSError, sqlite3.Error) as exc:
            logging.error('CRM read failed (%s)', type(exc).__name__)
            self.respond(503, {'status': 'unavailable', 'retryable': True})

    def do_POST(self):
        if not self.check_origin():
            return
        thread = self.review_thread()
        if self.path != '/signals' and not thread:
            self.respond(404, {'status': 'not_found'})
            return
        self.activity_thread = thread
        action = 'decision' if thread else 'intake'
        started = monotonic()
        try:
            status, body = self.handle_decision(thread) if thread else self.handle_signal()
        except Exception as exc:
            # Do not expose exceptions that may contain untrusted content.
            logging.error('%s dependency failed (%s)', action, type(exc).__name__)
            status, body = 503, {'status': 'unavailable', 'retryable': True}
        self.log_activity(action, status, body.get('status') or body['stage'], started)
        self.respond(status, body)

    def check_origin(self):
        host = f'127.0.0.1:{self.server.server_port}'
        origins = self.headers.get_all('Origin', [])
        if self.headers.get_all('Host') != [host] or origins not in ([], [f'http://{host}']):
            self.respond(403, {'status': 'forbidden'})
            return False
        return True

    def review_thread(self):
        prefix = '/api/reviews/'
        thread = self.path.removeprefix(prefix)
        return thread if self.path.startswith(prefix) and THREAD_PATTERN.fullmatch(thread) else None

    def log_activity(self, action, status, outcome, started):
        execution = self.headers.get('X-N8n-Execution-Id', '') if action == 'intake' else ''
        try:
            record_activity(self.server.db_path, action, outcome, status, round((monotonic() - started) * 1000),
                            self.activity_thread, execution if EXECUTION_PATTERN.fullmatch(execution) else None)
        except sqlite3.Error as exc:
            # Logging is best effort and cannot undo a committed review.
            logging.error('CRM activity write failed (%s)', type(exc).__name__)

    def handle_decision(self, thread):
        try:
            answer = self.read_json()
            validate_decision(answer)
        except ValueError as exc:
            return 400, {'status': 'invalid_decision', 'reason': str(exc)}
        try:
            result = save_decision(self.server.db_path, self.server.checkpoints, thread, answer)
        except ReviewConflict as exc:
            return 409, {'status': 'conflict', 'reason': str(exc)}
        except LookupError:
            return 404, {'status': 'not_found'}
        return 200, result

    def handle_signal(self):
        with closing(connect(self.server.db_path)) as db:
            try:
                payload = self.read_json()
            except InputError as exc:
                record_rejection(db, str(exc))
                return 400, {'status': 'rejected', 'reason': str(exc)}
            try:
                result = ingest(db, payload, fictional_only=True)
            except EventConflict as exc:
                return 409, {'status': 'conflict', 'reason': str(exc)}
            except InputError as exc:
                return 400, {'status': 'rejected', 'reason': str(exc)}
            signal = signal_state(db, payload['source'].strip(), payload['event_id'].strip())
        self.activity_thread = thread_for(signal['source'], signal['event_id'])
        review = start_or_recover(self.server.checkpoints, signal)
        return (201 if result['status'] == 'ingested' else 200), {**result, **review}

    def read_json(self):
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(lengths) != 1:
            raise InputError('one Content-Length header is required')
        size = lengths[0]
        if not size.isascii() or not size.isdecimal() or len(size) > 5 or not 0 < int(size) <= MAX_BODY:
            raise InputError('signal body must contain 1 to 8192 bytes')
        if self.headers.get_content_type() != 'application/json':
            raise InputError('signal body must be application/json')
        try:
            raw = self.rfile.read(int(size))
        except TimeoutError as exc:
            raise InputError('incomplete signal body') from exc
        if len(raw) != int(size):
            raise InputError('incomplete signal body')
        try:
            return json.loads(raw.decode('utf-8'))
        except (ValueError, RecursionError) as exc:
            raise InputError('signal body must contain valid UTF-8 JSON') from exc

    def respond(self, status: int, body: dict):
        self.send_bytes(status, json.dumps(body).encode(), 'application/json')

    def send_bytes(self, status, data, media_type):
        try:
            self.send_response(status)
            self.send_header('Content-Type', media_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionError, TimeoutError):
            # A sender that disconnected can retry the same event key.
            pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default='pipeline.sqlite3')
    parser.add_argument('--checkpoints', default='checkpoints.sqlite3')
    parser.add_argument('--port', type=int, default=8788)
    args = parser.parse_args()
    with IntakeServer(args.db, args.checkpoints, args.port) as server:
        print(f'Fictional intake listening on http://127.0.0.1:{server.server_port}/signals', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
