// Run with jsdom@26.1.0 in NODE_PATH; no browser storage or network is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

const NOT_FOUND = 'Customer context is not available.';
const NO_ACCESS = 'You do not have access to this customer context.';
const REJECTED = 'The request was rejected.';

async function run() {
    const dom = new JSDOM('<!doctype html><body><button id="customer-inventory-nav" hidden>Customer Inventory</button>' +
        '<button id="pir-management-nav" hidden>PIR Management</button></body>',
    { runScripts: 'outside-only', url: 'http://localhost' });
    const { window } = dom;
    let user = { id: 'alpha' };
    const calls = [];
    let customerPage = { items: [], total: 0 };
    let holdA = false;
    let releaseA = null;
    const customerHold = new Set();
    const customerReleases = new Map();
    let pageFiftySerial = 0;
    let listForbidden = false;
    for (const name of ['localStorage', 'sessionStorage', 'indexedDB', 'caches']) {
        Object.defineProperty(window, name, { get() { throw new Error('Inventory UI must not access browser persistence: ' + name); } });
    }
    window.MantisAuth = { getUser: () => user };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event('close')); };
    const response = (status, body) => ({ ok: status < 400, status, json: async () => body });
    const inventoryA = {
        customer_id: 'cust-a', state: 'VERIFIED', verified_revision_id: 'rev-2',
        verified_age_days: 4, max_age_days: 90,
        counts: { bindings: 2, log_sources: 7, field_mappings: 5, verified_field_mappings: 2 },
        revisions: [
            { id: 'rev-3', revision: 3, status: 'DRAFT', created_at: '2026-11-25T10:00:00Z', created_by: 'analyst_a', verified_at: null },
            { id: 'rev-2', revision: 2, status: 'VERIFIED', created_at: '2026-11-20T10:00:00Z', created_by: 'analyst_a', verified_at: '2026-11-21T09:00:00Z' },
            { id: 'rev-1', revision: 1, status: 'REJECTED', created_at: '2026-11-19T10:00:00Z', created_by: 'analyst_a', verified_at: '2026-11-20T09:00:00Z' },
        ],
    };
    const inventoryB = {
        customer_id: 'cust-b', state: 'NONE', verified_revision_id: null, verified_age_days: null,
        max_age_days: 90,
        counts: { bindings: 0, log_sources: 0, field_mappings: 0, verified_field_mappings: 0 },
        revisions: [],
    };
    const inventoryDraft = {
        customer_id: 'cust-draft', state: 'DRAFT_ONLY', verified_revision_id: null, verified_age_days: null,
        max_age_days: 90,
        counts: { bindings: 1, log_sources: 2, field_mappings: 1, verified_field_mappings: 0 },
        revisions: [{ id: 'rev-draft', revision: 1, status: 'DRAFT', created_at: '2026-11-24T10:00:00Z', created_by: 'analyst_a', verified_at: null }],
    };
    const inventoryMixed = {
        customer_id: 'cust-mixed', state: 'DRAFT_ONLY', verified_revision_id: null, verified_age_days: null,
        max_age_days: 90,
        counts: { bindings: 1, log_sources: 1, field_mappings: 4, verified_field_mappings: 1 },
        revisions: [{ id: 'rev-m2', revision: 2, status: 'DRAFT', created_at: '2026-11-25T10:00:00Z', created_by: 'analyst_a', verified_at: null }],
    };
    const inventoryStale = {
        customer_id: 'cust-stale', state: 'STALE', verified_revision_id: 'rev-s', verified_age_days: 120,
        max_age_days: 90,
        counts: { bindings: 1, log_sources: 1, field_mappings: 1, verified_field_mappings: 1 },
        revisions: [{ id: 'rev-s', revision: 1, status: 'VERIFIED', created_at: '2026-07-01T10:00:00Z', created_by: 'analyst_a', verified_at: '2026-07-02T09:00:00Z' }],
    };
    const inventoryRejected = {
        customer_id: 'cust-rejected', state: 'NONE', verified_revision_id: null, verified_age_days: null,
        max_age_days: 90,
        counts: { bindings: 0, log_sources: 0, field_mappings: 0, verified_field_mappings: 0 },
        revisions: [{ id: 'rev-r1', revision: 1, status: 'REJECTED', created_at: '2026-11-20T10:00:00Z', created_by: 'analyst_a', verified_at: '2026-11-21T09:00:00Z' }],
    };
    const inventoryRejectedNewer = {
        customer_id: 'cust-rejected-newer', state: 'DRAFT_ONLY', verified_revision_id: null, verified_age_days: null,
        max_age_days: 90,
        counts: { bindings: 2, log_sources: 1, field_mappings: 3, verified_field_mappings: 1 },
        revisions: [
            { id: 'rev-r3', revision: 3, status: 'REJECTED', created_at: '2026-11-25T10:00:00Z', created_by: 'analyst_a', verified_at: '2026-11-26T09:00:00Z' },
            { id: 'rev-r2', revision: 2, status: 'DRAFT', created_at: '2026-11-24T10:00:00Z', created_by: 'analyst_a', verified_at: null },
        ],
    };
    const revisionA = {
        id: 'rev-2', revision: 2, status: 'VERIFIED', created_at: '2026-11-20T10:00:00Z',
        created_by: 'analyst_a', verified_at: '2026-11-21T09:00:00Z', verified_by: 'verifier',
        source_note: 'Synthetic console walkthrough',
        bindings: [{ instance_id: 'i-1', instance_name: 'Synthetic Console 1', domain_id: 'd-1', domain_name: 'Domain 1' }],
        log_sources: [{ log_source_type_id: 'ls-1', log_source_name: 'Synthetic DSM', dsm_name: 'DSM', dsm_version: '7.5' }],
        event_categories: [{ event_category_id: 'ec-1', category_key: 'auth', name: 'Authentication' }],
        field_mappings: [
            { instance_id: 'i-1', concept: 'process_name', qradar_field: 'Image', field_kind: 'EVENT_FIELD', verification_status: 'VERIFIED' },
            { instance_id: 'i-1', concept: 'user_name', qradar_field: 'UserName', field_kind: 'EVENT_FIELD', verification_status: 'UNVERIFIED' },
        ],
        telemetry: [{ instance_id: 'i-1', domain_id: 'd-1', state: 'PARTIAL', retention_days: 30,
            observed_from: '2026-09-01', observed_to: '2026-11-20', note: 'process creation only' }],
    };
    window.fetch = async (path, options = {}) => {
        assert(path.startsWith('/api/mssp/'), 'unexpected origin: ' + path);
        assert.equal(options.cache, 'no-store');
        calls.push(path);
        const actor = user?.id;
        if (!actor) return response(401, { detail: 'Authentication required' });
        if (path.endsWith('registry/context')) return response(200, { user_id: actor, can_create: true, can_administer: false });
        if (path.includes('customers?')) {
            if (listForbidden) {
                listForbidden = false;
                return response(403, { detail: 'List detail must not be shown' });
            }
            const offset = Number(path.match(/[?&]offset=(\d+)/)[1] || 0);
            const body = offset === 0 ? customerPage
                : offset === 50 ? { items: [{ id: 'cust-page2', display_name: 'Page Two ' + (++pageFiftySerial), revision: 1 }], total: customerPage.total }
                : { items: [{ id: 'cust-page3', display_name: 'Page Three', revision: 1 }], total: customerPage.total };
            if (customerHold.has(offset)) {
                customerHold.delete(offset);
                return new Promise(resolve => { customerReleases.set(offset, () => resolve(response(200, body))); });
            }
            return response(200, body);
        }
        const inventory = path.match(/^\/api\/mssp\/customers\/([^/]+)\/inventory$/);
        if (inventory) {
            const id = decodeURIComponent(inventory[1]);
            if (id === 'cust-a' && holdA) {
                holdA = false;
                return new Promise(resolve => { releaseA = () => resolve(response(200, inventoryA)); });
            }
            if (id === 'cust-a') return response(200, inventoryA);
            if (id === 'cust-b') return response(200, inventoryB);
            if (id === 'cust-draft') return response(200, inventoryDraft);
            if (id === 'cust-mixed') return response(200, inventoryMixed);
            if (id === 'cust-stale') return response(200, inventoryStale);
            if (id === 'cust-rejected') return response(200, inventoryRejected);
            if (id === 'cust-rejected-newer') return response(200, inventoryRejectedNewer);
            if (id === 'cust-forbidden') return response(403, { detail: 'Internal grant detail' });
            if (id === 'cust-invalid') return response(422, { detail: 'Raw validation detail' });
            return response(404, { detail: 'Customer not found' });
        }
        const revision = path.match(/\/inventory\/revisions\/([^/?]+)/);
        if (revision) {
            return revision[1] === 'rev-2' ? response(200, revisionA) : response(404, { detail: 'Inventory revision not found' });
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
    window.eval(fs.readFileSync(require.resolve('./customer-context.js'), 'utf8'));
    assert(get('customer-inventory-nav').hidden);
    await waitFor(() => !get('customer-inventory-nav').hidden);

    await window.CustomerContextUI.openInventory();
    await waitFor(() => get('inventory-customers-message').textContent.includes('No assigned customers'));
    assert(get('inventory-summary').hidden);
    assert(get('inventory-pager').hidden);
    button('Close').click();

    customerPage = {
        items: [
            { id: 'cust-a', display_name: 'Synthetic A', revision: 1 },
            { id: 'cust-b', display_name: 'Synthetic B', revision: 1 },
            { id: 'cust-foreign', display_name: 'Foreign', revision: 1 },
            { id: 'cust-missing', display_name: 'Missing', revision: 1 },
            { id: 'cust-draft', display_name: 'Draft Only', revision: 1 },
            { id: 'cust-mixed', display_name: 'Mixed Draft', revision: 1 },
            { id: 'cust-stale', display_name: 'Stale', revision: 1 },
            { id: 'cust-rejected', display_name: 'Rejected Only', revision: 1 },
            { id: 'cust-rejected-newer', display_name: 'Rejected Newer', revision: 1 },
            { id: 'cust-forbidden', display_name: 'Forbidden', revision: 1 },
            { id: 'cust-invalid', display_name: 'Invalid', revision: 1 },
        ],
        total: 120,
    };
    await window.CustomerContextUI.openInventory();
    await waitFor(() => get('inventory-customers').textContent.includes('Synthetic A'));

    holdA = true;
    get('inventory-customers').querySelector('button').click();
    await waitFor(() => get('inventory-message').textContent.includes('Loading'));
    assert(get('inventory-summary').hidden);
    releaseA();
    await waitFor(() => get('inventory-summary').textContent.includes('State: VERIFIED'));
    const summary = get('inventory-summary').textContent.toLowerCase();
    assert(summary.includes('2 of 5'), 'verified mappings must be reported as a count, not a ratio of coverage');
    assert(!summary.includes('100'), 'no percentage may be rendered');
    assert(!summary.includes('full coverage'), 'no full-coverage claim may be rendered');
    assert(summary.includes('not a coverage percentage'));
    assert(get('inventory-summary').textContent.includes('verified 4 days ago'));
    assert(get('inventory-summary').textContent.includes('maximum age 90 days'));
    assert(get('inventory-summary').textContent.includes('Counts recorded in revision 2.'), 'counts must name the verified revision');
    assert(!get('inventory-summary').textContent.includes('unverified draft'));

    const revisionButton = [...get('inventory-summary').querySelectorAll('button')]
        .find(node => node.textContent.startsWith('Revision 2'));
    assert(revisionButton, 'revision history must be listed');
    revisionButton.click();
    await waitFor(() => get('inventory-detail').textContent.includes('process_name'));
    const detail = get('inventory-detail').textContent;
    assert(detail.includes('Image'));
    assert(detail.includes('VERIFIED'));
    assert(detail.includes('UNVERIFIED'));
    assert(detail.includes('process creation only'));

    const before = calls.length;
    button('Foreign').click();
    await waitFor(() => calls.length > before && get('inventory-message').textContent === NOT_FOUND);
    const foreign = get('inventory-message').textContent;
    const beforeMissing = calls.length;
    button('Missing').click();
    await waitFor(() => calls.length > beforeMissing && get('inventory-message').textContent === NOT_FOUND);
    assert.equal(get('inventory-message').textContent, foreign);
    assert(!get('inventory-message').textContent.includes('cust-'));
    assert(get('inventory-summary').hidden);

    button('Synthetic B').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: NONE'));
    assert(get('inventory-summary').textContent.includes('No inventory revision has been recorded'));
    assert(get('inventory-summary').textContent.includes('0 of 0'));

    button('Draft Only').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: DRAFT_ONLY'));
    const draft = get('inventory-summary').textContent;
    assert(draft.includes('Only a draft revision exists; no revision is verified.'));
    assert(!draft.includes('No inventory revision has been recorded'));
    assert(draft.includes('No verified revision'));
    assert(draft.includes('Bindings'));
    assert(draft.includes('0 of 1'));
    assert(draft.includes('Revision 1 · DRAFT'));
    assert(draft.includes('Counts recorded in unverified draft revision 1.'));

    button('Mixed Draft').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: DRAFT_ONLY'));
    assert(get('inventory-summary').textContent.includes('Counts recorded in unverified draft revision 2.'));

    button('Stale').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: STALE'));
    const stale = get('inventory-summary').textContent;
    assert(stale.includes('older than the maximum age'));
    assert(stale.includes('verified 120 days ago; maximum age 90 days'));
    assert(stale.includes('Counts recorded in revision 1.'));

    button('Rejected Only').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: NONE'));
    const rejected = get('inventory-summary').textContent;
    assert(rejected.includes('No inventory revision has been recorded'));
    assert(rejected.includes('No revision recorded; counts are zero.'));
    assert(!rejected.includes('Counts recorded in'), 'a rejected revision must not be named as the counts source');

    button('Rejected Newer').click();
    await waitFor(() => get('inventory-summary').textContent.includes('State: DRAFT_ONLY'));
    const rejectedNewer = get('inventory-summary').textContent;
    assert(rejectedNewer.includes('Counts recorded in unverified draft revision 2.'));
    assert(!rejectedNewer.includes('revision 3'), 'the newer rejected revision is not the counts source');

    button('Forbidden').click();
    await waitFor(() => get('inventory-message').textContent === NO_ACCESS);
    assert(!get('inventory-message').textContent.includes('Internal grant detail'));
    button('Invalid').click();
    await waitFor(() => get('inventory-message').textContent === REJECTED);
    assert(!get('inventory-message').textContent.includes('Raw validation detail'));

    get('inventory-next').click();
    await waitFor(() => get('inventory-page').textContent.includes('51–51 / 120'));
    assert(get('inventory-customers').textContent.includes('Page Two'));

    customerHold.add(100);
    const beforeHold = calls.length;
    get('inventory-next').click();
    await waitFor(() => calls.length === beforeHold + 1 && customerReleases.has(100));
    const beforeBack = calls.length;
    get('inventory-previous').click();
    await waitFor(() => calls.length === beforeBack + 1 && get('inventory-customers').textContent.includes('Page Two 2'));
    customerReleases.get(100)();
    await new Promise(resolve => setTimeout(resolve, 10));
    assert(!get('inventory-customers').textContent.includes('Page Three'), 'a late customer page must not repaint');
    assert(get('inventory-customers').textContent.includes('Page Two 2'));
    get('inventory-previous').click();
    await waitFor(() => get('inventory-customers').textContent.includes('Synthetic A'));

    holdA = true;
    button('Synthetic A').click();
    await waitFor(() => get('inventory-message').textContent.includes('Loading'));
    get('inventory-next').click();
    releaseA();
    user = { id: 'bravo' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('customer-inventory-nav').hidden);
    assert.equal(get('inventory-summary').textContent, '');
    assert(!window.document.body.textContent.includes('State: VERIFIED'));
    assert(!window.document.body.textContent.includes('Synthetic A'));
    await window.CustomerContextUI.openInventory();
    await waitFor(() => get('inventory-customers').textContent.includes('Synthetic A'));
    const lastCustomers = calls.filter(path => path.includes('customers?')).at(-1);
    assert(lastCustomers.includes('offset=0'), 'identity change must reset the customer page offset');
    assert.equal(get('inventory-pager').hidden, false);

    listForbidden = true;
    get('inventory-next').click();
    await waitFor(() => get('inventory-customers-message').textContent === NO_ACCESS);
    assert(!get('inventory-customers-message').textContent.includes('List detail must not be shown'));
    assert(get('inventory-pager').hidden, 'a list error must hide the stale pager');

    console.log(`Inventory UI: PASS (${calls.length} scoped requests; empty, loading, counts, revision detail, uniform 404, NONE, late identity response, no persistence)`);
    dom.window.close();
}

run().catch(error => { console.error(error); process.exitCode = 1; });
