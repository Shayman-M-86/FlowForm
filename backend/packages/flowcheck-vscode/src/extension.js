const vscode = require('vscode');
const { createExtension } = require('./controller');

function activate(context) {
  createExtension(vscode, context);
}

module.exports = { activate };
