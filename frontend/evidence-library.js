// Read-only M3.1 Evidence Library. Provider text is rendered as text only; this view never writes.
(function () {
    const nav = document.getElementById('evidence-library-nav');
    const TYPES = ['THREAT', 'IOC', 'DETECTION', 'ACTOR', 'CVE', 'ENTITY'];
    const PAGE = 50;
    const NOT_FOUND = 'Evidence record is not available.';
    const NO_ACCESS = 'You do not have access to the evidence library.';
    const UNAVAILABLE = 'The evidence library is unavailable.';
    const REFUSED = 'The request was rejected.';
    const VERSIONS_LOADING = 'Loading version history…';
    const VERSIONS_ONLY = 'Only this version';
    const VERSIONS_NONE = 'No version history was returned.';
    const RELEVANCE_EMPTY = 'No relevance assessment recorded.';
    const RELEVANCE_PICK = 'Select a customer to view relevance.';
    const RELEVANCE_INCOMPLETE = 'Select a PIR, a value for every dimension and a rationale.';
    const ADMIRALTY_RELIABILITY = ['A', 'B', 'C', 'D', 'E', 'F'];
    const ADMIRALTY_CREDIBILITY = ['1', '2', '3', '4', '5', '6'];
    const ADMIRALTY_CONFIDENCE = ['LOW', 'MODERATE', 'HIGH'];
    const REVIEW_REASONS = ['INSUFFICIENT_SOURCE', 'SINGLE_ORIGIN', 'CONTRADICTED', 'OUTDATED',
        'NOT_RELEVANT'];
    const ADMIRALTY_PROMPT = 'Show the recorded ratings for this evidence record or one of its claims.';
    const ADMIRALTY_LOADING = 'Loading Admiralty ratings…';
    const ADMIRALTY_NONE = 'No Admiralty rating recorded.';
    const ADMIRALTY_INCOMPLETE = 'Select both codes, a confidence and a rationale.';
    const ADMIRALTY_LOCKED = 'This record is locked or no longer current, so a new rating cannot be recorded. Recorded ratings stay readable.';
    const ADMIRALTY_FINAL = 'This rating is final. Record a new version to change it.';
    const REVIEW_SELF = 'Separation of duties: you cannot review a rating you proposed.';
    const REVIEW_AUTOMATION = 'Machine-authored ratings cannot be reviewed.';
    const REVIEW_NOTE = 'A note is required to reject or request evidence.';
    const SHARED_TEXT = 'This text is shared, visible to all workforce users.';
    const REVIEW_FINAL = 'This subject is final. A new version is required.';
    const REVIEW_RECORDED = 'Review recorded.';
    const QUEUE_LOADING = 'Loading review queue…';
    const QUEUE_EMPTY = 'No review subjects match these filters.';
    const QUEUE_PROMPT = 'Open the review queue to decide proposed ratings and claims.';
    const RELEVANCE_DIMENSIONS = [
        ['applicability', 'Applicability', ['MATCHED', 'PARTIALLY_MATCHED', 'NOT_MATCHED', 'UNKNOWN']],
        ['pir_alignment', 'PIR alignment', ['ALIGNED', 'PARTIAL', 'NOT_ALIGNED', 'UNKNOWN']],
        ['telemetry_feasibility', 'Telemetry feasibility',
            ['AVAILABLE', 'PARTIAL', 'UNAVAILABLE', 'UNKNOWN']],
    ];
    const RELEVANCE_EVIDENCE = [
        ['Provider', 'provider_id'], ['Tool', 'tool_name'], ['Type', 'object_type'],
        ['External ID', 'external_id'], ['Version', 'version'], ['Title', 'title'],
        ['State', 'state'], ['Content hash', 'content_hash'], ['As of', 'as_of'],
        ['Retrieved at', 'retrieved_at'], ['Licence class', 'license_class'],
        ['Attribution', 'attribution'], ['Truncated', 'truncated'],
        ['Supersedes', 'supersedes_id'],
    ];
    const PROVENANCE = [
        ['Type', 'object_type'], ['External ID', 'external_id'], ['Version', 'version'],
        ['State', 'state'], ['Trust level', 'trust_level'], ['Provider', 'provider_id'],
        ['Tool', 'tool_name'], ['Retrieved at', 'retrieved_at'], ['As of', 'as_of'],
        ['Published at', 'published_at'], ['Provider updated at', 'provider_updated_at'],
        ['Created at', 'created_at'], ['Licence class', 'license_class'],
        ['Attribution', 'attribution'], ['Content hash', 'content_hash'],
        ['Import run', 'import_run_id'], ['Supersedes', 'supersedes_id'],
        ['Retention until', 'retention_until'],
    ];
    let generation = 0;
    let userId = null;
    let ready = false;
    let dialog = null;
    let offset = 0;
    let objectType = '';
    let query = '';
    let listToken = 0;
    let detailToken = 0;
    let versionsHost = null;
    let versionsData = null;
    let relevanceToken = 0;
    let relevanceHost = null;
    let relevanceEvidenceId = null;
    let relevanceCustomer = null;
    let relevanceCustomers = null;
    let relevanceCustomersStatus = null;
    let relevanceData = null;
    let admiraltyToken = 0;
    let admiraltyHost = null;
    let admiraltyData = null;
    let admiraltyTarget = null;
    let admiraltyClaims = [];
    let admiraltyEvidenceId = null;
    let admiraltyEvidenceState = null;
    let queueToken = 0;
    let queueData = null;
    let queueOpen = false;
    let queueOffset = 0;
    const queueFilters = { state: 'PROPOSED', subject_type: '', origin: '', since: '', until: '' };
    let suppressedClose = 0;
    const current = version => version === generation && userId === window.MantisAuth?.getUser()?.id;

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function setStatus(node, text, state) {
        node.textContent = text;
        node.dataset.state = state;
        node.setAttribute('role', state === 'error' ? 'alert' : 'status');
    }

    function clearStatus(node) {
        node.textContent = '';
        node.dataset.state = 'ready';
        node.setAttribute('role', 'status');
    }

    function clearView() {
        offset = 0;
        query = '';
        if (!dialog) return;
        dialog.querySelector('#evidence-type').value = '';
        dialog.querySelector('#evidence-query').value = '';
        for (const id of ['evidence-list', 'evidence-detail-body', 'evidence-fields',
            'evidence-freshness', 'evidence-claims']) {
            const node = dialog.querySelector('#' + id);
            node.replaceChildren();
            node.hidden = true;
        }
        dialog.querySelector('#evidence-detail').hidden = true;
        dialog.querySelector('#evidence-claims-message').textContent = '';
        clearStatus(dialog.querySelector('#evidence-message'));
        dialog.querySelector('#evidence-pager').hidden = true;
        dialog.querySelector('#evidence-page').textContent = '';
        const queue = dialog.querySelector('#evidence-review-queue-panel');
        queue.hidden = true;
        dialog.querySelector('#evidence-review-queue').setAttribute('aria-expanded', 'false');
        dialog.querySelector('#evidence-queue-items').replaceChildren();
        dialog.querySelector('#evidence-queue-status').textContent = '';
        dialog.querySelector('#evidence-queue-status').dataset.state = 'ready';
        dialog.querySelector('#evidence-queue-pager').hidden = true;
        dialog.querySelector('#evidence-queue-page').textContent = '';
    }

    function reset() {
        generation += 1;
        userId = null;
        ready = false;
        objectType = '';
        listToken += 1;
        detailToken += 1;
        versionsHost = null;
        versionsData = null;
        relevanceToken += 1;
        relevanceHost = null;
        relevanceEvidenceId = null;
        relevanceCustomer = null;
        relevanceCustomers = null;
        relevanceCustomersStatus = null;
        relevanceData = null;
        admiraltyToken += 1;
        admiraltyHost = null;
        admiraltyData = null;
        admiraltyTarget = null;
        admiraltyClaims = [];
        admiraltyEvidenceId = null;
        admiraltyEvidenceState = null;
        queueToken += 1;
        queueData = null;
        queueOpen = false;
        queueOffset = 0;
        queueFilters.state = 'PROPOSED';
        queueFilters.subject_type = '';
        queueFilters.origin = '';
        queueFilters.since = '';
        queueFilters.until = '';
        nav.hidden = true;
        clearView();
        if (dialog?.open) { suppressedClose += 1; dialog.close(); }
    }

    async function request(path, options = {}) {
        const response = await fetch('/api/mssp/' + path, { cache: 'no-store', ...options });
        let body = null;
        try { body = await response.json(); } catch (_) { body = null; }
        if (!response.ok) {
            const error = new Error(typeof body?.detail === 'string' ? body.detail : 'Request rejected');
            error.status = response.status;
            error.reason = typeof body?.reason_code === 'string' ? body.reason_code : null;
            throw error;
        }
        return body;
    }

    function errorText(error) {
        if (error.status === 404) return NOT_FOUND;
        if (error.status === 403) return NO_ACCESS;
        if (error.status >= 400 && error.status < 500 && error.status !== 401) return REFUSED;
        return UNAVAILABLE;
    }

    function fail(error, version) {
        if (!current(version)) return;
        if (error.status === 401) { reset(); return; }
        listToken += 1;
        detailToken += 1;
        if (!dialog) return;
        dialog.querySelector('#evidence-list').replaceChildren();
        dialog.querySelector('#evidence-list').hidden = true;
        dialog.querySelector('#evidence-detail').hidden = true;
        dialog.querySelector('#evidence-detail-body').replaceChildren();
        for (const id of ['evidence-fields', 'evidence-freshness', 'evidence-claims']) {
            dialog.querySelector('#' + id).replaceChildren();
            dialog.querySelector('#' + id).hidden = true;
        }
        dialog.querySelector('#evidence-claims-message').textContent = '';
        dialog.querySelector('#evidence-pager').hidden = true;
        setStatus(dialog.querySelector('#evidence-message'), errorText(error), 'error');
    }

    async function identity() {
        reset();
        const user = window.MantisAuth?.getUser();
        if (!user || user.id === 'workstation_user') return;
        userId = user.id;
        const version = generation;
        try {
            const result = await request('registry/context');
            if (!current(version) || result.user_id !== userId) return;
            ready = true;
            nav.hidden = false;
        } catch (_) {
            if (current(version)) reset();
        }
    }

    function updatePager(items, total) {
        const pager = dialog.querySelector('#evidence-pager');
        const page = dialog.querySelector('#evidence-page');
        pager.hidden = total === 0;
        page.textContent = items.length
            ? `${offset + 1}–${offset + items.length} / ${total}`
            : `0 / ${total}`;
        dialog.querySelector('#evidence-previous').disabled = offset === 0;
        dialog.querySelector('#evidence-next').disabled = offset + items.length >= total;
    }

    function cell(row, text, className) {
        const node = element('td', className, text);
        row.append(node);
        return node;
    }

    function renderList(items) {
        const list = dialog.querySelector('#evidence-list');
        list.replaceChildren();
        const table = element('table', 'evidence-table');
        const head = element('thead');
        const headRow = element('tr');
        for (const label of ['Type', 'Title', 'External ID', 'Version', 'Retrieved', 'Trust', 'Attribution']) {
            const th = element('th', null, label);
            th.scope = 'col';
            headRow.append(th);
        }
        head.append(headRow);
        const body = element('tbody');
        for (const item of items) {
            const row = element('tr', 'evidence-row');
            row.dataset.evidenceId = item.id;
            cell(row, item.object_type || '—');
            const titleCell = element('td', 'evidence-title-cell');
            const open = element('button', 'evidence-open', item.title || '(untitled evidence)');
            open.type = 'button';
            open.addEventListener('click', () => openRecord(item.id));
            titleCell.append(open);
            row.append(titleCell);
            cell(row, item.external_id || '—', 'evidence-id');
            cell(row, String(item.version));
            cell(row, item.retrieved_at || '—');
            cell(row, item.trust_level || '—');
            cell(row, item.attribution || '—');
            body.append(row);
        }
        table.append(head, body);
        list.append(table);
        list.hidden = false;
    }

    async function loadList(version) {
        const token = ++listToken;
        detailToken += 1;
        const message = dialog.querySelector('#evidence-message');
        const list = dialog.querySelector('#evidence-list');
        const detail = dialog.querySelector('#evidence-detail');
        list.replaceChildren();
        list.hidden = true;
        detail.hidden = true;
        dialog.querySelector('#evidence-detail-body').replaceChildren();
        for (const id of ['evidence-fields', 'evidence-freshness', 'evidence-claims']) {
            dialog.querySelector('#' + id).replaceChildren();
            dialog.querySelector('#' + id).hidden = true;
        }
        dialog.querySelector('#evidence-claims-message').textContent = '';
        dialog.querySelector('#evidence-pager').hidden = true;
        setStatus(message, 'Loading evidence…', 'loading');
        let path = `intel/evidence?limit=${PAGE}&offset=${offset}`;
        if (objectType) path += `&type=${objectType}`;
        if (query) path += `&q=${encodeURIComponent(query)}`;
        try {
            const result = await request(path);
            if (!current(version) || token !== listToken) return;
            updatePager(result.items, result.total);
            if (!result.items.length) {
                setStatus(message, 'No evidence matches these filters.', 'empty');
                return;
            }
            clearStatus(message);
            renderList(result.items);
        } catch (error) {
            if (token !== listToken) return;
            fail(error, version);
        }
    }

    function addFacts(mount, values, pairs) {
        const list = element('dl', 'evidence-facts');
        const add = (label, value) => {
            list.append(element('dt', null, label));
            list.append(element('dd', null, value === null || value === undefined || value === '' ? '—' : String(value)));
        };
        for (const [label, key] of pairs) add(label, values[key]);
        mount.append(list);
    }

    function textBlock(mount, title, value) {
        mount.append(element('h4', null, title));
        mount.append(element('p', value ? 'evidence-text' : 'evidence-empty',
            value || 'No text was returned.'));
    }

    function renderFields(fields) {
        const node = dialog.querySelector('#evidence-fields');
        node.replaceChildren();
        const entries = Object.entries(fields || {});
        if (!entries.length) {
            node.append(element('p', 'evidence-empty', 'No structured fields were returned.'));
        } else {
            const list = element('dl', 'evidence-facts');
            for (const [key, value] of entries) {
                list.append(element('dt', null, key));
                list.append(element('dd', null, typeof value === 'string' ? value : JSON.stringify(value)));
            }
            node.append(list);
        }
        node.hidden = false;
    }

    function renderFreshness(freshness) {
        const node = dialog.querySelector('#evidence-freshness');
        node.replaceChildren();
        const pre = element('pre', 'evidence-json');
        pre.textContent = JSON.stringify(freshness || {}, null, 2);
        node.append(pre);
        node.hidden = false;
    }

    function renderClaims(claims) {
        const node = dialog.querySelector('#evidence-claims');
        const message = dialog.querySelector('#evidence-claims-message');
        node.replaceChildren();
        message.textContent = '';
        if (!claims.length) {
            node.hidden = true;
            message.textContent = 'No claims recorded.';
            return;
        }
        const table = element('table', 'evidence-table');
        const head = element('thead');
        const headRow = element('tr');
        for (const label of ['Subject', 'Predicate', 'Object', 'Provider basis', 'Extraction', 'Review']) {
            const th = element('th', null, label);
            th.scope = 'col';
            headRow.append(th);
        }
        head.append(headRow);
        const body = element('tbody');
        for (const claim of claims) {
            const row = element('tr');
            cell(row, `${claim.subject_type || '—'}: ${claim.subject_value || '—'}`);
            cell(row, claim.predicate || '—');
            cell(row, `${claim.object_type || '—'}: ${claim.object_value || '—'}`);
            cell(row, claim.provider_basis || '—');
            cell(row, claim.extraction_method || '—');
            cell(row, claim.review_state || '—', 'evidence-review');
            body.append(row);
        }
        table.append(head, body);
        node.append(table);
        node.hidden = false;
    }

    function paintVersions() {
        const host = versionsHost;
        if (!host || !host.isConnected) return;
        host.replaceChildren(element('h4', null, 'Version history'));
        if (!versionsData || versionsData.status === 'loading') {
            host.append(element('p', 'evidence-note', VERSIONS_LOADING));
            return;
        }
        if (versionsData.status === 'error') {
            host.append(element('p', 'evidence-error', versionsData.message));
            return;
        }
        if (versionsData.items.length < 2) {
            host.append(element('p', 'evidence-note',
                versionsData.items.length ? VERSIONS_ONLY : VERSIONS_NONE));
            return;
        }
        const table = element('table', 'evidence-table');
        const head = element('thead');
        const headRow = element('tr');
        for (const label of ['Version', 'State', 'Retrieved', 'Current', 'Truncated', 'Supersedes']) {
            const th = element('th', null, label);
            th.scope = 'col';
            headRow.append(th);
        }
        head.append(headRow);
        const body = element('tbody');
        for (const item of versionsData.items) {
            const row = element('tr');
            cell(row, String(item.version));
            cell(row, item.state || '—');
            cell(row, item.retrieved_at || '—');
            cell(row, item.is_current ? 'Current' : '—');
            cell(row, item.truncated ? 'Truncated' : '—');
            cell(row, item.supersedes_id || '—', 'evidence-id');
            body.append(row);
        }
        table.append(head, body);
        host.append(table);
    }

    function versionsSection(mount) {
        const host = element('section', 'evidence-versions');
        host.setAttribute('aria-label', 'Version history');
        mount.append(host);
        versionsHost = host;
        paintVersions();
    }

    async function loadVersions(id, version, token) {
        versionsHost = null;
        versionsData = { status: 'loading', items: [], message: '' };
        try {
            const result = await request('intel/evidence/' + encodeURIComponent(id) + '/versions');
            if (!current(version) || token !== detailToken) return;
            versionsData = {
                status: 'ready',
                items: Array.isArray(result?.items) ? result.items : [],
                message: '',
            };
        } catch (error) {
            if (!current(version) || token !== detailToken) return;
            if (error.status === 401) { reset(); return; }
            versionsData = { status: 'error', items: [], message: errorText(error) };
        }
        paintVersions();
    }

    function relevancePath() {
        return 'customers/' + encodeURIComponent(relevanceCustomer) + '/evidence/'
            + encodeURIComponent(relevanceEvidenceId) + '/relevance';
    }

    function relevanceTriple(values) {
        if (!values) return '—';
        return [values.applicability, values.pir_alignment, values.telemetry_feasibility]
            .map(value => value || '—').join(' / ');
    }

    function paintRelevance() {
        const host = relevanceHost;
        if (!host || !host.isConnected) return;
        host.replaceChildren();
        host.append(element('h4', null, 'Customer relevance'));
        const label = element('label', null, 'Customer');
        const select = element('select');
        select.id = 'evidence-relevance-customer';
        const placeholder = element('option', null, 'Select a customer');
        placeholder.value = '';
        select.append(placeholder);
        for (const customer of relevanceCustomers || []) {
            const option = element('option', null, customer.display_name);
            option.value = customer.id;
            select.append(option);
        }
        select.value = relevanceCustomer || '';
        select.disabled = !relevanceCustomers;
        select.addEventListener('change', event => pickRelevanceCustomer(event.currentTarget.value));
        label.append(select);
        host.append(label);
        if (relevanceCustomersStatus) {
            const note = element('p', 'evidence-note');
            setStatus(note, relevanceCustomersStatus.message, relevanceCustomersStatus.state);
            host.append(note);
        }
        const status = element('p', 'evidence-relevance-status');
        host.append(status);
        const data = relevanceData;
        if (!relevanceCustomer) {
            setStatus(status, RELEVANCE_PICK, 'empty');
            return;
        }
        if (!data || data.status === 'loading') {
            setStatus(status, 'Loading relevance assessments…', 'loading');
            return;
        }
        if (data.status === 'error') {
            setStatus(status, data.message, 'error');
            return;
        }
        if (data.notice) setStatus(status, data.notice, 'ready');
        else clearStatus(status);
        relevanceProvenance(host, data.evidence || {});
        relevanceList(host, data.items, data.total);
        relevanceForm(host, status);
    }

    function relevanceProvenance(host, evidence) {
        const block = element('section', 'evidence-relevance-provenance');
        block.append(element('h5', null, 'Provenance'));
        addFacts(block, evidence, RELEVANCE_EVIDENCE);
        const freshness = evidence.freshness;
        const entries = freshness && typeof freshness === 'object' && !Array.isArray(freshness)
            ? Object.entries(freshness) : [];
        block.append(element('h5', null, 'Freshness'));
        if (!entries.length) {
            block.append(element('p', 'evidence-empty', 'No freshness was returned.'));
        } else {
            const list = element('dl', 'evidence-facts');
            for (const [key, value] of entries) {
                list.append(element('dt', null, key));
                list.append(element('dd', null, typeof value === 'string' ? value
                    : value === null || value === undefined ? '—' : JSON.stringify(value)));
            }
            block.append(list);
        }
        host.append(block);
    }

    function relevanceList(host, items, total) {
        const block = element('section', 'evidence-relevance-list');
        block.append(element('h5', null, 'Assessments'));
        if (!items.length) {
            block.append(element('p', 'evidence-empty', RELEVANCE_EMPTY));
            host.append(block);
            return;
        }
        const table = element('table', 'evidence-table');
        const head = element('thead');
        const headRow = element('tr');
        for (const title of ['Recorded (applicability / PIR / telemetry)',
            'Effective (applicability / PIR / telemetry)', 'Overall', 'Inventory state',
            'Reason codes', 'Rationale', 'Created at', 'Business impact recorded',
            'Business impact effective', 'Business impact reason', 'Assessment overall']) {
            const th = element('th', null, title);
            th.scope = 'col';
            headRow.append(th);
        }
        head.append(headRow);
        const body = element('tbody');
        for (const item of items) {
            const row = element('tr');
            cell(row, relevanceTriple(item.recorded));
            cell(row, relevanceTriple(item.effective));
            cell(row, item.overall || '—');
            cell(row, item.inventory_revision_state || '—');
            cell(row, Array.isArray(item.reason_codes) && item.reason_codes.length
                ? item.reason_codes.join(', ') : '—');
            cell(row, item.rationale || '—');
            cell(row, item.created_at || '—');
            cell(row, item.business_impact?.recorded ?? 'Not recorded');
            cell(row, item.business_impact?.effective ?? '—');
            cell(row, item.business_impact?.reason_code ?? '—');
            cell(row, item.assessment_overall ?? '—');
            body.append(row);
        }
        table.append(head, body);
        block.append(table);
        if (total > items.length) {
            block.append(element('p', 'evidence-note',
                `Showing ${items.length} of ${total} assessments.`));
        }
        host.append(block);
    }

    function optionSelect(id, labelText) {
        const label = element('label', null, labelText);
        const select = element('select');
        select.id = id;
        label.append(select);
        return { label, select };
    }

    function sharedTextNote(id) {
        const note = element('p', 'evidence-note', SHARED_TEXT);
        note.id = id;
        return note;
    }

    function fillSelect(select, rows, placeholder, labelOf) {
        select.replaceChildren();
        const blank = element('option', null, placeholder);
        blank.value = '';
        select.append(blank);
        for (const row of rows) {
            const option = element('option', null, labelOf(row));
            option.value = row.id;
            select.append(option);
        }
    }

    function relevanceForm(host, status) {
        const data = relevanceData;
        const form = element('form', 'evidence-relevance-form');
        form.append(element('h5', null, 'Record an assessment'));
        const fields = element('fieldset');
        fields.append(element('legend', null, 'Assessment'));

        const pir = optionSelect('evidence-relevance-pir', 'PIR');
        fillSelect(pir.select, [], '', 'Select a PIR');
        for (const item of data.pirs) {
            const revision = item.active_revision || item.latest_revision || null;
            const option = element('option', null,
                (revision ? revision.decision : 'PIR without a revision') + ' · ' + item.status);
            option.value = item.id;
            pir.select.append(option);
        }
        fields.append(pir.label);
        if (!data.pirs.length) {
            fields.append(element('p', 'evidence-note',
                data.pirsMessage || 'No PIRs recorded for this customer.'));
        }

        const dimensions = {};
        for (const [key, labelText, values] of RELEVANCE_DIMENSIONS) {
            const control = optionSelect('evidence-relevance-' + key, labelText);
            fillSelect(control.select, values.map(value => ({ id: value })), 'Select a value', row => row.id);
            fields.append(control.label);
            dimensions[key] = control.select;
        }

        const rationaleLabel = element('label', null, 'Rationale');
        const rationale = element('textarea');
        rationale.id = 'evidence-relevance-rationale';
        rationale.maxLength = 2000;
        rationale.rows = 3;
        rationaleLabel.append(rationale);
        fields.append(rationaleLabel);

        const impact = optionSelect('evidence-business-impact', 'Business impact (optional)');
        fillSelect(impact.select, ['MATCHED', 'PARTIALLY_MATCHED', 'NOT_MATCHED', 'UNKNOWN']
            .map(id => ({ id })), 'Not recorded', row => row.id);
        const businessElement = optionSelect('evidence-business-element', 'Business element');
        fillSelect(businessElement.select, ['ASSET_CLASS', 'PROCESS', 'REVENUE', 'OBLIGATION', 'SAFETY', 'NONE']
            .map(id => ({ id })), 'Select an element', row => row.id);
        const impactLabel = element('label', null, 'Business impact rationale');
        const impactRationale = element('textarea');
        impactRationale.id = 'evidence-business-rationale';
        impactRationale.maxLength = 2000;
        impactLabel.append(impactRationale);
        fields.append(impact.label, businessElement.label, impactLabel);

        const scope = element('fieldset');
        scope.append(element('legend', null, 'Telemetry scope (optional)'));
        const instances = (data.instances || []).filter(row => row.status === 'ACTIVE');
        const instance = optionSelect('evidence-relevance-instance', 'Instance');
        const domain = optionSelect('evidence-relevance-domain', 'Domain');
        const source = optionSelect('evidence-relevance-log-source', 'Log source');
        const category = optionSelect('evidence-relevance-category', 'Event category');
        const refreshScope = () => {
            const row = instances.find(item => item.id === instance.select.value) || null;
            const active = key => (row && Array.isArray(row[key]) ? row[key] : [])
                .filter(item => item.status === 'ACTIVE');
            fillSelect(domain.select, active('domains'), 'Not observed', item => item.name || item.id);
            fillSelect(source.select, active('log_sources'), 'Not observed', item => item.name || item.id);
            fillSelect(category.select, active('event_categories'), 'No event category',
                item => item.name || item.category_key || item.id);
        };
        instance.select.addEventListener('change', refreshScope);
        fillSelect(instance.select, instances, 'Not observed', row => row.display_name || row.id);
        refreshScope();
        scope.append(instance.label, domain.label, source.label, category.label);
        if (data.instancesMessage) scope.append(element('p', 'evidence-note', data.instancesMessage));

        const submit = element('button', null, 'Record assessment');
        submit.type = 'submit';
        submit.id = 'evidence-relevance-submit';
        form.append(fields, scope, submit);
        form.addEventListener('submit', async event => {
            event.preventDefault();
            if (submit.disabled) return;
            const pirId = pir.select.value;
            const payload = {
                pir_id: pirId,
                applicability: dimensions.applicability.value,
                pir_alignment: dimensions.pir_alignment.value,
                telemetry_feasibility: dimensions.telemetry_feasibility.value,
                rationale: rationale.value.trim(),
            };
            if (!pirId || !payload.applicability || !payload.pir_alignment
                || !payload.telemetry_feasibility || !payload.rationale) {
                setStatus(status, RELEVANCE_INCOMPLETE, 'error');
                return;
            }
            if (impact.select.value) {
                if (!impactRationale.value.trim() || !businessElement.select.value) {
                    setStatus(status, 'Choose a business element and provide a business impact rationale.', 'error');
                    return;
                }
                if ((impact.select.value === 'UNKNOWN') !== (businessElement.select.value === 'NONE')) {
                    setStatus(status, 'UNKNOWN requires NONE; other values require a named business element.', 'error');
                    return;
                }
                payload.business_impact = impact.select.value;
                payload.business_element = businessElement.select.value;
                payload.business_impact_rationale = impactRationale.value.trim();
            }
            if (instance.select.value && domain.select.value && source.select.value) {
                payload.telemetry_scope = {
                    instance_id: instance.select.value,
                    domain_id: domain.select.value,
                    log_source_type_id: source.select.value,
                };
                if (category.select.value) payload.telemetry_scope.event_category_id = category.select.value;
            }
            const version = generation;
            const token = relevanceToken;
            fields.disabled = true;
            scope.disabled = true;
            submit.disabled = true;
            submit.textContent = 'Recording…';
            setStatus(status, 'Recording assessment…', 'loading');
            try {
                await request(relevancePath(), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });
                if (!current(version) || token !== relevanceToken) return;
                loadRelevance(version, 'Assessment recorded.');
            } catch (error) {
                if (!current(version) || token !== relevanceToken) return;
                if (error.status === 401) { reset(); return; }
                fields.disabled = false;
                scope.disabled = false;
                submit.disabled = false;
                submit.textContent = 'Record assessment';
                setStatus(status, errorText(error), 'error');
            }
        });
        host.append(form);
    }

    function pickRelevanceCustomer(id) {
        relevanceCustomer = id || null;
        relevanceToken += 1;
        relevanceData = null;
        paintRelevance();
        if (relevanceCustomer) loadRelevance(generation);
    }

    async function loadRelevanceCustomers(version) {
        relevanceCustomersStatus = { message: 'Loading customers…', state: 'loading' };
        try {
            const result = await request('customers?limit=100&offset=0');
            if (!current(version)) return;
            relevanceCustomers = Array.isArray(result.items) ? result.items : [];
            relevanceCustomersStatus = !relevanceCustomers.length
                ? { message: 'No assigned customers.', state: 'empty' }
                : result.total > relevanceCustomers.length
                    ? { message: `Showing ${relevanceCustomers.length} of ${result.total} customers.`, state: 'ready' }
                    : null;
        } catch (error) {
            if (!current(version)) return;
            if (error.status === 401) { reset(); return; }
            relevanceCustomers = [];
            relevanceCustomersStatus = { message: errorText(error), state: 'error' };
        }
        paintRelevance();
    }

    async function loadRelevance(version, notice) {
        const token = ++relevanceToken;
        relevanceData = { status: 'loading' };
        paintRelevance();
        const customerPath = 'customers/' + encodeURIComponent(relevanceCustomer);
        const [main, pirs, instances] = await Promise.allSettled([
            request(relevancePath() + '?limit=50&offset=0'),
            request(customerPath + '/pirs?limit=50&offset=0'),
            request('qradar/instances'),
        ]);
        if (!current(version) || token !== relevanceToken) return;
        if (main.status === 'rejected') {
            if (main.reason?.status === 401) { reset(); return; }
            relevanceData = { status: 'error', message: errorText(main.reason) };
            paintRelevance();
            return;
        }
        if ([pirs, instances].some(outcome => outcome.status === 'rejected'
            && outcome.reason?.status === 401)) { reset(); return; }
        const payload = main.value || {};
        relevanceData = {
            status: 'ready',
            notice: notice || '',
            evidence: payload.evidence || {},
            items: Array.isArray(payload.items) ? payload.items : [],
            total: Number.isInteger(payload.total) ? payload.total : 0,
            pirs: pirs.status === 'fulfilled' && Array.isArray(pirs.value?.items) ? pirs.value.items : [],
            pirsMessage: pirs.status === 'rejected' ? errorText(pirs.reason) : '',
            instances: instances.status === 'fulfilled' && Array.isArray(instances.value?.items)
                ? instances.value.items : [],
            instancesMessage: instances.status === 'rejected' ? errorText(instances.reason) : '',
        };
        paintRelevance();
    }

    function relevanceSection(mount, evidenceId) {
        const host = element('section', 'evidence-relevance');
        host.setAttribute('aria-label', 'Customer relevance');
        mount.append(host);
        relevanceHost = host;
        relevanceEvidenceId = evidenceId;
        const version = generation;
        if (!relevanceCustomers) loadRelevanceCustomers(version);
        paintRelevance();
        if (relevanceCustomer) loadRelevance(version);
    }

    // --- M4.4: Admiralty ratings and the review queue ----------------------

    function admiraltyErrorText(error) {
        if (error.status === 403 && error.reason === 'SEPARATION_OF_DUTIES') return REVIEW_SELF;
        if (error.status === 409) {
            if (error.reason === 'SUBJECT_NOT_CURRENT') return ADMIRALTY_LOCKED;
            if (error.reason === 'NOT_LATEST_VERSION') {
                return 'A newer version exists. Reload the history and record against it.';
            }
            if (error.reason === 'NEW_VERSION_REQUIRED') return REVIEW_FINAL;
            if (error.reason === 'ILLEGAL_TRANSITION') return 'That review transition is not allowed.';
            if (error.reason === 'CONFLICT') return 'Another decision was recorded first. Reload and retry.';
        }
        if (error.status === 422) {
            return 'The rating was rejected. Check both codes, the confidence and the rationale.';
        }
        return errorText(error);
    }

    function reviewErrorText(error) {
        if (error.status === 403) {
            return error.reason === 'SEPARATION_OF_DUTIES' ? REVIEW_SELF : NO_ACCESS;
        }
        if (error.status === 409) {
            if (error.reason === 'NEW_VERSION_REQUIRED') return REVIEW_FINAL;
            if (error.reason === 'ILLEGAL_TRANSITION') return 'That review transition is not allowed.';
            if (error.reason === 'CONFLICT') return 'Another decision was recorded first. Reload and retry.';
            if (error.reason === 'SUBJECT_NOT_CURRENT') return 'The review subject is no longer current.';
        }
        if (error.status === 404) return 'The review subject is not available.';
        if (error.status === 422) return 'The review was rejected. Check the reason and the note.';
        return errorText(error);
    }

    function admiraltyTargets() {
        const targets = [{ id: '', label: 'Evidence record' }];
        admiraltyClaims.forEach((claim, index) => {
            targets.push({
                id: claim.id,
                label: `Claim ${index + 1}: ${claim.subject_type || '—'}: ${claim.subject_value || '—'}`
                    + ` → ${claim.predicate || '—'} → ${claim.object_type || '—'}: ${claim.object_value || '—'}`,
            });
        });
        return targets;
    }

    function pickAdmiraltyTarget(value) {
        const claim = admiraltyClaims.find(item => item.id === value) || null;
        admiraltyTarget = claim
            ? { kind: 'claim', id: claim.id, state: null }
            : { kind: 'evidence', id: admiraltyEvidenceId, state: admiraltyEvidenceState };
    }

    function admiraltyReadOnly() {
        if (admiraltyEvidenceState && admiraltyEvidenceState !== 'ACTIVE') return ADMIRALTY_LOCKED;
        const newest = admiraltyData?.status === 'ready' ? admiraltyData.items[0] : null;
        if (newest && newest.evidence_current === false) return ADMIRALTY_LOCKED;
        return '';
    }

    function admiraltyForm(host, status, newest) {
        const form = element('form', 'evidence-admiralty-form');
        form.append(element('h5', null, newest ? 'Record a new version' : 'Record a rating'));
        const fields = element('fieldset');
        fields.append(element('legend', null, 'Assessment'));
        const source = optionSelect('evidence-admiralty-source', 'Source reliability');
        fillSelect(source.select, ADMIRALTY_RELIABILITY.map(value => ({ id: value })),
            'Select A–F', row => row.id);
        const credibility = optionSelect('evidence-admiralty-credibility', 'Information credibility');
        fillSelect(credibility.select, ADMIRALTY_CREDIBILITY.map(value => ({ id: value })),
            'Select 1–6', row => row.id);
        const confidence = optionSelect('evidence-admiralty-confidence', 'Analyst confidence');
        fillSelect(confidence.select, ADMIRALTY_CONFIDENCE.map(value => ({ id: value })),
            'Select a confidence', row => row.id);
        const rationaleLabel = element('label', null, 'Rationale');
        const rationale = element('textarea');
        rationale.id = 'evidence-admiralty-rationale';
        rationale.maxLength = 2000;
        rationale.rows = 3;
        rationale.setAttribute('aria-describedby', 'evidence-admiralty-rationale-shared');
        rationaleLabel.append(rationale, sharedTextNote('evidence-admiralty-rationale-shared'));
        fields.append(source.label, credibility.label, confidence.label, rationaleLabel);
        const submit = element('button', null, 'Record rating');
        submit.type = 'submit';
        submit.id = 'evidence-admiralty-submit';
        form.append(fields, submit);
        form.addEventListener('submit', async event => {
            event.preventDefault();
            if (submit.disabled) return;
            const payload = {
                source_reliability: source.select.value,
                information_credibility: credibility.select.value,
                analyst_confidence: confidence.select.value,
                rationale: rationale.value.trim(),
            };
            if (!payload.source_reliability || !payload.information_credibility
                || !payload.analyst_confidence || !payload.rationale) {
                setStatus(status, ADMIRALTY_INCOMPLETE, 'error');
                return;
            }
            if (admiraltyTarget.kind === 'claim') payload.claim_id = admiraltyTarget.id;
            else payload.evidence_record_id = admiraltyTarget.id;
            if (newest) payload.supersedes_id = newest.id;
            const version = generation;
            const token = admiraltyToken;
            fields.disabled = true;
            submit.disabled = true;
            submit.textContent = 'Recording…';
            setStatus(status, 'Recording rating…', 'loading');
            try {
                await request('intel/assessments', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });
                if (!current(version) || token !== admiraltyToken) return;
                loadAdmiralty(version, 'Rating recorded.');
            } catch (error) {
                if (!current(version) || token !== admiraltyToken) return;
                if (error.status === 401) { reset(); return; }
                fields.disabled = false;
                submit.disabled = false;
                submit.textContent = 'Record rating';
                setStatus(status, admiraltyErrorText(error), 'error');
            }
        });
        host.append(form);
    }

    function admiraltyHistory(host, items) {
        const block = element('section', 'evidence-admiralty-history');
        block.append(element('h5', null, 'Rating history'));
        const table = element('table', 'evidence-table');
        const head = element('thead');
        const headRow = element('tr');
        for (const title of ['Version', 'Source', 'Information', 'Confidence', 'Review',
            'Author', 'Created at', 'Newest', 'Origin changed']) {
            const th = element('th', null, title);
            th.scope = 'col';
            headRow.append(th);
        }
        head.append(headRow);
        const body = element('tbody');
        for (const item of items) {
            const row = element('tr');
            row.dataset.assessmentId = item.id;
            cell(row, String(item.version));
            cell(row, item.source_reliability || '—');
            cell(row, item.information_credibility || '—');
            cell(row, item.analyst_confidence || '—');
            cell(row, item.review_state || '—');
            cell(row, item.created_by || '—');
            cell(row, item.created_at || '—');
            cell(row, item.latest_version ? 'Newest' : '—');
            cell(row, item.origin_changed ? 'Changed' : '—');
            body.append(row);
        }
        table.append(head, body);
        block.append(table);
        host.append(block);
    }

    function admiraltyNewest(host, item, status) {
        const block = element('section', 'evidence-admiralty-current');
        block.append(element('h5', null, 'Newest rating'));
        addFacts(block, item, [
            ['Source reliability', 'source_reliability'],
            ['Information credibility', 'information_credibility'],
            ['Analyst confidence', 'analyst_confidence'],
            ['Review state', 'review_state'],
            ['Version', 'version'],
            ['Author', 'created_by'],
            ['Author kind', 'author_kind'],
            ['Created at', 'created_at'],
            ['Origin key', 'origin_key'],
            ['Current origin key', 'current_origin_key'],
            ['Origin changed', 'origin_changed'],
            ['Evidence current', 'evidence_current'],
            ['Target state', 'target_state'],
        ]);
        textBlock(block, 'Rationale', item.rationale);
        const final = item.review_state === 'ACCEPTED' || item.review_state === 'REJECTED';
        const reviewable = !final && item.evidence_current !== false && admiraltyReadOnly() === '';
        if (reviewable) {
            block.append(reviewForm('ADMIRALTY', item.id,
                { author_id: item.created_by, author_kind: item.author_kind }, status,
                'evidence-review-card', () => loadAdmiralty(generation, REVIEW_RECORDED)));
        } else if (final) {
            block.append(element('p', 'evidence-note', ADMIRALTY_FINAL));
        }
        host.append(block);
    }

    function paintAdmiralty() {
        const host = admiraltyHost;
        if (!host || !host.isConnected) return;
        host.replaceChildren();
        host.append(element('h4', null, 'Admiralty rating'));
        const controls = element('div', 'evidence-admiralty-controls');
        const targetLabel = element('label', null, 'Target');
        const target = element('select');
        target.id = 'evidence-admiralty-target';
        for (const item of admiraltyTargets()) {
            const option = element('option', null, item.label);
            option.value = item.id;
            target.append(option);
        }
        target.value = admiraltyTarget?.kind === 'claim' ? admiraltyTarget.id : '';
        targetLabel.append(target);
        const load = element('button', null, 'Show rating history');
        load.type = 'button';
        load.id = 'evidence-admiralty-load';
        load.addEventListener('click', () => {
            pickAdmiraltyTarget(target.value);
            admiraltyData = null;
            loadAdmiralty(generation);
        });
        controls.append(targetLabel, load);
        host.append(controls);
        const status = element('p', 'evidence-admiralty-status');
        host.append(status);
        const data = admiraltyData;
        if (!data) {
            setStatus(status, ADMIRALTY_PROMPT, 'empty');
            return;
        }
        if (data.status === 'loading') {
            setStatus(status, ADMIRALTY_LOADING, 'loading');
            return;
        }
        if (data.status === 'error') {
            setStatus(status, data.message, 'error');
            return;
        }
        if (data.notice) setStatus(status, data.notice, 'ready');
        else clearStatus(status);
        const newest = data.items[0] || null;
        if (data.total > data.items.length) {
            host.append(element('p', 'evidence-note',
                `Showing ${data.items.length} of ${data.total} versions.`));
        }
        if (!newest) {
            setStatus(status, ADMIRALTY_NONE, 'empty');
        } else {
            admiraltyNewest(host, newest, status);
            if (data.items.length > 1) admiraltyHistory(host, data.items);
        }
        const readOnly = admiraltyReadOnly();
        if (readOnly) {
            host.append(element('p', 'evidence-state evidence-locked', readOnly));
            return;
        }
        admiraltyForm(host, status, newest);
    }

    async function loadAdmiralty(version, notice) {
        const token = ++admiraltyToken;
        admiraltyData = { status: 'loading' };
        paintAdmiralty();
        const base = admiraltyTarget.kind === 'claim'
            ? 'claim_id=' + encodeURIComponent(admiraltyTarget.id)
            : 'evidence_id=' + encodeURIComponent(admiraltyTarget.id);
        try {
            const result = await request('intel/assessments?' + base + '&limit=100&offset=0');
            if (!current(version) || token !== admiraltyToken) return;
            admiraltyData = {
                status: 'ready',
                items: Array.isArray(result?.items) ? result.items : [],
                total: Number.isInteger(result?.total) ? result.total : 0,
                notice: notice || '',
            };
        } catch (error) {
            if (!current(version) || token !== admiraltyToken) return;
            if (error.status === 401) { reset(); return; }
            admiraltyData = { status: 'error', message: admiraltyErrorText(error) };
        }
        paintAdmiralty();
    }

    function admiraltySection(mount, data) {
        const host = element('section', 'evidence-admiralty');
        host.setAttribute('aria-label', 'Admiralty rating');
        mount.append(host);
        admiraltyHost = host;
        admiraltyEvidenceId = data.id;
        admiraltyEvidenceState = data.is_current === false ? 'SUPERSEDED' : data.state;
        admiraltyClaims = Array.isArray(data.claims)
            ? data.claims.filter(claim => claim && claim.id) : [];
        admiraltyTarget = { kind: 'evidence', id: data.id, state: admiraltyEvidenceState };
        admiraltyData = null;
        paintAdmiralty();
    }

    function reviewForm(subjectType, subjectId, subject, status, prefix, reload) {
        const form = element('form', 'evidence-review-form');
        form.dataset.subjectId = subjectId;
        form.append(element('h6', null, 'Review'));
        if (subject.author_kind === 'AUTOMATION') {
            form.append(element('p', 'evidence-note', REVIEW_AUTOMATION));
            return form;
        }
        if (subject.author_id && subject.author_id === userId) {
            form.append(element('p', 'evidence-note', REVIEW_SELF));
            return form;
        }
        const reason = optionSelect(prefix + '-reason', 'Reason code');
        fillSelect(reason.select, REVIEW_REASONS.map(value => ({ id: value })),
            'No reason code', row => row.id);
        const noteLabel = element('label', null, 'Note');
        const note = element('textarea');
        note.id = prefix + '-note';
        note.maxLength = 2000;
        note.rows = 2;
        note.setAttribute('aria-describedby', prefix + '-note-shared');
        noteLabel.append(note, sharedTextNote(prefix + '-note-shared'));
        const actions = element('div', 'evidence-review-actions');
        const buttons = [];
        for (const [decision, label] of [['ACCEPT', 'Accept'], ['REQUEST_EVIDENCE', 'Request evidence'],
            ['REJECT', 'Reject']]) {
            const button = element('button', null, label);
            button.type = 'button';
            button.dataset.decision = decision;
            button.addEventListener('click', () => send(decision));
            actions.append(button);
            buttons.push(button);
        }
        form.append(reason.label, noteLabel, actions);
        let busy = false;
        const send = async decision => {
            if (busy) return;
            const text = note.value.trim();
            if ((decision === 'REJECT' || decision === 'REQUEST_EVIDENCE') && !text) {
                setStatus(status, REVIEW_NOTE, 'error');
                return;
            }
            const payload = { subject_type: subjectType, subject_id: subjectId, decision };
            if (reason.select.value) payload.reason_code = reason.select.value;
            if (text) payload.note = text;
            const version = generation;
            busy = true;
            for (const button of buttons) button.disabled = true;
            setStatus(status, 'Recording review…', 'loading');
            try {
                await request('intel/reviews', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });
                if (!current(version)) return;
                reload();
            } catch (error) {
                if (!current(version)) return;
                if (error.status === 401) { reset(); return; }
                busy = false;
                for (const button of buttons) button.disabled = false;
                setStatus(status, reviewErrorText(error), 'error');
            }
        };
        form.addEventListener('submit', event => event.preventDefault());
        return form;
    }

    function propositionTable(host, proposition) {
        const block = element('section', 'evidence-queue-proposition');
        block.append(element('h6', null, 'Proposition'));
        addFacts(block, proposition, [
            ['Subject type', 'subject_type'], ['Subject value', 'subject_value'],
            ['Predicate', 'predicate'], ['Object type', 'object_type'],
            ['Object value', 'object_value'],
        ]);
        host.append(block);
    }

    function queueItem(item, index) {
        const card = element('article', 'evidence-queue-item');
        card.dataset.subjectType = item.subject_type;
        card.dataset.subjectId = item.subject_id;
        card.append(element('h5', null,
            `${item.subject_type} · ${item.state}${item.version ? ' · v' + item.version : ''}`));
        addFacts(card, item, [
            ['Subject id', 'subject_id'], ['Evidence id', 'evidence_record_id'],
            ['Claim id', 'claim_id'], ['Origin key', 'origin_key'],
            ['Author', 'author_id'], ['Author kind', 'author_kind'],
            ['Created at', 'created_at'], ['From state', 'from_state'],
            ['Recorded state', 'recorded_review_state'],
        ]);
        if (item.source_reliability !== undefined) {
            addFacts(card, item, [
                ['Source reliability', 'source_reliability'],
                ['Information credibility', 'information_credibility'],
                ['Analyst confidence', 'analyst_confidence'],
            ]);
            textBlock(card, 'Rationale', item.rationale);
        }
        if (item.proposition) propositionTable(card, item.proposition);
        const status = element('p', 'evidence-queue-item-status');
        card.append(status);
        if (item.state === 'PROPOSED' || item.state === 'NEEDS_EVIDENCE') {
            card.append(reviewForm(item.subject_type, item.subject_id, item, status,
                'evidence-review-queue-' + index, () => loadQueue(generation, REVIEW_RECORDED)));
        } else {
            card.append(element('p', 'evidence-note', REVIEW_FINAL));
        }
        return card;
    }

    function updateQueuePager(items, total) {
        const pager = dialog.querySelector('#evidence-queue-pager');
        pager.hidden = total === 0;
        const page = dialog.querySelector('#evidence-queue-page');
        page.textContent = items.length
            ? `${queueOffset + 1}–${queueOffset + items.length} / ${total}`
            : `0 / ${total}`;
        dialog.querySelector('#evidence-queue-previous').disabled = queueOffset === 0;
        dialog.querySelector('#evidence-queue-next').disabled = queueOffset + items.length >= total;
    }

    function paintQueue() {
        if (!dialog) return;
        const status = dialog.querySelector('#evidence-queue-status');
        const host = dialog.querySelector('#evidence-queue-items');
        dialog.querySelector('#evidence-queue-state').value = queueFilters.state;
        dialog.querySelector('#evidence-queue-subject').value = queueFilters.subject_type;
        dialog.querySelector('#evidence-queue-origin').value = queueFilters.origin;
        dialog.querySelector('#evidence-queue-since').value = queueFilters.since;
        dialog.querySelector('#evidence-queue-until').value = queueFilters.until;
        const data = queueData;
        if (!data) {
            setStatus(status, QUEUE_PROMPT, 'empty');
            return;
        }
        if (data.status === 'loading') {
            host.replaceChildren();
            dialog.querySelector('#evidence-queue-pager').hidden = true;
            setStatus(status, QUEUE_LOADING, 'loading');
            return;
        }
        if (data.status === 'error') {
            host.replaceChildren();
            dialog.querySelector('#evidence-queue-pager').hidden = true;
            setStatus(status, data.message, 'error');
            return;
        }
        if (!data.items.length) {
            host.replaceChildren();
            updateQueuePager(data.items, data.total);
            setStatus(status, QUEUE_EMPTY, 'empty');
            return;
        }
        host.replaceChildren();
        data.items.forEach((item, index) => host.append(queueItem(item, index)));
        updateQueuePager(data.items, data.total);
        if (data.notice) setStatus(status, data.notice, 'ready');
        else clearStatus(status);
    }

    async function loadQueue(version, notice) {
        const token = ++queueToken;
        queueData = { status: 'loading' };
        paintQueue();
        let path = 'intel/reviews?state=' + encodeURIComponent(queueFilters.state)
            + '&limit=' + PAGE + '&offset=' + queueOffset;
        if (queueFilters.subject_type) path += '&subject_type=' + queueFilters.subject_type;
        if (queueFilters.origin) path += '&origin=' + encodeURIComponent(queueFilters.origin);
        if (queueFilters.since) path += '&since=' + queueFilters.since;
        if (queueFilters.until) path += '&until=' + queueFilters.until;
        try {
            const result = await request(path);
            if (!current(version) || token !== queueToken) return;
            queueData = {
                status: 'ready',
                items: Array.isArray(result?.items) ? result.items : [],
                total: Number.isInteger(result?.total) ? result.total : 0,
                notice: notice || '',
            };
        } catch (error) {
            if (!current(version) || token !== queueToken) return;
            if (error.status === 401) { reset(); return; }
            queueData = { status: 'error', message: reviewErrorText(error) };
        }
        paintQueue();
    }

    function applyQueueFilters() {
        if (queueData?.status === 'loading') return;
        const origin = dialog.querySelector('#evidence-queue-origin').value.trim().toLowerCase();
        if (origin && !/^[a-z0-9][a-z0-9._:-]{2,199}$/.test(origin)) {
            setStatus(dialog.querySelector('#evidence-queue-status'),
                'Origin must be a lowercase key such as vendor-report:acme-2026-11.', 'error');
            return;
        }
        const since = dialog.querySelector('#evidence-queue-since').value;
        const until = dialog.querySelector('#evidence-queue-until').value;
        if (since && until && until < since) {
            setStatus(dialog.querySelector('#evidence-queue-status'),
                'The end date must not be before the start date.', 'error');
            return;
        }
        queueFilters.state = dialog.querySelector('#evidence-queue-state').value || 'PROPOSED';
        queueFilters.subject_type = dialog.querySelector('#evidence-queue-subject').value;
        queueFilters.origin = origin;
        queueFilters.since = since;
        queueFilters.until = until;
        queueOffset = 0;
        loadQueue(generation);
    }

    function toggleQueue() {
        const panel = dialog.querySelector('#evidence-review-queue-panel');
        queueOpen = panel.hidden;
        panel.hidden = !queueOpen;
        dialog.querySelector('#evidence-review-queue').setAttribute('aria-expanded', String(queueOpen));
        if (queueOpen) loadQueue(generation);
    }

    function lineageSection(mount, data) {
        const host = element('section', 'evidence-relevance');
        host.append(element('h4', null, 'Origin and corroboration'));
        host.append(element('p', 'evidence-note', 'Shared: visible to all workforce users.'));
        const origin = element('div');
        const status = element('p', 'evidence-note', 'Loading origin…');
        status.setAttribute('role', 'status');
        host.append(status, origin);
        const path = 'intel/evidence/' + encodeURIComponent(data.id) + '/origins';
        const version = generation;
        const token = detailToken;
        const valid = () => current(version) && token === detailToken && host.isConnected;
        async function load() {
            try {
                const result = await request(path);
                if (!valid()) return;
                origin.replaceChildren();
                clearStatus(status);
                for (const [label, value] of [['Display-effective origin', result.display_effective],
                    ['Counting-effective origin', result.counting_effective]]) {
                    const item = value || {};
                    origin.append(element('p', null, `${label}: ${item.origin_key || '—'} · ${item.origin_kind || '—'} · ${item.label || '—'} · ${item.review_state || '—'}`));
                }
                origin.append(element('h5', null, 'Assignment history'));
                const assignments = Array.isArray(result.assignments) ? result.assignments : [];
                if (!assignments.length) origin.append(element('p', 'evidence-note', 'No assignments recorded.'));
                for (const item of assignments) {
                    origin.append(element('p', null, `${item.id} · ${item.origin_key} · ${item.origin_kind} · ${item.label} · ${item.review_state} · ${item.note}`));
                }
                const form = element('form', 'evidence-relevance-form');
                form.append(element('h5', null, 'Propose origin'));
                const controls = {};
                for (const [key, title] of [['origin_key', 'Origin key'], ['origin_kind', 'Origin kind'],
                    ['label', 'Label (shared with all workforce users)'],
                    ['note', 'Note (shared with all workforce users)'], ['supersedes_id', 'Supersedes assignment id']]) {
                    const label = element('label', null, title);
                    const input = element(key === 'note' ? 'textarea' : key === 'origin_kind' ? 'select' : 'input');
                    if (key === 'origin_kind') for (const value of ['', 'PROVIDER', 'PRIMARY_SOURCE', 'VENDOR_REPORT', 'COMMUNITY', 'UNKNOWN']) {
                        const option = element('option', null, value || 'Select a kind'); option.value = value; input.append(option);
                    }
                    input.name = key;
                    input.required = key !== 'supersedes_id';
                    if (key === 'supersedes_id' && assignments.length) input.value = assignments[0].id;
                    label.append(input);
                    form.append(label);
                    controls[key] = input;
                }
                const submit = element('button', null, 'Propose origin');
                submit.type = 'submit';
                form.append(submit);
                form.addEventListener('submit', async event => {
                    event.preventDefault();
                    const payload = {};
                    for (const key of Object.keys(controls)) payload[key] = controls[key].value.trim();
                    payload.supersedes_id = payload.supersedes_id || null;
                    submit.disabled = true;
                    try {
                        await request(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
                        if (valid()) await load();
                    } catch (error) {
                        if (valid() && error.status === 401) { reset(); return; }
                        if (valid()) setStatus(status, error.status === 409 ? 'Origin conflict. Check the latest assignment and origin key.' : errorText(error), 'error');
                    } finally { submit.disabled = false; }
                });
                origin.append(form);
            } catch (error) {
                if (valid() && error.status === 401) { reset(); return; }
                if (valid()) setStatus(status, errorText(error), 'error');
            }
        }
        const claims = Array.isArray(data.claims) ? data.claims.filter(item => item.id) : [];
        if (claims.length) {
            const select = optionSelect('evidence-corroboration-claim', 'Claim');
            fillSelect(select.select, claims, 'Select a claim', item => `${item.subject_value || '—'} · ${item.predicate || '—'} · ${item.object_value || '—'}`);
            const results = element('div');
            let claimToken = 0;
            select.select.addEventListener('change', async () => {
                const selected = select.select.value;
                const requestToken = ++claimToken;
                results.replaceChildren();
                if (!selected) return;
                results.append(element('p', 'evidence-note', 'Loading corroboration…'));
                try {
                    const response = await request('intel/claims/' + encodeURIComponent(selected) + '/corroboration');
                    if (!valid() || requestToken !== claimToken) return;
                    results.replaceChildren();
                    results.append(element('p', null, `Independent lines: ${response.independent_lines} · Basis: ${response.basis} · Truncated: ${response.truncated}`));
                    propositionTable(results, response.proposition || {});
                    for (const item of response.origins || []) results.append(element('p', null,
                        `${item.origin_key} · ${item.origin_kind} · Evidence: ${(item.evidence_ids || []).join(', ')} · Truncated: ${item.truncated}`));
                    const excluded = response.excluded || {};
                    results.append(element('p', null, `Claims not accepted: ${excluded.claims_not_accepted} · Claims on superseded records: ${excluded.claims_on_superseded_records}`));
                } catch (error) {
                    if (valid() && requestToken === claimToken && error.status === 401) { reset(); return; }
                    if (valid() && requestToken === claimToken) results.replaceChildren(element('p', 'evidence-error', errorText(error)));
                }
            });
            host.append(select.label, results);
        }
        mount.append(host);
        load();
    }

    function stateNotice(mount, data) {
        if (data.state === 'LOCKED') {
            mount.append(element('p', 'evidence-state evidence-locked',
                'Locked by the provider: this read returned no unlocked content.'));
        } else if (data.state === 'TOMBSTONED') {
            mount.append(element('p', 'evidence-state evidence-tombstoned',
                'This record was tombstoned: its text and claims were removed.'));
        }
    }

    function renderDetail(data) {
        const detail = dialog.querySelector('#evidence-detail');
        const mount = dialog.querySelector('#evidence-detail-body');
        mount.replaceChildren();
        mount.hidden = false;
        detail.hidden = false;
        mount.append(element('h3', null, data.title || '(untitled evidence)'));
        stateNotice(mount, data);
        if (data.state === 'TOMBSTONED') {
            addFacts(mount, data, PROVENANCE.concat([['Deleted at', 'deleted_at'], ['Deleted by', 'deleted_by']]));
            versionsSection(mount);
            textBlock(mount, 'Summary', 'Text was removed.');
            textBlock(mount, 'Body', 'Text was removed.');
        } else if (data.state === 'LOCKED') {
            addFacts(mount, data, PROVENANCE.concat([['Truncated', 'truncated']]));
            versionsSection(mount);
        } else {
            addFacts(mount, data, PROVENANCE.concat([['Truncated', 'truncated']]));
            versionsSection(mount);
            textBlock(mount, 'Summary', data.summary);
            textBlock(mount, 'Body', data.body);
        }
        const source = element('p', 'evidence-source');
        source.append(document.createTextNode('Source URL: '));
        let sourceHref = null;
        if (data.source_url) {
            try {
                const parsed = new URL(data.source_url);
                if (parsed.protocol === 'http:' || parsed.protocol === 'https:') sourceHref = parsed.href;
            } catch (_) { sourceHref = null; }
        }
        if (sourceHref) {
            const link = element('a', null, data.source_url);
            link.href = sourceHref;
            link.rel = 'noopener noreferrer';
            link.target = '_blank';
            source.append(link);
        } else {
            source.append(document.createTextNode(data.source_url || '—'));
        }
        mount.append(source);
        renderFields(data.fields);
        renderFreshness(data.freshness);
        renderClaims(Array.isArray(data.claims) ? data.claims : []);
        relevanceSection(mount, data.id);
        if (data.state !== 'TOMBSTONED') { admiraltySection(mount, data); lineageSection(mount, data); }
    }

    async function openRecord(id) {
        const version = generation;
        const token = ++detailToken;
        admiraltyToken += 1;
        const detail = dialog.querySelector('#evidence-detail');
        const body = dialog.querySelector('#evidence-detail-body');
        const claimsMessage = dialog.querySelector('#evidence-claims-message');
        detail.hidden = false;
        body.hidden = false;
        body.replaceChildren(element('p', 'evidence-loading', 'Loading evidence record…'));
        dialog.querySelector('#evidence-claims').hidden = true;
        dialog.querySelector('#evidence-fields').hidden = true;
        dialog.querySelector('#evidence-freshness').hidden = true;
        claimsMessage.textContent = '';
        loadVersions(id, version, token);
        try {
            const data = await request('intel/evidence/' + encodeURIComponent(id));
            if (!current(version) || token !== detailToken) return;
            renderDetail(data);
        } catch (error) {
            if (!current(version) || token !== detailToken) return;
            if (error.status === 401) { reset(); return; }
            dialog.querySelector('#evidence-claims').hidden = true;
            dialog.querySelector('#evidence-fields').hidden = true;
            dialog.querySelector('#evidence-freshness').hidden = true;
            const node = element('p', 'evidence-error', errorText(error));
            node.setAttribute('role', 'alert');
            body.replaceChildren(node);
        }
    }

    function shell() {
        const typeOptions = ['<option value="">All types</option>']
            .concat(TYPES.map(type => `<option value="${type}">${type}</option>`)).join('');
        return `<header><h2 id="evidence-title">Evidence Library</h2><div class="evidence-header-actions"><button id="evidence-review-queue" type="button" aria-expanded="false" aria-controls="evidence-review-queue-panel">Review queue</button><button id="evidence-close" type="button">Close</button></div></header>
            <section class="evidence-filters" aria-label="Evidence filters">
            <label>Type<select id="evidence-type">${typeOptions}</select></label>
            <label>Search<input id="evidence-query" type="search" maxlength="200" placeholder="Title or summary"></label>
            <button id="evidence-search" type="button">Search</button>
            <button id="evidence-reset" type="button">Clear filters</button></section>
            <p id="evidence-message" role="status"></p>
            <section id="evidence-list" aria-label="Evidence records" hidden></section>
            <div class="mssp-pager" id="evidence-pager" hidden><button id="evidence-previous" type="button" aria-label="Previous evidence">Previous</button>
            <span id="evidence-page"></span><button id="evidence-next" type="button" aria-label="Next evidence">Next</button></div>
            <section id="evidence-detail" aria-label="Evidence record" hidden>
            <div id="evidence-detail-body"></div>
            <p id="evidence-claims-message" class="evidence-note"></p>
            <section id="evidence-fields" aria-label="Structured fields" hidden></section>
            <section id="evidence-freshness" aria-label="Freshness" hidden></section>
            <section id="evidence-claims" aria-label="Claims" hidden></section>
            </section>
            <section id="evidence-review-queue-panel" aria-label="Review queue" hidden>
            <h3>Review queue</h3>
            <div class="evidence-queue-filters">
            <label>State<select id="evidence-queue-state"><option value="PROPOSED">PROPOSED</option><option value="NEEDS_EVIDENCE">NEEDS_EVIDENCE</option><option value="ACCEPTED">ACCEPTED</option><option value="REJECTED">REJECTED</option></select></label>
            <label>Subject<select id="evidence-queue-subject"><option value="">All subjects</option><option value="ADMIRALTY">ADMIRALTY</option><option value="CLAIM">CLAIM</option><option value="ORIGIN">ORIGIN</option></select></label>
            <label>Origin<input id="evidence-queue-origin" type="text" maxlength="200" placeholder="provider:threadlinqs"></label>
            <label>Since<input id="evidence-queue-since" type="date"></label>
            <label>Until<input id="evidence-queue-until" type="date"></label>
            <button id="evidence-queue-apply" type="button">Apply filters</button></div>
            <p id="evidence-queue-status" role="status"></p>
            <div id="evidence-queue-items"></div>
            <div class="mssp-pager" id="evidence-queue-pager" hidden><button id="evidence-queue-previous" type="button" aria-label="Previous review subjects">Previous</button>
            <span id="evidence-queue-page"></span><button id="evidence-queue-next" type="button" aria-label="Next review subjects">Next</button></div>
            </section>`;
    }

    function ensureDialog() {
        if (dialog) return;
        dialog = document.createElement('dialog');
        dialog.id = 'evidence-library-dialog';
        dialog.setAttribute('aria-labelledby', 'evidence-title');
        dialog.innerHTML = shell();
        document.body.append(dialog);
        dialog.querySelector('#evidence-close').addEventListener('click', () => dialog.close());
        dialog.addEventListener('close', () => {
            if (suppressedClose) { suppressedClose -= 1; return; }
            listToken += 1;
            detailToken += 1;
        });
        dialog.querySelector('#evidence-type').addEventListener('change', event => {
            objectType = event.currentTarget.value;
            offset = 0;
            loadList(generation);
        });
        dialog.querySelector('#evidence-search').addEventListener('click', () => {
            query = dialog.querySelector('#evidence-query').value.trim();
            offset = 0;
            loadList(generation);
        });
        dialog.querySelector('#evidence-query').addEventListener('keydown', event => {
            if (event.key === 'Enter') {
                event.preventDefault();
                dialog.querySelector('#evidence-search').click();
            }
        });
        dialog.querySelector('#evidence-reset').addEventListener('click', () => {
            objectType = '';
            query = '';
            offset = 0;
            dialog.querySelector('#evidence-type').value = '';
            dialog.querySelector('#evidence-query').value = '';
            loadList(generation);
        });
        dialog.querySelector('#evidence-previous').addEventListener('click', () => {
            offset = Math.max(0, offset - PAGE);
            loadList(generation);
        });
        dialog.querySelector('#evidence-next').addEventListener('click', () => {
            offset += PAGE;
            loadList(generation);
        });
        dialog.querySelector('#evidence-review-queue').addEventListener('click', toggleQueue);
        dialog.querySelector('#evidence-queue-apply').addEventListener('click', applyQueueFilters);
        dialog.querySelector('#evidence-queue-previous').addEventListener('click', () => {
            queueOffset = Math.max(0, queueOffset - PAGE);
            loadQueue(generation);
        });
        dialog.querySelector('#evidence-queue-next').addEventListener('click', () => {
            queueOffset += PAGE;
            loadQueue(generation);
        });
    }

    async function open() {
        if (!ready || userId !== window.MantisAuth?.getUser()?.id) await identity();
        if (!ready) return;
        ensureDialog();
        if (!dialog.open) dialog.showModal();
        loadList(generation);
    }

    nav.addEventListener('click', open);
    window.addEventListener('mantis:identity', event => {
        if (!event.detail?.id) { reset(); return; }
        identity();
    });
    window.addEventListener('pagehide', reset);
    window.EvidenceLibraryUI = { open, reset };
    identity();
})();
