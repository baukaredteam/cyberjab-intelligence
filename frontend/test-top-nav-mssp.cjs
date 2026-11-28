// Headless check of the real index.html navigation: the MSSP screens must be reachable from the top menu.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

async function run() {
    const html = fs.readFileSync(require.resolve('./index.html'), 'utf8')
        .replace(/<script\b[\s\S]*?<\/script>/gi, '');
    const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost' });
    const { window } = dom;
    const response = (status, body) => ({ ok: status < 400, status, json: async () => body });
    let user = null;
    window.MantisAuth = { getUser: () => user };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event('close')); };
    window.fetch = async path => {
        assert(path.startsWith('/api/mssp/'), 'unexpected origin: ' + path);
        if (path.endsWith('registry/context')) return response(200, { user_id: 'alpha', can_create: false, can_administer: false });
        if (path.includes('customers?')) return response(200, { items: [{ id: 'cust-a', display_name: 'Synthetic A', revision: 1 }], total: 1 });
        return response(200, { items: [], total: 0 });
    };
    const waitFor = async predicate => {
        for (let attempt = 0; attempt < 200; attempt++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 2));
        }
        throw new Error('Top navigation condition was not reached');
    };
    const get = id => window.document.getElementById(id);
    const evalFile = name => window.eval(fs.readFileSync(require.resolve(name), 'utf8'));
    evalFile('./customer-registry.js');
    evalFile('./customer-context.js');
    evalFile('./evidence-library.js');
    evalFile('./top-nav.js');
    await new Promise(resolve => setTimeout(resolve, 10));

    const menu = get('main-navigation');
    assert(menu, 'top navigation menu must exist');
    const mssp = menu.querySelector('[data-top-menu="mssp"]');
    assert(mssp, 'top menu must contain an MSSP Center group');
    assert.equal(mssp.hidden, true, 'MSSP Center must be hidden until a screen is available');
    user = { id: 'alpha' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('customer-inventory-nav').hidden && !get('pir-management-nav').hidden);
    assert.equal(mssp.hidden, false, 'MSSP Center must appear after identity');
    assert(mssp.textContent.includes('MSSP Center'));
    const panel = mssp.querySelector('.top-menu-panel');
    assert.equal(panel.querySelectorAll('button').length, 4);
    for (const id of ['customer-registry-nav', 'customer-inventory-nav', 'pir-management-nav', 'evidence-library-nav']) {
        assert.equal(panel.querySelector('#' + id)?.id, id, id + ' must be moved into the MSSP panel');
        assert.equal(get(id).hidden, false, id + ' must be visible after identity');
    }

    mssp.querySelector('.top-menu-trigger').click();
    assert(mssp.classList.contains('open'), 'MSSP Center must open');
    get('customer-inventory-nav').click();
    await waitFor(() => get('customer-inventory-dialog')?.open);
    assert.equal(get('inventory-title').textContent, 'Customer Inventory');
    get('inventory-close').click();
    get('pir-management-nav').click();
    await waitFor(() => get('pir-dialog')?.open);
    assert.equal(get('pir-title').textContent, 'PIR Management');
    get('pir-close').click();
    get('evidence-library-nav').click();
    await waitFor(() => get('evidence-library-dialog')?.open);
    assert.equal(get('evidence-title').textContent, 'Evidence Library');
    get('evidence-close').click();
    get('customer-registry-nav').click();
    await waitFor(() => get('customer-registry-dialog')?.open);
    assert.equal(get('registry-title').textContent, 'Customer Registry');
    get('registry-close').click();

    const wrapped = ['ioc', 'threat-intel', 'threat', 'infra', 'hunting-detection', 'monitor', 'lab', 'telegram', 'drawer'];
    for (const id of wrapped) {
        const wrap = menu.querySelector('[data-top-menu="' + id + '"]');
        assert(wrap, 'missing group ' + id);
        assert(wrap.querySelectorAll('.top-menu-panel [data-tab]').length > 0, 'group ' + id + ' has no items');
        wrap.querySelector('.top-menu-trigger').click();
        assert(wrap.classList.contains('open'), 'group ' + id + ' must open');
    }
    assert.equal(menu.querySelectorAll('.top-menu-direct').length, 3, 'direct groups must stay rendered');
    assert(menu.querySelector('[data-tab="ioc-search"]'), 'IOC item must stay in the top menu');
    assert(menu.querySelector('[data-tab="binary-lab"]'), 'Malware Lab item must stay in the top menu');

    console.log('Top navigation: PASS (MSSP Center lists and opens all four screens; existing groups still render and open)');
    dom.window.close();
}

run().catch(error => { console.error(error); process.exitCode = 1; });
