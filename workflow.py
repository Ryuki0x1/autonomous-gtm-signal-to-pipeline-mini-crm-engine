"""Local, checkpointed review workflow over an already-ingested signal.

No network, LLM, outreach, or business-database writes occur in this graph.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from pipeline import connect
from mcp_research import use_fictional_toolkit
from briefing import build_brief, validate_attribution


class ReviewState(TypedDict, total=False):
    domain: str
    source: str
    event_id: str
    signal_type: str
    signal_text: str
    evidence: dict
    account_research: dict
    score: dict
    draft: str
    decision: str
    notes: str


class ReviewConflict(ValueError):
    pass


def prepare(state: ReviewState) -> dict:
    research = asyncio.run(use_fictional_toolkit(state['domain']))
    evidence = research['untrusted_evidence']
    validate_attribution(state['domain'], evidence)
    return {'account_research': evidence}


def draft_brief(state: ReviewState) -> dict:
    evidence = {
        'source': state['source'], 'event_id': state['event_id'],
        'signal_type': state['signal_type'], 'signal_text': state['signal_text'],
        'account_research': state['account_research'], 'fictional': True,
    }
    score, draft = build_brief(state['domain'], state['signal_type'], state['account_research'])
    return {'evidence': evidence, 'score': score, 'draft': draft}


def review(state: ReviewState) -> dict:
    answer = interrupt({
        'domain': state['domain'], 'evidence': state['evidence'], 'draft': state['draft'],
        'score': state.get('score'),
        'instruction': 'Review the evidence and approve or reject this draft.',
    })
    # Validate even if callers bypass the CLI wrapper; fail closed.
    validate_decision(answer)
    return {'decision': answer['decision'], 'notes': answer.get('notes', '')}


def validate_decision(answer: object) -> None:
    if not isinstance(answer, dict) or set(answer) - {'decision', 'notes'} or answer.get('decision') not in ('approve', 'reject'):
        raise ValueError('decision must be approve or reject')
    notes = answer.get('notes', '')
    if not isinstance(notes, str) or len(notes) > 1000:
        raise ValueError('notes must be a string up to 1000 characters')
    try:
        notes.encode('utf-8')
    except UnicodeError as exc:
        raise ValueError('notes must be valid UTF-8') from exc


def graph_for(saver: SqliteSaver):
    builder = StateGraph(ReviewState)
    builder.add_node('prepare', prepare)
    builder.add_node('draft_brief', draft_brief)
    builder.add_node('review', review)
    builder.add_edge(START, 'prepare')
    builder.add_edge('prepare', 'draft_brief')
    builder.add_edge('draft_brief', 'review')
    builder.add_edge('review', END)
    return builder.compile(checkpointer=saver)


def config_for(thread: str) -> dict:
    if not isinstance(thread, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', thread):
        raise ValueError('thread ID must use letters, numbers, hyphens or underscores')
    return {'configurable': {'thread_id': thread}}


def signal_state(db: sqlite3.Connection, source: str, event_id: str) -> ReviewState:
    row = db.execute(
        'SELECT domain,source,event_id,signal_type,text AS signal_text FROM signals WHERE source=? AND event_id=?',
        (source, event_id),
    ).fetchone()
    if row is None:
        raise ValueError('signal not found; ingest it first')
    if not row['domain'].endswith('.example'):
        raise ValueError('offline review requires a fictional .example domain')
    return dict(row)


def review_status(snapshot) -> str:
    if any(task.interrupts for task in snapshot.tasks):
        return 'awaiting_review'
    return 'needs_retry' if snapshot.next else 'complete'


def decide_review(graph, config, answer: dict):
    validate_decision(answer)
    snapshot = graph.get_state(config)
    if snapshot.next != ('review',) or review_status(snapshot) != 'awaiting_review':
        raise ReviewConflict('thread is not awaiting review')
    graph.invoke(Command(resume=answer), config)


@contextmanager
def store_lock(checkpoints: str):
    # A separate SQLite lock file avoids blocking the checkpointer's own writes.
    # All CLI mutations of a checkpoint store must take this lock.
    lock_path = str(Path(checkpoints).resolve()) + '.lock.sqlite3'
    connection = sqlite3.connect(lock_path, timeout=30)
    try:
        connection.execute('BEGIN IMMEDIATE')
        yield
        connection.commit()
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description='Review a local fictional signal; no messages are sent.')
    parser.add_argument('--db', default='pipeline.sqlite3')
    parser.add_argument('--checkpoints', default='checkpoints.sqlite3')
    sub = parser.add_subparsers(dest='command', required=True)
    start = sub.add_parser('start')
    start.add_argument('--thread', required=True)
    start.add_argument('--source', required=True)
    start.add_argument('--event-id', required=True)
    status = sub.add_parser('status')
    status.add_argument('--thread', required=True)
    retry = sub.add_parser('retry', help='Continue a failed or interrupted non-review step')
    retry.add_argument('--thread', required=True)
    resume = sub.add_parser('resume')
    resume.add_argument('--thread', required=True)
    resume.add_argument('--decision', choices=('approve', 'reject'), required=True)
    resume.add_argument('--notes', default='')
    args = parser.parse_args()
    try:
        config = config_for(args.thread)
        # Serialize the snapshot-check + invocation across CLI processes.
        # Disable inherited tracing for the complete offline graph invocation.
        with tracing_context(enabled=False), store_lock(args.checkpoints), SqliteSaver.from_conn_string(args.checkpoints) as saver:
            graph = graph_for(saver)
            snapshot = graph.get_state(config)
            if args.command == 'start':
                if snapshot.values or snapshot.next:
                    raise ValueError('thread already exists; inspect its status instead')
                db = connect(args.db)
                try:
                    state = signal_state(db, args.source, args.event_id)
                finally:
                    db.close()
                graph.invoke(state, config)
            elif args.command == 'resume':
                decide_review(graph, config, {'decision': args.decision, 'notes': args.notes})
            elif args.command == 'retry':
                if not snapshot.next or any(task.interrupts for task in snapshot.tasks):
                    raise ValueError('thread does not have a retryable non-review step')
                graph.invoke(None, config)
            elif not snapshot.values and not snapshot.next:
                raise ValueError('thread not found')
            current = graph.get_state(config)
            interrupts = [i.value for task in current.tasks for i in task.interrupts]
            print(json.dumps({'status': review_status(current), 'state': current.values, 'interrupts': interrupts}, indent=2, ensure_ascii=True))
    except TimeoutError:
        parser.exit(2, 'Cannot continue: the MCP research request timed out.\n')
    except (ValueError, OSError) as exc:
        parser.exit(2, f'Cannot continue: {exc}\n')


if __name__ == '__main__':
    main()
