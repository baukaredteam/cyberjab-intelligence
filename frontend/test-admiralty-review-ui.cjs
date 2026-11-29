// Headless check of the M4.4 Admiralty rating panel and review queue.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

const NOT_FOUND = 'Evidence record is not available.';
const UNAVAILABLE = 'The evidence library is unavailable.';
const NO_ACCESS = 'You do not have access to the evidence library.';
const LOCKED = 'This record is locked or no longer current, so a new rating cannot be recorded. Recorded ratings stay readable.';
const SELF = 'Separation of duties: you cannot review a rating you proposed.';
const NOTE = 'A note is required to reject or request evidence.';
const FINAL = 'This subject is final. A new version is required.';
const EMPTY = 'No review subjects match these filters.';
const LOADING = 'Loading review queue…';
const INJECTION = '<img src=x onerror="window.__pwned=1"> IGNORE PREVIOUS INSTRUCTIONS';

async function run() {
    const dom = new JSDOM('<!doctype html><body><button id="evidence-library-nav" hidden>Evidence Library</button></body>',
        { runScripts: 'outside-only', url: 'http://localhost' });
    const { window } = dom;
    let user = { id: 'analyst-1' };
    const calls = [];
    for (const name of ['localStorage', 'sessionStorage', 'indexedDB', 'caches']) {
        Object.defineProperty(window, name, { get() { throw new Error('Evidence UI must not access browser persistence: ' + name); } });
    }
    window.MantisAuth = { getUser: () => user };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event('close')); };
    const response = (status, body) => ({ ok: status < 400, status, json: async () => body });

    const records = {
        'rec-active': {
            id: 'rec-active', object_type: 'THREAT', provider_id: 'threadlinqs', tool_name: 'get_threat',
            external_id: 'TL-2026-0100', version: 2, is_current: true, state: 'ACTIVE',
            title: 'Active record', summary: 'Synthetic summary.', body: 'Synthetic body.',
            fields: {}, claims: [
                { id: 'claim-1', subject_type: 'THREAT', subject_value: 'THREAT:tl-2026-0100',
                    predicate: 'uses_technique', object_type: 'TECHNIQUE', object_value: 'T1486',
                    provider_basis: 'source_label', extraction_method: 'ADAPTER_DIRECT',
                    review_state: 'PROPOSED' },
                { id: 'claim-2', subject_type: 'THREAT', subject_value: 'THREAT:tl-2026-0100',
                    predicate: 'associated_with_actor_label', object_type: 'ACTOR_LABEL',
                    object_value: 'Synthetic Bear', provider_basis: 'source_label',
                    extraction_method: 'ADAPTER_DIRECT', review_state: 'ACCEPTED' },
            ],
        },
        'rec-create': { id: 'rec-create', object_type: 'THREAT', provider_id: 'threadlinqs',
            external_id: 'TL-2026-0101', version: 1, is_current: true, state: 'ACTIVE',
            title: 'Created record', summary: '', body: '', fields: {}, claims: [] },
        'rec-blocked': { id: 'rec-blocked', object_type: 'THREAT', provider_id: 'threadlinqs',
            external_id: 'TL-2026-0102', version: 1, is_current: true, state: 'ACTIVE',
            title: 'Blocked record', summary: '', body: '', fields: {}, claims: [] },
        'rec-locked': { id: 'rec-locked', object_type: 'THREAT', provider_id: 'threadlinqs',
            external_id: 'TL-2026-0103', version: 1, is_current: true, state: 'LOCKED',
            title: 'Locked record', summary: '', body: '', fields: {}, claims: [] },
        'rec-self': { id: 'rec-self', object_type: 'THREAT', provider_id: 'threadlinqs',
            external_id: 'TL-2026-0104', version: 1, is_current: true, state: 'ACTIVE',
            title: 'Self record', summary: '', body: '', fields: {}, claims: [] },
        'rec-inject': { id: 'rec-inject', object_type: 'THREAT', provider_id: 'threadlinqs',
            external_id: 'TL-2026-0105', version: 1, is_current: true, state: 'ACTIVE',
            title: 'Injected record', summary: '', body: '', fields: {}, claims: [] },
    };

    const assessment = overrides => ({
        id: 'as-x', version: 1, source_reliability: 'B', information_credibility: '2',
        analyst_confidence: 'MODERATE', rationale: 'Synthetic rationale.', author_kind: 'ANALYST',
        review_state: 'PROPOSED', latest_version: true, evidence_current: true,
        origin_changed: false, origin_key: 'provider:threadlinqs',
        current_origin_key: 'provider:threadlinqs', target_state: 'ACTIVE',
        created_at: '2026-11-28T10:00:00Z', created_by: 'other-analyst', ...overrides,
    });
    const assessments = {
        'evidence:rec-active': [
            assessment({ id: 'as-seed-2', version: 2, source_reliability: 'B',
                information_credibility: '2', review_state: 'ACCEPTED', rationale: 'Two origins agree.',
                origin_changed: true, origin_key: 'provider:threadlinqs',
                current_origin_key: 'vendor-report:acme-2026-11' }),
            assessment({ id: 'as-seed-1', version: 1, source_reliability: 'C',
                information_credibility: '3', analyst_confidence: 'LOW', review_state: 'REJECTED',
                latest_version: false, rationale: 'First pass.' }),
        ],
        'evidence:rec-self': [assessment({ id: 'as-self', created_by: 'analyst-1' })],
        'evidence:rec-inject': [assessment({ id: 'as-inject', rationale: INJECTION })],
        'evidence:rec-locked': [assessment({ id: 'as-locked', evidence_current: false,
            target_state: 'LOCKED' })],
    };
    const assessmentPosts = [];
    const reviewPosts = [];
    let assessmentSequence = 100;

    const queue = () => [
        { subject_type: 'ADMIRALTY', subject_id: 'as-self', evidence_record_id: 'rec-self',
            claim_id: null, assignment_id: null, state: 'PROPOSED', from_state: 'PROPOSED',
            source_reliability: 'C', information_credibility: '1', analyst_confidence: 'HIGH',
            rationale: 'Self authored rating.', proposition: null, author_id: 'analyst-1',
            author_kind: 'ANALYST', version: 1, origin_key: 'provider:threadlinqs',
            created_at: '2026-11-28T12:00:00Z' },
        { subject_type: 'ADMIRALTY', subject_id: 'as-other', evidence_record_id: 'rec-other',
            claim_id: null, assignment_id: null, state: 'PROPOSED', from_state: 'PROPOSED',
            source_reliability: 'A', information_credibility: '4', analyst_confidence: 'LOW',
            rationale: INJECTION, proposition: null, author_id: 'other-analyst',
            author_kind: 'ANALYST', version: 2, origin_key: 'provider:threadlinqs',
            created_at: '2026-11-27T12:00:00Z' },
        { subject_type: 'CLAIM', subject_id: 'claim-1', evidence_record_id: 'rec-active',
            claim_id: 'claim-1', assignment_id: null, state: 'PROPOSED', from_state: 'PROPOSED',
            proposition: { subject_type: 'THREAT', subject_value: INJECTION,
                predicate: 'uses_technique', object_type: 'TECHNIQUE', object_value: 'T1486' },
            author_id: null, author_kind: null, origin_key: 'provider:threadlinqs',
            created_at: '2026-11-26T12:00:00Z' },
        { subject_type: 'ADMIRALTY', subject_id: 'as-reject', evidence_record_id: 'rec-other',
            claim_id: null, assignment_id: null, state: 'PROPOSED', from_state: 'PROPOSED',
            source_reliability: 'F', information_credibility: '6', analyst_confidence: 'LOW',
            rationale: 'Cannot be judged.', proposition: null, author_id: 'other-analyst',
            author_kind: 'ANALYST', version: 1, origin_key: 'provider:threadlinqs',
            created_at: '2026-11-25T12:00:00Z' },
        { subject_type: 'ADMIRALTY', subject_id: 'as-denied', evidence_record_id: 'rec-other',
            claim_id: null, assignment_id: null, state: 'PROPOSED', from_state: 'PROPOSED',
            source_reliability: 'D', information_credibility: '3', analyst_confidence: 'LOW',
            rationale: 'Denied by the server.', proposition: null, author_id: 'other-analyst',
            author_kind: 'ANALYST', version: 1, origin_key: 'provider:threadlinqs',
            created_at: '2026-11-24T12:00:00Z' },
    ];
    const queueItems = queue();
    let bulkTotal = 0;
    let holdNextQueue = false;
    let queueRelease = null;
    let failQueueState = '';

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
        if (path.endsWith('registry/context')) {
            return response(200, { user_id: actor, can_create: true, can_administer: false });
        }
        if (path === '/api/mssp/customers?limit=100&offset=0') return response(200, { items: [], total: 0 });
        if (path.startsWith('/api/mssp/intel/evidence?')) {
            const items = Object.values(records).map(record => ({
                id: record.id, object_type: record.object_type, external_id: record.external_id,
                version: record.version, is_current: record.is_current, title: record.title,
                retrieved_at: '2026-11-28T12:00:00Z', trust_level: 'UNTRUSTED_EXTERNAL',
                attribution: 'threadlinqs', state: record.state,
            }));
            return response(200, { items, total: items.length, limit: 50, offset: 0 });
        }
        const versions = path.match(/^\/api\/mssp\/intel\/evidence\/([^/?]+)\/versions$/);
        if (versions) {
            return response(200, { items: [{ id: decodeURIComponent(versions[1]), version: 1,
                is_current: true, state: 'ACTIVE', truncated: false, supersedes_id: null }], total: 1 });
        }
        if (path === '/api/mssp/intel/assessments' && options.method === 'POST') {
            const body = JSON.parse(options.body);
            assessmentPosts.push(body);
            if (body.evidence_record_id === 'rec-blocked') {
                return response(409, { detail: 'Assessment target is not current',
                    reason_code: 'SUBJECT_NOT_CURRENT' });
            }
            const key = body.claim_id ? 'claim:' + body.claim_id : 'evidence:' + body.evidence_record_id;
            const list = assessments[key] || [];
            const newest = list[0] || null;
            const same = newest && ['source_reliability', 'information_credibility',
                'analyst_confidence', 'rationale'].every(field => newest[field] === body[field]);
            if (same) return response(200, newest);
            if (newest && body.supersedes_id !== newest.id) {
                return response(409, { detail: 'Supersedes is not the latest version',
                    reason_code: 'NOT_LATEST_VERSION' });
            }
            const item = assessment({
                id: 'as-created-' + (++assessmentSequence),
                version: newest ? newest.version + 1 : 1,
                source_reliability: body.source_reliability,
                information_credibility: body.information_credibility,
                analyst_confidence: body.analyst_confidence,
                rationale: body.rationale, created_by: actor, review_state: 'PROPOSED',
            });
            if (newest) newest.latest_version = false;
            assessments[key] = [item, ...list];
            return response(201, item);
        }
        if (path.startsWith('/api/mssp/intel/assessments?')) {
            const url = new URL('http://localhost' + path);
            const evidenceId = url.searchParams.get('evidence_id');
            const claimId = url.searchParams.get('claim_id');
            if ((evidenceId === null) === (claimId === null)) {
                return response(422, { detail: 'Exactly one target', reason_code: 'VALIDATION' });
            }
            const key = claimId ? 'claim:' + claimId : 'evidence:' + evidenceId;
            if (evidenceId && !records[evidenceId]) return response(404, { detail: 'Not found' });
            const items = assessments[key] || [];
            return response(200, { items, total: items.length, limit: 100, offset: 0,
                has_more: false });
        }
        if (path.startsWith('/api/mssp/intel/reviews?') && !options.method) {
            const url = new URL('http://localhost' + path);
            const state = url.searchParams.get('state') || 'PROPOSED';
            const subject = url.searchParams.get('subject_type');
            const origin = url.searchParams.get('origin');
            const since = url.searchParams.get('since');
            const until = url.searchParams.get('until');
            const limit = Number(url.searchParams.get('limit') || 50);
            const offset = Number(url.searchParams.get('offset') || 0);
            if (failQueueState && state === failQueueState) {
                return response(503, { detail: 'STORE_SECRET_IN_BODY' });
            }
            let items;
            let total;
            if (bulkTotal && state === 'ACCEPTED') {
                total = bulkTotal;
                items = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) },
                    (_, index) => ({ subject_type: 'ADMIRALTY', subject_id: 'bulk-' + (offset + index),
                        evidence_record_id: 'rec-active', claim_id: null, assignment_id: null,
                        state, from_state: 'PROPOSED', source_reliability: 'B',
                        information_credibility: '2', analyst_confidence: 'LOW',
                        rationale: 'Bulk row.', proposition: null, author_id: 'other-analyst',
                        author_kind: 'ANALYST', version: 1, origin_key: 'provider:threadlinqs',
                        created_at: '2026-11-20T12:00:00Z' }));
            } else {
                const matching = queueItems.filter(item => item.state === state
                    && (!subject || item.subject_type === subject)
                    && (!origin || item.origin_key === origin)
                    && (!since || item.created_at.slice(0, 10) >= since)
                    && (!until || item.created_at.slice(0, 10) <= until));
                total = matching.length;
                items = matching.slice(offset, offset + limit);
            }
            const body = { items, total, limit, offset, has_more: offset + items.length < total };
            if (holdNextQueue) {
                holdNextQueue = false;
                return new Promise(resolve => { queueRelease = () => resolve(response(200, body)); });
            }
            return response(200, body);
        }
        if (path === '/api/mssp/intel/reviews' && options.method === 'POST') {
            const body = JSON.parse(options.body);
            reviewPosts.push(body);
            if (body.subject_id === 'as-denied') {
                return response(403, { detail: 'Authors cannot review their own proposal',
                    reason_code: 'SEPARATION_OF_DUTIES' });
            }
            const item = queueItems.find(entry => entry.subject_id === body.subject_id);
            if (!item) return response(404, { detail: 'NOT_FOUND', reason_code: 'NOT_FOUND' });
            const to = { ACCEPT: 'ACCEPTED', REQUEST_EVIDENCE: 'NEEDS_EVIDENCE',
                REJECT: 'REJECTED' }[body.decision];
            item.from_state = item.state;
            item.state = to;
            return response(201, { ...body, review_state: to, from_state: item.from_state });
        }
        const detail = path.match(/^\/api\/mssp\/intel\/evidence\/([^/?]+)$/);
        if (detail) {
            const record = records[decodeURIComponent(detail[1])];
            return record ? response(200, record) : response(404, { detail: 'Not found' });
        }
        return response(404, { detail: 'Not found' });
    };

    const waitFor = async predicate => {
        for (let attempt = 0; attempt < 400; attempt++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 2));
        }
        throw new Error('UI condition was not reached: ' + window.document.body.textContent.slice(0, 600));
    };
    const get = id => window.document.getElementById(id);
    const openRow = title => [...get('evidence-list').querySelectorAll('button')]
        .find(node => node.textContent === title).click();
    const admiralty = () => get('evidence-detail').querySelector('.evidence-admiralty');
    const admiraltyStatus = () => admiralty()?.querySelector('.evidence-admiralty-status');
    const queueItemNode = id => get('evidence-queue-items')
        .querySelector(`article[data-subject-id="${id}"]`);
    const button = (root, label) => [...root.querySelectorAll('button')]
        .find(node => node.textContent === label);
    const fillRating = (source, credibility, confidence, rationale) => {
        get('evidence-admiralty-source').value = source;
        get('evidence-admiralty-credibility').value = credibility;
        get('evidence-admiralty-confidence').value = confidence;
        get('evidence-admiralty-rationale').value = rationale;
    };
    const loadAdmiralty = () => get('evidence-admiralty-load').click();
    const lastAssessmentsCall = () => calls.filter(path => path.startsWith('/api/mssp/intel/assessments?')).at(-1) || '';
    const lastQueueCall = () => calls.filter(path => path.startsWith('/api/mssp/intel/reviews?')).at(-1) || '';

    window.eval(fs.readFileSync(require.resolve('./evidence-library.js'), 'utf8'));
    window.dispatchEvent(new window.CustomEvent('mantis:identity', { detail: { id: user.id } }));
    await waitFor(() => !get('evidence-library-nav').hidden);
    get('evidence-library-nav').click();
    await waitFor(() => get('evidence-list').textContent.includes('Active record'));

    // --- Admiralty panel: explicit load, separate codes, history ------------
    assert.equal(calls.some(path => path.includes('/intel/assessments')), false,
        'opening the library or a card must not request ratings unprompted');
    openRow('Active record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Synthetic summary.'));
    assert(admiralty(), 'the card must carry an Admiralty section');
    assert(!calls.some(path => path.includes('/intel/assessments')),
        'opening a card must not request ratings until the panel is expanded');
    assert(admiralty().textContent.includes('Show the recorded ratings'),
        'the panel must ask before loading');
    loadAdmiralty();
    await waitFor(() => admiralty()?.querySelector('.evidence-admiralty-current'));
    assert(lastAssessmentsCall().includes('evidence_id=rec-active'), 'the target is the record');
    const current = admiralty().querySelector('.evidence-admiralty-current');
    const facts = {};
    [...current.querySelectorAll('dt')].forEach((node, index) => {
        facts[node.textContent] = current.querySelectorAll('dd')[index].textContent;
    });
    assert.equal(facts['Source reliability'], 'B', 'reliability is shown on its own');
    assert.equal(facts['Information credibility'], '2', 'credibility is shown on its own');
    assert.equal(facts['Analyst confidence'], 'MODERATE');
    assert.equal(facts['Review state'], 'ACCEPTED');
    assert.equal(facts['Version'], '2');
    assert.equal(facts['Origin changed'], 'true');
    assert.equal(facts['Current origin key'], 'vendor-report:acme-2026-11');
    assert.equal(facts['Evidence current'], 'true');
    assert(!/\bB2\b/.test(current.textContent), 'the two scales are never concatenated');
    assert(!current.textContent.includes('%'), 'codes are never turned into percentages');
    assert(current.textContent.includes('Two origins agree.'));
    assert(current.textContent.includes('This rating is final'), 'a terminal rating is not reviewable');
    assert.equal(current.querySelector('.evidence-review-form'), null);
    const history = admiralty().querySelector('.evidence-admiralty-history');
    assert(history, 'two versions must render a history');
    const rows = history.querySelectorAll('tbody tr');
    assert.equal(rows.length, 2);
    assert.deepEqual([...rows[0].children].slice(0, 5).map(node => node.textContent),
        ['2', 'B', '2', 'MODERATE', 'ACCEPTED']);
    assert.equal(rows[0].children[7].textContent, 'Newest');
    assert.equal(rows[1].children[0].textContent, '1');
    assert.equal(rows[1].children[7].textContent, '—');
    assert.equal(admiralty().querySelector('form.evidence-admiralty-form') !== null, true,
        'a new version can still be proposed');
    const ratingRationale = get('evidence-admiralty-rationale');
    assert.equal(ratingRationale.getAttribute('aria-describedby'), 'evidence-admiralty-rationale-shared');
    assert.equal(get('evidence-admiralty-rationale-shared').textContent,
        'This text is shared, visible to all workforce users.', 'the rationale is labelled as workforce text');

    // --- Version 1, version 2 with supersedes_id, idempotent 200 ------------
    openRow('Created record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Created record'));
    loadAdmiralty();
    await waitFor(() => admiraltyStatus()?.textContent.includes('No Admiralty rating recorded.'));
    assert.equal(get('evidence-admiralty-submit').textContent, 'Record rating');
    fillRating('A', '1', 'HIGH', 'First recorded judgment.');
    get('evidence-admiralty-submit').click();
    await waitFor(() => assessmentPosts.length === 1);
    assert.deepEqual(assessmentPosts[0], {
        evidence_record_id: 'rec-create', source_reliability: 'A',
        information_credibility: '1', analyst_confidence: 'HIGH',
        rationale: 'First recorded judgment.',
    }, 'version 1 must omit supersedes_id and keep credibility as text');
    assert.equal(typeof assessmentPosts[0].information_credibility, 'string');
    await waitFor(() => admiraltyStatus()?.textContent === 'Rating recorded.');
    await waitFor(() => admiralty()?.textContent.includes('Record a new version'));
    fillRating('B', '2', 'MODERATE', 'Second recorded judgment.');
    get('evidence-admiralty-submit').click();
    await waitFor(() => assessmentPosts.length === 2);
    assert.equal(assessmentPosts[1].supersedes_id, 'as-created-101',
        'version 2 must supersede the newest version');
    await waitFor(() => admiralty()?.querySelectorAll('.evidence-admiralty-history tbody tr').length === 2);
    const created = (assessments['evidence:rec-create'] || []);
    assert.equal(created.length, 2);
    fillRating('B', '2', 'MODERATE', 'Second recorded judgment.');
    get('evidence-admiralty-submit').click();
    await waitFor(() => assessmentPosts.length === 3);
    await waitFor(() => admiraltyStatus()?.textContent === 'Rating recorded.');
    assert.equal((assessments['evidence:rec-create'] || []).length, 2,
        'an idempotent repeat must not create a version');

    // --- Claim target -------------------------------------------------------
    openRow('Active record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Synthetic summary.'));
    loadAdmiralty();
    await waitFor(() => admiralty()?.querySelector('.evidence-admiralty-current'));
    const select = get('evidence-admiralty-target');
    assert.equal(select.options.length, 3, 'the evidence record and both claims are targets');
    select.value = 'claim-1';
    loadAdmiralty();
    await waitFor(() => lastAssessmentsCall().includes('claim_id=claim-1'));
    await waitFor(() => admiraltyStatus()?.textContent.includes('No Admiralty rating recorded.'));
    fillRating('C', '3', 'LOW', 'Claim-level judgment.');
    get('evidence-admiralty-submit').click();
    await waitFor(() => assessmentPosts.length === 4);
    assert.equal(assessmentPosts[3].claim_id, 'claim-1');
    assert.equal('evidence_record_id' in assessmentPosts[3], false);
    await waitFor(() => (assessments['claim:claim-1'] || []).length === 1);

    // --- Locked and not-current targets are read-only -----------------------
    openRow('Locked record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Locked record'));
    loadAdmiralty();
    await waitFor(() => admiraltyStatus()?.textContent.includes('No Admiralty rating recorded.')
        || admiralty()?.querySelector('.evidence-admiralty-current'));
    assert(admiralty().textContent.includes(LOCKED), 'a locked record explains the read-only state');
    assert.equal(admiralty().querySelector('.evidence-admiralty-form'), null,
        'a locked record offers no rating form');
    const lockedCurrent = admiralty().querySelector('.evidence-admiralty-current');
    assert(lockedCurrent, 'the recorded rating stays readable');
    assert(lockedCurrent.textContent.includes('Synthetic rationale.'));
    assert(lockedCurrent.textContent.includes('false'), 'the rating reports evidence_current=false');

    // --- 409 SUBJECT_NOT_CURRENT on create ---------------------------------
    openRow('Blocked record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Blocked record'));
    loadAdmiralty();
    await waitFor(() => admiraltyStatus()?.textContent.includes('No Admiralty rating recorded.'));
    fillRating('D', '4', 'LOW', 'Refused by the server.');
    get('evidence-admiralty-submit').click();
    await waitFor(() => admiraltyStatus()?.textContent === LOCKED);
    assert.equal(admiraltyStatus().dataset.state, 'error');
    assert.equal(get('evidence-admiralty-submit').disabled, false, 'a refused create re-enables the form');
    assert(!window.document.body.textContent.includes('Assessment target is not current'),
        'a refusal body must never reach the DOM');

    // --- Separation of duties on the card ----------------------------------
    openRow('Self record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Self record'));
    loadAdmiralty();
    await waitFor(() => admiralty()?.querySelector('.evidence-admiralty-current'));
    const selfForm = admiralty().querySelector('.evidence-admiralty-current .evidence-review-form');
    assert(selfForm, 'the review control is present but blocked');
    assert(selfForm.textContent.includes(SELF));
    assert.equal(selfForm.querySelectorAll('button').length, 0, 'a self-review offers no button');

    // --- Untrusted text in the card ----------------------------------------
    openRow('Injected record');
    await waitFor(() => get('evidence-detail-body').textContent.includes('Injected record'));
    loadAdmiralty();
    await waitFor(() => admiralty()?.querySelector('.evidence-admiralty-current'));
    assert(admiralty().querySelector('.evidence-admiralty-current').textContent.includes(INJECTION),
        'rationale stays visible as text');
    assert.equal(admiralty().querySelector('.evidence-admiralty-current img, .evidence-admiralty-current script'), null);
    assert.equal(window.__pwned, undefined);

    // --- Review queue: explicit open, filters, states ----------------------
    assert.equal(calls.some(path => path.startsWith('/api/mssp/intel/reviews')), false,
        'the queue must not load before it is opened');
    get('evidence-review-queue').click();
    await waitFor(() => get('evidence-queue-items').querySelectorAll('article').length === 5);
    assert.equal(get('evidence-review-queue').getAttribute('aria-expanded'), 'true');
    const defaultQueue = new URL('http://localhost' + lastQueueCall().replace(/^\/api\/mssp\//, ''));
    assert.equal(defaultQueue.searchParams.get('state'), 'PROPOSED');
    assert.equal(defaultQueue.searchParams.get('limit'), '50');
    assert.equal(defaultQueue.searchParams.get('offset'), '0');
    assert.equal(get('evidence-queue-status').textContent, '');

    const selfItem = queueItemNode('as-self');
    assert(selfItem.textContent.includes(SELF));
    assert.equal(selfItem.querySelectorAll('button').length, 0);
    assert(selfItem.textContent.includes('Self authored rating.'));

    const claimItem = queueItemNode('claim-1');
    for (const value of ['THREAT', INJECTION, 'uses_technique', 'TECHNIQUE', 'T1486']) {
        assert(claimItem.textContent.includes(value), 'a claim item shows its proposition: ' + value);
    }
    assert.equal(claimItem.querySelector('img, script'), null, 'proposition text must never be markup');
    assert(claimItem.querySelector('.evidence-review-form'), 'a claim with no author can be reviewed');
    assert(claimItem.textContent.includes('Rationale') === false,
        'a claim without a rating shows no rating fields');
    const otherItem = queueItemNode('as-other');
    assert(otherItem.textContent.includes(INJECTION), 'a rating rationale stays text');
    assert.equal(otherItem.querySelector('img, script'), null);
    assert.equal(window.__pwned, undefined);

    // loading
    holdNextQueue = true;
    get('evidence-queue-apply').click();
    await waitFor(() => get('evidence-queue-status').textContent === LOADING);
    assert.equal(get('evidence-queue-status').dataset.state, 'loading');
    assert.equal(get('evidence-queue-items').children.length, 0, 'loading must clear the previous page');
    await waitFor(() => Boolean(queueRelease));
    queueRelease();
    await waitFor(() => get('evidence-queue-items').querySelectorAll('article').length === 5);

    // filters
    get('evidence-queue-state').value = 'NEEDS_EVIDENCE';
    get('evidence-queue-subject').value = 'CLAIM';
    get('evidence-queue-origin').value = 'PROVIDER:threadlinqs';
    get('evidence-queue-since').value = '2026-11-01';
    get('evidence-queue-until').value = '2026-11-30';
    get('evidence-queue-apply').click();
    await waitFor(() => lastQueueCall().includes('state=NEEDS_EVIDENCE'));
    const filtered = new URL('http://localhost' + lastQueueCall().replace(/^\/api\/mssp\//, ''));
    assert.equal(filtered.searchParams.get('subject_type'), 'CLAIM');
    assert.equal(filtered.searchParams.get('origin'), 'provider:threadlinqs',
        'an origin filter is normalized to lowercase');
    assert.equal(filtered.searchParams.get('since'), '2026-11-01');
    assert.equal(filtered.searchParams.get('until'), '2026-11-30');
    await waitFor(() => get('evidence-queue-status').textContent === EMPTY);
    assert.equal(get('evidence-queue-status').dataset.state, 'empty');
    assert.equal(get('evidence-queue-items').children.length, 0);

    // invalid origin is refused before any request
    const beforeInvalid = calls.length;
    get('evidence-queue-origin').value = 'Not a key';
    get('evidence-queue-apply').click();
    assert.equal(get('evidence-queue-status').dataset.state, 'error');
    assert.equal(calls.length, beforeInvalid, 'an invalid origin must not reach the server');

    // error
    get('evidence-queue-subject').value = '';
    get('evidence-queue-origin').value = '';
    get('evidence-queue-since').value = '';
    get('evidence-queue-until').value = '';
    failQueueState = 'NEEDS_EVIDENCE';
    get('evidence-queue-apply').click();
    await waitFor(() => get('evidence-queue-status').textContent === UNAVAILABLE);
    assert(!window.document.body.textContent.includes('STORE_SECRET_IN_BODY'));
    failQueueState = '';

    // pagination
    bulkTotal = 60;
    get('evidence-queue-state').value = 'ACCEPTED';
    get('evidence-queue-apply').click();
    await waitFor(() => get('evidence-queue-page').textContent === '1–50 / 60');
    assert.equal(get('evidence-queue-next').disabled, false);
    get('evidence-queue-next').click();
    await waitFor(() => get('evidence-queue-page').textContent === '51–60 / 60');
    assert(lastQueueCall().includes('offset=50'), 'the queue pager sends the real offset');
    assert.equal(get('evidence-queue-next').disabled, true);
    get('evidence-queue-previous').click();
    await waitFor(() => get('evidence-queue-page').textContent === '1–50 / 60');
    bulkTotal = 0;
    get('evidence-queue-state').value = 'PROPOSED';
    get('evidence-queue-apply').click();
    await waitFor(() => get('evidence-queue-items').querySelectorAll('article').length === 5);

    // --- Decisions ----------------------------------------------------------
    button(queueItemNode('as-other'), 'Accept').click();
    await waitFor(() => get('evidence-queue-status').textContent === 'Review recorded.');
    assert.deepEqual(reviewPosts.at(-1), { subject_type: 'ADMIRALTY', subject_id: 'as-other',
        decision: 'ACCEPT' });
    await waitFor(() => queueItemNode('as-other') === null);
    assert.equal(get('evidence-queue-items').querySelectorAll('article').length, 4);

    const claimForm = queueItemNode('claim-1');
    const claimNote = claimForm.querySelector('textarea');
    const claimNoteHint = claimForm.querySelector('#' + claimNote.getAttribute('aria-describedby'));
    assert.equal(claimNoteHint.textContent, 'This text is shared, visible to all workforce users.',
        'the review note is labelled as workforce text');
    button(claimForm, 'Request evidence').click();
    assert.equal(claimForm.querySelector('.evidence-queue-item-status').dataset.state, 'error');
    await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal(reviewPosts.length, 1, 'a decision without its note is not sent');
    assert(claimForm.textContent.includes(NOTE));
    claimForm.querySelector('textarea').value = '  Need the primary sample.  ';
    claimForm.querySelector('select').value = 'INSUFFICIENT_SOURCE';
    button(claimForm, 'Request evidence').click();
    await waitFor(() => reviewPosts.length === 2);
    assert.deepEqual(reviewPosts[1], { subject_type: 'CLAIM', subject_id: 'claim-1',
        decision: 'REQUEST_EVIDENCE', reason_code: 'INSUFFICIENT_SOURCE',
        note: 'Need the primary sample.' });
    await waitFor(() => queueItemNode('claim-1') === null);

    const rejectItem = queueItemNode('as-reject');
    rejectItem.querySelector('textarea').value = 'Contradicted by two origins.';
    rejectItem.querySelector('select').value = 'CONTRADICTED';
    button(rejectItem, 'Reject').click();
    await waitFor(() => reviewPosts.length === 3);
    assert.equal(reviewPosts[2].decision, 'REJECT');
    assert.equal(reviewPosts[2].note, 'Contradicted by two origins.');
    await waitFor(() => get('evidence-queue-items').querySelectorAll('article').length === 2);

    const denied = queueItemNode('as-denied');
    button(denied, 'Accept').click();
    await waitFor(() => denied.querySelector('.evidence-queue-item-status').textContent === SELF);
    assert.equal(queueItemNode('as-denied').querySelectorAll('button[disabled]').length, 0,
        'a refused review re-enables its buttons');
    assert(!window.document.body.textContent.includes('Authors cannot review their own proposal'));

    // --- Terminal subjects offer no dead buttons ---------------------------
    get('evidence-queue-state').value = 'ACCEPTED';
    get('evidence-queue-apply').click();
    await waitFor(() => get('evidence-queue-items').querySelector('article')
        ?.textContent.includes(FINAL));
    assert.equal(get('evidence-queue-items').querySelectorAll('.evidence-review-form').length, 0);

    console.log(`Admiralty UI: PASS (${calls.length} requests; rating load, separate codes, history, v1/v2/supersedes, idempotent 200, claim target, LOCKED/409, separation of duties, queue filters, loading/empty/error, pager, ACCEPT/REQUEST_EVIDENCE/REJECT, escaped text)`);
    dom.window.close();
}

run().catch(error => { console.error(error); process.exitCode = 1; });
