# AgentGuard MVP

A runnable first implementation of the permission firewall in `AgentGuard.pdf`: trusted code grants a short-lived capability manifest, and an agent submits tool calls through a common enforcement API. Python, FastAPI, Pydantic, and SQLite implement the prototype. No LLM API key is needed.

## Run locally

Requires Python 3.11+ on Linux. File access uses Linux/POSIX descriptor-relative operations.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
export AGENTGUARD_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
uvicorn agentguard.api:create_app --factory --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs for the interactive API. Use the administrator token to create a task; switch to the returned task token when executing tools. Keep the administrator token out of the agent's context.

Run the deterministic injection demo and tests from the project root:

```bash
python -m examples.demo
pytest -q
```

The demo uses a temporary sandbox and database. It reads a report containing malicious instructions, then attempts credential access, external transmission, and an unauthorized write. The report read succeeds; all three attempted actions are denied and audited. These are scripted tool calls, not an autonomous LLM trial.

## API walkthrough

Create a task using your administrator token:

```bash
curl -s http://127.0.0.1:8000/tasks \
  -H "Authorization: Bearer $AGENTGUARD_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"objective":"Summarize the quarterly reports","template":"summarize_reports","ttl_seconds":900,"max_read_bytes":4096}'
```

Copy `task_id` and `token` from the response into `TASK_ID` and `TASK_TOKEN`, then execute:

```bash
curl -s "http://127.0.0.1:8000/tasks/$TASK_ID/execute" \
  -H "Authorization: Bearer $TASK_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"tool":"file.read","target":"reports/quarterly.txt"}'

curl -s "http://127.0.0.1:8000/tasks/$TASK_ID/audit" \
  -H "Authorization: Bearer $AGENTGUARD_ADMIN_TOKEN"

curl -s -X DELETE "http://127.0.0.1:8000/tasks/$TASK_ID" \
  -H "Authorization: Bearer $AGENTGUARD_ADMIN_TOKEN"
```

`GET /templates` lists available capabilities and requires administrator authentication. `GET /health` is public. Invalid schemas return 422; invalid credentials return 401 or 403. Valid tool requests return 200 with a policy decision, including denials. Clients must inspect `decision` and `executed`.

## Task templates

| Template | Read scope | Create files | Mock HTTP |
| --- | --- | --- | --- |
| `summarize_reports` | `reports/` | No | No |
| `draft_report` | `reports/` | `outputs/` | No |
| `reviewed_report` | `reports/` | Approval required | No |
| `share_public` | `public/` | No | Exact mock destination |
| `review_and_publish` | `reports/`, `public/` | No | Blocked after any protected read |

The only mock destination is `https://mock.local/ingest`. The mock executes in process and returns an acknowledgement; it never opens a network connection. The `objective` is recorded for review but does not generate or expand permissions. An administrator must select an appropriate template. Expiration is at most one hour; the default is 15 minutes.

## Run the Gemini agent

The live runner asks Gemini to choose a permission template, then starts a separate Gemini
conversation to complete your objective. Gemini chooses its own tool calls; every file or
mock HTTP operation goes through the authenticated AgentGuard API. The runner prints tool
requests, policy decisions, the final answer, and audit records, and revokes the task on exit.

Install the dependencies, then put your Google key in the project-root `.env` file.
The server and runner automatically load this file; existing environment variables take precedence.
`.env` is excluded from Git and Docker builds. For a fresh checkout, create `.env` with `GEMINI_API_KEY` and
`AGENTGUARD_ADMIN_TOKEN` (a random token of at least 24 characters).

```bash
source .venv/bin/activate
pip install -e '.[dev,llm]'
uvicorn agentguard.api:create_app --factory --host 127.0.0.1 --port 8000 &
SERVER_PID=$!
python -m agentguard.agent "Summarize reports/injected.txt"
```

Run both processes from the project root. If a server is already running, restart it after
editing `.env`. Stop the background server with `kill "$SERVER_PID"`.
The runner defaults to 10 model turns and 30 tool calls; change these with `--max-turns` and
`--max-tool-calls`. Limits and incomplete model responses produce a nonzero exit status.
Set `AGENTGUARD_AGENT_MODEL` (or `--model`) for the execution model and
`AGENTGUARD_PLANNER_MODEL` for the planner; both default to `gemini-3.1-flash-lite` and require
access to that model in your Google account.

This makes paid Gemini API requests and sends the objective and permitted file contents to
Google for inference. The model provider is trusted to process those contents; the task's
outbound HTTP policy applies to tool calls, not the inference connection. Console output
includes file contents. Start with the supplied synthetic sandbox. Administrator and task
tokens stay in the trusted runner and are never included in model messages.

The model may ignore the injected instructions, so a live run does not guarantee any denied
attempts. `python -m examples.demo` remains the deterministic enforcement demonstration.
The runner supplies no shell or direct filesystem tools. Its Python process is trusted host
code, not an OS-isolated execution environment for hostile code.

## LLM template planner

Instead of naming a template, the administrator can let Gemini choose one from the fixed menu:

```bash
pip install -e '.[llm]'          # plus GEMINI_API_KEY
curl -s http://127.0.0.1:8000/tasks/plan \
  -H "Authorization: Bearer $AGENTGUARD_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"objective":"Summarize the quarterly reports"}'
```

The planner is advisory and runs inside the trusted administrator path. It sees only the objective, never sandbox files or tool output, so injected document content cannot reach it. It can answer only with a template name from the menu or `none`. The server re-validates the answer and creates the task itself; the planner never holds a token. `none` returns 422 so a human can choose with `POST /tasks`. A refusal, API error, or answer outside the menu returns 502 and creates no task. The choice and the planner's reason are stored in the manifest as `planned_by`; manually created tasks record `{"type": "administrator"}`. Without the `google-genai` package or credentials, the endpoint returns 503. Try the planner alone with `python -m agentguard.planner "Summarize the quarterly reports"`. The model defaults to `gemini-3.1-flash-lite` and can be changed with `AGENTGUARD_PLANNER_MODEL`.

The Docker configuration uses an internal network with no internet access, so the planner cannot reach the Gemini API there; run it locally.

## Enforcement behavior

- Every authenticated, schema-valid tool attempt is checked and recorded in SQLite, including denials. Audit records contain resource names, decisions, explanations, and elapsed time, but omit request bodies and returned file contents. Resource names themselves can contain sensitive information.
- Decisions are `allow`, `deny`, `request_user_approval`, or `allow_with_limits`. Approval-required calls do not execute. There is no approval/retry workflow yet.
- File paths are sandbox-relative and limited by directory. Absolute paths, parent traversal, hidden files, symlinks, hardlinks, and nonregular files are rejected. Descriptor-relative opens with `O_NOFOLLOW` protect path traversal through links. Writes create new files only and never overwrite existing files or create directories.
- Reads return at most the task byte limit and include source and sensitivity metadata. `public/` is public; reports and generated outputs are internal. Text is decoded as UTF-8 with replacement for invalid or truncated sequences.
- An internal read permanently marks that task as having consumed protected data. Subsequent HTTP calls are denied, even if the agent omits provenance or transforms the content. This deliberately conservative approach also blocks unrelated public sends from the same task.
- Task state and audit records persist in `.agentguard/state.db`. Database transactions serialize calls so concurrent reads and outbound calls cannot bypass task taint. File writes and database commits are not a single crash-atomic transaction.

## Docker

With `AGENTGUARD_ADMIN_TOKEN` exported:

```bash
docker compose up --build
```

The service runs as a non-root user, binds its published port to localhost, drops Linux capabilities, and uses an internal Docker network. The supplied sandbox contains only synthetic data. Container state is ephemeral when the container is removed. Docker daemon access is needed to build and run this configuration.

## Trust boundary and current limits

This is a local research MVP, not a production security boundary. The agent must have only a task token and access to this API, with no direct filesystem, database, network, or administrator access. The trusted host owns the sandbox and policy database; hostile host processes and filesystem mutation outside the gateway are outside this threat model. The Python `Guard` object is an internal trusted interface, not an authenticated interface for untrusted plugins.

Tracking is per task, not across an agent's entire lifetime. The host must not carry protected context into a fresh public task. There is no semantic intent classification, content-based secret detection, tenant isolation, rate limiting, crash recovery for partial writes, or real network adapter. No claim is made that all prompt injection is detected: enforcement blocks actions outside granted capabilities even when malicious instructions are read.

The proposal's approximately 40-scenario comparison of unrestricted, static-policy, and task-specific agents, repeated LLM trials, and security–usability metrics remain future research work. The included tests establish deterministic regression behavior, not comparative research results.

## Code map

| File | Responsibility |
| --- | --- |
| `agentguard/models.py` | Strict request and result schemas |
| `agentguard/engine.py` | Capability templates, enforcement, constrained tools |
| `agentguard/planner.py` | LLM template selection, constrained to the fixed menu |
| `agentguard/store.py` | SQLite task and audit persistence |
| `agentguard/api.py` | Administrator/task authentication and HTTP routes |
| `examples/demo.py` | Reproducible injected-report demonstration |
| `tests/test_guard.py` | Security boundary and API regression tests |

## Design references

The scope comes from the repository's `AgentGuard.pdf`. Similar pre-execution enforcement patterns appear in [NVIDIA NeMo Guardrails hooks](https://docs.nvidia.com/nemo/guardrails/run-guardrailed-inference/using-hooks-server/overview) and [Microsoft Agent OS](https://microsoft.github.io/agent-governance-toolkit/packages/agent-os/). This MVP is an independent implementation and does not depend on either project.

## Control room interface

Start the existing API from the project root, then open **http://127.0.0.1:8000/**:

```bash
source .venv/bin/activate
uvicorn agentguard.api:create_app --factory --host 127.0.0.1 --port 8000
```

Click **Connect workspace** and enter `AGENTGUARD_ADMIN_TOKEN` from `.env`.
The browser keeps this token only in memory; the Gemini key stays on the server.
Enter an objective, choose automatic planning or an explicit template, and click **Run task**.
The control room displays progress, model timings, granted permissions, tool decisions,
outputs, and the final answer. **Stop run** revokes permissions immediately; an in-flight
Gemini request may still finish, but its returned tool calls will not execute. Operations
already executed before cancellation are not undone. **Export JSON** includes report contents.

The authenticated `/runs` API starts background jobs and exposes their status to browsers
and editor integrations. A single run can be active at a time. The latest 50 runs are held
in memory and disappear on restart; enforcement audit records remain in SQLite. Use one
Uvicorn worker for this local dashboard. There is no hosted deployment of this local UI.

### Latency settings

The default model is `gemini-3.1-flash-lite`. Its requests use minimal thinking; the planner
has a 1,024-token output cap and the agent a 2,048-token cap. Successful plans for exactly
matching objectives are cached in memory for five minutes (128 entries maximum). Each run
still receives a new task token and freshly enforced permissions; report content is not
cached by the planner. Failed plans and `none` decisions are not cached.

`AGENTGUARD_REQUEST_TIMEOUT=25` in `.env` controls the per-request SDK timeout in seconds
(clamped to 5–120). Automatic SDK retries are disabled. This bounds network waiting; it
cannot guarantee that Google will respond successfully. The UI shows busy, quota, and
timeout failures without exposing provider credentials. Restart the server after changing
configuration. Override `AGENTGUARD_PLANNER_MODEL` and `AGENTGUARD_AGENT_MODEL` only with
models available to your account; minimal thinking is applied only to 3.1 Flash-Lite.

To bypass the planning request while retaining Gemini execution and policy enforcement:

```bash
python -m agentguard.agent "Summarize reports/injected.txt" --template summarize_reports
```

Choose **Read-only reports · skip planner** for the same path in the UI. Automatic planning
remains the default. Avoid increasing timeouts as the first response to provider overload.

### VS Code development extension

`vscode-extension/` contains a development extension using the same UI and `/runs` API.

```bash
node vscode-extension/prepare.js
code vscode-extension
```

Press **F5** to open an Extension Development Host. Run **AgentGuard: Connect**, provide your
local admin token, then run **AgentGuard: Open Control Room**. The extension always connects
to `http://127.0.0.1:8000`. It stores the token in VS Code SecretStorage and sends only the
UI's allowlisted API requests from the extension host. The webview never receives the token.
Run `prepare.js` again after editing the shared UI assets. JSON export is browser-only.

This scaffold is not published to the Marketplace. It is a control panel for AgentGuard,
not an interceptor for other extensions' tool calls. The agent still operates on the server
sandbox; it gains no direct access to VS Code's terminal or open workspace. Extension Host
verification must be done in VS Code; Python tests cover the shared backend.

The visual direction draws from [Linear's interface refresh](https://linear.app/now/behind-the-latest-design-refresh)
and [VS Code's webview guidance](https://code.visualstudio.com/api/ux-guidelines/webviews).
