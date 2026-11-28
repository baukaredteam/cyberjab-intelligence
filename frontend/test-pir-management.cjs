// Run with jsdom@26.1.0 in NODE_PATH; no browser storage or network is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

const NOT_FOUND = 'Customer context is not available.';

async function run() {
    const dom = new JSDOM('<!doctype html><body><button id="customer-inventory-nav" hidden>Customer Inventory</button>' +
        '<button id="pir-management-nav" hidden>PIR Management</button></body>',
    { runScripts: 'outside-only', url: 'http://localhost' });
    const { window } = dom;
    let user = { id: 'alpha' };
    const calls = [];
    let customerPage = { items: [{ id: 'cust-a', display_name: 'Synthetic A', revision: 1 },
        { id: 'cust-b', display_name: 'Synthetic B', revision: 1 }, { id: 'cust-foreign', display_name: 'Foreign', revision: 1 },
        { id: 'cust-empty', display_name: 'Empty', revision: 1 }], total: 4 };
    let holdDetail = false;
    let releaseDetail = null;
    for (const name of ['localStorage', 'sessionStorage', 'indexedDB', 'caches']) {
        Object.defineProperty(window, name, { get() { throw new Error('PIR UI must not access browser persistence: ' + name); } });
    }
    window.MantisAuth = { getUser: () => user };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event('close')); };
    const response = (status, body) => ({ ok: status < 400, status, json: async () => body });
    const revisionOne = {
        id: 'pr-1', pir_id: 'pir-a', revision: 1, decision: 'Fund EDR coverage for finance',
        question: 'Which finance hosts lack process lineage?', owner_user_id: 'analyst_a', priority: 'P1',
        valid_from: '2026-10-01', valid_until: '2027-03-01', review_interval_days: 30,
        rationale: 'Budget decision in Q1', approval_state: 'APPROVED', created_at: '2026-10-01T08:00:00Z',
        created_by: 'analyst_a', approved_at: '2026-10-02T09:30:00Z', approved_by: 'verifier', approval_note: 'scope agreed',
    };
    const revisionTwo = { ...revisionOne, id: 'pr-2', revision: 2, approval_state: 'DRAFT',
        decision: 'Fund EDR coverage for finance (revised)', approved_at: null, approved_by: null, approval_note: null };
    const pirView = {
        id: 'pir-a', customer_id: 'cust-a', status: 'ACTIVE', next_review_at: '2026-11-01',
        review_overdue: true, active_revision_id: 'pr-1', latest_revision: revisionTwo,
        active_revision: revisionOne, revisions_total: 2, created_at: '2026-10-01T08:00:00Z', created_by: 'analyst_a',
    };
    const historyItem = number => ({ ...revisionOne, id: 'pr-h-' + number, revision: number, approval_state: 'DRAFT' });
    const pirRevisions = {
        items: [revisionTwo, revisionOne, ...Array.from({ length: 48 }, (_, index) => historyItem(index + 3))],
        total: 51,
    };
    const auxPir = number => ({ ...pirView, id: 'pir-a-' + number, status: 'DRAFT', active_revision_id: null,
        active_revision: null, review_overdue: false,
        latest_revision: { ...revisionOne, id: 'pr-a-' + number, decision: 'Auxiliary PIR ' + number,
            approval_state: 'DRAFT', approved_at: null, approved_by: null, approval_note: null } });
    const pageOne = [pirView, ...Array.from({ length: 49 }, (_, index) => auxPir(index + 1))];
    const pageTwo = [{ ...auxPir(51), latest_revision: { ...revisionOne, id: 'pr-a-51', decision: 'Archived A PIR',
        approval_state: 'DRAFT', approved_at: null, approved_by: null, approval_note: null } }];
    const pirB = { ...auxPir(1), id: 'pir-b', customer_id: 'cust-b', status: 'DRAFT',
        latest_revision: { ...revisionOne, id: 'pr-b-1', decision: 'Synthetic B PIR', approval_state: 'DRAFT',
            approved_at: null, approved_by: null, approval_note: null } };
    window.fetch = async (path, options = {}) => {
        assert(path.startsWith('/api/mssp/'), 'unexpected origin: ' + path);
        assert.equal(options.cache, 'no-store');
        calls.push(path);
        const actor = user?.id;
        if (!actor) return response(401, { detail: 'Authentication required' });
        if (path.endsWith('registry/context')) return response(200, { user_id: actor, can_create: true, can_administer: false });
        if (path.includes('customers?')) return response(200, customerPage);
        if (/\/customers\/(cust-a|cust-b)\/inventory$/.test(path)) {
            const id = path.match(/\/customers\/([^/]+)\/inventory$/)[1];
            return response(200, {
                customer_id: id, state: 'NONE', verified_revision_id: null, verified_age_days: null,
                max_age_days: 90, counts: { bindings: 0, log_sources: 0, field_mappings: 0, verified_field_mappings: 0 },
                revisions: [],
            });
        }
        const list = path.match(/^\/api\/mssp\/customers\/([^/]+)\/pirs\?/);
        if (list) {
            const id = decodeURIComponent(list[1]);
            const offset = Number((path.match(/[?&]offset=(\d+)/) || [0, '0'])[1]);
            if (id === 'cust-a') return response(200, offset >= 50 ? { items: pageTwo, total: 51 } : { items: pageOne, total: 51 });
            if (id === 'cust-b') return response(200, offset >= 50 ? { items: [], total: 1 } : { items: [pirB], total: 1 });
            if (id === 'cust-empty') return response(200, { items: [], total: 0 });
            return response(404, { detail: 'Customer not found' });
        }
        const revisions = path.match(/^\/api\/mssp\/customers\/([^/]+)\/pirs\/([^/?]+)\/revisions\?/);
        if (revisions) {
            const id = decodeURIComponent(revisions[2]);
            if (id === 'pir-a') return response(200, pirRevisions);
            return response(404, { detail: 'PIR not found' });
        }
        const detail = path.match(/^\/api\/mssp\/customers\/([^/]+)\/pirs\/([^/?]+)$/);
        if (detail) {
            const id = decodeURIComponent(detail[2]);
            if (id === 'pir-a' && holdDetail) {
                holdDetail = false;
                return new Promise(resolve => { releaseDetail = () => resolve(response(200, pirView)); });
            }
            if (id === 'pir-a') return response(200, pirView);
            return response(404, { detail: 'PIR not found' });
        }
        return response(404, { detail: 'Not found' });
    };
    const waitFor = async predicate => {
        for (let attempt = 0; attempt < 150; attempt++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 2));
        }
        throw new Error('UI condition was not reached');
    };
    const get = id => window.document.getElementById(id);
    const button = text => [...window.document.querySelectorAll('button')].find(node => node.textContent.includes(text));
    const customerButton = (kind, name) => [...get(kind + '-customers').querySelectorAll('button')]
        .find(node => node.textContent === name);
    window.eval(fs.readFileSync(require.resolve('./customer-context.js'), 'utf8'));
    await waitFor(() => !get('pir-management-nav').hidden);

    await window.CustomerContextUI.openInventory();
    await waitFor(() => get('inventory-customers').textContent.includes('Synthetic A'));
    get('inventory-customers').querySelector('button').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: NONE'));
    button('Close').click();
    await window.CustomerContextUI.openPirs();
    await waitFor(() => get('pir-customers').textContent.includes('Synthetic A'));
    await waitFor(() => get('pir-message').textContent === '' && !get('pir-list').hidden);
    assert(get('pir-list').textContent.includes('Fund EDR coverage'));
    assert(get('pir-list').textContent.includes('P1'));
    assert(get('pir-list').textContent.includes('Review overdue'));
    assert(get('pir-list').textContent.includes('2026-11-01'));
    assert(get('pir-list').textContent.includes('Revisions 2'));
    assert.equal(window.document.querySelectorAll('dialog[open]').length, 1, 'overdue must not open a modal');
    assert.equal(get('pir-previous').getAttribute('aria-label'), 'Previous customers');
    assert.equal(get('pir-next').getAttribute('aria-label'), 'Next customers');
    assert.equal(get('pir-results-previous').getAttribute('aria-label'), 'Previous PIRs');
    assert.equal(get('pir-results-next').getAttribute('aria-label'), 'Next PIRs');

    get('pir-status').value = 'ACTIVE';
    get('pir-status').dispatchEvent(new window.Event('change', { bubbles: true }));
    await waitFor(() => calls.some(path => path.includes('status=ACTIVE')));
    assert(calls.some(path => path.includes('/pirs?') && path.includes('status=ACTIVE')));
    await waitFor(() => get('pir-list').textContent.includes('Fund EDR coverage'));

    button('Fund EDR coverage').click();
    await waitFor(() => get('pir-detail').textContent.includes('Which finance hosts'));
    const detail = get('pir-detail').textContent;
    assert(detail.includes('P1'));
    assert(detail.includes('2026-10-01'));
    assert(detail.includes('2027-03-01'));
    assert(detail.includes('30'));
    assert(detail.includes('APPROVED'));
    assert(detail.includes('2026-10-02'));
    assert(detail.includes('verifier'));
    assert(detail.includes('revised'), 'revision history must be shown');
    assert(detail.includes('Showing 50 of 51 revisions.'));

    // D1: the PIR page offset must reset when the shared customer selection changes on another screen.
    get('pir-results-next').click();
    await waitFor(() => get('pir-results-page').textContent.includes('51–51 / 51'));
    assert(calls.some(path => path.includes('/customers/cust-a/pirs?') && path.includes('offset=50')));
    get('pir-close').click();
    await window.CustomerContextUI.openInventory();
    await waitFor(() => get('inventory-customers').textContent.includes('Synthetic B'));
    customerButton('inventory', 'Synthetic B').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: NONE'));
    get('inventory-close').click();
    await window.CustomerContextUI.openPirs();
    await waitFor(() => get('pir-list').textContent.includes('Synthetic B PIR'));
    const bRequests = calls.filter(path => path.includes('/customers/cust-b/pirs?'));
    assert(bRequests.at(-1).includes('offset=0'), 'customer change must reset the PIR page offset');
    assert(!get('pir-message').textContent.includes('No PIRs recorded'));

    customerButton('pir', 'Empty').click();
    await waitFor(() => get('pir-message').textContent.includes('No PIRs recorded'));
    assert(get('pir-list').hidden);
    assert.equal(get('pir-pager').hidden, false, 'customer pager stays visible while customers exist');
    assert(get('pir-results-pager').hidden);

    const before = calls.length;
    customerButton('pir', 'Foreign').click();
    await waitFor(() => calls.length > before && get('pir-message').textContent === NOT_FOUND);
    const foreign = get('pir-message').textContent;
    assert(!foreign.includes('cust-'));

    holdDetail = true;
    customerButton('pir', 'Synthetic A').click();
    await waitFor(() => get('pir-list').textContent.includes('Fund EDR coverage'));
    get('pir-list').querySelector('button').click();
    await waitFor(() => get('pir-detail').textContent.includes('Loading'));
    customerButton('pir', 'Empty').click();
    releaseDetail();
    await waitFor(() => get('pir-message').textContent.includes('No PIRs recorded'));
    assert(!get('pir-detail').textContent.includes('Which finance hosts'));
    assert(!get('pir-detail').textContent.includes('Fund EDR coverage'));

    user = { id: 'bravo' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('pir-management-nav').hidden);
    assert.equal(get('pir-list').textContent, '');
    assert.equal(get('pir-detail').textContent, '');
    assert.equal(get('pir-status').value, '', 'identity change must reset the status filter');
    await window.CustomerContextUI.openPirs();
    await waitFor(() => get('pir-customers').textContent.includes('Synthetic A'));
    customerButton('pir', 'Synthetic A').click();
    await waitFor(() => get('pir-list').textContent.includes('Fund EDR coverage'));
    const lastList = calls.filter(path => path.includes('/pirs?')).at(-1);
    assert(lastList.includes('offset=0'), 'identity change must reset the PIR page offset');
    assert(!lastList.includes('status='), 'identity change must reset the status filter');

    console.log(`PIR UI: PASS (${calls.length} scoped requests; loading, empty, uniform 404, overdue flag, status filter, revision history, late detail response, no persistence)`);
    dom.window.close();
}

run().catch(error => { console.error(error); process.exitCode = 1; });
