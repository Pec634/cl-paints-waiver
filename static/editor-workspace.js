(() => {
    const main = document.getElementById('portal-main');
    const overview = document.getElementById('editor-workspace-overview');
    const editing = document.getElementById('editor-workspace-editing');
    const editors = document.getElementById('editor-workspace-editors');
    const tools = new Map([...overview.querySelectorAll('[data-editor-src]')].map(link => [link.dataset.editorTool, link]));
    const toolbar = document.getElementById('editor-workspace-toolbar');
    const status = document.getElementById('editor-workspace-status');
    const title = document.getElementById('editor-workspace-title');
    const actions = document.getElementById('editor-workspace-actions');
    const frames = new Map();
    const lastOpened = new Map();
    const observedDocuments = new WeakSet();
    let activeFrame = null;
    let observedFrame = null;
    let scheduled = false;
    const savedButtonControls = new Map();
    const observer = new MutationObserver(() => {
        if (scheduled) return;
        scheduled = true;
        requestAnimationFrame(() => { scheduled = false; updateToolbar(); });
    });

    function updateToolbar() {
        const frame = activeFrame;
        const child = frame?.contentDocument;
        toolbar.hidden = !frame;
        if (!frame) return;
        title.textContent = frame.title;
        const reported = [...(child?.querySelectorAll('[data-workspace-status]') ?? [])].find(item => !item.closest('[hidden]'));
        const message = reported?.textContent.trim() || 'Editor open';
        if (status.textContent !== message) status.textContent = message;
        if (observedFrame !== child) {
            observer.disconnect();
            observedFrame = child;
            if (child?.body) observer.observe(child.body, {subtree: true, childList: true,
                characterData: true, attributes: true, attributeFilter: ['disabled', 'hidden', 'data-workspace-action']});
        }
        const controls = new Map();
        for (const control of child?.querySelectorAll('[data-workspace-action]') ?? []) {
            if (!control.closest('[hidden]')) controls.set(control.dataset.workspaceAction, control);
        }
        for (const [label, button] of savedButtonControls) if (!controls.has(label)) {
            button.remove();
            savedButtonControls.delete(label);
        }
        for (const [label, control] of controls) {
            let button = savedButtonControls.get(label);
            if (!button) {
                button = document.createElement('button');
                button.className = 'btn';
                button.type = 'button';
                button.textContent = label;
                button.addEventListener('click', () => {
                    const original = [...(activeFrame?.contentDocument?.querySelectorAll('[data-workspace-action]') ?? [])]
                        .find(item => item.dataset.workspaceAction === label && !item.closest('[hidden]'));
                    if (!original || original.matches(':disabled')) return;
                    if (original.dataset.workspaceConfirm && !window.confirm(original.dataset.workspaceConfirm)) return;
                    original.click();
                });
                actions.append(button);
                savedButtonControls.set(label, button);
            }
            button.disabled = control.matches(':disabled');
        }
    }

    function connectFrame(frame) {
        const connect = () => {
            const child = frame.contentDocument;
            const signIn = child?.querySelector('#staff-signin-title, #owner-signin-title');
            if (!frame.hidden && signIn && child.location?.pathname === '/admin/login') {
                window.location.assign(child.location.href);
                return;
            }
            if (child && !observedDocuments.has(child)) {
                observedDocuments.add(child);
                child.addEventListener('click', event => {
                    const related = event.target.closest('a[data-workspace-related]');
                    if (related && ordinaryClick(event)) openLink(event, related);
                });
                const markDirty = event => {
                    const form = event.target.closest('[data-workspace-draft]');
                    const indicator = child.querySelector('[data-workspace-status]');
                    if (form && indicator) indicator.textContent = 'Unsaved changes';
                };
                child.addEventListener('input', markDirty);
                child.addEventListener('change', markDirty);
            }
            if (frame === activeFrame) updateToolbar();
        };
        frame.addEventListener('load', connect);
        if (frame.contentDocument?.readyState === 'complete') connect();
    }

    const frameKey = (tool, source) => `${tool}|${source || ''}`;

    function show(tool, source, label) {
        const link = tools.get(tool);
        const group = link?.dataset.editorSection;
        const key = source ? frameKey(tool, source) : lastOpened.get(tool) || frameKey(tool);
        let frame = frames.get(key);
        if (link && !frame) {
            frame = document.createElement('iframe');
            frame.className = 'editor-workspace-frame';
            frame.dataset.workspaceEditor = tool;
            frame.title = label || link.textContent.trim();
            frame.src = source || link.dataset.editorSrc;
            editors.append(frame);
            frames.set(key, frame);
            connectFrame(frame);
        }
        if (frame) lastOpened.set(tool, key);
        activeFrame = frame || null;
        for (const editor of frames.values()) editor.hidden = editor !== activeFrame;
        overview.hidden = Boolean(link);
        editing.hidden = !link;
        for (const list of editing.querySelectorAll('[data-editor-group]')) list.hidden = list.dataset.editorGroup !== group;
        for (const tab of main.querySelectorAll('.editor-navigation-tabs [data-editor-tool]')) {
            if (tab.dataset.editorGroupLink === group && group) tab.setAttribute('aria-current', 'true');
            else if (tab.dataset.editorTool === tool && (tab.hasAttribute('data-editor-tab') || !tool)) tab.setAttribute('aria-current', 'page');
            else tab.removeAttribute('aria-current');
        }
        updateToolbar();
    }

    const ordinaryClick = event => !event.defaultPrevented && event.button === 0 &&
        !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey;

    function openLink(event, link) {
        const url = new URL(link.href);
        const tool = link.dataset.editorTool ?? url.searchParams.get('tool');
        if (tool && !tools.has(tool)) return;
        event.preventDefault();
        if (location.href !== url.href) history.pushState(null, '', url);
        show(tool, url.searchParams.get('editor'), link.dataset.editorLabel);
    }

    main.addEventListener('click', event => {
        const link = event.target.closest('a[data-editor-tool]');
        if (!link || !ordinaryClick(event)) return;
        const wasInOverview = overview.contains(link);
        const wasSearchResult = results.contains(link);
        openLink(event, link);
        if (wasSearchResult) results.hidden = true;
        if (wasInOverview || wasSearchResult) editing.querySelector('[data-editor-tab][aria-current="page"]')?.focus();
    });

    function showAddress() {
        const address = new URLSearchParams(location.search);
        show(address.get('tool') || '', address.get('editor'));
    }
    for (const frame of editors.querySelectorAll('[data-workspace-editor]')) {
        const key = frameKey(frame.dataset.workspaceEditor, new URLSearchParams(location.search).get('editor'));
        frames.set(key, frame);
        lastOpened.set(frame.dataset.workspaceEditor, key);
        connectFrame(frame);
    }
    window.addEventListener('popstate', showAddress);
    const initialFrame = editors.querySelector('[data-workspace-editor]');
    if (initialFrame) show(initialFrame.dataset.workspaceEditor, new URLSearchParams(location.search).get('editor'));
    else showAddress();

    const search = main.querySelector('[data-search-url]');
    search.hidden = false;
    const input = document.getElementById('editor-item-search');
    const results = document.getElementById('editor-search-results');
    const searchStatus = document.getElementById('editor-search-status');
    let timer, pending;
    input.addEventListener('input', () => {
        clearTimeout(timer);
        pending?.abort();
        const query = input.value.trim();
        results.replaceChildren();
        results.hidden = true;
        searchStatus.textContent = '';
        if (!query) return;
        timer = setTimeout(async () => {
            pending = new AbortController();
            const url = new URL(search.dataset.searchUrl, location.href);
            url.searchParams.set('q', query);
            try {
                const response = await fetch(url, {signal: pending.signal, headers: {Accept: 'application/json'}});
                if (!response.ok) throw Error();
                const {results: matches} = await response.json();
                if (input.value.trim() !== query) return;
                for (const match of matches) {
                    const item = document.createElement('li');
                    const link = document.createElement('a');
                    const label = document.createElement('strong');
                    const detail = document.createElement('span');
                    link.href = match.url;
                    link.dataset.editorTool = match.tool;
                    link.dataset.editorLabel = match.label;
                    label.textContent = match.label;
                    detail.textContent = match.detail;
                    link.append(label, detail);
                    item.append(link);
                    results.append(item);
                }
                results.hidden = !matches.length;
                searchStatus.textContent = matches.length ? `${matches.length} matches` : 'No editable items found.';
            } catch (error) {
                if (error.name !== 'AbortError') searchStatus.textContent = 'Search is unavailable. Try again.';
            }
        }, 220);
    });
})();
