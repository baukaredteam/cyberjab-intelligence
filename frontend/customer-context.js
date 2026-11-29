// Read-only M2 screens. Data lives only in these dialogs and is fetched again after identity or customer changes.
(function () {
    const NOT_FOUND = 'Customer context is not available.';
    const inventoryNav = document.getElementById('customer-inventory-nav');
    const pirNav = document.getElementById('pir-management-nav');
    const views = {
        inventory: { dialog: null, token: 0, listToken: 0, customerOffset: 0, contentOffset: 0, status: '' },
        pir: { dialog: null, token: 0, listToken: 0, customerOffset: 0, contentOffset: 0, status: '' },
    };
    const STATE_TEXT = {
        NONE: 'No inventory revision has been recorded for this customer.',
        DRAFT_ONLY: 'Only a draft revision exists; no revision is verified.',
        VERIFIED: 'A verified revision is within the maximum age.',
        STALE: 'The newest verified revision is older than the maximum age.',
    };
    const PIR_FIELDS = [
        ['Decision', 'decision'], ['Question', 'question'], ['Priority', 'priority'],
        ['Valid from', 'valid_from'], ['Valid until', 'valid_until'],
        ['Review interval (days)', 'review_interval_days'], ['Approval state', 'approval_state'],
        ['Approved at', 'approved_at'], ['Approved by', 'approved_by'], ['Rationale', 'rationale'],
        ['Created at', 'created_at'], ['Created by', 'created_by'],
    ];
    let generation = 0;
    let userId = null;
    let context = null;
    let selected = null;
    let suppressedClose = 0;
    let assessmentToken = 0;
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

    function clearContent(kind) {
        const dialog = views[kind].dialog;
        if (!dialog) return;
        const ids = kind === 'inventory'
            ? ['inventory-message', 'inventory-customers', 'inventory-customers-message', 'inventory-summary', 'inventory-detail']
            : ['pir-message', 'pir-customers', 'pir-customers-message', 'pir-list', 'pir-detail'];
        for (const id of ids) dialog.querySelector('#' + id).replaceChildren();
        if (kind === 'inventory') {
            dialog.querySelector('#customer-assessments').replaceChildren();
            dialog.querySelector('#inventory-summary').hidden = true;
            dialog.querySelector('#inventory-detail').hidden = true;
            dialog.querySelector('#inventory-page').textContent = '';
        } else {
            dialog.querySelector('#pir-list').hidden = true;
            dialog.querySelector('#pir-detail').hidden = true;
            dialog.querySelector('#pir-results-pager').hidden = true;
            dialog.querySelector('#pir-page').textContent = '';
            dialog.querySelector('#pir-results-page').textContent = '';
        }
    }

    function reset() {
        assessmentToken += 1;
        generation += 1;
        userId = null;
        context = null;
        selected = null;
        inventoryNav.hidden = true;
        pirNav.hidden = true;
        for (const kind of ['inventory', 'pir']) {
            const view = views[kind];
            view.token += 1;
            view.listToken += 1;
            view.customerOffset = 0;
            view.contentOffset = 0;
            view.status = '';
            if (!view.dialog) continue;
            const select = view.dialog.querySelector('#pir-status');
            if (select) select.value = '';
            clearContent(kind);
            if (view.dialog.open) { suppressedClose += 1; view.dialog.close(); }
        }
    }

    async function request(path, options = {}) {
        const response = await fetch('/api/mssp/' + path, { cache: 'no-store', ...options });
        const body = await response.json();
        if (!response.ok) {
            const error = new Error(typeof body.detail === 'string' ? body.detail : 'Request rejected');
            error.status = response.status;
            throw error;
        }
        return body;
    }

    function errorText(error) {
        if (error.status === 404) return NOT_FOUND;
        if (error.status === 403) return 'You do not have access to this customer context.';
        if (error.status === 422) return 'The request was rejected.';
        if (!error.status || error.status >= 500) return 'Customer context is unavailable.';
        return error.message || 'Request failed.';
    }

    function fail(kind, error, version, scope) {
        if (!current(version)) return;
        if (error.status === 401) { reset(); return; }
        const dialog = views[kind].dialog;
        const message = dialog.querySelector('#' + kind + (scope === 'customers' ? '-customers-message' : '-message'));
        setStatus(message, errorText(error), 'error');
        if (scope === 'customers') {
            dialog.querySelector('#' + kind + '-customers').replaceChildren();
            dialog.querySelector('#' + kind + '-pager').hidden = true;
            return;
        }
        const ids = kind === 'inventory' ? ['inventory-summary', 'inventory-detail'] : ['pir-list', 'pir-detail'];
        for (const id of ids) {
            const node = dialog.querySelector('#' + id);
            node.hidden = true;
            node.replaceChildren();
        }
        if (kind === 'pir') dialog.querySelector('#pir-results-pager').hidden = true;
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
            context = result;
            inventoryNav.hidden = false;
            pirNav.hidden = false;
        } catch (_) {
            if (current(version)) reset();
        }
    }

    function markPressed(kind) {
        const dialog = views[kind].dialog;
        if (!dialog) return;
        for (const button of dialog.querySelectorAll('#' + kind + '-customers button')) {
            if (selected && button.dataset.customerId === selected.id) button.setAttribute('aria-pressed', 'true');
            else button.removeAttribute('aria-pressed');
        }
    }

    function updatePager(prefix, offset, count, total, dialog) {
        dialog.querySelector('#' + prefix + '-pager').hidden = total === 0;
        dialog.querySelector('#' + prefix + '-page').textContent = `${offset + 1}–${offset + count} / ${total}`;
        dialog.querySelector('#' + prefix + '-previous').disabled = offset === 0;
        dialog.querySelector('#' + prefix + '-next').disabled = offset + count >= total;
    }

    async function loadCustomers(kind, version) {
        const view = views[kind];
        const token = ++view.listToken;
        const dialog = view.dialog;
        const message = dialog.querySelector('#' + kind + '-customers-message');
        setStatus(message, 'Loading customers…', 'loading');
        try {
            const result = await request(`customers?limit=50&offset=${view.customerOffset}`);
            if (!current(version) || token !== view.listToken) return;
            const mount = dialog.querySelector('#' + kind + '-customers');
            mount.replaceChildren();
            for (const customer of result.items) {
                const button = element('button', 'mssp-customer', customer.display_name);
                button.type = 'button';
                button.dataset.customerId = customer.id;
                button.addEventListener('click', () => selectCustomer(kind, customer));
                mount.append(button);
            }
            markPressed(kind);
            updatePager(kind, view.customerOffset, result.items.length, result.total, dialog);
            if (!result.items.length) setStatus(message, 'No assigned customers.', 'empty');
            else clearStatus(message);
        } catch (error) { if (token === view.listToken) fail(kind, error, version, 'customers'); }
    }

    function selectCustomer(kind, customer) {
        assessmentToken += 1;
        const assessments = views.inventory.dialog?.querySelector('#customer-assessments');
        if (assessments) assessments.replaceChildren();
        selected = { id: customer.id, display_name: customer.display_name };
        for (const other of ['inventory', 'pir']) {
            markPressed(other);
            views[other].contentOffset = 0;
            if (other !== kind && views[other].dialog) {
                views[other].token += 1;
                const ids = other === 'inventory' ? ['inventory-summary', 'inventory-detail'] : ['pir-list', 'pir-detail'];
                for (const id of ids) {
                    const node = views[other].dialog.querySelector('#' + id);
                    node.replaceChildren();
                    node.hidden = true;
                }
            }
        }
        reload(kind, generation);
        if (kind === 'inventory') assessmentSection();
    }

    function reload(kind, version) {
        const view = views[kind];
        if (!selected) return;
        const token = ++view.token;
        if (kind === 'inventory') loadInventory(version, token);
        else loadPirs(version, token);
    }

    function renderInventory(mount, data) {
        mount.replaceChildren();
        mount.append(element('h3', null, selected.display_name));
        mount.append(element('p', 'mssp-state', `State: ${data.state}`));
        mount.append(element('p', 'mssp-state-detail', STATE_TEXT[data.state] || ''));
        const verified = data.revisions.find(revision => revision.id === data.verified_revision_id);
        mount.append(element('p', 'mssp-facts', verified
            ? `Verified revision ${verified.revision}; verified ${data.verified_age_days} days ago; maximum age ${data.max_age_days} days.`
            : `No verified revision; maximum age ${data.max_age_days} days.`));
        const counted = data.verified_revision_id
            ? data.revisions.find(revision => revision.id === data.verified_revision_id) || null
            : data.revisions.find(revision => revision.status === 'DRAFT') || null;
        const source = !counted ? 'No revision recorded; counts are zero.'
            : counted.status === 'VERIFIED' ? `Counts recorded in revision ${counted.revision}.`
            : `Counts recorded in unverified draft revision ${counted.revision}.`;
        mount.append(element('p', 'mssp-counts-note', `${source} This is not a coverage percentage.`));
        const counts = element('dl', 'mssp-counts');
        const add = (label, value) => counts.append(element('dt', null, label), element('dd', null, String(value)));
        add('Bindings', data.counts.bindings);
        add('Log sources', data.counts.log_sources);
        add('Field mappings', data.counts.field_mappings);
        add('Verified field mappings', `${data.counts.verified_field_mappings} of ${data.counts.field_mappings}`);
        mount.append(counts);
        mount.append(element('h4', null, 'Revision history'));
        if (!data.revisions.length) { mount.append(element('p', 'mssp-empty', 'No revisions recorded.')); return; }
        for (const revision of data.revisions) {
            const button = element('button', 'mssp-revision', `Revision ${revision.revision} · ${revision.status} · created ${revision.created_at}`
                + (revision.verified_at ? ` · verified ${revision.verified_at}` : ''));
            button.type = 'button';
            button.addEventListener('click', () => openRevision(revision.id));
            mount.append(button);
        }
    }

    function addBlock(mount, title, rows) {
        const section = element('section', 'mssp-block');
        section.append(element('h4', null, title));
        if (!rows.length) section.append(element('p', 'mssp-empty', 'None recorded.'));
        for (const row of rows) section.append(element('p', 'mssp-row', row));
        mount.append(section);
    }

    function renderRevision(mount, data) {
        mount.replaceChildren();
        mount.append(element('h3', null, `Revision ${data.revision} — ${data.status}`));
        mount.append(element('p', 'mssp-facts', `created ${data.created_at}` + (data.verified_at ? `; verified ${data.verified_at}` : '')));
        if (data.source_note) mount.append(element('p', 'mssp-note', data.source_note));
        addBlock(mount, 'Bindings', data.bindings.map(row => `${row.instance_name} / ${row.domain_name}`));
        addBlock(mount, 'Log sources', data.log_sources.map(row => `${row.log_source_name} (${row.dsm_name}${row.dsm_version ? ' ' + row.dsm_version : ''})`));
        addBlock(mount, 'Event categories', data.event_categories.map(row => row.name));
        addBlock(mount, 'Field mappings', data.field_mappings.map(row => `${row.concept} → ${row.qradar_field} (${row.field_kind}): ${row.verification_status}`
            + (row.verification_note ? ` — ${row.verification_note}` : '')));
        const retention = row => row.retention_days === null ? 'unknown' : row.retention_days + ' days';
        addBlock(mount, 'Telemetry', data.telemetry.map(row => `${row.state}; retention ${retention(row)}; observed ${row.observed_from || 'unknown'}–${row.observed_to || 'unknown'}`
            + (row.note ? `; ${row.note}` : '')));
    }

    async function openRevision(revisionId) {
        const view = views.inventory;
        const version = generation;
        const token = ++view.token;
        const detail = view.dialog.querySelector('#inventory-detail');
        detail.hidden = false;
        detail.replaceChildren(element('p', 'mssp-loading', 'Loading revision…'));
        try {
            const data = await request(`customers/${encodeURIComponent(selected.id)}/inventory/revisions/${encodeURIComponent(revisionId)}`);
            if (!current(version) || token !== view.token) return;
            renderRevision(detail, data);
        } catch (error) {
            if (!current(version) || token !== view.token) return;
            const node = element('p', 'mssp-error', errorText(error));
            node.setAttribute('role', 'alert');
            detail.replaceChildren(node);
        }
    }

    async function loadInventory(version, token) {
        const view = views.inventory;
        const dialog = view.dialog;
        const summary = dialog.querySelector('#inventory-summary');
        const detail = dialog.querySelector('#inventory-detail');
        const message = dialog.querySelector('#inventory-message');
        summary.hidden = true;
        summary.replaceChildren();
        detail.hidden = true;
        detail.replaceChildren();
        setStatus(message, 'Loading customer inventory…', 'loading');
        try {
            const data = await request(`customers/${encodeURIComponent(selected.id)}/inventory`);
            if (!current(version) || token !== view.token) return;
            clearStatus(message);
            summary.hidden = false;
            renderInventory(summary, data);
        } catch (error) {
            if (!current(version) || token !== view.token) return;
            fail('inventory', error, version, 'content');
        }
    }

    function renderPirs(mount, items) {
        mount.replaceChildren();
        for (const pir of items) {
            const item = element('article', 'mssp-pir');
            const latest = pir.active_revision || pir.latest_revision;
            const button = element('button', 'mssp-pir-open', latest?.decision || 'PIR without a revision');
            button.type = 'button';
            button.addEventListener('click', () => openPir(pir.id));
            item.append(button);
            item.append(element('p', 'mssp-pir-meta', `Priority ${latest?.priority || 'unknown'} · Status ${pir.status} · Revisions ${pir.revisions_total}`
                + ` · Next review ${pir.next_review_at || 'not scheduled'}`));
            if (pir.review_overdue) item.append(element('p', 'mssp-overdue', 'Review overdue'));
            mount.append(item);
        }
    }

    function fields(values) {
        const list = element('dl', 'mssp-fields');
        for (const [label, key] of PIR_FIELDS) {
            list.append(element('dt', null, label), element('dd', null, values[key] === null || values[key] === undefined || values[key] === '' ? '—' : String(values[key])));
        }
        return list;
    }

    function renderPirDetail(mount, pir, revisions) {
        mount.replaceChildren();
        mount.append(element('h3', null, pir.active_revision?.decision || pir.latest_revision?.decision || 'PIR'));
        mount.append(element('p', 'mssp-facts', `Status ${pir.status} · Revisions ${pir.revisions_total} · Next review ${pir.next_review_at || 'not scheduled'}`));
        if (pir.review_overdue) mount.append(element('p', 'mssp-overdue', 'Review overdue'));
        mount.append(element('h4', null, 'Active revision'));
        if (pir.active_revision) mount.append(fields(pir.active_revision));
        else mount.append(element('p', 'mssp-empty', 'No active revision.'));
        mount.append(element('h4', null, 'Revision history'));
        if (!revisions.items.length) { mount.append(element('p', 'mssp-empty', 'No revisions recorded.')); return; }
        for (const revision of revisions.items) {
            const block = element('details', 'mssp-revision-block');
            block.append(element('summary', null, `Revision ${revision.revision} · ${revision.approval_state}`));
            block.append(fields(revision));
            mount.append(block);
        }
        if (revisions.total > revisions.items.length) {
            mount.append(element('p', 'mssp-note', `Showing ${revisions.items.length} of ${revisions.total} revisions.`));
        }
    }

    async function openPir(pirId) {
        const view = views.pir;
        const version = generation;
        const token = ++view.token;
        const detail = view.dialog.querySelector('#pir-detail');
        detail.hidden = false;
        detail.replaceChildren(element('p', 'mssp-loading', 'Loading PIR…'));
        const base = `customers/${encodeURIComponent(selected.id)}/pirs/${encodeURIComponent(pirId)}`;
        try {
            const [pir, revisions] = await Promise.all([request(base), request(`${base}/revisions?limit=50&offset=0`)]);
            if (!current(version) || token !== view.token) return;
            renderPirDetail(detail, pir, revisions);
        } catch (error) {
            if (!current(version) || token !== view.token) return;
            const node = element('p', 'mssp-error', errorText(error));
            node.setAttribute('role', 'alert');
            detail.replaceChildren(node);
        }
    }

    async function loadPirs(version, token) {
        const view = views.pir;
        const dialog = view.dialog;
        const list = dialog.querySelector('#pir-list');
        const detail = dialog.querySelector('#pir-detail');
        const message = dialog.querySelector('#pir-message');
        list.hidden = true;
        list.replaceChildren();
        detail.hidden = true;
        detail.replaceChildren();
        setStatus(message, 'Loading PIRs…', 'loading');
        const query = `customers/${encodeURIComponent(selected.id)}/pirs?limit=50&offset=${view.contentOffset}`
            + (view.status ? `&status=${encodeURIComponent(view.status)}` : '');
        try {
            const result = await request(query);
            if (!current(version) || token !== view.token) return;
            updatePager('pir-results', view.contentOffset, result.items.length, result.total, dialog);
            if (!result.items.length) {
                setStatus(message, 'No PIRs recorded for this customer.', 'empty');
                return;
            }
            clearStatus(message);
            list.hidden = false;
            renderPirs(list, result.items);
        } catch (error) {
            if (!current(version) || token !== view.token) return;
            fail('pir', error, version, 'content');
        }
    }

    function inventoryShell() {
        return `<header><h2 id="inventory-title">Customer Inventory</h2><button id="inventory-close" type="button">Close</button></header>
            <section aria-label="Customer selection"><h3>Customer</h3><p id="inventory-customers-message" role="status"></p>
            <div id="inventory-customers"></div><div class="mssp-pager" id="inventory-pager">
            <button id="inventory-previous" type="button" aria-label="Previous customers">Previous</button>
            <span id="inventory-page"></span><button id="inventory-next" type="button" aria-label="Next customers">Next</button></div></section>
            <p id="inventory-message" role="status"></p>
            <section id="inventory-summary" aria-label="Inventory state" hidden></section>
            <section id="inventory-detail" aria-label="Revision detail" hidden></section>
            <section id="customer-assessments" aria-label="Customer assessments"></section>`;
    }

    function assessmentSection() {
        const host = views.inventory.dialog.querySelector('#customer-assessments');
        host.replaceChildren();
        if (!selected) return;
        const customerId = selected.id;
        const version = generation;
        let offset = 0;
        host.append(element('h3', null, 'Customer assessments'));
        const form = element('form', 'mssp-block');
        const filters = {};
        for (const [key, labelText] of [['since', 'Since'], ['until', 'Until'],
            ['business_impact_recorded', 'Recorded business impact'], ['business_impact_effective', 'Effective business impact']]) {
            const label = element('label', null, labelText);
            const control = element(key.startsWith('business_') ? 'select' : 'input');
            control.name = key;
            if (control.tagName === 'INPUT') control.type = 'datetime-local';
            else for (const value of ['', 'MATCHED', 'PARTIALLY_MATCHED', 'NOT_MATCHED', 'UNKNOWN']) {
                const option = element('option', null, value || 'All'); option.value = value; control.append(option);
            }
            label.append(control); form.append(label); filters[key] = control;
        }
        const apply = element('button', null, 'Apply filters'); apply.type = 'submit'; form.append(apply);
        const message = element('p'); message.setAttribute('role', 'status');
        const list = element('div');
        const pager = element('div', 'mssp-pager');
        const previous = element('button', null, 'Previous assessments'); previous.type = 'button';
        const page = element('span');
        const next = element('button', null, 'Next assessments'); next.type = 'button';
        pager.append(previous, page, next);
        host.append(form, message, list, pager);
        async function load() {
            const token = ++assessmentToken;
            list.replaceChildren(); page.textContent = ''; previous.disabled = next.disabled = true;
            setStatus(message, 'Loading assessments…', 'loading');
            const params = new URLSearchParams({ limit: '50', offset: String(offset) });
            for (const [key, control] of Object.entries(filters)) {
                if (control.value) params.set(key, key === 'since' || key === 'until'
                    ? new Date(control.value).toISOString() : control.value);
            }
            try {
                const result = await request(`customers/${encodeURIComponent(customerId)}/assessments?${params}`);
                if (!current(version) || token !== assessmentToken || selected?.id !== customerId) return;
                const items = Array.isArray(result.items) ? result.items : [];
                if (!items.length) setStatus(message, 'No assessments recorded.', 'empty'); else clearStatus(message);
                for (const item of items) {
                    const section = element('section', 'mssp-block');
                    const impact = item.business_impact || {};
                    section.append(element('h4', null, `Assessment ${item.id || '—'}`));
                    for (const [label, value] of [['Recorded business impact', impact.recorded ?? 'Not recorded'],
                        ['Effective business impact', impact.effective], ['Business element', impact.business_element],
                        ['Reason', impact.reason_code], ['Assessment overall', item.assessment_overall],
                        ['Inventory revision', item.inventory_revision_id], ['Inventory state', item.inventory_revision_state],
                        ['Relevance reason codes', Array.isArray(item.reason_codes) ? item.reason_codes.join(', ') : item.reason_code],
                        ['Recorded relevance', JSON.stringify(item.recorded || {})], ['Effective relevance', JSON.stringify(item.effective || {})]]) {
                        section.append(element('p', null, `${label}: ${value ?? '—'}`));
                    }
                    list.append(section);
                }
                page.textContent = `${items.length ? offset + 1 : 0}–${offset + items.length} / ${result.total}`;
                previous.disabled = offset === 0; next.disabled = offset + items.length >= result.total;
            } catch (error) {
                if (!current(version) || token !== assessmentToken || selected?.id !== customerId) return;
                if (error.status === 401) { reset(); return; }
                setStatus(message, errorText(error), 'error');
            }
        }
        form.addEventListener('submit', event => { event.preventDefault(); offset = 0; load(); });
        previous.addEventListener('click', () => { offset = Math.max(0, offset - 50); load(); });
        next.addEventListener('click', () => { offset += 50; load(); });
        load();
    }

    function pirShell() {
        return `<header><h2 id="pir-title">PIR Management</h2><button id="pir-close" type="button">Close</button></header>
            <section aria-label="Customer selection"><h3>Customer</h3><p id="pir-customers-message" role="status"></p>
            <div id="pir-customers"></div><div class="mssp-pager" id="pir-pager">
            <button id="pir-previous" type="button" aria-label="Previous customers">Previous</button>
            <span id="pir-page"></span><button id="pir-next" type="button" aria-label="Next customers">Next</button></div></section>
            <section aria-label="PIR filters"><label>Status<select id="pir-status"><option value="">All</option>
            <option value="DRAFT">DRAFT</option><option value="SCHEDULED">SCHEDULED</option><option value="ACTIVE">ACTIVE</option>
            <option value="EXPIRED">EXPIRED</option><option value="RETIRED">RETIRED</option></select></label></section>
            <p id="pir-message" role="status"></p><section id="pir-list" aria-label="PIRs" hidden></section>
            <div class="mssp-pager" id="pir-results-pager" hidden><button id="pir-results-previous" type="button" aria-label="Previous PIRs">Previous</button>
            <span id="pir-results-page"></span><button id="pir-results-next" type="button" aria-label="Next PIRs">Next</button></div>
            <section id="pir-detail" aria-label="PIR detail" hidden></section>`;
    }

    function pageCustomers(kind, delta) {
        const view = views[kind];
        view.customerOffset = Math.max(0, view.customerOffset + delta);
        loadCustomers(kind, generation);
    }

    function ensureDialog(kind) {
        if (views[kind].dialog) return;
        const dialog = document.createElement('dialog');
        dialog.id = kind === 'inventory' ? 'customer-inventory-dialog' : 'pir-dialog';
        dialog.setAttribute('aria-labelledby', kind + '-title');
        dialog.innerHTML = kind === 'inventory' ? inventoryShell() : pirShell();
        document.body.append(dialog);
        views[kind].dialog = dialog;
        dialog.querySelector('#' + kind + '-close').addEventListener('click', () => dialog.close());
        dialog.addEventListener('close', () => {
            if (suppressedClose) { suppressedClose -= 1; return; }
            views[kind].token += 1;
            views[kind].listToken += 1;
            clearContent(kind);
        });
        dialog.querySelector('#' + kind + '-previous').addEventListener('click', () => pageCustomers(kind, -50));
        dialog.querySelector('#' + kind + '-next').addEventListener('click', () => pageCustomers(kind, 50));
        if (kind === 'pir') {
            dialog.querySelector('#pir-status').addEventListener('change', event => {
                const view = views.pir;
                view.status = event.currentTarget.value;
                view.contentOffset = 0;
                if (selected) reload('pir', generation);
            });
            dialog.querySelector('#pir-results-previous').addEventListener('click', () => {
                views.pir.contentOffset = Math.max(0, views.pir.contentOffset - 50);
                if (selected) reload('pir', generation);
            });
            dialog.querySelector('#pir-results-next').addEventListener('click', () => {
                views.pir.contentOffset += 50;
                if (selected) reload('pir', generation);
            });
        }
    }

    async function open(kind) {
        if (!context || userId !== window.MantisAuth?.getUser()?.id) await identity();
        if (!context) return;
        ensureDialog(kind);
        const dialog = views[kind].dialog;
        const version = generation;
        if (!dialog.open) dialog.showModal();
        loadCustomers(kind, version);
        if (selected) reload(kind, version);
        if (selected && kind === 'inventory') assessmentSection();
    }

    inventoryNav.addEventListener('click', () => open('inventory'));
    pirNav.addEventListener('click', () => open('pir'));
    window.addEventListener('mantis:identity', event => {
        if (!event.detail?.id) { reset(); return; }
        identity();
    });
    window.addEventListener('pagehide', reset);
    window.CustomerContextUI = {
        openInventory: () => open('inventory'),
        openPirs: () => open('pir'),
        reset,
    };
    identity();
})();
