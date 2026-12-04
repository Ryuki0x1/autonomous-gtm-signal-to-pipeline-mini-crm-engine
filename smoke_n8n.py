"""Verify or preview the full fictional workflow in a temporary local n8n instance."""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent
WORKFLOW_ID = 'FlagshipIntake01'
N8N_PORT = 5679
BROKER_PORT = 5680
BRIDGE_PORT = 8788


def request(port, path, payload=None, *, content_type='application/json'):
    connection = HTTPConnection('127.0.0.1', port, timeout=65)
    try:
        if payload is None:
            connection.request('GET', path)
        else:
            body = json.dumps(payload) if content_type == 'application/json' else urlencode(payload)
            connection.request('POST', path, body, {'Content-Type': content_type})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def wait_ready(process, port, path, expected_status):
    deadline = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < deadline:
        try:
            if request(port, path)[0] == expected_status:
                return
        except (ConnectionError, TimeoutError, ValueError):
            pass
        time.sleep(0.4)
    raise RuntimeError(f'Local server failed to start on port {port}')


def stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=10)


def wait_for_webhook(process, path, payload):
    deadline = time.monotonic() + 45
    while process.poll() is None and time.monotonic() < deadline:
        status, result = request(N8N_PORT, path, payload)
        if status != 404:
            return status, result
        time.sleep(1)
    raise RuntimeError('n8n did not register the local webhook')


def deliver(path, signal):
    status, result = request(N8N_PORT, path, signal)
    assert (status, result.get('status'), result.get('review')) == (201, 'ingested', 'awaiting_review'), (status, result)
    return result['thread']


def verify_review(thread, score, decision):
    url = f'/api/reviews/{thread}'
    status, review = request(BRIDGE_PORT, url)
    assert status == 200 and review['stage'] == 'awaiting_review' and review['score']['total'] == score, review
    notes = 'Fictional review'
    status, final = request(BRIDGE_PORT, url, {'decision': decision, 'notes': notes})
    expected_stage = {'approve': 'approved', 'reject': 'rejected'}[decision]
    assert status == 200 and final['stage'] == expected_stage and final['draft'] == review['draft'], final
    assert final['notes'] == notes
    return final


def verify_pipeline(path, juniper, cedar, db_args):
    status, result = request(N8N_PORT, path, juniper, content_type='application/x-www-form-urlencoded')
    assert (status, result.get('status')) == (400, 'rejected'), (status, result)
    juniper_thread = deliver(path, juniper)
    cedar_thread = deliver(path, cedar)
    assert cedar_thread != juniper_thread
    status, duplicate = request(N8N_PORT, path, juniper)
    assert (status, duplicate.get('status'), duplicate.get('thread')) == (200, 'duplicate', juniper_thread), (status, duplicate)
    for payload, expected in (({**juniper, 'text': 'Changed fictional text'}, (409, 'conflict')),
                              ({**juniper, 'text': 42}, (400, 'rejected'))):
        status, result = request(N8N_PORT, path, payload)
        assert (status, result.get('status')) == expected, (status, result)

    approved = verify_review(juniper_thread, 100, 'approve')
    rejected = verify_review(cedar_thread, 20, 'reject')
    status, conflict = request(BRIDGE_PORT, f'/api/reviews/{juniper_thread}', {'decision': 'reject'})
    assert (status, conflict.get('status')) == (409, 'conflict'), conflict
    for fixture, thread, packet in ((juniper, juniper_thread, approved), (cedar, cedar_thread, rejected)):
        cli = json.loads(subprocess.check_output([
            sys.executable, str(ROOT / 'workflow.py'), *db_args, 'status', '--thread', thread,
        ], timeout=30))
        assert cli['state']['decision'] == packet['decision'] and cli['state']['notes'] == packet['notes'], cli
        status, replay = request(N8N_PORT, path, fixture)
        assert (status, replay.get('thread'), replay.get('review')) == (200, thread, 'complete'), (status, replay)
        assert request(BRIDGE_PORT, f'/api/reviews/{thread}') == (200, packet)

    status, overview = request(BRIDGE_PORT, '/api/dashboard')
    stages = {signal['thread']: signal['stage'] for signal in overview['signals']}
    assert status == 200 and stages == {juniper_thread: 'approved', cedar_thread: 'rejected'}, overview
    assert overview['intake_counts'] == {'ingested': 2, 'duplicate': 3, 'conflict': 1, 'rejected': 2}, overview
    intake_events = [event for event in overview['activity'] if event['action'] == 'intake']
    assert all(event['elapsed_ms'] >= 0 for event in overview['activity']), overview
    assert all(isinstance(event['n8n_execution'], str) and event['n8n_execution'].isdecimal() for event in intake_events), overview
    logged_decisions = {(event['thread'], event['outcome']) for event in overview['activity'] if event['action'] == 'decision'}
    assert {(juniper_thread, 'approved'), (cedar_thread, 'rejected')} <= logged_decisions, overview
    return overview


def run(n8n_script, preview=False):
    for port in (N8N_PORT, BROKER_PORT, BRIDGE_PORT):
        with socket.socket() as listener:
            if os.name != 'nt':
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', port))
            listener.listen(1)
    juniper, cedar = (json.loads((ROOT / 'fixtures' / name).read_text(encoding='utf-8'))
                     for name in ('signal.json', 'cedar-signal.json'))
    workflow = json.loads((ROOT / 'fixtures/n8n-intake.json').read_text(encoding='utf-8'))
    workflow['id'] = WORKFLOW_ID
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        export = folder / 'intake.json'
        export.write_text(json.dumps(workflow), encoding='utf-8')
        isolated_prefixes = ('N8N_', 'DB_', 'QUEUE_', 'EXECUTIONS_', 'EXTERNAL_HOOK_', 'DOTENV_CONFIG_')
        isolated_keys = {'WEBHOOK_URL', 'NO_PROXY', 'NODE_OPTIONS', 'NODE_PATH', 'NODE_CONFIG_DIR'}
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in isolated_keys and not key.upper().startswith(isolated_prefixes)}
        env.update(N8N_USER_FOLDER=temp, DB_TYPE='sqlite', N8N_LISTEN_ADDRESS='127.0.0.1',
                   NO_PROXY='127.0.0.1,localhost',
                   N8N_HOST='localhost', N8N_PORT=str(N8N_PORT), N8N_WEBHOOK_URL=f'http://127.0.0.1:{N8N_PORT}/',
                   N8N_DIAGNOSTICS_ENABLED='false', N8N_VERSION_NOTIFICATIONS_ENABLED='false',
                   N8N_TEMPLATES_ENABLED='false', N8N_PAYLOAD_SIZE_MAX='1', N8N_LOG_LEVEL='warn',
                   N8N_RUNNERS_MODE='external', N8N_RUNNERS_BROKER_PORT=str(BROKER_PORT),
                   N8N_RUNNERS_BROKER_LISTEN_ADDRESS='127.0.0.1', N8N_RUNNERS_AUTH_TOKEN=os.urandom(32).hex(),
                   N8N_COMMUNITY_PACKAGES_ENABLED='false', N8N_UNVERIFIED_PACKAGES_ENABLED='false',
                   N8N_SSRF_PROTECTION_ENABLED='true', N8N_SSRF_ALLOWED_IP_RANGES='127.0.0.1/32')
        command = ['node', str(n8n_script)]
        subprocess.run([*command, 'import:workflow', f'--input={export}'], cwd=folder, env=env, check=True, timeout=120)
        db_args = ['--db', str(folder / 'signals.db'), '--checkpoints', str(folder / 'reviews.db')]
        n8n = subprocess.Popen([*command, 'start'], cwd=folder, env=env)
        try:
            wait_ready(n8n, N8N_PORT, '/healthz/readiness', 200)
            subprocess.run([*command, 'publish:workflow', f'--id={WORKFLOW_ID}'], cwd=folder, env=env, check=True, timeout=120)
            path = '/webhook/signal-to-pipeline-fictional'
            status, body = wait_for_webhook(n8n, path, juniper)
            assert (status, body) == (503, {'status': 'unavailable', 'retryable': True}), (status, body)
            bridge = subprocess.Popen([sys.executable, str(ROOT / 'intake_server.py'), *db_args])
            try:
                wait_ready(bridge, BRIDGE_PORT, '/healthz', 200)
                if preview:
                    deliver(path, juniper)
                    deliver(path, cedar)
                    input(f'Open http://127.0.0.1:{BRIDGE_PORT}/ to review both signals. Press Enter to stop the demo.\n')
                else:
                    overview = verify_pipeline(path, juniper, cedar, db_args)
            finally:
                stop(bridge)
            if not preview:
                bridge = subprocess.Popen([sys.executable, str(ROOT / 'intake_server.py'), *db_args])
                try:
                    wait_ready(bridge, BRIDGE_PORT, '/healthz', 200)
                    assert request(BRIDGE_PORT, '/api/dashboard') == (200, overview)
                finally:
                    stop(bridge)
        finally:
            stop(n8n)
        if not preview:
            print('n8n smoke passed: intake, both CRM decisions, replay, activity and restart persistence.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('n8n_script', type=Path, help='Path to node_modules/n8n/bin/n8n')
    parser.add_argument('--preview', action='store_true', help='Open a temporary demo with two briefs awaiting review')
    args = parser.parse_args()
    try:
        run(args.n8n_script.resolve(strict=True), args.preview)
    except KeyboardInterrupt:
        parser.exit(130)
