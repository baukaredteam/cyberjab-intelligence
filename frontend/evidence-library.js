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
            'Reason codes', 'Rationale', 'Created at']) {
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
    }

    async function openRecord(id) {
        const version = generation;
        const token = ++detailToken;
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
        return `<header><h2 id="evidence-title">Evidence Library</h2><button id="evidence-close" type="button">Close</button></header>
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
