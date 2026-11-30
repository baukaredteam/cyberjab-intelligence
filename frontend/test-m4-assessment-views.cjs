const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

async function run() {
    const dom = new JSDOM('<button id="customer-inventory-nav"></button><button id="pir-management-nav"></button>',
        { runScripts: 'outside-only', url: 'http://localhost' });
    const w = dom.window;
    w.MantisAuth = { getUser: () => ({ id: 'analyst' }) };
    w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event('close')); };
    const calls = [];
    const response = data => ({ ok: true, status: 200, json: async () => data });
    w.fetch = async path => {
        calls.push(path);
        if (path.endsWith('registry/context')) return response({ user_id: 'analyst' });
        if (path.includes('customers?')) return response({ items: [{ id: 'a', display_name: 'A' }, { id: 'b', display_name: 'B' }], total: 2 });
        if (path.includes('/assessments?')) return response({ items: [{ id: path.includes('/a/') ? '<img src=x>' : 'B-only',
            business_impact: { recorded: null, effective: 'UNKNOWN', reason_code: 'BUSINESS_IMPACT_UNRECORDED' },
            assessment_overall: 'UNKNOWN', inventory_revision_state: 'NONE', reason_codes: ['INVENTORY_MISSING'], recorded: {}, effective: {} }], total: path.includes('/a/') ? 51 : 1 });
        if (path.endsWith('/inventory')) return response({ state: 'NONE', revisions: [], max_age_days: 90,
            counts: { bindings: 0, log_sources: 0, field_mappings: 0, verified_field_mappings: 0 } });
        throw Error('Unexpected request ' + path);
    };
    w.eval(fs.readFileSync('frontend/customer-context.js', 'utf8'));
    const tick = async () => { for (let i = 0; i < 8; i++) await new Promise(resolve => setTimeout(resolve, 0)); };
    await tick(); await w.CustomerContextUI.openInventory(); await tick();
    const dialog = w.document.querySelector('#customer-inventory-dialog');
    dialog.querySelector('[data-customer-id="a"]').click(); await tick();
    const host = dialog.querySelector('#customer-assessments');
    assert.match(host.textContent, /BUSINESS_IMPACT_UNRECORDED/);
    assert.match(host.textContent, /INVENTORY_MISSING/);
    assert.match(host.textContent, /<img src=x>/);
    assert.equal(host.querySelector('img'), null);
    host.querySelector('[name="business_impact_effective"]').value = 'UNKNOWN';
    host.querySelector('[name="business_impact_recorded"]').value = 'MATCHED';
    host.querySelector('form').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })); await tick();
    assert(calls.some(path => path.includes('business_impact_effective=UNKNOWN')));
    assert(calls.some(path => path.includes('business_impact_recorded=MATCHED')));
    assert.equal(host.querySelector('[name="since"]').type, 'date');
    assert.equal(host.querySelector('[name="until"]').type, 'date');
    host.querySelector('[name="since"]').value = '2026-11-28';
    host.querySelector('[name="until"]').value = '2026-11-29';
    host.querySelector('form').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })); await tick();
    const dateCall = calls.find(path => path.includes('since='));
    const dateParams = new URLSearchParams(dateCall.slice(dateCall.indexOf('?')));
    assert.equal(dateParams.get('since'), '2026-11-28');
    assert.equal(dateParams.get('until'), '2026-11-29');
    assert.doesNotMatch(dateParams.get('since'), /[TZ]/);
    [...host.querySelectorAll('button')].find(button => button.textContent === 'Next assessments').click(); await tick();
    assert(calls.some(path => path.includes('/a/assessments?') && path.includes('offset=50')));
    dialog.querySelector('[data-customer-id="b"]').click(); await tick();
    assert.match(host.textContent, /B-only/);
    assert.doesNotMatch(host.textContent, /<img src=x>/);
    console.log('M4 assessment views: PASS (filters, unrecorded impact, XSS text, customer switch)');
    dom.window.close();
    await testLineage();
}

async function testLineage() {
    const dom = new JSDOM('<button id="evidence-library-nav"></button>', { runScripts: 'outside-only', url: 'http://localhost' });
    const w = dom.window;
    w.MantisAuth = { getUser: () => ({ id: 'analyst' }) };
    w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event('close')); };
    const response = (status, data) => ({ ok: status < 400, status, json: async () => data });
    const origin = { origin_key: 'provider:threadlinqs', origin_kind: 'PROVIDER', label: '<img src=x>', review_state: 'ACCEPTED' };
    let expired = false;
    let postedImpact = null;
    const detail = { id: 'ev1', title: 'Synthetic evidence', state: 'ACTIVE', claims: [{ id: 'c1', subject_value: 'Threat', predicate: 'uses', object_value: 'T1059' }], fields: {} };
    w.fetch = async (path, options = {}) => {
        if (path.endsWith('registry/context')) return response(200, { user_id: 'analyst' });
        if (path.includes('intel/evidence?')) return response(200, { items: [detail], total: 1 });
        if (path.endsWith('/versions')) return response(200, { items: [] });
        if (path.endsWith('/origins')) return options.method === 'POST' ? response(409, {}) : response(200, { display_effective: origin, counting_effective: origin, assignments: [] });
        if (path.endsWith('/corroboration')) return expired ? response(401, {}) : response(200, { basis: 'DISTINCT_ORIGINS', independent_lines: 1,
            proposition: { subject_value: 'Threat' }, origins: [{ origin_key: 'provider:threadlinqs', origin_kind: 'PROVIDER', evidence_ids: ['ev1'], truncated: false }],
            excluded: { claims_not_accepted: 2, claims_on_superseded_records: 1 }, truncated: false });
        if (path.endsWith('/intel/evidence/ev1')) return response(200, detail);
        if (path.includes('customers?')) return response(200, { items: [{ id: 'a', display_name: 'Synthetic A' }], total: 1 });
        if (path.includes('/pirs?')) return response(200, { items: [{ id: 'pir1', status: 'ACTIVE', active_revision: { decision: 'Synthetic PIR' } }] });
        if (path.includes('/relevance')) {
            if (options.method === 'POST') { postedImpact = JSON.parse(options.body); return response(201, {}); }
            return response(200, { items: [], total: 0, evidence: {} });
        }
        return response(200, { items: [], total: 0 });
    };
    w.eval(fs.readFileSync('frontend/evidence-library.js', 'utf8'));
    const tick = async () => { for (let i = 0; i < 10; i++) await new Promise(resolve => setTimeout(resolve, 0)); };
    await tick(); await w.EvidenceLibraryUI.open(); await tick();
    w.document.querySelector('.evidence-open').click(); await tick();
    const host = [...w.document.querySelectorAll('.evidence-relevance')].find(node => node.textContent.includes('Origin and corroboration'));
    const customer = w.document.querySelector('#evidence-relevance-customer');
    customer.value = 'a'; customer.dispatchEvent(new w.Event('change')); await tick();
    const set = (id, value) => { w.document.querySelector('#' + id).value = value; };
    set('evidence-relevance-pir', 'pir1');
    set('evidence-relevance-applicability', 'MATCHED');
    set('evidence-relevance-pir_alignment', 'ALIGNED');
    set('evidence-relevance-telemetry_feasibility', 'AVAILABLE');
    set('evidence-relevance-rationale', 'Synthetic relevance');
    set('evidence-business-impact', 'NOT_MATCHED');
    set('evidence-business-element', 'PROCESS');
    const relevanceForm = w.document.querySelector('.evidence-relevance-form');
    relevanceForm.dispatchEvent(new w.Event('submit', { cancelable: true })); await tick();
    assert.equal(postedImpact, null, 'business rationale is required');
    set('evidence-business-rationale', 'Synthetic impact');
    relevanceForm.dispatchEvent(new w.Event('submit', { cancelable: true })); await tick();
    assert.deepEqual(postedImpact, { pir_id: 'pir1', applicability: 'MATCHED', pir_alignment: 'ALIGNED',
        telemetry_feasibility: 'AVAILABLE', rationale: 'Synthetic relevance', business_impact: 'NOT_MATCHED',
        business_element: 'PROCESS', business_impact_rationale: 'Synthetic impact' });
    assert.match(host.textContent, /provider:threadlinqs/);
    assert.match(host.textContent, /No assignments recorded/);
    assert.match(host.textContent, /<img src=x>/);
    assert.equal(host.querySelector('img'), null);
    const select = host.querySelector('#evidence-corroboration-claim');
    select.value = 'c1'; select.dispatchEvent(new w.Event('change')); await tick();
    assert.match(host.textContent, /Independent lines: 1/);
    assert.match(host.textContent, /DISTINCT_ORIGINS/);
    const form = host.querySelector('form');
    form.querySelector('[name=origin_key]').value = 'vendor:one';
    form.querySelector('[name=origin_kind]').value = 'VENDOR_REPORT';
    form.querySelector('[name=label]').value = 'Example';
    form.querySelector('[name=note]').value = 'Synthetic note';
    form.dispatchEvent(new w.Event('submit', { cancelable: true })); await tick();
    assert.match(host.textContent, /Origin conflict/);
    assert.equal(form.querySelector('[name=note]').value, 'Synthetic note');
    expired = true;
    select.dispatchEvent(new w.Event('change')); await tick();
    assert.equal(w.document.querySelector('#evidence-library-nav').hidden, true);
    console.log('M4 lineage views: PASS (default, XSS text, corroboration, retained 409 form)');
    dom.window.close();
}
run().catch(error => { console.error(error); process.exitCode = 1; });
