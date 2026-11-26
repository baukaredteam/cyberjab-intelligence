// Run with jsdom@26.1.0 in NODE_PATH; no browser storage or network is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

async function run() {
    const dom = new JSDOM('<!doctype html><body><button id="customer-registry-nav" hidden>Customer Registry</button></body>', { runScripts: 'outside-only', url: 'http://localhost' });
    const { window } = dom;
    let user = { id: 'alpha' };
    let mode = 'server';
    const profiles = new Map();
    const grants = new Map();
    const calls = [];
    let deferred = null;
    let hold = false;
    for (const name of ['localStorage', 'sessionStorage', 'indexedDB', 'caches']) {
        Object.defineProperty(window, name, { get() { throw new Error('Registry must not access browser persistence: ' + name); } });
    }
    window.MantisAuth = { getUser: () => user };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event('close')); };
    const response = (status, body) => ({ ok: status < 400, status, json: async () => body });
    window.fetch = async (path, options = {}) => {
        assert(path.startsWith('/api/mssp/'));
        assert.equal(options.cache, 'no-store');
        calls.push(path);
        const actor = user?.id;
        if (!actor) return response(401, { detail: 'Authentication required' });
        if (mode !== 'server') return response(403, { detail: 'Registry disabled' });
        if (path.endsWith('registry/context')) return response(200, { user_id: actor, can_create: actor !== 'admin', can_administer: actor === 'admin' });
        if (path.endsWith('admin/customers')) return response(200, { customers: [...profiles.values()].map(p => ({ id: p.id })) });
        if (path.includes('customers?')) {
            const items = [...profiles.values()].filter(p => grants.get(p.id)?.has(actor));
            return response(200, { items, total: items.length });
        }
        if (options.method === 'POST') {
            const fields = JSON.parse(options.body);
            const profile = { id: actor === 'alpha' ? 'customer-a' : 'customer-b', revision: 1, ...fields };
            profiles.set(profile.id, profile);
            grants.set(profile.id, new Set([actor]));
            return response(201, profile);
        }
        const id = path.split('/').pop();
        if (hold && id === 'customer-a') {
            hold = false;
            return new Promise(resolve => { deferred = () => resolve(response(200, profiles.get(id))); });
        }
        return grants.get(id)?.has(actor) ? response(200, profiles.get(id)) : response(404, { detail: 'Customer not found' });
    };
    const waitFor = async predicate => {
        for (let attempt = 0; attempt < 100; attempt++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 2));
        }
        throw new Error('UI condition was not reached');
    };
    const get = id => window.document.getElementById(id);
    window.eval(fs.readFileSync(require.resolve('./customer-registry.js'), 'utf8'));
    await waitFor(() => !get('customer-registry-nav').hidden);
    await window.CustomerRegistryUI.open();
    assert.equal(get('registry-create').hidden, false);
    get('registry-name').value = 'Synthetic <A>';
    get('registry-description').value = 'Private fixture A';
    get('registry-create').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => get('registry-profile').textContent.includes('Private fixture A'));
    assert.equal(get('registry-profile').querySelector('a'), null);
    assert(get('registry-profile').textContent.includes('Synthetic <A>'));
    hold = true;
    get('registry-list').querySelector('button').click();
    await waitFor(() => deferred !== null);
    user = { id: 'bravo' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user?.id || null } }));
    deferred();
    await waitFor(() => !get('customer-registry-nav').hidden);
    assert.equal(get('registry-profile').textContent, '');
    assert.equal(get('registry-name').value, '');
    assert(!window.document.body.textContent.includes('Private fixture A'));
    await window.CustomerRegistryUI.open();
    get('registry-name').value = 'Synthetic B';
    get('registry-description').value = 'Private fixture B';
    get('registry-create').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => get('registry-profile').textContent.includes('Private fixture B'));
    grants.get('customer-b').clear();
    get('registry-refresh').click();
    await waitFor(() => get('registry-list').textContent.includes('No assigned customers'));
    assert.equal(get('registry-profile').textContent, '');
    user = { id: 'admin' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user?.id || null } }));
    await waitFor(() => !get('customer-registry-nav').hidden);
    await window.CustomerRegistryUI.open();
    assert(get('registry-create').hidden);
    assert(!get('registry-administration').hidden);
    assert(!window.document.body.textContent.includes('Private fixture'));
    mode = 'workstation';
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user?.id || null } }));
    await waitFor(() => get('customer-registry-nav').hidden);
    assert.equal(get('registry-profile').textContent, '');
    assert.equal(profiles.size, 2);
    user = null;
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user?.id || null } }));
    assert(get('customer-registry-nav').hidden);
    console.log(`Registry UI: PASS (${calls.length} scoped requests; create/open, identity switch, late response, revocation, admin metadata, workstation, no persistence)`);
    dom.window.close();
}

run().catch(error => { console.error(error); process.exitCode = 1; });
