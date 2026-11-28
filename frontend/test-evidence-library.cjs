// Headless check of the read-only Evidence Library: list, filters, paging, card states, safe text.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

const NOT_FOUND = 'Evidence record is not available.';
const UNAVAILABLE = 'The evidence library is unavailable.';
const NO_ACCESS = 'You do not have access to the evidence library.';
const REJECTED = 'The request was rejected.';

async function run() {
    const dom = new JSDOM('<!doctype html><body><button id="evidence-library-nav" hidden>Evidence Library</button></body>',
        { runScripts: 'outside-only', url: 'http://localhost' });
    const { window } = dom;
    let user = null;
    const calls = [];
    let total = 120;
    const held = new Map();
    const releases = new Map();
    const heldDetail = new Set();
    const detailReleases = new Map();
    const failure = { type: null };
    for (const name of ['localStorage', 'sessionStorage', 'indexedDB', 'caches']) {
        Object.defineProperty(window, name, { get() { throw new Error('Evidence UI must not access browser persistence: ' + name); } });
    }
    window.MantisAuth = { getUser: () => user };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event('close')); };
    const response = (status, body) => ({ ok: status < 400, status, json: async () => body });

    const IDS = ['id-active', 'id-locked', 'id-tombstoned', 'id-injected', 'id-error', 'id-missing',
        'id-js-url', 'id-data-url', 'id-rel-url', 'id-https-url', 'id-secret-error', 'id-unauthorized',
        'id-http-url', 'id-versions-401'];
    const listItem = (index, type) => ({
        id: IDS[index] || `id-${index}`,
        object_type: type || 'THREAT',
        external_id: 'TL-2026-' + String(index).padStart(4, '0'),
        version: 1 + (index % 3), is_current: true,
        title: type ? `${type} result ${index}` : `Synthetic threat ${index}.`,
        retrieved_at: '2026-11-26T12:00:00Z', trust_level: 'UNTRUSTED_EXTERNAL',
        attribution: 'threadlinqs; https://intel.threadlinqs.com/threat/TL-2026-' + String(index).padStart(4, '0'),
        state: 'ACTIVE',
    });
    const page = (offset, type) => {
        const count = Math.max(0, Math.min(50, total - offset));
        return { items: Array.from({ length: count }, (_, index) => listItem(offset + index, type)),
            total, limit: 50, offset };
    };

    const active = {
        id: 'id-active', object_type: 'THREAT', provider_id: 'threadlinqs', tool_name: 'get_threat',
        external_id: 'TL-2026-0002', version: 2, is_current: true,
        title: 'Synthetic loader campaign', summary: 'Synthetic loader activity used for mapping tests.',
        body: 'Line one.\nLine two.', fields: { severity: 'critical', category: 'APT' },
        source_url: 'https://intel.threadlinqs.com/threat/TL-2026-0002',
        attribution: 'threadlinqs; https://intel.threadlinqs.com/threat/TL-2026-0002',
        published_at: '2026-11-18T08:00:00Z', provider_updated_at: '2026-11-24T09:30:00Z',
        retrieved_at: '2026-11-26T12:00:00Z', as_of: '2026-11-26T12:00:00Z',
        freshness: { freshness: [{ source: 'threats', status: 'ok' }], truncated: [], partial: [], notes: [] },
        license_class: 'QUOTE_CITE_ATTRIBUTION', truncated: false, trust_level: 'UNTRUSTED_EXTERNAL',
        state: 'ACTIVE', import_run_id: 'run-1', supersedes_id: null, retention_until: null,
        created_at: '2026-11-26T12:00:00Z', deleted_at: null, deleted_by: null, content_hash: 'abc123',
        claims: [
            { id: 'c1', subject_type: 'THREAT', subject_value: 'THREAT:tl-2026-0002', predicate: 'uses_technique',
                object_type: 'TECHNIQUE', object_value: 'T1486', provider_basis: 'source_label',
                extraction_method: 'ADAPTER_DIRECT', review_state: 'ACCEPTED', created_at: '2026-11-26T12:00:00Z' },
            { id: 'c2', subject_type: 'THREAT', subject_value: 'THREAT:tl-2026-0002', predicate: 'associated_with_actor_label',
                object_type: 'ACTOR_LABEL', object_value: 'Synthetic Bear', provider_basis: 'source_label',
                extraction_method: 'ADAPTER_DIRECT', review_state: 'PROPOSED', created_at: '2026-11-26T12:00:00Z' },
        ],
    };
    const records = {
        'id-active': active,
        'id-locked': { ...active, id: 'id-locked', external_id: 'TL-2026-0003', state: 'LOCKED',
            title: 'Synthetic locked threat', summary: 'LOCKED-SUMMARY-MUST-NOT-RENDER',
            body: 'LOCKED-BODY-MUST-NOT-RENDER', fields: {}, claims: [] },
        'id-tombstoned': { ...active, id: 'id-tombstoned', external_id: 'TL-2026-0004', state: 'TOMBSTONED',
            title: '', summary: '', body: null, fields: {}, claims: [],
            deleted_at: '2026-11-27T10:00:00Z', deleted_by: 'admin' },
        'id-injected': { ...active, id: 'id-injected', title: '<img src=x onerror="window.__pwned=1">Provider title',
            summary: '<script>window.__pwned=1</script>', body: 'Safe plain body', claims: [] },
        'id-js-url': { ...active, id: 'id-js-url', title: 'Javascript source', claims: [],
            source_url: 'javascript:window.__pwned=1' },
        'id-data-url': { ...active, id: 'id-data-url', title: 'Data source', claims: [],
            source_url: 'data:text/html,<script>window.__pwned=1</script>' },
        'id-rel-url': { ...active, id: 'id-rel-url', title: 'Relative source', claims: [],
            source_url: '/relative/path' },
        'id-https-url': { ...active, id: 'id-https-url', title: 'Https source', claims: [],
            source_url: 'https://intel.threadlinqs.com/threat/TL-2026-0009' },
        'id-http-url': { ...active, id: 'id-http-url', title: 'Http source', claims: [],
            source_url: 'http://intel.threadlinqs.com/threat/TL-2026-0010' },
        'id-versions-401': { ...active, id: 'id-versions-401', external_id: 'TL-2026-0013',
            title: 'Versions unauthorized', claims: [] },
    };
    const versionItem = (record, overrides = {}) => ({
        id: record.id, version: record.version, is_current: true, state: record.state,
        content_hash: record.content_hash, retrieved_at: record.retrieved_at, as_of: record.as_of,
        truncated: Boolean(record.truncated), supersedes_id: record.supersedes_id ?? null,
        import_run_id: record.import_run_id, created_at: record.created_at, ...overrides,
    });
    const histories = {
        'id-active': [
            versionItem(active, { supersedes_id: 'id-active-v1' }),
            versionItem(active, { id: 'id-active-v1', version: 1, is_current: false,
                retrieved_at: '2026-11-20T08:00:00Z', supersedes_id: null, truncated: true }),
        ],
        'id-data-url': [
            versionItem(records['id-data-url'], { version: 42, retrieved_at: '2020-07-07T07:07:07Z' }),
            versionItem(records['id-data-url'], { id: 'id-data-url-v1', version: 41, is_current: false,
                retrieved_at: '2020-07-06T07:07:07Z', supersedes_id: null }),
        ],
    };
    const historyFor = id => histories[id] || (records[id] ? [versionItem(records[id])] : []);
    const versionsFailure = new Map([['id-rel-url', 500], ['id-https-url', 404],
        ['id-versions-401', 401]]);
    const heldVersions = new Set();
    const versionReleases = new Map();
    const CUSTOMERS = [
        { id: 'cust-alpha', display_name: 'Alpha Bank' },
        { id: 'cust-bravo', display_name: 'Bravo Retail' },
        { id: 'cust-denied', display_name: 'Denied Customer' },
        { id: 'cust-invalid', display_name: 'Invalid Customer' },
        { id: 'cust-down', display_name: 'Unavailable Customer' },
        { id: 'cust-expired', display_name: 'Expired Session' },
    ];
    const PIRS = {
        'cust-alpha': [{ id: 'pir-alpha', status: 'ACTIVE',
            active_revision: { id: 'rev-alpha', decision: 'Alpha ransomware access', priority: 'HIGH' } }],
        'cust-bravo': [{ id: 'pir-bravo', status: 'ACTIVE',
            active_revision: { id: 'rev-bravo', decision: 'Bravo phishing campaign', priority: 'MEDIUM' } }],
        'cust-denied': [], 'cust-invalid': [], 'cust-down': [], 'cust-expired': [],
    };
    const INSTANCES = [
        { id: 'inst-one', display_name: 'Synthetic Console 1', status: 'ACTIVE',
            domains: [{ id: 'dom-one', name: 'Events', status: 'ACTIVE' },
                { id: 'dom-retired', name: 'Old domain', status: 'RETIRED' }],
            log_sources: [{ id: 'ls-one', name: 'Windows Security', status: 'ACTIVE' }],
            event_categories: [{ id: 'cat-one', name: 'Authentication', status: 'ACTIVE' }],
            custom_properties: [] },
        { id: 'inst-retired', display_name: 'Retired Console', status: 'RETIRED',
            domains: [], log_sources: [], event_categories: [], custom_properties: [] },
    ];
    const assessment = (overrides) => ({
        id: 'rel-1', customer_id: 'cust-alpha', pir_revision_id: 'rev-alpha',
        evidence_record_id: 'id-active', claim_id: null, supersedes_id: null,
        rationale: 'ALPHA-ONLY rationale for the tagged source.', inventory_revision_id: 'inv-alpha',
        inventory_revision_state: 'VERIFIED', telemetry_scope: null,
        recorded: { applicability: 'MATCHED', pir_alignment: 'ALIGNED', telemetry_feasibility: 'AVAILABLE' },
        effective: { applicability: 'MATCHED', pir_alignment: 'ALIGNED', telemetry_feasibility: 'UNKNOWN' },
        overall: 'PARTIALLY_MATCHED', reason_code: 'TELEMETRY_UNOBSERVED',
        reason_codes: ['TELEMETRY_UNOBSERVED'], created_at: '2026-11-27T10:00:00Z',
        created_by: 'alpha-analyst', ...overrides,
    });
    const ASSESSMENTS = {
        'cust-alpha': [
            assessment({}),
            assessment({ id: 'rel-2', customer_id: 'cust-alpha',
                rationale: '<script>window.__pwned=1</script>Provider rationale',
                overall: 'UNKNOWN', inventory_revision_state: 'STALE',
                reason_codes: ['INVENTORY_STALE', 'PIR_NOT_ACTIVE'] }),
        ],
        'cust-bravo': [assessment({ id: 'rel-bravo', customer_id: 'cust-bravo',
            pir_revision_id: 'rev-bravo', evidence_record_id: 'id-active',
            rationale: 'BRAVO-ONLY rationale: no telemetry observed.',
            recorded: { applicability: 'NOT_MATCHED', pir_alignment: 'NOT_ALIGNED', telemetry_feasibility: 'UNKNOWN' },
            effective: { applicability: 'NOT_MATCHED', pir_alignment: 'NOT_ALIGNED', telemetry_feasibility: 'UNKNOWN' },
            overall: 'NOT_MATCHED', reason_codes: ['TELEMETRY_UNOBSERVED'] })],
    };
    const relevanceBody = (customerId, evidence) => ({
        evidence: {
            id: evidence.id, provider_id: evidence.provider_id, tool_name: evidence.tool_name,
            object_type: evidence.object_type, external_id: evidence.external_id,
            version: evidence.version, title: evidence.title, state: evidence.state,
            content_hash: evidence.content_hash, as_of: evidence.as_of,
            retrieved_at: evidence.retrieved_at, freshness: evidence.freshness,
            source_url: evidence.source_url, license_class: evidence.license_class,
            attribution: evidence.attribution, truncated: evidence.truncated,
            supersedes_id: evidence.supersedes_id ?? null,
        },
        items: evidence.id === 'id-active' ? (ASSESSMENTS[customerId] || []) : [],
        total: evidence.id === 'id-active' ? (ASSESSMENTS[customerId] || []).length : 0,
    });
    const heldRelevance = new Set();
    const relevanceReleases = new Map();
    const posts = [];
    const heldPost = new Set();
    const postReleases = new Map();

    window.fetch = async (path, options = {}) => {
        assert(path.startsWith('/api/mssp/'), 'unexpected origin: ' + path);
        assert.equal(options.cache, 'no-store');
        if (options.method) {
            assert.equal(options.method, 'POST');
            assert.equal(options.headers['Content-Type'], 'application/json');
        }
        calls.push(path);
        const actor = user?.id;
        if (!actor) return response(401, { detail: 'Authentication required' });
        if (path.endsWith('registry/context')) return response(200, { user_id: actor, can_create: true, can_administer: false });
        if (path.startsWith('/api/mssp/intel/evidence?')) {
            const url = new URL('http://localhost' + path);
            const type = url.searchParams.get('type') || '';
            if (type === failure.type) return response(500, { detail: 'SQLITE_BUSY at internal path' });
            if (type === 'CVE') return response(403, { detail: 'Internal grant detail' });
            if (type === 'ENTITY') return response(409, { detail: 'PROVIDER_SECRET_IN_BODY' });
            if (url.searchParams.get('q') === 'absent') return response(200, { items: [], total: 0, limit: 50, offset: 0 });
            const offset = Number(url.searchParams.get('offset') || 0);
            const body = page(offset, type);
            if (held.has(offset)) {
                held.delete(offset);
                return new Promise(resolve => { releases.set(offset, () => resolve(response(200, body))); });
            }
            return response(200, body);
        }
        if (path === '/api/mssp/customers?limit=100&offset=0') {
            return response(200, { items: CUSTOMERS, total: CUSTOMERS.length });
        }
        const pirsMatch = path.match(/^\/api\/mssp\/customers\/([^/?]+)\/pirs\?limit=50&offset=0$/);
        if (pirsMatch) {
            const customerId = decodeURIComponent(pirsMatch[1]);
            if (!CUSTOMERS.some(customer => customer.id === customerId)) {
                return response(404, { detail: 'Customer not found' });
            }
            const items = PIRS[customerId] || [];
            return response(200, { items, total: items.length });
        }
        if (path === '/api/mssp/qradar/instances') {
            return response(200, { items: INSTANCES, total: INSTANCES.length });
        }
        const relevanceMatch = path.match(
            /^\/api\/mssp\/customers\/([^/?]+)\/evidence\/([^/?]+)\/relevance\?limit=50&offset=0$/);
        const relevancePost = path.match(
            /^\/api\/mssp\/customers\/([^/?]+)\/evidence\/([^/?]+)\/relevance$/);
        if (relevanceMatch || (relevancePost && options.method === 'POST')) {
            const customerId = decodeURIComponent((relevanceMatch || relevancePost)[1]);
            const evidenceId = decodeURIComponent((relevanceMatch || relevancePost)[2]);
            if (customerId === 'cust-expired') return response(401, { detail: 'SESSION_SECRET_IN_BODY' });
            if (customerId === 'cust-denied') return response(403, { detail: 'Internal grant detail' });
            if (customerId === 'cust-invalid') return response(422, { detail: 'VALIDATION_SECRET_IN_BODY' });
            if (customerId === 'cust-down') return response(503, { detail: 'STORAGE_SECRET_IN_BODY' });
            const evidence = records[evidenceId];
            if (!evidence) return response(404, { detail: 'Evidence record not found' });
            if (options.method === 'POST') {
                const body = JSON.parse(options.body);
                posts.push({ path, body });
                if (body.rationale.startsWith('REJECT')) return response(422, { detail: 'REJECT_SECRET_IN_BODY' });
                if (heldPost.has(customerId)) {
                    heldPost.delete(customerId);
                    return new Promise(resolve => {
                        postReleases.set(customerId, () => resolve(response(201, assessment({
                            id: 'rel-created', customer_id: customerId,
                            rationale: body.rationale }))));
                    });
                }
                return response(201, assessment({ id: 'rel-created', customer_id: customerId,
                    rationale: body.rationale }));
            }
            const key = customerId + ':' + evidenceId;
            const body = relevanceBody(customerId, evidence);
            if (heldRelevance.has(key)) {
                heldRelevance.delete(key);
                return new Promise(resolve => {
                    relevanceReleases.set(key, () => resolve(response(200, body)));
                });
            }
            return response(200, body);
        }
        const versionsMatch = path.match(/^\/api\/mssp\/intel\/evidence\/([^?]+)\/versions$/);
        if (versionsMatch) {
            const id = decodeURIComponent(versionsMatch[1]);
            if (!records[id]) return response(404, { detail: 'Evidence record not found' });
            const status = versionsFailure.get(id);
            if (status) return response(status, { detail: 'VERSIONS_SECRET_IN_BODY' });
            if (heldVersions.has(id)) {
                heldVersions.delete(id);
                return new Promise(resolve => {
                    versionReleases.set(id, () => {
                        const items = historyFor(id);
                        resolve(response(200, { items, total: items.length }));
                    });
                });
            }
            const items = historyFor(id);
            return response(200, { items, total: items.length });
        }
        const match = path.match(/^\/api\/mssp\/intel\/evidence\/([^?]+)$/);
        if (match) {
            const id = decodeURIComponent(match[1]);
            if (id === 'id-error') return response(500, { detail: 'SQLITE_BUSY at internal path' });
            if (id === 'id-secret-error') return response(409, { detail: 'PROVIDER_SECRET_IN_BODY' });
            if (id === 'id-unauthorized') return response(401, { detail: 'SESSION_SECRET_IN_BODY' });
            if (heldDetail.has(id)) {
                heldDetail.delete(id);
                return new Promise(resolve => { detailReleases.set(id, () => resolve(response(200, records[id]))); });
            }
            return records[id] ? response(200, records[id]) : response(404, { detail: 'Evidence record not found' });
        }
        return response(404, { detail: 'Not found' });
    };

    const waitFor = async predicate => {
        for (let attempt = 0; attempt < 300; attempt++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 2));
        }
        throw new Error('UI condition was not reached: ' + window.document.body.textContent.slice(0, 500));
    };
    const get = id => window.document.getElementById(id);
    const openRow = title => [...get('evidence-list').querySelectorAll('button')]
        .find(node => node.textContent === title).click();
    const lastListCall = () => calls.filter(path => path.startsWith('/api/mssp/intel/evidence?')).at(-1) || '';

    window.eval(fs.readFileSync(require.resolve('./evidence-library.js'), 'utf8'));
    assert(get('evidence-library-nav').hidden, 'the MSSP entry must stay hidden before workforce identity');
    user = { id: 'analyst' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('evidence-library-nav').hidden);

    get('evidence-library-nav').click();
    await waitFor(() => get('evidence-library-dialog')?.open && get('evidence-list').textContent.includes('Synthetic threat 0.'));
    assert.equal(get('evidence-message').textContent, '', 'a successful list must not leave a status message');
    assert.equal(get('evidence-page').textContent, '1–50 / 120', 'honest pager range');
    assert.equal(get('evidence-previous').disabled, true);
    assert.equal(get('evidence-next').disabled, false);
    const rowText = get('evidence-list').querySelector('tbody tr').textContent;
    for (const value of ['THREAT', 'Synthetic threat 0.', 'TL-2026-0000', '1', '2026-11-26T12:00:00Z',
        'UNTRUSTED_EXTERNAL', 'threadlinqs']) {
        assert(rowText.includes(value), 'list row must show ' + value);
    }

    get('evidence-type').value = 'THREAT';
    get('evidence-type').dispatchEvent(new window.Event('change'));
    await waitFor(() => lastListCall().includes('type=THREAT'));
    assert(lastListCall().includes('offset=0'), 'a filter change must reset the offset');
    assert(!lastListCall().includes('q='), 'a type filter must not invent a search');

    get('evidence-query').value = 'ransom ware&x';
    get('evidence-search').click();
    await waitFor(() => lastListCall().includes('q='));
    const searchPath = new URL('http://localhost' + lastListCall());
    assert.equal(searchPath.searchParams.get('q'), 'ransom ware&x');
    assert.equal(searchPath.searchParams.get('type'), 'THREAT');
    assert.equal(searchPath.searchParams.get('offset'), '0');

    get('evidence-reset').click();
    await waitFor(() => !lastListCall().includes('q=') && !lastListCall().includes('type='));
    assert.equal(get('evidence-query').value, '');

    get('evidence-next').click();
    await waitFor(() => get('evidence-page').textContent === '51–100 / 120');
    assert(lastListCall().includes('offset=50'));
    get('evidence-next').click();
    await waitFor(() => get('evidence-page').textContent === '101–120 / 120');
    assert.equal(get('evidence-next').disabled, true, 'the pager must stop at the real total');
    assert.equal(get('evidence-previous').disabled, false);
    get('evidence-previous').click();
    await waitFor(() => get('evidence-page').textContent === '51–100 / 120');

    held.set(100);
    get('evidence-next').click();
    await waitFor(() => releases.has(100));
    get('evidence-type').value = 'IOC';
    get('evidence-type').dispatchEvent(new window.Event('change'));
    await waitFor(() => get('evidence-list').textContent.includes('IOC result 0'));
    releases.get(100)();
    await new Promise(resolve => setTimeout(resolve, 20));
    assert(get('evidence-list').textContent.includes('IOC result 0'), 'a late list response must not repaint');
    assert(!get('evidence-list').textContent.includes('Synthetic threat 100.'));
    assert(lastListCall().includes('offset=0'), 'a late page must not move the current offset');

    get('evidence-reset').click();
    await waitFor(() => get('evidence-list').textContent.includes('Synthetic threat 0.'));

    openRow('Synthetic threat 0.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Synthetic loader campaign'));
    const card = get('evidence-detail').textContent;
    for (const value of ['TL-2026-0002', 'ACTIVE', 'UNTRUSTED_EXTERNAL', 'threadlinqs', 'get_threat',
        'QUOTE_CITE_ATTRIBUTION', 'abc123', 'run-1', 'Line one.', 'Line two.', 'severity', 'critical',
        'T1486', 'ACCEPTED', 'Synthetic Bear', 'PROPOSED', 'Source URL']) {
        assert(card.includes(value), 'card must show ' + value);
    }
    const sourceLink = get('evidence-detail').querySelector('.evidence-source a');
    assert(sourceLink, 'source_url must be a text link');
    assert.equal(sourceLink.textContent, 'https://intel.threadlinqs.com/threat/TL-2026-0002');
    assert.equal(sourceLink.getAttribute('href'), 'https://intel.threadlinqs.com/threat/TL-2026-0002');

    assert(calls.includes('/api/mssp/intel/evidence/id-active/versions'),
        'opening a card must request its version history separately');
    const versionsNode = get('evidence-detail').querySelector('.evidence-versions');
    assert(versionsNode, 'the card must carry a version history section');
    await waitFor(() => versionsNode.querySelectorAll('tbody tr').length === 2);
    const versionRows = versionsNode.querySelectorAll('tbody tr');
    assert.equal(versionRows[0].children[0].textContent, '2', 'the newest version comes first');
    assert.equal(versionRows[0].children[1].textContent, 'ACTIVE');
    assert.equal(versionRows[0].children[3].textContent, 'Current', 'the current version must be marked');
    assert.equal(versionRows[0].children[5].textContent, 'id-active-v1',
        'the newer version must point at the one it supersedes');
    assert.equal(versionRows[1].children[0].textContent, '1');
    assert.equal(versionRows[1].children[2].textContent, '2026-11-20T08:00:00Z');
    assert.equal(versionRows[1].children[3].textContent, '—', 'an older version is not current');
    assert.equal(versionRows[1].children[4].textContent, 'Truncated');
    assert.equal(versionsNode.querySelector('a, button'), null,
        'version history is metadata, never a link or an action');
    assert(!versionsNode.textContent.includes('Synthetic loader activity'),
        'version history must not carry provider text');

    openRow('Synthetic threat 6.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Javascript source'));
    assert.equal(get('evidence-detail').querySelector('.evidence-source a'), null,
        'a javascript: source_url must not become an anchor');
    assert(get('evidence-detail').textContent.includes('javascript:window.__pwned=1'),
        'an unsafe source_url stays visible as plain text');
    assert.equal(window.__pwned, undefined);

    heldVersions.add('id-data-url');
    openRow('Synthetic threat 7.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Data source'));
    await waitFor(() => versionReleases.has('id-data-url'));
    assert(get('evidence-detail').textContent.includes('Loading version history…'),
        'loading must be distinct from empty and error');
    assert.equal(get('evidence-detail').querySelector('.evidence-source a'), null,
        'a data: source_url must not become an anchor');
    assert.equal(window.__pwned, undefined);

    openRow('Synthetic threat 8.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Relative source'));
    assert.equal(get('evidence-detail').querySelector('.evidence-source a'), null,
        'a relative source_url must not become an anchor');
    await waitFor(() => get('evidence-detail').querySelector('.evidence-versions')
        ?.textContent.includes(UNAVAILABLE));
    assert(get('evidence-detail-body').textContent.includes('Relative source'),
        'a version history error must keep the card');
    assert(!get('evidence-detail').textContent.includes('VERSIONS_SECRET_IN_BODY'),
        'a version history error body must never reach the DOM');

    openRow('Synthetic threat 9.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Https source'));
    versionReleases.get('id-data-url')();
    await new Promise(resolve => setTimeout(resolve, 20));
    assert(!get('evidence-detail').textContent.includes('2020-07-07T07:07:07Z'),
        'a late version response must not repaint the newer card');
    const httpsLink = get('evidence-detail').querySelector('.evidence-source a');
    assert(httpsLink, 'an https source_url must stay a link');
    assert.equal(httpsLink.getAttribute('href'), 'https://intel.threadlinqs.com/threat/TL-2026-0009');
    await waitFor(() => get('evidence-detail').querySelector('.evidence-versions')
        ?.textContent.includes(NOT_FOUND));
    assert(get('evidence-detail-body').textContent.includes('Https source'),
        'a 404 on version history must keep the card');
    assert(get('evidence-library-dialog').open, 'a 404 on version history must not close the card');

    openRow('Synthetic threat 12.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Http source'));
    const httpLink = get('evidence-detail').querySelector('.evidence-source a');
    assert(httpLink, 'an http source_url must stay a link');
    assert.equal(httpLink.getAttribute('href'), 'http://intel.threadlinqs.com/threat/TL-2026-0010');

    openRow('Synthetic threat 1.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Synthetic locked threat'));
    await waitFor(() => get('evidence-detail').querySelector('.evidence-versions')
        ?.textContent.includes('Only this version'));
    assert.equal(get('evidence-detail').querySelector('.evidence-versions tbody'), null,
        'a single version must not render a history table');
    const lockedCard = get('evidence-detail').textContent;
    assert(lockedCard.includes('Locked by the provider'), 'LOCKED must be shown as locked');
    assert(lockedCard.includes('LOCKED'));
    assert(lockedCard.includes('TL-2026-0003'), 'a locked record must still show its provenance');
    assert(!lockedCard.includes('LOCKED-SUMMARY-MUST-NOT-RENDER'), 'a locked record must not render its summary');
    assert(!lockedCard.includes('LOCKED-BODY-MUST-NOT-RENDER'), 'a locked record must not render its body');
    assert(!get('evidence-detail-body').querySelector('h4')?.textContent.includes('Summary'),
        'a locked card must not show a Summary heading');
    assert(!lockedCard.includes('Body'), 'a locked card must not show a Body heading');

    heldDetail.add('id-active');
    openRow('Synthetic threat 0.');
    await waitFor(() => detailReleases.has('id-active'));
    openRow('Synthetic threat 1.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Synthetic locked threat'));
    detailReleases.get('id-active')();
    await new Promise(resolve => setTimeout(resolve, 20));
    assert(get('evidence-detail-body').textContent.includes('Synthetic locked threat'),
        'a late detail response must not replace the newer card');
    assert(!get('evidence-detail-body').textContent.includes('Synthetic loader campaign'));

    openRow('Synthetic threat 2.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('tombstoned'));
    const tombCard = get('evidence-detail').textContent;
    assert(!tombCard.includes('Synthetic loader campaign'), 'a tombstone must not show purged text');
    assert(tombCard.includes('Text was removed.'));
    assert(tombCard.includes('No claims recorded.'));
    assert(tombCard.includes('2026-11-27T10:00:00Z'), 'a tombstone keeps its deletion metadata');

    openRow('Synthetic threat 3.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Provider title'));
    assert.equal(window.__pwned, undefined, 'provider text must never execute');
    assert.equal(get('evidence-detail').querySelector('img, script'), null, 'provider text must never become markup');
    assert(get('evidence-detail').textContent.includes('<img src=x onerror="window.__pwned=1">Provider title'));

    openRow('Synthetic threat 4.');
    await waitFor(() => get('evidence-detail-body').textContent === UNAVAILABLE);
    assert(!get('evidence-detail').textContent.includes('SQLITE_BUSY'), 'a server error must not leak its body');

    openRow('Synthetic threat 5.');
    await waitFor(() => get('evidence-detail-body').textContent === NOT_FOUND);
    assert(!get('evidence-detail').textContent.includes('id-missing'), 'a 404 must not reveal the identifier');
    assert.notEqual(UNAVAILABLE, NOT_FOUND);

    openRow('Synthetic threat 10.');
    await waitFor(() => get('evidence-detail-body').textContent === REJECTED);
    assert(!window.document.body.textContent.includes('PROVIDER_SECRET_IN_BODY'),
        'a server error body must never reach the DOM');

    get('evidence-type').value = 'ENTITY';
    get('evidence-type').dispatchEvent(new window.Event('change'));
    await waitFor(() => get('evidence-message').textContent === REJECTED);
    assert(!window.document.body.textContent.includes('PROVIDER_SECRET_IN_BODY'),
        'a list error body must never reach the DOM');

    get('evidence-type').value = 'CVE';
    get('evidence-type').dispatchEvent(new window.Event('change'));
    await waitFor(() => get('evidence-message').textContent === NO_ACCESS);
    assert(!get('evidence-message').textContent.includes('Internal grant detail'));
    assert(get('evidence-pager').hidden, 'a list error must hide the stale pager');
    assert(get('evidence-detail').hidden, 'a list error must clear the stale card');

    failure.type = 'ACTOR';
    get('evidence-type').value = 'ACTOR';
    get('evidence-type').dispatchEvent(new window.Event('change'));
    await waitFor(() => get('evidence-message').textContent === UNAVAILABLE);

    get('evidence-reset').click();
    await waitFor(() => get('evidence-list').textContent.includes('Synthetic threat 0.'));
    get('evidence-query').value = 'absent';
    get('evidence-search').click();
    await waitFor(() => get('evidence-message').textContent === 'No evidence matches these filters.');
    assert(get('evidence-list').hidden, 'empty must be distinct from loading and error');
    assert.equal(get('evidence-message').dataset.state, 'empty');

    get('evidence-reset').click();
    await waitFor(() => get('evidence-list').textContent.includes('Synthetic threat 0.'));
    openRow('Synthetic threat 11.');
    await waitFor(() => !get('evidence-library-dialog').open && get('evidence-library-nav').hidden);
    assert(!window.document.body.textContent.includes('SESSION_SECRET_IN_BODY'),
        'a 401 body must never reach the DOM');
    assert(!window.document.body.textContent.includes('Synthetic loader campaign'),
        'a 401 must clear the previous card');

    user = { id: 'analyst' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('evidence-library-nav').hidden);
    get('evidence-library-nav').click();
    await waitFor(() => get('evidence-list').textContent.includes('Synthetic threat 0.'));
    get('evidence-type').value = 'CVE';
    get('evidence-type').dispatchEvent(new window.Event('change'));
    await waitFor(() => get('evidence-message').textContent === NO_ACCESS);

    get('evidence-reset').click();
    await waitFor(() => get('evidence-list').textContent.includes('Synthetic threat 0.'));
    openRow('Synthetic threat 13.');
    await waitFor(() => !get('evidence-library-dialog').open && get('evidence-library-nav').hidden);
    assert(!window.document.body.textContent.includes('VERSIONS_SECRET_IN_BODY'),
        'a versions 401 body must never reach the DOM');
    assert(!window.document.body.textContent.includes('Synthetic loader campaign'),
        'a versions 401 must clear the previous card');

    user = { id: 'bravo' };
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('evidence-library-nav').hidden);
    assert.equal(get('evidence-message').textContent, '', 'an identity change must clear the previous status');
    assert.equal(get('evidence-library-dialog').open, false, 'an identity change must close and clear the view');
    assert(!window.document.body.textContent.includes('Synthetic threat 0.'));
    get('evidence-library-nav').click();
    await waitFor(() => get('evidence-list').textContent.includes('Synthetic threat 0.'));

    // --- CTI-33: customer relevance panel -----------------------------------
    const relevance = () => get('evidence-detail').querySelector('.evidence-relevance');
    const relevanceStatus = () => relevance()?.querySelector('.evidence-relevance-status');
    const pickCustomer = id => {
        const select = get('evidence-relevance-customer');
        select.value = id;
        select.dispatchEvent(new window.Event('change'));
    };

    openRow('Synthetic threat 0.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Synthetic loader campaign'));
    assert(relevance(), 'the card must carry a customer relevance section');
    await waitFor(() => get('evidence-relevance-customer')?.options.length === CUSTOMERS.length + 1);
    assert(relevance().textContent.includes('Select a customer to view relevance.'),
        'the panel must ask for a customer before showing anything customer-scoped');
    assert.equal(relevance().querySelector('form'), null, 'a form cannot be shown without a customer');

    pickCustomer('cust-alpha');
    await waitFor(() => relevance()?.textContent.includes('ALPHA-ONLY'));
    const alphaText = relevance().textContent;
    for (const value of ['threadlinqs', 'get_threat', 'THREAT', 'TL-2026-0002', 'abc123',
        'QUOTE_CITE_ATTRIBUTION', '2026-11-26T12:00:00Z', 'threats', 'ok',
        'MATCHED / ALIGNED / AVAILABLE', 'MATCHED / ALIGNED / UNKNOWN', 'PARTIALLY_MATCHED',
        'VERIFIED', 'TELEMETRY_UNOBSERVED', 'INVENTORY_STALE', 'PIR_NOT_ACTIVE',
        '2026-11-27T10:00:00Z']) {
        assert(alphaText.includes(value), 'the relevance panel must show ' + value);
    }
    assert(alphaText.includes('<script>window.__pwned=1</script>'), 'assessment text must stay text');
    assert.equal(relevance().querySelector('script, img'), null);
    assert.equal(relevance().querySelector('a'), null, 'relevance data must not become links');
    assert.equal(window.__pwned, undefined);
    assert(relevance().querySelector('form'), 'a customer with assessments still offers the form');
    assert.equal(get('evidence-relevance-pir').options.length, 2, 'PIR options come from the customer');
    for (const key of ['applicability', 'pir_alignment', 'telemetry_feasibility']) {
        assert.equal(get('evidence-relevance-' + key).options.length, 5, key + ' must offer four values');
    }
    assert.equal([...relevance().querySelectorAll('input, select, textarea')]
        .filter(node => !node.closest('label')).length, 0, 'every control needs a label');

    pickCustomer('cust-bravo');
    assert(relevance().textContent.includes('Loading relevance assessments…'),
        'a customer switch repaints the section immediately');
    assert(!relevance().textContent.includes('ALPHA-ONLY'),
        'switching the customer must clear the previous assessments at once');
    await waitFor(() => relevance()?.textContent.includes('BRAVO-ONLY'));
    assert(!relevance().textContent.includes('ALPHA-ONLY'));
    assert.equal(get('evidence-relevance-pir').options.length, 2);

    heldRelevance.add('cust-alpha:id-active');
    pickCustomer('cust-alpha');
    await waitFor(() => relevanceReleases.has('cust-alpha:id-active'));
    pickCustomer('cust-bravo');
    await waitFor(() => relevance()?.textContent.includes('BRAVO-ONLY'));
    relevanceReleases.get('cust-alpha:id-active')();
    await new Promise(resolve => setTimeout(resolve, 20));
    assert(!relevance().textContent.includes('ALPHA-ONLY'),
        'a late relevance response must not repaint another customer');

    heldPost.add('cust-bravo');
    get('evidence-relevance-pir').value = 'pir-bravo';
    get('evidence-relevance-applicability').value = 'MATCHED';
    get('evidence-relevance-pir_alignment').value = 'ALIGNED';
    get('evidence-relevance-telemetry_feasibility').value = 'AVAILABLE';
    get('evidence-relevance-rationale').value = '  Synthetic rationale recorded by analyst.  ';
    get('evidence-relevance-instance').value = 'inst-one';
    get('evidence-relevance-instance').dispatchEvent(new window.Event('change'));
    assert.equal(get('evidence-relevance-domain').options.length, 2,
        'domains are offered from the chosen instance');
    assert([...get('evidence-relevance-domain').options].every(option => option.value !== 'dom-retired'),
        'retired domains are not offered');
    get('evidence-relevance-domain').value = 'dom-one';
    get('evidence-relevance-log-source').value = 'ls-one';
    get('evidence-relevance-category').value = 'cat-one';
    const reloadsBefore = calls.filter(path => /\/relevance\?/.test(path)).length;
    get('evidence-relevance-submit').click();
    await waitFor(() => postReleases.has('cust-bravo'));
    assert.equal(get('evidence-relevance-submit').disabled, true,
        'the form must be disabled while recording');
    assert.equal(get('evidence-relevance-submit').textContent, 'Recording…');
    assert.equal(relevanceStatus().textContent, 'Recording assessment…');
    assert.equal(relevanceStatus().dataset.state, 'loading');
    postReleases.get('cust-bravo')();
    await waitFor(() => relevanceStatus()?.textContent === 'Assessment recorded.');
    assert(calls.filter(path => /\/relevance\?/.test(path)).length > reloadsBefore,
        'a recorded assessment reloads the list');
    assert.deepEqual(posts[0].body, {
        pir_id: 'pir-bravo', applicability: 'MATCHED', pir_alignment: 'ALIGNED',
        telemetry_feasibility: 'AVAILABLE',
        rationale: 'Synthetic rationale recorded by analyst.',
        telemetry_scope: { instance_id: 'inst-one', domain_id: 'dom-one',
            log_source_type_id: 'ls-one', event_category_id: 'cat-one' },
    }, 'the POST payload must match the contract');
    assert.equal(posts[0].path, '/api/mssp/customers/cust-bravo/evidence/id-active/relevance');

    get('evidence-relevance-pir').value = 'pir-bravo';
    get('evidence-relevance-applicability').value = 'PARTIALLY_MATCHED';
    get('evidence-relevance-pir_alignment').value = 'PARTIAL';
    get('evidence-relevance-telemetry_feasibility').value = 'UNKNOWN';
    get('evidence-relevance-rationale').value = 'Scope-free rationale.';
    get('evidence-relevance-submit').click();
    await waitFor(() => posts.length === 2);
    assert.equal('telemetry_scope' in posts[1].body, false,
        'an unselected telemetry scope is omitted from the payload');
    await waitFor(() => relevanceStatus()?.textContent === 'Assessment recorded.');

    get('evidence-relevance-pir').value = 'pir-bravo';
    get('evidence-relevance-applicability').value = 'MATCHED';
    get('evidence-relevance-pir_alignment').value = 'ALIGNED';
    get('evidence-relevance-telemetry_feasibility').value = 'AVAILABLE';
    get('evidence-relevance-rationale').value = 'REJECT this assessment';
    get('evidence-relevance-submit').click();
    await waitFor(() => relevanceStatus()?.textContent === REJECTED);
    assert(!relevance().textContent.includes('REJECT_SECRET_IN_BODY'),
        'a rejected POST body must never reach the DOM');
    assert.equal(get('evidence-relevance-submit').disabled, false,
        'a rejected POST re-enables the form');
    assert.equal(get('evidence-relevance-submit').textContent, 'Record assessment');

    pickCustomer('cust-down');
    await waitFor(() => relevanceStatus()?.textContent === UNAVAILABLE);
    assert.equal(relevance().querySelector('form'), null, 'an error must not offer the form');
    assert(!relevance().textContent.includes('STORAGE_SECRET_IN_BODY'));

    pickCustomer('cust-denied');
    await waitFor(() => relevanceStatus()?.textContent === NO_ACCESS);
    assert(!relevance().textContent.includes('Internal grant detail'));

    pickCustomer('cust-invalid');
    await waitFor(() => relevanceStatus()?.textContent === REJECTED);
    assert(!relevance().textContent.includes('VALIDATION_SECRET_IN_BODY'));

    pickCustomer('cust-alpha');
    await waitFor(() => relevance()?.textContent.includes('ALPHA-ONLY'));
    openRow('Synthetic threat 9.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Https source'));
    await waitFor(() => relevance()?.textContent.includes('No relevance assessment recorded.'));
    assert(relevance().querySelector('form'), 'an empty list still offers the form');

    openRow('Synthetic threat 3.');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Provider title'));
    await waitFor(() => relevance()?.textContent
        .includes('<img src=x onerror="window.__pwned=1">Provider title'));
    assert.equal(window.__pwned, undefined, 'relevance provenance must never execute');
    assert.equal(relevance().querySelector('img, script'), null);

    pickCustomer('cust-expired');
    await waitFor(() => !get('evidence-library-dialog').open && get('evidence-library-nav').hidden);
    assert(!window.document.body.textContent.includes('SESSION_SECRET_IN_BODY'),
        'a relevance 401 body must never reach the DOM');

    console.log(`Evidence UI: PASS (${calls.length} requests; list, filters, search, pager, card, locked, tombstone, escaped text, 404 vs error, late response, no persistence; relevance panel, payload, customer switch, errors)`);
    dom.window.close();
}

run().catch(error => { console.error(error); process.exitCode = 1; });
