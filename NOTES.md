# AgentGuard development notes

## 2026-11-30 — Gemini agent and control room

### Implemented

- Replaced Claude planning with Gemini using the Google Gen AI SDK. Both planner and agent load configuration from the local `.env` file.
- Added a real model-driven execution loop. The model chooses tools; AgentGuard validates each call and enforces the task's capability template. Model messages do not contain administrator or task tokens.
- Added model-turn and tool-call limits, cancellation checks, task revocation, and readable provider errors. Outbound HTTP tools remain simulated.
- Fixed Gemini structured output submission to use JSON Schema and validate the returned plan before task creation.
- Added a local browser control room at `/` with task creation, permission inspection, live progress, model timings, tool decisions, recent runs, final responses, cancellation, and JSON export.
- Added authenticated background-run endpoints: `POST /runs`, `GET /runs`, `GET /runs/{id}`, and `DELETE /runs/{id}`. One run is active at a time; the latest 50 runs remain in memory until server restart. Enforcement audit records persist in SQLite.
- Added a VS Code development extension that reuses the interface. The extension host stores the administrator token in SecretStorage and forwards allowlisted requests to the local API. It does not intercept other extensions or give the agent editor/terminal access.

### Latency changes

- Default to `gemini-3.1-flash-lite`, with minimal thinking for that model family.
- Cache successful plans for exactly matching objectives for five minutes, with at most 128 entries. Each execution still gets a fresh task and independently enforced permissions. Failures and `none` plans are not cached.
- Limit planner output to 1,024 tokens and agent output to 2,048 tokens.
- Default SDK request timeout to 25 seconds, configurable through `AGENTGUARD_REQUEST_TIMEOUT` within 5–120 seconds. Automatic SDK retries are disabled.
- Allow explicit template selection in the UI or CLI (`--template summarize_reports`) to skip the planning request while preserving model-driven execution.

### Verification and limits

- 47 automated tests passed, covering API authorization, enforcement, Gemini responses, plan caching, background runs, cancellation, provider timeouts, and shutdown revocation.
- Headless browser checks passed for connection, task execution, blocked actions, revocation, template selection, integration navigation, and desktop/mobile layouts. Browser checks used simulated model responses; their timings are not provider benchmarks.
- Earlier live verification completed planning and a tool-call loop with Gemini Flash-Lite. A later live request timed out at approximately 25 seconds under provider load. Reliable provider latency is not established; the timeout limits waiting rather than guaranteeing success.
- VS Code extension JavaScript syntax was checked. Running the extension inside an Extension Development Host remains a manual verification step. The extension is not published to the Marketplace.
- The dashboard is local, not hosted. Use one Uvicorn worker. Report contents can appear in the browser and exports and are sent to Gemini for inference when permitted by the task.

### Running it

From the project root, install `.[dev,llm]`, configure `.env` locally, and start:

```bash
source .venv/bin/activate
python -m uvicorn agentguard.api:create_app --factory --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` and connect with the local administrator token. Never put actual tokens or API keys in these notes, source code, screenshots, or commits. Restart the server after configuration changes.

For the extension, run `node vscode-extension/prepare.js`, open `vscode-extension/` in VS Code, press F5, and use **AgentGuard: Connect** followed by **AgentGuard: Open Control Room**.

### Design references

- [Linear interface refresh](https://linear.app/now/behind-the-latest-design-refresh): subdued navigation and clear information hierarchy.
- [VS Code webview guidance](https://code.visualstudio.com/api/ux-guidelines/webviews): editor integration, theming, and accessibility.
