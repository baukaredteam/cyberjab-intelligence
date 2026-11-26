const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

async function check() {
    let response = { ok: true, json: async () => ({ mode: 'server', is_server: true }) };
    let message;
    const context = {
        window: { mantisAlert: value => { message = value.message; } },
        document: {
            readyState: 'loading', addEventListener() {},
            getElementById: () => null, querySelector: () => null,
            querySelectorAll: () => [], body: { classList: { toggle() {} } },
        },
        console: { error() {}, warn() {} },
        fetch: async () => response,
    };
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(require.resolve('./deployment-mode.js'), 'utf8'), context);
    await context.window.DeploymentMode.fetch();
    assert.equal(context.window.DeploymentMode.getState().mode, 'server');
    response = { ok: false, status: 400, json: async () => ({ detail: 'Configure locally and restart.' }) };
    await context.window.DeploymentMode.setMode('workstation');
    assert.equal(message, 'Configure locally and restart.');
    assert.equal(context.window.DeploymentMode.getState().mode, 'server');
    response = { ok: false, status: 422, json: async () => ({ detail: [] }) };
    await context.window.DeploymentMode.setMode('workstation');
    assert.equal(message, 'Failed to change mode (HTTP 422)');
    console.log('Deployment UI contract: PASS (state retained, restart detail, validation fallback)');
}

check().catch(error => { console.error(error); process.exitCode = 1; });
