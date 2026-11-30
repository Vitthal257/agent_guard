const fs = require('node:fs');
const path = require('node:path');
fs.cpSync(path.join(__dirname, '..', 'agentguard', 'static'), path.join(__dirname, 'media'), {recursive:true});
process.stdout.write('AgentGuard UI copied to vscode-extension/media. Press F5 in the extension workspace.\n');
