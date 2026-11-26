// Registry data lives only in this view and is fetched again after identity changes.
(function () {
    let generation = 0;
    let userId = null;
    let context = null;
    let dialog = null;
    let offset = 0;
    let selection = 0;
    let suppressedClose = 0;
    const nav = document.getElementById('customer-registry-nav');
    const current = version => version === generation && userId === window.MantisAuth?.getUser()?.id;

    function eraseView() {
        selection += 1;
        if (!dialog) return;
        for (const id of ['registry-list', 'registry-profile', 'registry-message', 'registry-admin-customers']) {
            dialog.querySelector('#' + id).replaceChildren();
        }
        dialog.querySelectorAll('input, textarea').forEach(input => { input.value = ''; });
        dialog.querySelector('#registry-create').hidden = true;
        dialog.querySelector('#registry-administration').hidden = true;
        offset = 0;
    }

    function reset() {
        generation += 1;
        userId = null;
        context = null;
        nav.hidden = true;
        eraseView();
        if (dialog?.open) { suppressedClose += 1; dialog.close(); }
    }

    async function request(path, options = {}) {
        const response = await fetch('/api/mssp/' + path, { cache: 'no-store', ...options });
        const body = await response.json();
        if (!response.ok) {
            const error = new Error(typeof body.detail === 'string' ? body.detail : 'Registry request rejected');
            error.status = response.status;
            throw error;
        }
        return body;
    }

    function showError(error, version) {
        if (!current(version)) return;
        dialog.querySelector('#registry-profile').replaceChildren();
        dialog.querySelector('#registry-message').textContent = error.message;
        if (error.status === 401) reset();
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
            nav.hidden = false;
        } catch (_) {
            if (current(version)) reset();
        }
    }

    function renderProfile(profile) {
        const mount = dialog.querySelector('#registry-profile');
        mount.replaceChildren();
        const title = document.createElement('h3');
        title.textContent = profile.display_name;
        const description = document.createElement('p');
        description.textContent = profile.description;
        const metadata = document.createElement('p');
        metadata.textContent = `${profile.id} · revision ${profile.revision}`;
        mount.append(title, description, metadata);
    }

    async function openProfile(id, version) {
        const selected = ++selection;
        dialog.querySelector('#registry-profile').replaceChildren();
        try {
            const profile = await request('customers/' + encodeURIComponent(id));
            if (current(version) && selected === selection) renderProfile(profile);
        } catch (error) { if (selected === selection) showError(error, version); }
    }

    async function loadList(version) {
        try {
            const result = await request(`customers?limit=50&offset=${offset}`);
            if (!current(version)) return;
            const mount = dialog.querySelector('#registry-list');
            mount.replaceChildren();
            for (const profile of result.items) {
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = profile.display_name;
                button.addEventListener('click', () => openProfile(profile.id, generation));
                mount.append(button);
            }
            if (!result.items.length) mount.textContent = 'No assigned customers on this page.';
            dialog.querySelector('#registry-page').textContent = `${offset + 1}–${offset + result.items.length} / ${result.total}`;
            dialog.querySelector('#registry-previous').disabled = offset === 0;
            dialog.querySelector('#registry-next').disabled = offset + result.items.length >= result.total;
        } catch (error) { showError(error, version); }
    }

    async function administer(action, version) {
        const target = dialog.querySelector('#registry-target-user').value.trim();
        const customer = dialog.querySelector('#registry-target-customer').value.trim();
        try {
            if (action === 'create-allow' || action === 'create-revoke') {
                await request('admin/create-permissions/' + encodeURIComponent(target), {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled: action === 'create-allow' }),
                });
            } else {
                await request(`admin/customers/${encodeURIComponent(customer)}/grants/${encodeURIComponent(target)}`, {
                    method: action === 'read-allow' ? 'PUT' : 'DELETE',
                });
            }
            if (current(version)) {
                dialog.querySelector('#registry-message').textContent = 'Permission updated.';
                dialog.querySelector('#registry-profile').replaceChildren();
                await loadList(version);
                await adminMetadata(version);
            }
        } catch (error) { showError(error, version); }
    }

    async function adminMetadata(version) {
        try {
            const result = await request('admin/customers');
            if (!current(version)) return;
            const mount = dialog.querySelector('#registry-admin-customers');
            mount.replaceChildren();
            for (const customer of result.customers) {
                const row = document.createElement('p');
                row.textContent = customer.id;
                mount.append(row);
            }
        } catch (error) { showError(error, version); }
    }

    function ensureDialog() {
        if (dialog) return;
        dialog = document.createElement('dialog');
        dialog.id = 'customer-registry-dialog';
        dialog.setAttribute('aria-labelledby', 'registry-title');
        dialog.innerHTML = `<header><h2 id="registry-title">Customer Registry</h2><button id="registry-close" type="button">Close</button></header>
            <p id="registry-message" role="status"></p>
            <form id="registry-create" hidden><label>Customer name<input id="registry-name" required maxlength="200" autocomplete="off"></label>
            <label>Description<textarea id="registry-description" maxlength="2000" autocomplete="off"></textarea></label><button type="submit">Create customer</button></form>
            <section aria-label="Assigned customers"><h3>Assigned customers</h3><div id="registry-list"></div>
            <button id="registry-previous" type="button">Previous</button><span id="registry-page"></span><button id="registry-next" type="button">Next</button>
            <button id="registry-refresh" type="button">Refresh</button></section><section id="registry-profile" aria-label="Customer profile"></section>
            <details id="registry-administration" hidden><summary>Registry permissions</summary>
            <p>Use workforce IDs from Users &amp; Team. Direct self-assignment is not permitted. Customer content requires a separate grant.</p>
            <label>Workforce user ID<input id="registry-target-user" autocomplete="off"></label>
            <label>Customer UUID<input id="registry-target-customer" autocomplete="off"></label>
            <div id="registry-admin-customers" aria-label="Customer IDs for administration"></div>
            <button type="button" data-registry-action="create-allow">Allow creation</button><button type="button" data-registry-action="create-revoke">Revoke creation</button>
            <button type="button" data-registry-action="read-allow">Grant profile access</button><button type="button" data-registry-action="read-revoke">Revoke profile access</button></details>`;
        document.body.append(dialog);
        dialog.querySelector('#registry-close').addEventListener('click', () => dialog.close());
        dialog.addEventListener('close', () => {
            if (suppressedClose) { suppressedClose -= 1; return; }
            generation += 1;
            eraseView();
        });
        dialog.querySelector('#registry-create').addEventListener('submit', async event => {
            event.preventDefault();
            const version = generation;
            const button = event.currentTarget.querySelector('button');
            button.disabled = true;
            try {
                const profile = await request('customers', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ display_name: dialog.querySelector('#registry-name').value, description: dialog.querySelector('#registry-description').value }) });
                if (!current(version)) return;
                dialog.querySelector('#registry-create').reset();
                offset = 0;
                await loadList(version);
                if (current(version)) await openProfile(profile.id, version);
            } catch (error) { showError(error, version); }
            finally { button.disabled = false; }
        });
        for (const [id, change] of [['registry-previous', -50], ['registry-next', 50]]) {
            dialog.querySelector('#' + id).addEventListener('click', () => {
                generation += 1;
                offset = Math.max(0, offset + change);
                dialog.querySelector('#registry-profile').replaceChildren();
                loadList(generation);
            });
        }
        dialog.querySelector('#registry-refresh').addEventListener('click', () => {
            generation += 1;
            eraseView();
            dialog.querySelector('#registry-create').hidden = !context?.can_create;
            dialog.querySelector('#registry-administration').hidden = !context?.can_administer;
            loadList(generation);
            if (context?.can_administer) adminMetadata(generation);
        });
        dialog.querySelectorAll('[data-registry-action]').forEach(button => {
            button.addEventListener('click', () => administer(button.dataset.registryAction, generation));
        });
    }

    async function open() {
        await identity();
        if (!context) return;
        ensureDialog();
        const version = generation;
        dialog.querySelector('#registry-create').hidden = !context.can_create;
        dialog.querySelector('#registry-administration').hidden = !context.can_administer;
        dialog.showModal();
        await loadList(version);
        if (context?.can_administer && current(version)) await adminMetadata(version);
    }

    nav.addEventListener('click', open);
    window.addEventListener('mantis:identity', event => {
        if (!event.detail?.id) { reset(); return; }
        identity();
    });
    window.addEventListener('pagehide', reset);
    window.CustomerRegistryUI = { open, reset };
    identity();
})();
