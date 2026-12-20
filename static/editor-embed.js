if (window.frameElement?.hasAttribute('data-workspace-editor')) {
    document.documentElement.classList.add('editor-workspace-embedded');
} else if (window.top === window && /^https?:$/.test(window.location.protocol)) {
    const workspace = document.documentElement.dataset.editorWorkspaceUrl;
    if (workspace) {
        const url = new URL(workspace, window.location.origin);
        if (window.location.hash) url.searchParams.set('editor', window.location.pathname + window.location.search + window.location.hash);
        window.location.replace(url.href);
    }
}
