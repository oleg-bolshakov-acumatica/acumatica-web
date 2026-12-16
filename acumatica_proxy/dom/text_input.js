(() => {
    const state = globalThis.acumaticaMcpTextInput ??= {
        elements: new WeakMap(), next: 0, prefix: Date.now().toString(36) + Math.random().toString(36).slice(2),
    };
    const foreground = () => document.visibilityState === "visible" && document.hasFocus();
    const ownsFocus = (editor, descendants = false) => {
        if (!editor?.isConnected) return false;
        const active = editor.getRootNode().activeElement;
        if (active !== editor && !((descendants || editor.isContentEditable) && editor.contains(active))) return false;
        let page = editor.ownerDocument;
        while (page !== document) {
            const frame = page.defaultView?.frameElement;
            if (!frame || frame.getRootNode().activeElement !== frame) return false;
            page = frame.ownerDocument;
        }
        return true;
    };
    const status = ({token, commit, keep}) => {
        const guard = state.guard;
        if (!guard || guard.token !== token) return {state: "focus_guard_unavailable"};
        const delivered = guard.delivered || guard.masked && guard.keypress && guard.editor.value !== guard.initial;
        const focused = foreground() && ownsFocus(guard.editor);
        const result = {state: "observed", delivered, blocked: guard.blocked, focused};
        if (!keep) guard.close();
        if (commit && delivered && !result.blocked && focused) {
            guard.editor.blur();
            if (guard.editor.isContentEditable && ownsFocus(guard.editor)) {
                guard.editor.ownerDocument.defaultView?.frameElement?.blur();
            }
            result.committed = !ownsFocus(guard.editor);
        }
        return result;
    };
    const inspect = (editor, check, docs) => {
        if (!state.elements.has(editor)) state.elements.set(editor, state.prefix + "-" + ++state.next);
        const editor_ref = state.elements.get(editor);
        const inFront = foreground();
        const focused = inFront && ownsFocus(editor) && (!check || editor_ref === check.editor_ref);
        const result = {editor_ref, focused, foreground: inFront};
        if (!focused || !check?.arm) return result;

        state.guard?.close();
        const events = new AbortController();
        const guard = {editor, token: check.arm, delivered: false, blocked: false,
            masked: Boolean(check.masked), initial: check.masked ? editor.value : undefined, keypress: false};
        const timer = setTimeout(() => guard.close(), 15000);
        guard.close = () => {
            clearTimeout(timer);
            events.abort();
            if (state.guard === guard) delete state.guard;
        };
        const targetMatches = event => foreground() && ownsFocus(editor) && event.composedPath().includes(editor);
        const requireTarget = event => {
            if (!targetMatches(event)) {
                guard.blocked = true;
                if (event.cancelable) event.preventDefault();
                event.stopImmediatePropagation();
            }
        };
        const listener = {capture: true, signal: events.signal};
        for (const page of docs) {
            page.addEventListener("beforeinput", requireTarget, listener);
            page.addEventListener("keydown", event => {
                if (event.key === "Backspace" || event.key === check.finish_key ||
                    ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a") || guard.masked) {
                    requireTarget(event);
                }
            }, listener);
            if (guard.masked) page.addEventListener("keypress", event => {
                if (targetMatches(event)) guard.keypress = true;
                else requireTarget(event);
            }, listener);
            page.addEventListener("input", event => { if (targetMatches(event)) guard.delivered = true; }, listener);
        }
        state.guard = guard;
        return {...result, armed: true};
    };
    return {foreground, ownsFocus, inspect, status};
})()
