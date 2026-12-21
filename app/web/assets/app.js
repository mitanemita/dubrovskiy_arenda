const install = document.querySelector('#install');
const installButton = document.querySelector('#install-button');
if (matchMedia('(display-mode: standalone)').matches || navigator.standalone) {
    install.hidden = true;
}
window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installButton.hidden = false;
    installButton.onclick = async () => {
        await event.prompt();
        installButton.hidden = true;
    };
});
window.addEventListener('appinstalled', () => { install.hidden = true; });

// Only a deliberate filter action links directly to a directory section.
window.addEventListener('pageshow', event => {
    if (event.persisted) {
        document.querySelectorAll('details[open]').forEach(panel => { panel.open = false; });
    } else if (location.hash.startsWith('#directory-section-')) {
        const section = document.getElementById(location.hash.slice(1));
        if (section?.matches('details.panel')) section.open = true;
    }
});

const navLinks = [...document.querySelectorAll('.sidebar nav a')];
const active = navLinks
    .filter(link => link.pathname === '/app/' ? location.pathname === '/app/' :
        location.pathname === link.pathname || location.pathname.startsWith(link.pathname + '/'))
    .sort((a, b) => b.pathname.length - a.pathname.length)[0];
if (active) {
    active.setAttribute('aria-current', 'page');

}

const mobileMenu = document.querySelector('.mobile-menu');
if (mobileMenu) {
    for (const link of mobileMenu.querySelectorAll('a')) {
        if (link.pathname === active?.pathname) link.setAttribute('aria-current', 'page');
    }
    document.addEventListener('click', event => {
        if (mobileMenu.open && !mobileMenu.contains(event.target)) mobileMenu.open = false;
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && mobileMenu.open) {
            mobileMenu.open = false;
            mobileMenu.querySelector('summary').focus();
        }
    });
}

const feedback = document.querySelector('#action-feedback');

function showFeedback(message, error = false) {
    feedback.textContent = message;
    feedback.classList.toggle('notice', error);
    feedback.hidden = false;
}

function refreshSelection(region) {
    for (const form of region.querySelectorAll('[data-selection]')) {
        const boxes = [...region.querySelectorAll('input[type="checkbox"]:checked')]
            .filter(box => box.form === form);
        form.querySelector('button').disabled = boxes.length === 0;
        const output = form.querySelector('output');
        const sum = boxes.reduce((total, box) => total + Number(box.dataset.cents || 0), 0);
        output.textContent = sum ? `Выбрано: ${boxes.length} · ${(sum / 100).toLocaleString('ru-RU')} ₽` :
            `Выбрано: ${boxes.length}`;
    }
}

function applyFilter(input) {
    const region = input.closest('[data-inline-region]') || input.closest('[data-filter-scope]');
    const needle = input.value.toLocaleLowerCase().trim();
    for (const row of region.querySelectorAll('[data-search-item]')) {
        const summary = row.querySelector(':scope > details > summary');
        const text = summary && row.classList.contains('directory-item') ? summary.textContent : row.textContent;
        row.hidden = !text.toLocaleLowerCase().includes(needle);
        if (needle && !row.hidden) {
            const section = row.closest('details.panel');
            if (section) section.open = true;
        }
    }
}

document.addEventListener('input', event => {
    if (event.target.matches('[data-filter]')) applyFilter(event.target);
});
document.addEventListener('change', event => {
    const input = event.target;
    if (input.matches('form[data-month-picker][method="get"] input[type="month"][name="month"]')
        && input.value && input.validity.valid) {
        input.form.requestSubmit();
        return;
    }
    const region = event.target.closest('[data-inline-region]');
    if (region) refreshSelection(region);
});
document.querySelectorAll('[data-inline-region]').forEach(refreshSelection);

function setupLeaseTerm(field) {
    const form = field.closest('form');
    const start = form.elements.contract_date;
    const months = form.elements.lease_months;
    const end = field.querySelector('output');
    const savedEnd = end.textContent;
    const buttons = field.querySelectorAll('[data-lease-step]');

    function updateEnd() {
        for (const button of buttons) {
            const limit = Number(button.dataset.leaseStep) < 0 ? months.min : months.max;
            button.disabled = months.value === limit;
        }
        const startDate = start?.value || field.dataset.startDate;
        if (!startDate || !months.value || !months.validity.valid) {
            end.textContent = savedEnd;
            return;
        }

        const target = new Date(`${startDate}T00:00:00Z`);
        const day = target.getUTCDate();
        target.setUTCDate(1);
        target.setUTCMonth(target.getUTCMonth() + months.valueAsNumber + 1, 0);
        target.setUTCDate(Math.min(day, target.getUTCDate()));
        end.textContent = target.getUTCFullYear() <= 9999
            ? target.toISOString().slice(0, 10).split('-').reverse().join('.')
            : 'Укажите допустимый срок';
    }

    start?.addEventListener('input', updateEnd);
    months.addEventListener('input', updateEnd);
    for (const button of buttons) {
        button.hidden = false;
        button.addEventListener('click', () => {
            months.stepUp(Number(button.dataset.leaseStep));
            updateEnd();
        });
    }
    updateEnd();
}

document.querySelectorAll('[data-lease-term]').forEach(setupLeaseTerm);

document.addEventListener('toggle', async event => {
    const detail = event.target;
    if (!(detail instanceof HTMLDetailsElement) || !detail.open) return;
    const url = detail.dataset.paymentPanel || detail.dataset.directoryPanel;
    if (!url) return;
    const target = detail.querySelector('[data-panel-target]');
    if (!target || target.dataset.loaded) return;
    target.dataset.loaded = 'loading';
    try {
        const response = await fetch(url);
        const html = new DOMParser().parseFromString(await response.text(), 'text/html');
        const panel = html.querySelector(detail.dataset.directoryPanel ? '[data-directory-content]' : '[data-contract-content]');
        if (!response.ok || !panel) throw new Error('Не удалось открыть карточку.');
        target.replaceChildren(panel);
        panel.querySelectorAll('[data-lease-term]').forEach(setupLeaseTerm);
        target.dataset.loaded = 'true';
    } catch (error) {
        delete target.dataset.loaded;
        showFeedback(error.message, true);
    }
}, true);

document.addEventListener('submit', async event => {
    const form = event.target;
    if (!form.matches('[data-inline]')) return;
    const region = form.closest('[data-inline-region]');
    const submitter = event.submitter;
    const method = submitter?.getAttribute('formmethod') || form.getAttribute('method');
    if (!region || method?.toLowerCase() !== 'post') return;
    // A control named "action" shadows the form.action property.
    const action = submitter?.getAttribute('formaction') || form.getAttribute('action') || location.href;
    event.preventDefault();
    if (form.dataset.busy || (form.dataset.confirm && !window.confirm(form.dataset.confirm))) return;
    form.dataset.busy = 'true';
    const details = [...region.querySelectorAll('details[id]')].map(detail => [detail.id, detail.open]);
    const filter = region.querySelector('[data-filter]')?.value || '';
    try {
        const body = new URLSearchParams(new FormData(form, submitter || undefined));
        const response = await fetch(new URL(action, document.baseURI), {method: 'POST', body});
        let html = new DOMParser().parseFromString(await response.text(), 'text/html');
        if (!response.ok) {
            const error = html.querySelector('main [role="alert"], main h1')?.textContent ||
                html.body.textContent.trim() || 'Не удалось сохранить данные.';
            throw new Error(error);
        }
        if (new URL(response.url).pathname === '/app/login') {
            location.assign(response.url);
            return;
        }
        let fresh = html.getElementById(region.id);
        if ((!fresh && region.id === 'payment-workspace') || (region.id === 'directory-workspace' && location.search)) {
            const current = await fetch(location.href);
            html = new DOMParser().parseFromString(await current.text(), 'text/html');
            fresh = html.getElementById(region.id);
        }
        if (!fresh) throw new Error('Данные сохранены. Обновите страницу для просмотра.');
        region.replaceWith(fresh);
        for (const [id, open] of details) {
            const expanded = fresh.querySelector('#' + CSS.escape(id));
            if (expanded) expanded.open = open;
        }
        const search = fresh.querySelector('[data-filter]');
        if (search && filter) {
            search.value = filter;
            applyFilter(search);
        }
        refreshSelection(fresh);
        showFeedback('Изменения сохранены.');
    } catch (error) {
        showFeedback(error.message, true);
    } finally {
        delete form.dataset.busy;
    }
});
