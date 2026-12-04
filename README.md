<div align="center">

![Autonomous GTM Signal-to-Pipeline & Mini-CRM Engine](https://capsule-render.vercel.app/api?type=waving&color=0:126E69,100:6849A0&height=190&section=header&text=Autonomous%20GTM%20Signal-to-Pipeline&fontSize=33&fontColor=ffffff&fontAlignY=33&desc=Mini-CRM%20Engine&descAlignY=55&animation=fadeIn)

**From a buying signal to a brief ready for human review.**

[![Tests](https://github.com/Ryuki0x1/autonomous-gtm-signal-to-pipeline-mini-crm-engine/actions/workflows/tests.yml/badge.svg)](https://github.com/Ryuki0x1/autonomous-gtm-signal-to-pipeline-mini-crm-engine/actions) ![LangGraph](https://img.shields.io/badge/Workflow-LangGraph-333333?style=flat-square) ![MCP](https://img.shields.io/badge/Research-MCP-333333?style=flat-square) ![n8n](https://img.shields.io/badge/Intake-n8n-333333?style=flat-square)

[Interactive demo](DEMO.md) · [Architecture](#workflow) · [Run locally](#try-the-interactive-demo) · [AI agent prompt](#use-with-your-ai-agent)

</div>

# Autonomous GTM Signal-to-Pipeline & Mini-CRM Engine

Signal-to-Pipeline turns fictional buying signals into scored accounts and human-reviewed, three-touch outreach briefs.

A local n8n webhook routes intake to a LangGraph workflow, which calls a bundled MCP research server and stores each review in a durable SQLite checkpoint. A mini CRM displays the evidence, briefs, decisions and intake activity. Scoring and drafting are deterministic; this demo does not call a model or send outreach.

## From signal to review

Fictional accounts enter the queue with a score and review stage. A reviewer can filter the queue before opening a brief.

![Fictional account queue showing scores and review stages](https://raw.githubusercontent.com/Ryuki0x1/readme-screenshots/main/signal-queue.png)

The review shows the score factors, outreach brief, source evidence, and approval controls together.

![Fictional account review showing scoring, outreach brief and decision controls](https://raw.githubusercontent.com/Ryuki0x1/readme-screenshots/main/signal-review.png)

## Try the interactive demo

The [demo guide](DEMO.md) walks through two fictional accounts, their scores and evidence, approval and rejection, and a duplicate delivery. It uses a temporary local n8n instance and needs Python 3.11+, Node.js and n8n 2.50.7. From the repository root, in a Python virtual environment:

```sh
python -m pip install -r requirements.txt
python smoke_n8n.py /path/to/node_modules/n8n/bin/n8n --preview
```

Open `http://127.0.0.1:8788/` when the CRM URL appears; press Enter in the terminal to end the session. The guide includes installation and port details. For a dependency-free first check, use the intake commands below.

The [first GitHub Actions run](https://github.com/Ryuki0x1/autonomous-gtm-signal-to-pipeline-mini-crm-engine/actions/runs/47406680037) and local n8n smoke test provide evidence for the published demo. The smoke test exercises the webhook, validation, duplicate and conflict handling, review outcomes and activity; it is not a hosted or live-customer integration.

## Run the first slice

Python 3.11+; intake itself needs no API key, service account, or third-party package. The review workflow below has separate free dependencies.

```sh
python pipeline.py ingest fixtures/signal.json
python pipeline.py ingest fixtures/signal.json
python pipeline.py list
python -m unittest test_pipeline -v
```

The second ingestion returns `duplicate`. SQLite persists one account per normalized domain and one signal per `(source, event_id)`. The same event key with changed content is rejected. Rejected schema values produce a dead-letter reason without storing the rejected raw payload. Database files are ignored by Git. All provided examples are fictional.

## Run the n8n intake

Use a dedicated, loopback-only n8n Community Edition instance with its own user folder and no cloud credentials. The [n8n npm installation guide](https://docs.n8n.io/hosting/installation/npm/) covers supported Node versions. Use n8n 2.50.7 to reproduce the smoke test. Set `N8N_LISTEN_ADDRESS=127.0.0.1` and run the Python bridge on the same host, with no public proxy or tunnel. With SSRF protection enabled, allow the bridge IP with `N8N_SSRF_ALLOWED_IP_RANGES=127.0.0.1/32` in this isolated instance.

1. Install the Python dependencies with `python -m pip install -r requirements.txt`, then run `python intake_server.py`.
2. Import [the inactive workflow](fixtures/n8n-intake.json) into the local instance. Select **Listen for test event** on **Receive fictional signal**.
3. POST [the fictional fixture](fixtures/signal.json) to the test URL. Repeat **Listen for test event** before each delivery.

```sh
curl -i -H 'Content-Type: application/json' --data-binary @fixtures/signal.json http://127.0.0.1:5678/webhook-test/signal-to-pipeline-fictional
python workflow.py status --thread <thread-from-response>
python workflow.py resume --thread <thread-from-response> --decision approve
```

The bridge accepts fictional `.example` accounts and up to 8 KiB of JSON after n8n serializes the parsed body. The local n8n smoke test sets its inbound payload cap separately to 1 MiB. The bridge returns `201` for a new signal, `200` for an identical replay, `409` for a reused key with different content, and `400` for invalid input. The error branch returns a retryable `503` if the bridge cannot be reached. An identical retry after a graph failure resumes the same checkpoint. Replays preserve a pending or completed human decision. Invalid payloads leave only a bounded reason in SQLite.

To run the end-to-end smoke test, use a machine with local ports 5679, 5680 and 8788 available and pass the installed n8n executable script. The smoke test imports and enables the workflow only in its temporary n8n instance, checks the webhook and review, then stops both processes.

```sh
python smoke_n8n.py /path/to/node_modules/n8n/bin/n8n
```

Verified on local n8n 2.50.7 with fictional data. The smoke test covered bridge downtime, form and invalid-field rejection, intake, duplicate delivery, changed-payload conflict, human approval and replay of the completed review. n8n 3.x is outside this verification scope.

## Test the durable review flow

Install the free packages in an isolated Python environment using `python -m pip install -r requirements.txt`. Then run:

```sh
python workflow.py start --thread example-1 --source fictional-feed --event-id juniper-release-001
python workflow.py status --thread example-1
python workflow.py resume --thread example-1 --decision approve --notes "Reviewed"
python workflow.py status --thread example-1
python -m unittest -v
```

Use a fresh thread ID and `--decision reject` to test rejection. The graph accepts fictional .example domains. Accounts without a homepage fixture receive points only for the signal. It runs without API keys and sends nothing. It keeps raw signal and homepage text as evidence separate from the message templates. Older checkpoints retain their original review packet. Start a fresh thread to see the scored brief.

The `developer-tools-v1` rubric gives 45 points for a release, 30 for hiring or 20 for funding. It adds 35 for a GitHub link and 20 for a developer tooling phrase in the homepage description. Each factor shows its basis. This is a review priority heuristic, and every score requires a human decision.

The workflow checkpoints into a separate SQLite file and can resume in a later process. It refuses a second decision on a completed review. If a non-review step fails, `status` reports `needs_retry` and `python workflow.py retry --thread example-1` retries it. A separate SQLite lock serializes CLI operations against the same checkpoint file. The CLI disables tracing.

## Discover the MCP toolkit

Install and test the separate [MCP toolkit](https://github.com/Ryuki0x1/mcp-gtm-toolkit) in its own Python environment, then run:

```sh
python mcp_research.py --toolkit-python /absolute/path/to/toolkit/python
```

Discovery lists tools from the separately installed toolkit without scanning websites. The graph uses the same MCP client with a bundled fictional server and checks the final hostname before scoring. The standalone adapter can fetch an explicitly chosen public domain using `--domain`. That mode may follow redirects to other public origins. Check the final URL before attributing standalone findings to an account.

## Workflow

This reconstruction shows the four nodes in the exported n8n intake workflow. The local bridge validates the event and starts the LangGraph review.

![Reconstruction of the n8n intake workflow with normal and connection error responses](https://raw.githubusercontent.com/Ryuki0x1/readme-screenshots/main/n8n-workflow-reconstruction.png)

```mermaid
flowchart LR
  A[Local n8n webhook] -->|fictional signal| B[Validate and deduplicate]
  B --> C[LangGraph review]
  D[Bundled MCP fixtures] -->|evidence| C
  C <-->|checkpoint| E[(SQLite)]
  C -->|brief| F[Mini CRM]
  F -->|approve or reject| C
```

Signals and website evidence are untrusted data. The local flow uses bundled content and sends no messages. See [SCOPE.md](SCOPE.md) for the full checklist and remaining work.

## Use with your AI agent

```text
Help me set up and extend this Signal-to-Pipeline project for [describe your goal]. Read the README and repository instructions first, run the offline tests and fictional fixture, and explain what is implemented versus planned. Use isolated data; ask before connecting real accounts, scanning unspecified sites, sending messages, spending money, or deploying. Keep credentials and databases out of Git.
```

![Decorative wave](https://capsule-render.vercel.app/api?type=waving&color=0:126E69,100:6849A0&height=90&section=footer)
