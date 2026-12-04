'use strict';

const byId = (id) => document.getElementById(id);
const state = {signals: [], activity: [], intake_counts: {}, selected: null, detailVersion: 0, dashboardVersion: 0};
const labels = {
  github_release: 'GitHub release', funding_round: 'Funding round', hiring_spike: 'Hiring spike',
  awaiting_review: 'Awaiting review', approved: 'Approved', rejected: 'Rejected', needs_retry: 'Needs retry',
  received: 'Received', complete: 'Complete', ingested: 'Ingested', duplicate: 'Duplicate',
  conflict: 'Conflict', unavailable: 'Unavailable', invalid_decision: 'Invalid decision', not_found: 'Not found',
  intake: 'Intake', decision: 'Review decision', state_conflict: 'State conflict',
};
const label = (value) => labels[value] || value;
const feedback = (message) => { byId('feedback').textContent = message; };

function node(tag, value, className) {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  if (className) element.className = className;
  return element;
}

function pill(status) {
  return node('span', label(status), `pill ${status}`);
}

async function getJson(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(body.reason || `Workspace request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return body;
}

function metrics(target, values) {
  byId(target).replaceChildren(...values.map(([title, value]) => {
    const item = node('div', undefined, 'metric');
    item.append(node('dt', title), node('dd', value));
    return item;
  }));
}

function renderQueue() {
  const selectedStage = byId('stage').value;
  const signals = state.signals.filter((signal) => selectedStage === 'all' || signal.stage === selectedStage);
  byId('queue-rows').replaceChildren(...signals.map((signal) => {
    const row = node('tr');
    const account = node('td');
    const button = node('button', signal.domain, 'account');
    button.dataset.thread = signal.thread;
    button.addEventListener('click', () => openReview(signal, true));
    if (state.selected === signal.thread) button.setAttribute('aria-current', 'true');
    button.setAttribute('aria-label', `${signal.domain}, ${label(signal.signal_type)}, ${signal.source} ${signal.event_id}`);
    account.append(button, node('small', `${label(signal.signal_type)} · ${signal.event_id}`));
    const stage = node('td');
    stage.append(pill(signal.stage));
    row.append(account, stage, node('td', signal.score ?? '—', 'score-cell'));
    return row;
  }));
  const empty = byId('empty-queue');
  empty.hidden = signals.length > 0;
  empty.textContent = state.signals.length ? 'No signals in this stage.' : 'No signals yet. Send a fictional signal through n8n, then refresh.';
}

function renderActivity() {
  const counts = state.intake_counts;
  metrics('activity-metrics', [
    ['Ingested', counts.ingested || 0], ['Duplicate', counts.duplicate || 0],
    ['Rejected or conflicted', (counts.rejected || 0) + (counts.conflict || 0)], ['Unavailable', counts.unavailable || 0],
  ]);
  byId('empty-activity').hidden = state.activity.length > 0;
  byId('activity-rows').replaceChildren(...state.activity.map((entry) => {
    const row = node('tr');
    const outcome = node('td');
    outcome.append(pill(entry.outcome));
    row.append(node('td', entry.occurred_at.slice(0, 19).replace('T', ' ')), node('td', label(entry.action)), outcome,
      node('td', entry.http_status), node('td', `${entry.elapsed_ms} ms`), node('td', entry.n8n_execution ?? '—'));
    return row;
  }));
}

async function refresh() {
  const version = ++state.dashboardVersion;
  const dashboard = await getJson('/api/dashboard');
  if (version !== state.dashboardVersion) return false;
  Object.assign(state, dashboard);
  const count = (status) => state.signals.filter((signal) => signal.stage === status).length;
  metrics('pipeline-metrics', [['Signals', state.signals.length], ['Awaiting review', count('awaiting_review')],
    ['Approved', count('approved')], ['Needs retry', count('needs_retry')]]);
  renderQueue();
  renderActivity();
  return true;
}

function showReview(review) {
  byId('review-message').hidden = true;
  byId('review-content').hidden = false;
  const status = byId('review-stage');
  status.className = `pill ${review.stage}`;
  status.textContent = label(review.stage);
  byId('scoring').hidden = !review.score;
  if (review.score) {
    byId('review-score').textContent = `${review.score.total} / ${review.score.maximum}`;
    byId('factors').replaceChildren(...review.score.factors.map((factor) => {
      const item = node('div', undefined, 'factor');
      const criterion = node('dt', factor.criterion);
      criterion.append(node('small', label(factor.basis)));
      item.append(criterion, node('dd', `+${factor.points}`));
      return item;
    }));
  }
  byId('draft').textContent = review.draft || 'No draft yet. Replay the same signal through n8n to retry.';
  const evidence = review.evidence || {};
  const research = evidence.account_research || {};
  const pairs = [['Source', review.source], ['Event', review.event_id], ['Signal', evidence.signal_text],
    ['Homepage', research.url], ['Description', research.description], ['Links', research.social_links?.join('\n')],
    ['Scoring rubric', review.score?.rubric]];
  byId('evidence').replaceChildren(...pairs.filter(([, value]) => value).flatMap(([title, value]) => [node('dt', title), node('dd', value)]));
  byId('decision').hidden = review.stage !== 'awaiting_review';
  byId('saved-decision').hidden = !review.decision;
  byId('saved-notes').textContent = review.notes || 'No review notes.';
}

async function openReview(signal, focus = false) {
  if (state.selected !== signal.thread) byId('notes').value = '';
  state.selected = signal.thread;
  const version = ++state.detailVersion;
  for (const button of document.querySelectorAll('.account')) {
    if (button.dataset.thread === signal.thread) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  byId('review-title').textContent = signal.domain;
  byId('review-meta').textContent = label(signal.signal_type);
  byId('review-meta').hidden = false;
  const status = byId('review-stage');
  status.hidden = false;
  status.className = `pill ${signal.stage}`;
  status.textContent = label(signal.stage);
  byId('review-content').hidden = true;
  const message = byId('review-message');
  message.hidden = false;
  message.textContent = signal.stage === 'received' ? 'Send this signal through n8n to prepare a review.' : 'Loading review…';
  if (focus) byId('review-title').focus();
  if (signal.stage === 'received') return;
  try {
    const review = await getJson(`/api/reviews/${signal.thread}`);
    if (version === state.detailVersion) showReview(review);
  } catch (error) {
    if (version === state.detailVersion) message.textContent = error.message;
  }
}

function switchView(activity) {
  byId('pipeline-view').hidden = activity;
  byId('activity-view').hidden = !activity;
  byId('view-title').textContent = activity ? 'Intake activity' : 'Signal pipeline';
  byId('view-description').textContent = activity ? 'Delivery and decision outcomes recorded by the local bridge.' : 'Review evidence and decide which outreach briefs to keep.';
  byId(activity ? 'activity-tab' : 'pipeline-tab').setAttribute('aria-current', 'page');
  byId(activity ? 'pipeline-tab' : 'activity-tab').removeAttribute('aria-current');
}

byId('pipeline-tab').addEventListener('click', () => switchView(false));
byId('activity-tab').addEventListener('click', () => switchView(true));
byId('stage').addEventListener('change', renderQueue);
byId('refresh').addEventListener('click', async () => {
  const button = byId('refresh');
  button.disabled = true;
  try {
    if (!await refresh()) return;
    const signal = state.signals.find(({thread}) => thread === state.selected);
    if (signal) await openReview(signal);
    feedback('Workspace refreshed.');
  } catch (error) {
    feedback(error.message);
  } finally {
    button.disabled = false;
  }
});

byId('decision').addEventListener('submit', async (event) => {
  event.preventDefault();
  const decision = event.submitter?.value;
  if (!decision || !state.selected) return;
  const thread = state.selected;
  const buttons = byId('decision').querySelectorAll('button');
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const result = await getJson(`/api/reviews/${thread}`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({decision, notes: byId('notes').value}),
    });
    if (state.selected === thread) {
      state.detailVersion++;
      showReview(result);
      byId('review-title').focus();
    }
    feedback(result.stage === 'approved' ? 'Brief approved.' : 'Brief rejected.');
    await refresh();
  } catch (error) {
    if (error.status === 409 && state.selected === thread) {
      const signal = state.signals.find((item) => item.thread === thread);
      if (signal) await openReview(signal, true);
    }
    feedback(error.message);
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
});

refresh().catch((error) => feedback(error.message));
