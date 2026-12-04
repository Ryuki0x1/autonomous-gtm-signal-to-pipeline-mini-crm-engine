# Flagship scope and implementation checklist

## Audience and outcome

This portfolio demo is for a small B2B GTM team that wants to identify accounts with relevant developer or product activity and prepare a reviewable outreach brief. The operator is a sales or partnerships researcher. Initial examples use fictional developer-tools companies and fictional public signals; they are examples, not real lead recommendations.

An account is keyed by a normalized domain. A signal has a source, a source event ID, a signal type, and bounded untrusted text. Exact redeliveries must be idempotent; reuse of a source event ID for different content is a conflict, not a silent overwrite. Multiple distinct events can belong to one account.

## Review policy

Every outreach brief requires a human decision before it is marked approved. Rejected briefs remain rejected until an operator explicitly requests revision; no messages are sent by this project. A score may prioritize review but must not grant approval. Scores, when implemented, need visible criteria, evidence, and a version; they are a heuristic, not a business outcome prediction.

## Delivery checklist

- [x] Define a target user, example account and signal shape, and a human approval policy.
- [x] Define local event-key deduplication, conflict behavior, validation, and bounded dead-letter reasons.
- [x] Implement and test the first local signal-ingestion and persistence slice.
- [x] Implement and export isolated n8n ingestion with a retryable error branch. Verify fictional requests end to end in local n8n, including duplicate delivery, conflicting payloads, invalid input, bridge downtime and replay after approval.
- [x] Implement and test fictional MCP account research, explicit scoring criteria, and durable graph state. The published toolkit was discovered separately through stdio.
- [x] Generate a three-touch brief and test graph interruption, restart, approval, rejection, retry, and competing decisions. The review stores a decision and has no sending step.
- [x] Evaluate Deep Agents for this workflow and record the architecture decision below.
- [x] Build a loopback mini CRM with a filterable signal queue, scores, evidence, briefs and decisions stored in LangGraph. Hosted deployment remains open.
- [x] Record local intake and CRM decision outcomes, response codes and durations. Verify execution IDs from n8n and surface pipeline stages in the CRM.
- [x] Verify and package the full fictional path with demo setup, limitations, CI, and the existing AI-agent prompt. The [demo guide](DEMO.md) covers the same two accounts used in the n8n smoke and Chrome preview checks.
- [x] Publish the standalone [GitHub repository](https://github.com/Ryuki0x1/gtm-signal-deep-agent) and verify the [first Actions run](https://github.com/Ryuki0x1/gtm-signal-deep-agent/actions/runs/47406680037). Videos remain deferred.

The original PRD proposed n8n, LangGraph, Deep Agents, MCP, Cloudflare D1, React, and LangSmith. These are candidate integrations, not claims about what is currently implemented. No cloud service or model is required for the current slice.

## Mini CRM and activity scope

Start `python intake_server.py` and open `http://127.0.0.1:8788/`. Send `fixtures/signal.json` through the isolated n8n workflow and refresh the queue. The CRM uses the intake database and checkpoint database together. A mismatch blocks access to that review and prevents a decision. Approval and rejection preserve the draft and require an explicit action. The demo sends no messages.

The queue shows up to 100 fictional signals. The activity view displays the latest 50 events and counts intake responses within the last 1,000 stored events. SQLite stores fixed outcomes, timestamps, HTTP codes, request durations, optional checkpoint identifiers and numeric n8n execution IDs. It omits request and response bodies. Activity writes are best effort. A transport error before a request reaches the bridge appears in the n8n webhook response. CLI decisions change the queue and only decisions submitted through the CRM API appear in activity. Entries count responses, so an event stored before a graph failure may appear as unavailable followed by duplicate on replay.

## Architecture decision

The demo keeps its explicit LangGraph workflow. Research uses one bounded MCP lookup. Scoring and drafting follow the same rules on every run. LangGraph supplies the SQLite checkpoint, stable thread ID, and human `interrupt()` / `Command(resume=...)` path. Deep Agents adds model-driven planning, filesystem context, and delegation. A future version with multi-source research or model-written drafts could use those features with separately scoped tool permissions. This evaluation compared capabilities and did not run a Deep Agents model or subagent. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [Deep Agents overview](https://docs.langchain.com/oss/python/deepagents/overview)
