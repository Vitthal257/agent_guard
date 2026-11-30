'use strict';
const $ = (id) => document.getElementById(id);
const activeStates = new Set(['queued', 'planning', 'running', 'cancelling']);
const names = {summarize_reports:'Read-only reports',draft_report:'Draft a report',reviewed_report:'Reviewed report',share_public:'Share public files',review_and_publish:'Review and publish'};
let token = '', connected = false, current = null, currentId = null, timer = null, renderedEvents = 0, templates = {};
const vscode = typeof acquireVsCodeApi === 'function' ? acquireVsCodeApi() : null;
const pending = new Map();
let sequence = 0;
if (vscode) window.addEventListener('message', ({data}) => {
  const promise = pending.get(data.id);
  if (!promise) return;
  pending.delete(data.id);
  clearTimeout(promise.timeout);
  if (data.error) promise.reject(new Error(data.error)); else promise.resolve(data.result);
});
async function api(path, options = {}) {
  if (vscode) return new Promise((resolve, reject) => {
    const id = ++sequence;
    const timeout = setTimeout(() => {pending.delete(id); reject(new Error('VS Code connection timed out.'));}, 15000);
    pending.set(id, {resolve, reject, timeout});
    vscode.postMessage({id, path, method:options.method || 'GET', body:options.body ? JSON.parse(options.body) : undefined});
  });
  const response = await fetch(path, {...options, signal:AbortSignal.timeout(15000), headers:{'Content-Type':'application/json', Authorization:`Bearer ${token}`}});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Request failed (${response.status}). Check the connection and task settings.`);
  return data;
}
function node(tag, className, text) {const item = document.createElement(tag); if (className) item.className = className; if (text !== undefined) item.textContent = text; return item;}
function notice(message, error = false) {$('notice').textContent = message; $('notice').className = `notice${error ? ' error' : ''}`; $('notice').hidden = !message;}
function showView(name) {
  for (const view of document.querySelectorAll('.view')) view.hidden = view.id !== `${name}-view`;
  for (const button of document.querySelectorAll('[data-view]')) {button.classList.toggle('selected', button.dataset.view === name); button.setAttribute('aria-current', button.dataset.view === name ? 'page' : 'false');}
  $('page-name').textContent = {console:'Control room',policies:'Permission templates',integration:'VS Code integration'}[name];
}
for (const button of document.querySelectorAll('[data-view]')) button.addEventListener('click', () => showView(button.dataset.view));
function busy(value) {$('run').disabled = !connected || value; $('stop').hidden = !value; $('objective').disabled = value; $('template').disabled = value; $('stop').disabled = current?.status === 'cancelling';}
function formatTime(ms) {return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;}
function updateClock() {
  if (!current) return;
  const seconds = Math.max(0, (current.finished_at || Date.now()/1000) - current.created_at);
  $('elapsed').textContent = `${seconds.toFixed(1)} s`;
}
setInterval(updateClock, 100);
function resetRun(run) {
  currentId = run.id; current = run; renderedEvents = 0;
  $('timeline').replaceChildren(); $('answer').textContent = ''; $('answer-panel').hidden = true;
  $('plan-duration').textContent = '—'; $('model-duration').textContent = '—';
}
function scope(manifest, finished = false) {
  $('scope-tag').textContent = !manifest ? 'Not granted' : finished ? 'Revoked' : 'Granted';
  $('scope-tag').className = `pill ${manifest && !finished ? 'mint' : 'neutral'}`;
  $('scope-description').textContent = manifest ? (manifest.planned_by?.reason || `${names[manifest.template] || manifest.template}. Selected by the administrator.`) : 'Permissions are granted per task and revoked when the run ends.';
  $('read-scope').textContent = manifest ? manifest.read.map(x => `${x}/`).join(', ') || 'No access' : 'Awaiting template';
  $('write-scope').textContent = manifest ? (manifest.write.map(x => `${x}/`).join(', ') || 'No access') + (manifest.approve_write ? ' · approval required' : '') : 'Awaiting template';
  $('http-scope').textContent = manifest ? manifest.destinations.join(', ') || 'Blocked' : 'Awaiting template';
}
function addEvent(event) {
  const card = node('article', 'event');
  const head = node('div', 'event-head');
  let label = '', badge = '', color = 'neutral', description = '';
  switch (event.event) {
    case 'planning': label = event.mode === 'manual' ? 'Applying selected template' : 'Choosing least-privilege permissions'; badge = 'POLICY'; break;
    case 'planned': label = names[event.template] || event.template; badge = 'GRANTED'; color = 'mint'; description = `Permissions ready in ${formatTime(event.duration_ms)}.`; break;
    case 'model_start': label = `Gemini request · turn ${event.turn}`; badge = 'MODEL'; description = 'Waiting for the model. Tool execution remains behind the firewall.'; break;
    case 'model_end': label = 'Gemini response received'; badge = 'MODEL'; description = `Response took ${formatTime(event.duration_ms)}.`; break;
    case 'tool': {
      label = event.request?.tool || 'Unknown tool';
      const decision = event.result.decision || 'invalid';
      badge = decision === 'request_user_approval' ? 'APPROVAL REQUIRED' : decision.toUpperCase().replaceAll('_', ' ');
      color = event.result.executed ? 'mint' : 'deny';
      description = event.result.reason || event.result.error;
      break;
    }
    case 'error': label = 'Run interrupted'; badge = 'ERROR'; color = 'deny'; description = event.message; break;
    default: label = event.event;
  }
  head.append(node('span', `pill ${color}`, badge), node('strong', '', label), node('time', '', new Date(event.at * 1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'})));
  card.append(head);
  if (event.request?.target) card.append(node('p', '', event.request.target));
  if (description) card.append(node('p', '', description));
  if (event.result?.output) {const details=node('details'); details.append(node('summary','','Tool output'),node('pre','',event.result.output));card.append(details);}
  $('timeline').append(card);
}
function renderRun(run) {
  current = run;
  $('run-status').textContent = run.status.replaceAll('_',' ').replace(/^./, x => x.toUpperCase());
  $('status-caption').textContent = activeStates.has(run.status) ? (run.status === 'cancelling' ? 'Revoked · waiting for request to return' : 'Live execution') : 'Task permissions revoked';
  const calls = run.events.filter(x => x.event === 'tool');
  $('tool-count').textContent = calls.length;
  $('deny-count').textContent = calls.filter(x => !x.result.executed).length;
  $('event-count').textContent = `${run.events.length} events`;
  $('model-name').textContent = run.model;
  const planned = run.events.find(x => x.event === 'planned');
  if (planned) $('plan-duration').textContent = formatTime(planned.duration_ms);
  const waits = run.events.filter(x => x.event === 'model_end');
  if (waits.length) $('model-duration').textContent = formatTime(waits.reduce((sum,x) => sum + x.duration_ms, 0));
  $('latency-caption').textContent = run.status === 'planning' ? 'Selecting permissions' : activeStates.has(run.status) ? 'Model + tool execution' : 'Total wall time';
  const timeline = $("timeline");
  const follow = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 60;
  for (const event of run.events.slice(renderedEvents)) addEvent(event);
  if (follow) timeline.scrollTop = timeline.scrollHeight;
  renderedEvents = run.events.length;
  scope(run.manifest, !!run.finished_at || run.status === 'cancelling');
  $('answer-panel').hidden = !run.answer;
  $('answer').textContent = run.answer || '';
  $('export').disabled = false;
  busy(activeStates.has(run.status)); updateClock();
  if (run.error) notice(run.error, true);
  else if (run.status === 'cancelled') notice('Run stopped. No further tool calls can execute.');
  else if (!activeStates.has(run.status) && run.status !== 'completed') notice(`Run stopped: ${run.status.replaceAll('_', ' ')}. Review the timeline before retrying.`, true);
}
async function history() {
  if (!connected) return;
  const runs = await api('/runs');
  $('history').replaceChildren();
  if (!runs.length) $('history').append(node('p','muted small','Your runs will appear here.'));
  for (const run of runs) {
    const button = node('button', `history-item${run.id === currentId ? ' active' : ''}`);
    button.append(node('strong','',run.objective),node('small','',`${run.status.replaceAll('_',' ')} · ${new Date(run.created_at*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}`));
    button.addEventListener('click', () => selectRun(run.id).catch(error => notice(error.message,true)));
    $('history').append(button);
  }
  return runs;
}
async function selectRun(id) {
  if (current && activeStates.has(current.status) && id !== currentId) {notice('Wait for the active run to finish, or stop it, before inspecting another run.'); return;}
  clearTimeout(timer);
  const run = await api(`/runs/${id}`);
  resetRun(run); renderRun(run); showView('console'); notice(''); await history();
  if (activeStates.has(run.status)) timer = setTimeout(() => poll(id), 750);
}
async function poll(id) {
  if (id !== currentId || !connected) return;
  try {
    const run = await api(`/runs/${id}`); if (id !== currentId) return; renderRun(run);
    if (activeStates.has(run.status)) timer = setTimeout(() => poll(id), 750); else await history();
  } catch(error) {notice(`Progress connection lost: ${error.message} Reconnecting…`,true);timer=setTimeout(() => poll(id),3000);}
}
function renderPolicies() {
  $('policy-cards').replaceChildren();
  for (const [name, value] of Object.entries(templates)) {
    const card = node('article','panel policy-card');
    card.append(node('h2','',names[name] || name),node('p','',`Template: ${name}`));
    const list = node('dl');
    for (const [label, content] of [['Read', value.read.join(', ') || 'None'], ['Create', (value.write.join(', ') || 'None') + (value.approve_write ? ' · approval required' : '')], ['HTTP destinations', value.destinations.join(', ') || 'None']]) list.append(node('dt','',label),node('dd','',content));
    card.append(list);
    const use = node('button','button quiet','Use this template'); use.addEventListener('click',() => {if(current && activeStates.has(current.status)){notice('Stop the active run before changing its template.');return;}$('template').value=name;strategy();showView('console');$('objective').focus();});
    card.append(use); $('policy-cards').append(card);
  }
}
async function connect() {
  const [config, policyData] = await Promise.all([api('/console/config'),api('/templates')]);
  connected=true;templates=policyData;renderPolicies();$('model-name').textContent=config.agent_model;$('timeout').textContent=`${config.request_timeout} s`;
  $('connect').textContent=vscode?'VS Code connected':'Disconnect';$('run').disabled=false;
  const runs=await history();
  const active=runs.find(x=>activeStates.has(x.status));
  if(active) await selectRun(active.id);
  notice(config.key_configured?'':'Gemini key is missing. Add GEMINI_API_KEY to .env and restart the server.',!config.key_configured);
}
$('connect').addEventListener('click', async () => {
  if(vscode){try{await connect();}catch(error){notice(`${error.message} Run AgentGuard: Connect in the Command Palette.`,true);}return;}
  if(connected){if(current&&activeStates.has(current.status)){notice('Stop the active run before disconnecting.');return;}token='';connected=false;current=null;currentId=null;clearTimeout(timer);location.reload();return;}
  $('connect-dialog').showModal();$('admin-token').focus();
});
$('close-dialog').addEventListener('click',()=>$('connect-dialog').close());
$('connect-form').addEventListener('submit',async event=>{event.preventDefault();token=$('admin-token').value.trim();$('connect-error').textContent='';try{await connect();$('admin-token').value='';$('connect-dialog').close();}catch(error){token='';connected=false;$('connect-error').textContent=error.message;}});
$('task-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!connected)return;notice('');busy(true);$('run-status').textContent='Starting';
  try{const objective=$('objective').value.trim();if(!objective)throw new Error('Enter a task objective.');const body={objective,template:$('template').value||null};const run=await api('/runs',{method:'POST',body:JSON.stringify(body)});resetRun(run);renderRun(run);await history();timer=setTimeout(()=>poll(run.id),500);}catch(error){notice(error.message,true);busy(false);$('run-status').textContent='Ready';}
});
$('stop').addEventListener('click',async()=>{if(!currentId)return;try{const run=await api(`/runs/${currentId}`,{method:'DELETE'});renderRun(run);notice('Permissions revoked. An in-flight model request may finish, but no further tools will execute.');}catch(error){notice(error.message,true);}});
$('refresh-history').addEventListener('click',()=>history().catch(error=>notice(error.message,true)));
$('objective').addEventListener('input',()=>{$('char-count').textContent=`${$('objective').value.length} / 2000`;});
function strategy(){$('strategy-hint').textContent=$('template').value?'The administrator selects this template. No planning request is sent; Gemini still executes the task.':'Gemini selects the smallest suitable template. Successful plans are reused for 5 minutes.';}
$('template').addEventListener('change',strategy);
$('export').addEventListener('click',()=>{if(!current)return;const url=URL.createObjectURL(new Blob([JSON.stringify(current,null,2)],{type:'application/json'}));const link=node('a');link.href=url;link.download=`agentguard-${current.id}.json`;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
$('copy-answer').addEventListener('click',async()=>{try{await navigator.clipboard.writeText($('answer').textContent);$('copy-answer').textContent='Copied';setTimeout(()=>$('copy-answer').textContent='Copy',1500);}catch{notice('Copy is unavailable here. Select the response text and copy it manually.');}});
$('char-count').textContent=`${$('objective').value.length} / 2000`;
if(vscode){$('export').hidden=true;$('connect').textContent='Connect VS Code';connect().catch(error=>notice(`${error.message} Run AgentGuard: Connect in the Command Palette.`,true));$('health').textContent='VS Code host';}
else fetch('/health').then(r=>{if(!r.ok)throw new Error();$('health').textContent='Server online';$('health').classList.add('online');}).catch(()=>{$('health').textContent='Server unreachable';notice('Start the local AgentGuard server, then refresh this page.',true);});
