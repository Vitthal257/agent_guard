const vscode = require('vscode');
const fs = require('node:fs/promises');
const ORIGIN = 'http://127.0.0.1:8000';
function allowed(path, method) {
  if (['/console/config','/templates'].includes(path)) return method === 'GET';
  if (path === '/runs') return ['GET','POST'].includes(method);
  return /^\/runs\/[0-9a-f-]{36}$/.test(path) && ['GET','DELETE'].includes(method);
}
function activate(context) {
  context.subscriptions.push(vscode.commands.registerCommand('agentguard.connect', async () => {
    const token = await vscode.window.showInputBox({title:'Connect to local AgentGuard', prompt:'Paste AGENTGUARD_ADMIN_TOKEN from .env (not your Gemini key)',password:true,ignoreFocusOut:true});
    if (!token) return;
    try {
      const response = await fetch(`${ORIGIN}/console/config`, {headers:{Authorization:`Bearer ${token.trim()}`},redirect:'error',signal:AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error('Connection rejected. Check your admin token and server.');
      await context.secrets.store('agentguard.admin', token.trim());
      vscode.window.showInformationMessage('AgentGuard connected. Open the Control Room or reconnect its panel.');
    } catch {vscode.window.showErrorMessage('Could not connect. Start AgentGuard at localhost:8000 and check your admin token.');}
  }));
  context.subscriptions.push(vscode.commands.registerCommand('agentguard.open', async () => {
    const media = vscode.Uri.joinPath(context.extensionUri,'media');
    let html;
    try {html = await fs.readFile(vscode.Uri.joinPath(media,'index.html').fsPath,'utf8');}
    catch {vscode.window.showErrorMessage('Run node vscode-extension/prepare.js from the repository first.');return;}
    const panel = vscode.window.createWebviewPanel('agentguard','AgentGuard',vscode.ViewColumn.Beside,{enableScripts:true,localResourceRoots:[media],retainContextWhenHidden:true});
    html = html.replaceAll('/assets/app.js',panel.webview.asWebviewUri(vscode.Uri.joinPath(media,'app.js')).toString())
      .replaceAll('/assets/app.css',panel.webview.asWebviewUri(vscode.Uri.joinPath(media,'app.css')).toString())
      .replaceAll('/assets/mark.svg',panel.webview.asWebviewUri(vscode.Uri.joinPath(media,'mark.svg')).toString())
      .replace('href="/"','href="#"').replace('href="/docs"',`href="${ORIGIN}/docs"`)
      .replace('<head>',`<head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${panel.webview.cspSource} data:; style-src ${panel.webview.cspSource}; script-src ${panel.webview.cspSource}; connect-src 'none';">`);
    panel.webview.html = html;
    panel.webview.onDidReceiveMessage(async message => {
      const id = message?.id;
      try {
        if (!Number.isSafeInteger(id) || !allowed(message.path,message.method)) throw new Error('Unsupported request');
        const token = await context.secrets.get('agentguard.admin');
        if (!token) throw new Error('No saved connection.');
        const response = await fetch(`${ORIGIN}${message.path}`, {
          method:message.method,headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/json'},
          body:message.method === 'POST' ? JSON.stringify(message.body) : undefined,
          redirect:'error',signal:AbortSignal.timeout(10000),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : `Request failed (${response.status})`);
        await panel.webview.postMessage({id,result});
      } catch(error) {await panel.webview.postMessage({id,error:error instanceof TypeError ? 'Local server unreachable.' : error.message});}
    },undefined,context.subscriptions);
  }));
}
module.exports = {activate};
