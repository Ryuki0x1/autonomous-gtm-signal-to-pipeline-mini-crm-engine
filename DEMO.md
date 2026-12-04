# Signal-to-Pipeline demo

The demo uses a temporary, loopback-only n8n instance and two fictional accounts. It needs Python 3.11+, Node.js, and n8n 2.50.7 installed locally. There are no API keys, subscriptions, models, or external accounts to configure. Keep ports 5679, 5680, and 8788 available.

## Start an interactive session

From the repository root, activate a Python virtual environment and run:

```sh
python -m pip install -r requirements.txt
python smoke_n8n.py /path/to/node_modules/n8n/bin/n8n --preview
```

Pass the path to the actual n8n script. For a separate npm install, run `npm install --prefix .local-n8n n8n@2.50.7`, then use `.local-n8n/node_modules/n8n/bin/n8n` as the path. The demo imports the inactive workflow into its own temporary database and enables that copy while it runs. When the terminal prints the CRM URL, open `http://127.0.0.1:8788/`. Press Enter in the terminal to stop the services and discard the session.

1. Open **juniper.example**. Inspect its 100-point score and the source evidence. The fictional homepage contains instruction-like text, which remains evidence. The brief uses a template grounded in the recognized developer-tooling phrase and GitHub link.
2. Approve Juniper and add a short review note. Open **cedar.example**, which scores 20 points and has a discovery-first brief, then reject it. A different reviewer can choose a different decision in a fresh session.
3. Replay Juniper from another terminal and check that the response says `duplicate` and `complete`.

   ```sh
   curl -i -H "Content-Type: application/json" --data-binary @fixtures/signal.json http://127.0.0.1:5679/webhook/signal-to-pipeline-fictional
   ```

4. Select **Refresh**, then **Activity**. Compare the new delivery and the replay, including their HTTP codes, durations, and n8n execution IDs. Approval and rejection appear as review decisions. The demo records decisions and sends no messages.

## Run the verification

```sh
python -m unittest discover -v
node --check web/crm.js
python smoke_n8n.py /path/to/node_modules/n8n/bin/n8n
```

The smoke test uses the real local webhook. It checks the unavailable bridge response, invalid requests, duplicate delivery, key conflicts, both fictional scores, both review outcomes, and activity after a bridge restart. The unit suite separately exercises competing review decisions and concurrent delivery. The automated smoke runs without a browser.

The verified workflow uses bundled MCP fixtures. The standalone research adapter can discover the separate MCP toolkit. Hosted operation, model-assisted research, and automated outreach are outside the demo. [SCOPE.md](SCOPE.md) documents the activity window, retry behavior, and release checklist.
