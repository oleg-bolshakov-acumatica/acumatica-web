((options, inspectContext, textInput, inspectOperation) => {
    const root = new URL(options.base);
    const trim = (value, limit = 256) => String(value ?? "").trim().slice(0, limit);
    const visible = (el) => Boolean(el && el.getClientRects().length &&
        el.ownerDocument.defaultView.getComputedStyle(el).visibility === "visible" &&
        !el.closest('[hidden], [aria-hidden="true"]'));
    const onScreen = (el) => {
        const r = el.getBoundingClientRect();
        return r.bottom > 0 && r.right > 0;
    };
    const all = (scope, selector) => Array.from(scope.querySelectorAll(selector)).filter(visible);
    const customMenuRow = "div.qp-tool-bar-menu-item.qp-menu-item";
    const menuRow = customMenuRow + ', [role="menuitem"]';
    const toolbarPopup = '.qp-tool-bar-menu, [id$="_MenuOpener_menu_items"]';
    // Modern UI writes a Boolean value to a custom row's disabled attribute.
    const disabled = (el) => !el || Boolean(el.disabled || el.readOnly ||
        el.closest(`[disabled]:not(${customMenuRow}[disabled="false"]), [aria-disabled="true"]`) ||
        (!el.matches(".qp-selector-link-text, a[href]") && el.closest("[readonly], .qp-selector-readonly")) ||
        el.matches(".disabled") || el.querySelector(":scope > .qp-tool-bar-button.disabled"));
    const inside = (url) => url.origin === root.origin &&
        (url.pathname === root.pathname.slice(0, -1) || url.pathname.startsWith(root.pathname));
    const {ownsFocus} = textInput;
    const docs = [document];
    if (!inside(location)) return {state: "tab_site_changed"};
    if (options.want === "text_guard_status") {
        return textInput.status(options);
    }
    for (let i = 0; i < docs.length && docs.length < 8; i++) {
        for (const frame of all(docs[i], "iframe, frame")) {
            if (frame.closest("qp-rich-text-editor")) continue;
            try {
                if (frame.contentDocument && inside(new URL(frame.contentDocument.URL))) docs.push(frame.contentDocument);
            } catch {
                // Cross-origin documents are outside this adapter's scope.
            }
            if (docs.length >= 8) break;
        }
    }

    const label = (el) => trim(el?.getAttribute("aria-label") || el?.labels?.[0]?.textContent ||
        el?.getAttribute("title") || el?.getAttribute("caption") || el?.getAttribute("placeholder") ||
        el?.querySelector("legend, .qp-tool-bar-text, qp-caption, label")?.textContent ||
        (el?.matches('button, [role="option"], [role="menuitem"], a') ? el.innerText : ""));
    const command = (el) => trim(el?.getAttribute("data-cmd") || el?.getAttribute("data-action") ||
        el?.getAttribute("itemid") || el?.id || label(el));
    const toolbarSelector = ".top-bar-cont, .qp-tool-bar, [data-form-toolbar], [role=toolbar], qp-tool-bar";
    const commandOwner = el => el?.closest("[data-cmd], [data-action], [itemid]") || el;
    const actionIdentity = (el, scope) => {
        if (!el) return null;
        const owner = commandOwner(el);
        const aliases = [...new Set([el, owner].flatMap(control => [
            control.getAttribute("data-cmd"), control.getAttribute("data-action"), control.getAttribute("itemid"),
            label(control), trim(control.innerText)
        ]).filter(Boolean))];
        return {name: command(owner), scope, aliases};
    };
    const choose = (items) => items.length === 1 ? items[0] : null;
    const eq = (a, b) => trim(a, 1024).toLowerCase() === trim(b, 1024).toLowerCase();
    const gridSelector = 'qp-grid, [data-grid], [role="grid"], table[data-grid-name]';
    const owningGrid = el => {
        const grid = el.closest(gridSelector);
        return grid?.matches("table.grid-content-table:not([data-grid]):not([data-grid-name])")
            ? grid.closest("qp-grid") || grid : grid;
    };
    const markers = 'qp-field, qp-grid, [data-grid], [data-field], .top-bar-cont';
    const dialogs = 'ux-dialog, [role="dialog"], dialog[open], [aria-modal="true"], qp-panel[open]';
    const modalStack = docs.flatMap(doc => all(doc, dialogs));
    const modal = modalStack.at(-1);
    const doc = modal?.ownerDocument || [...docs].reverse().find(item => item.querySelector(markers)) || document;
    const modern = docs.some(item => item.querySelector("qp-field, qp-grid, qp-fieldset, qp-screen, .qp-tool-bar"));
    const classic = !modern && docs.some(item => item.querySelector(
        'form[action*="/Pages/" i] input[name="__VIEWSTATE"], .GridMain, [id*="phG_GRID"]'
    ));
    const topScreen = (() => {
        for (const page of [doc, document]) {
            const element = page.querySelector("[data-screen-id], [screen-id]");
            const attr = element?.getAttribute("data-screen-id") || element?.getAttribute("screen-id");
            const url = new URL(page.URL);
            const param = [...url.searchParams].find(([name]) => eq(name, "ScreenID"))?.[1];
            const file = url.pathname.split("/").at(-1)?.split(".")[0];
            const value = [attr, param, file].find((item) => /^[A-Za-z]{2}\d{4}[A-Za-z0-9]{2}$/.test(item ?? ""));
            if (value) return value.toUpperCase();
        }
        return null;
    })();
    const roots = all(doc, "qp-screen, [data-screen-root]").filter(el => el.querySelector(markers) &&
        !el.parentElement?.closest("qp-screen, [data-screen-root]"));
    const scopedRoot = choose(roots.filter(el => el.matches('[data-active="true"], [aria-current="true"]'))) ||
        choose(roots.filter(el => [el.getAttribute("data-screen-id"), el.getAttribute("screen-id")].includes(topScreen))) ||
        choose(roots);
    const scope = modal || scopedRoot || doc;

    const context = inspectContext(document, options.context).context;
    const frameContext = doc === document ? context : inspectContext(doc, options.context).context;
    for (const name of Object.keys(context)) context[name] ??= frameContext[name];

    const section = all(doc, '[role="tabpanel"], qp-tab, section[data-section]').find(
        el => el.getAttribute("aria-selected") === "true" || el.classList.contains("active") || el.hasAttribute("data-active")
    );
    const sectionOwner = el => {
        const panel = el.closest('[role="tabpanel"], qp-tab');
        return panel ? trim(panel.id || panel.getAttribute("aria-labelledby") || panel.getAttribute("aria-label")) || "panel" : null;
    };
    const sectionCaption = el => {
        const panel = el.closest('[role="tabpanel"], qp-tab');
        if (!panel) return null;
        const heading = panel.ownerDocument.getElementById(panel.getAttribute("aria-labelledby") || "");
        return label(heading) || panel.getAttribute("caption") || panel.getAttribute("aria-label") || null;
    };
    const sectionPath = el => {
        const path = [];
        for (let panel = el.closest('qp-tab, [role="tabpanel"]'); panel;
                panel = panel.parentElement?.closest('qp-tab, [role="tabpanel"]')) {
            const heading = panel.ownerDocument.getElementById(panel.getAttribute("aria-labelledby") || "");
            const bar = panel.matches("qp-tab") ? panel.closest("qp-tabbar") : heading?.closest('[role="tablist"]');
            const name = panel.matches("qp-tab") ? panel.id : heading?.id;
            const container = bar?.id || bar?.getAttribute("aria-label");
            if (name) path.unshift({name, ...(container ? {container} : {})});
        }
        return path;
    };
    const matchesSection = (el, name) => {
        const panel = el.closest('[role="tabpanel"], qp-tab');
        if (!panel) return false;
        const heading = panel.ownerDocument.getElementById(panel.getAttribute("aria-labelledby") || "");
        return [sectionOwner(el), sectionCaption(el), heading?.getAttribute("tabid")]
            .some(value => value && eq(value, name));
    };
    const gridsWithin = (where) => all(where, gridSelector).filter(
        el => !el.parentElement?.closest(gridSelector)
    );
    const container = (el) => {
        const frame = el.closest("qp-fieldset, [wg-container], [data-container], [data-section], [role=tabpanel]");
        return trim(frame?.getAttribute("wg-container") || frame?.getAttribute("data-container") || frame?.id);
    };
    const fieldIdentity = (host, editor, kind) => {
        const controlID = host.getAttribute("control-id") || host.getAttribute("element") || editor?.id || host.id;
        const generated = /^ed([^-]+)-([A-Za-z0-9_]+)(?:[_-].*)?$/.exec(controlID || "");
        const binding = /^(.*?)\.([^.]*)$/.exec(host.getAttribute("control-state.bind") || "");
        return {
            name: trim(host.getAttribute("data-field") || host.getAttribute("name") || generated?.[2] ||
                binding?.[2] || editor?.name || controlID),
            view: trim(host.getAttribute("data-view") || generated?.[1] || binding?.[1] ||
                host.closest("qp-fieldset")?.getAttribute("view.bind")),
            container: container(host),
            label: label(host) || label(editor),
            // The role comes from the control kind, so it does not change when the field turns read-only.
            role: kind,
        };
    };
    const editorSelector = 'input:not([type="hidden"]):not([type="password"]):not([type="button"]):not([type="submit"]), textarea, select, [contenteditable="true"]';
    const textboxSelector = 'textarea, input:not([type]), input:is([type=text], [type=search], [type=tel], [type=email], [type=url]), [contenteditable=true][role=textbox]';
    const sensitive = (el) => Boolean(el && (el.closest('[data-sensitive], input[type="password"]') ||
        /password|secret|access.?token/i.test([el.id, el.getAttribute("name"), el.getAttribute("data-field"), label(el)].join(" "))));
    const safe = el => !sensitive(el) && !sensitive(el.closest("qp-field, [data-field]"));
    let secrets;
    const redact = (value) => {
        secrets ??= [...new Set(docs.flatMap(page =>
            [...page.querySelectorAll("input, textarea, select, [contenteditable=true], [data-field-value]")]
                .filter(el => !safe(el)).map(el => el.value || el.getAttribute("data-field-value") || el.innerText)
                .filter(Boolean)))].sort((a, b) => b.length - a.length);
        let text = String(value ?? "");
        for (const secret of secrets) text = text.split(secret).join("[redacted]");
        return text.replace(/\b(password|secret|api[_ -]?key|access[_ -]?token|authorization|cookie)\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi,
            "$1=[redacted]");
    };
    const editorKinds = {
        "qp-selector": "lookup", "qp-segmented-selector": "segmented_lookup", "qp-tree-selector": "tree_lookup",
        "qp-branch-selector": "branch_lookup", "qp-currency": "currency",
        "qp-drop-down": "choice", "qp-simple-selector": "choice", "qp-radio": "choice",
        "qp-check-box": "checkbox", "qp-datetime-edit": "date_time", "qp-datetime-edit-utc": "date_time",
        "qp-number-editor": "number", "qp-mask-editor": "masked_text", "qp-text-editor": "text",
        "qp-rich-text-editor": "rich_text", "qp-time-span": "duration",
    };
    const editorComponents = Object.keys(editorKinds).join(", ");
    const richTextSurface = host => {
        const area = choose(all(host, ".qp-rte-body").filter(el => el.closest("qp-rich-text-editor") === host));
        if (!area) return null;
        const frames = all(area, "iframe");
        if (!frames.length) {
            return choose([...(area.isContentEditable ? [area] : []),
                ...all(area, '[contenteditable="true"], [contenteditable="plaintext-only"]').filter(el =>
                    !el.parentElement?.isContentEditable)]);
        }
        const frame = choose(frames);
        if (!frame) return null;
        // A rendered editor can own an inherited-origin document. Keep it out of application discovery.
        const page = frame.contentDocument;
        if (!page || !(inside(new URL(page.URL)) || ["about:blank", "about:srcdoc"].includes(page.URL))) return null;
        return visible(page.body) ? page.body : null;
    };
    const pickerSelector = ".drop-down__editor, select, [role=combobox]";
    const choicePicker = host => host.matches(pickerSelector) ? host : choose(all(host, pickerSelector)
        .filter(el => !el.parentElement?.closest(".drop-down__editor")));
    const choiceValue = picker => {
        if (!picker) return {};
        if (picker.tagName === "SELECT") {
            return {value: picker.value, caption: trim(picker.selectedOptions[0]?.textContent)};
        }
        const selected = picker.querySelector(".drop-down__text");
        return {value: selected?.getAttribute("valueattr") ?? picker.getAttribute("data-value"),
            caption: trim(selected?.getAttribute("valuetextattr") ?? selected?.innerText ??
                picker.querySelector(".drop-down__display-text")?.value)};
    };
    const editorKind = (host, editor, lookup) => {
        if (editor?.closest(".qp-datetime__editor")) return "date_time";
        if (editor?.matches("input.qp-float, input.qp-integer")) return "number";
        const component = host.matches(editorComponents) ? host : host.querySelector(editorComponents);
        const kind = component ? editorKinds[component.localName] : null;
        if (kind && kind !== "text") return kind;
        // A disabled selector hides its lookup button but keeps its selector control.
        if (lookup || host.querySelector(".main-field.qp-selector-control")) return "lookup";
        if (choicePicker(host)) return "choice";
        if (kind) return kind;
        if (editor?.matches('select, input[type="radio"], [role=combobox]')) return "choice";
        if (editor?.type === "checkbox") return "checkbox";
        return ({number: "number", date: "date_time", time: "date_time", "datetime-local": "date_time"})[editor?.type] ||
            (editor?.isContentEditable ? "rich_text" : editor ? "text" : "display");
    };
    const fieldsWithin = (where) => {
        const data = [];
        for (const host of all(where, 'qp-field, [data-field], qp-rich-text-editor, ' + editorSelector)) {
            if (host.closest(gridSelector) || host.closest("header, [role=banner], qp-filter-box, [data-grid-filter], .qp-rte-toolbar")) continue;
            if (host.parentElement?.closest("qp-field, [data-field], qp-rich-text-editor")) continue;
            const rich = host.matches("qp-rich-text-editor") ? host : choose(all(host, "qp-rich-text-editor"));
            if (rich) {
                const identity = fieldIdentity(host, null, "rich_text");
                if (!identity.label && rich.previousElementSibling?.matches("qp-caption")) {
                    identity.label = label(rich.previousElementSibling);
                }
                if (!(identity.name || identity.label) || !safe(host) || !safe(rich)) continue;
                const body = richTextSurface(rich);
                if (body && !safe(body)) continue;
                const text = body?.innerText?.trim() ?? "";
                const readOnly = disabled(host) || disabled(rich) ||
                    rich.getAttribute("aria-readonly") === "true" || rich.querySelector(".qp-rte-control-readonly");
                const editor = !readOnly && body?.isContentEditable ? body : null;
                data.push({host, editor, identity, value: body ? text.slice(0, 4096) : null, selectedKey: null,
                    valueTruncated: text.length > 4096});
                continue;
            }
            const editor = host.matches(editorSelector) ? host : choose(all(host, editorSelector)) ||
                choicePicker(host)?.querySelector(".drop-down__display-text");
            const lookup = choose(all(host, '[data-lookup], button.qp-field-editor__button, button[aria-haspopup="dialog"]'));
            const display = host.querySelector("[data-field-value]") ||
                host.querySelector(".qp-selector-link > span:first-child") || host.querySelector(".qp-selector-link");
            if (!editor && !lookup && !visible(display)) continue;
            const identity = fieldIdentity(host, editor, editorKind(host, editor, lookup));
            if (!identity.name && !identity.label) continue;
            const secret = sensitive(host) || sensitive(editor) ||
                /password|secret|access.?token/i.test(identity.name + " " + identity.label);
            if (secret) continue;
            const selectorText = display?.matches(".qp-selector-link") ?
                Array.from(display.childNodes).filter(node => node.nodeType === 3).map(node => node.textContent).join("").trim()
                : display?.textContent;
            const picker = choicePicker(host);
            const choiceCaption = picker && picker.tagName !== "SELECT" ? choiceValue(picker).caption : null;
            const explicitKey = host.getAttribute("data-selected-key") ?? editor?.getAttribute("data-selected-key");
            const selectorLink = display?.closest(".qp-selector-link");
            const selectedKey = explicitKey ?? (visible(display) && selectorLink?.querySelector(".qp-selector-link-desc")?.textContent?.trim()
                && display !== selectorLink ? selectorText : null);
            const value = editor?.type === "checkbox" || editor?.type === "radio" ? editor.checked :
                trim(host.getAttribute("data-selected-key") ?? (choiceCaption || null) ?? editor?.value ?? editor?.textContent ??
                    display?.getAttribute("data-field-value") ?? selectorText, 1024);
            // An empty masked editor renders its placeholder (for example "__/__/____"). Report it as empty.
            const shown = typeof value === "string" && /^[_\/:.\-\s]*_[_\/:.\-\s]*$/.test(value) ? "" : value;
            data.push({host, editor, lookup, identity, value: shown,
                selectedKey: typeof selectedKey === "string" ? trim(selectedKey, 1024) : null});
        }
        return data;
    };
    const gridLabel = (el) => {
        const own = trim(el.getAttribute("aria-label") || el.getAttribute("title") || el.getAttribute("caption") ||
            el.getAttribute("data-caption"));
        if (own) return own;
        const panel = el.closest('[role="tabpanel"], qp-tab');
        const header = panel?.getAttribute("aria-labelledby") && doc.getElementById(panel.getAttribute("aria-labelledby"));
        return trim(header?.innerText || panel?.getAttribute("caption") || panel?.getAttribute("aria-label"));
    };
    const gridIdentity = (el) => ({
        name: trim(el.getAttribute("data-grid-name") || el.getAttribute("data-grid") || el.id || el.getAttribute("name")),
        view: trim(el.getAttribute("data-view") || el.getAttribute("view.bind")), container: container(el),
        label: gridLabel(el), role: "grid",
    });
    const gridRows = grid => all(grid, "tbody tr, tfoot tr, [role=row]").filter(row =>
        owningGrid(row) === grid && row.querySelector('td:not(.row-selector), [role="gridcell"]') &&
        !row.closest('[role="columnheader"], thead'));
    const summaryRow = row => Boolean(row.closest("tfoot, .grid-header.is-footer")) ||
        row.matches(".total-row, .grid-total-row, [data-row-kind=total], [data-row-kind=summary]") ||
        row.cells?.[0]?.getAttribute("data-row-kind") === "total";
    // Rows rendered by each grid: the count, the row indexes and a signature of the edge rows.
    const gridState = () => gridOwners.slice(0, 24).map(el => {
        const rows = gridRows(el).filter(row => !summaryRow(row));
        const edge = [rows[0], rows.at(-1)].filter(Boolean).map(row => trim(row.innerText, 200)).join("|");
        let hash = 0;
        for (const ch of edge) hash = (hash * 31 + ch.charCodeAt(0)) | 0;
        const indexes = rows.map(row => row.getAttribute("data-index") ?? row.getAttribute("aria-rowindex"))
            .filter(value => /^\d+$/.test(value ?? "")).map(Number).slice(0, 80);
        // A grid is settled when it shows rows or its empty-state marker and no loader. Zero rows alone prove nothing.
        const empty = all(el, "qp-empty-message, [data-empty-grid]").length > 0;
        const loading = all(el, '[aria-busy="true"], qp-loader-indicator, [data-loading="true"]').length > 0;
        return {name: gridIdentity(el).name, id: el.id, container: container(el), rows: rows.length, indexes, sig: hash,
            empty, loaded: !loading && (rows.length > 0 || empty)};
    });
    const identityMatch = (candidate, ref) => {
        for (const part of ["container", "view"]) if (ref[part] && !eq(candidate[part], ref[part])) return false;
        if (ref.name) return eq(candidate.name, ref.name);
        return ref.label && eq(candidate.label, ref.label) && eq(candidate.role, ref.role);
    };
    const gridOwners = gridsWithin(scope);
    const findGrid = () => gridOwners.filter(el => identityMatch(gridIdentity(el), options.ref));
    const fields = fieldsWithin(scope);
    const visibleEditors = ref => all(scope, textboxSelector).filter(el => safe(el) &&
        !el.closest(gridSelector + ', header, [role=banner], qp-filter-box, [data-grid-filter]'))
        .map(editor => {
            const host = editor.closest("qp-field, [data-field]") || editor;
            const identity = {...fieldIdentity(host, editor, "textbox"), label: label(host) || label(editor)};
            return {host, editor, identity, value: trim(choiceValue(choicePicker(host)).caption ||
                (editor.value ?? editor.textContent), 1024),
                selectedKey: fields.find(field => field.editor === editor)?.selectedKey};
        }).filter(item => identityMatch(item.identity, ref));

    // Modern UI uses the full bar for visible commands in toolbar-only mode and positions it off-screen to measure overflow.
    const toolbarMeasurement = el => {
        const fullBar = el.closest('ul[id$="_full_bar"]');
        return fullBar?.style.position === "absolute" && !onScreen(fullBar);
    };
    const actions = (where) => all(where, '[data-cmd], [data-action], qp-tool-bar [role="command"], .top-bar-cont button, [role="toolbar"] button')
        .filter(el => !toolbarMeasurement(el))
        .map(el => ({el, name: command(el), label: label(el), enabled: !disabled(el),
            scope: el.closest(gridSelector) ? "grid" : el.closest(dialogs) ? "dialog" :
                el.closest(".top-bar-cont, [data-form-toolbar], [role=toolbar], qp-tool-bar") ? "form" : "other"}));
    const buttons = actions(scope);
    // Commands a visible toolbar offers only in its menu, from the toolbar view model (main world). invoke_action
    // opens the menu to reach them; `menu` names their menu category.
    const menuActions = () => (Array.isArray(options.toolbar_menus) ? options.toolbar_menus : []).flatMap(bar => {
        const page = docs.find(item => item.URL === bar.url);
        const el = page?.getElementById(bar.id);
        if (!el || !visible(el) || !scope.contains(el) || !Array.isArray(bar.menu)) return [];
        const rendered = new Set(buttons.filter(item => item.el.closest(".qp-tool-bar") === el)
            .flatMap(item => [item.name, item.label]).filter(Boolean).map(value => value.toLowerCase()));
        const owner = actionGrid(el);
        return bar.menu.filter(entry => !rendered.has(entry.name.toLowerCase())).map(entry => ({
            el, name: entry.name, label: entry.label, enabled: entry.enabled, scope: owner ? "grid" : "form",
            menu: entry.category || "More"}));
    });
    const saveButtons = !modal ? buttons.filter(item => item.scope === "form" && eq(item.name, "Save")) : [];
    const dirtyMarkers = all(doc, '[data-dirty="true"], [data-is-dirty="true"], .has-unsaved-changes');
    const cleanMarkers = all(doc, '[data-dirty="false"], [data-is-dirty="false"]');
    // The screen application's unsaved-changes flag, read in the page's main world (`screenIsDirty()`).
    const appStates = (Array.isArray(options.app_state) ? options.app_state : []).filter(item => item.url === doc.URL);
    const appDirty = appStates.length && appStates.every(item => item.dirty === appStates[0].dirty)
        ? appStates[0].dirty : null;
    // An open grid cell editor can hold a value the application has not received yet.
    const openGridEditor = docs.some(page => all(page, "qp-grid qp-inline-field, [data-grid-editor]").length > 0);
    const dirtyNow = appDirty === true || dirtyMarkers.length > 0;
    const saveStatus = all(doc, "[data-save-status]").at(-1)?.getAttribute("data-save-status");
    const busy = all(scope, '[aria-busy="true"], qp-loader-indicator, [data-loading="true"]').length > 0 ||
        docs.some(page => all(page, ".wait-cursor").length > 0);
    const dialogLabel = modal ? redact(label(modal) ||
        trim(modal.querySelector("h1, h2, h3, [role=heading], ux-dialog-header")?.innerText) || "Dialog") : "";
    const dialogID = modal?.id || modal?.closest("qp-panel")?.id || "";
    const pending = modal && (modal.matches('[data-unsaved-changes]') ||
        /unsaved|save changes|discard changes/i.test(dialogLabel + " " + trim(modal.innerText, 500)));
    const login = docs.some(page => page.querySelector('input[type="password"][id$="txtPass"]'));
    const initialized = modern && Boolean(fields.length || gridOwners.length || modal ||
        all(scope, '[data-screen-ready="true"]').length);
    const state = login ? "login_required" : classic ? "unsupported_ui" :
        docs.some(page => all(page, '[data-access-denied], .screen-access-denied').length) ? "access_denied" :
        docs.some(page => all(page, '[data-screen-unavailable], [data-screen-available="false"]').length) ? "screen_unavailable" :
            initialized ? "ready" : "screen_loading";

    const dialogButtons = modal ? all(modal, "qp-button, button, [data-cmd]").filter(
        (el, _, items) => !items.some(other => other !== el && other.contains(el))) : [];
    const processingClose = el => Boolean(el?.closest('.processing-dialog__footer [id$="_close"]'));
    const dialogResult = el => {
        const reply = trim(el?.closest("[dialog-result]")?.getAttribute("dialog-result")).toLowerCase();
        return reply || (processingClose(el) || el?.closest("ux-dialog-header") && /_closer$/i.test(el.id) ? "close" : "");
    };
    const ownDialogButtons = dialogButtons.filter(el => !el.closest(gridSelector) || dialogResult(el) ||
        (el.getAttribute("data-cmd") || "").toLowerCase() === "select" && el.closest("footer, ux-dialog-footer"));
    const isDialogReply = el => Boolean(dialogResult(el) || el.closest("footer, ux-dialog-footer"));
    const orderedReplies = [...ownDialogButtons.filter(isDialogReply), ...ownDialogButtons.filter(el => !isDialogReply(el))];
    const dialogDetail = modal ? {message: trim(redact(modal.innerText), 400),
        actions: orderedReplies.slice(0, 8).map(el => ({
            name: command(el) || dialogResult(el) || trim(redact(label(el) || el.innerText)),
            label: trim(redact(label(el) || el.innerText)) || dialogResult(el), enabled: !disabled(el),
        })), actions_truncated: orderedReplies.length > 8} : null;

    // Key fields: configured by the operator for a ScreenID, otherwise discovered from the form. A keyed form shows
    // record navigation, and its key is the leading run of header fields that ends with a selector.
    const discoverKeys = () => {
        const keyName = item => (item.identity.view ? item.identity.view + "." : "") + item.identity.name;
        const marked = formFields.filter(item => item.host.matches('[data-record-key="true"]') ||
            item.editor?.matches('[data-record-key="true"]'));
        if (marked.length) return [...new Set(marked.map(keyName))];
        const formActions = modal ? actions(doc) : buttons;
        if (!formActions.some(item => item.scope === "form" && eq(item.name, "First"))) return [];
        const head = formFields.filter(item => !item.host.closest('[role="tabpanel"], qp-tab')).slice(0, 4);
        if (!head.length) return [];
        const view = head[0].identity.view;
        const run = [];
        for (const item of head) {
            if (item.identity.view !== view) break;
            run.push(item);
            if (item.lookup || editorKind(item.host, item.editor, item.lookup) === "lookup") {
                return run.slice(0, -1).every(prior => editorKind(prior.host, prior.editor, prior.lookup) === "choice")
                    ? run.map(keyName) : [];
            }
        }
        return [];
    };
    const formFields = modal ? fieldsWithin(doc).filter(item => !item.host.closest(dialogs)) : fields;
    const configuredKeys = options.keys?.[topScreen];
    const keyFields = configuredKeys?.length ? configuredKeys : discoverKeys();
    const renderId = el => {
        const state = globalThis.acumaticaMcpRenderIdentity ??= {elements: new WeakMap(), next: 0,
            prefix: Date.now().toString(36) + Math.random().toString(36).slice(2)};
        if (!state.elements.has(el)) state.elements.set(el, state.prefix + "-" + ++state.next);
        return state.elements.get(el);
    };
    const screenView = renderId(scopedRoot || doc.documentElement);
    const route = [doc, document].map(page => new URL(page.URL)).filter(url => {
        const addressedScreen = [...url.searchParams].find(([name]) => eq(name, "ScreenID"))?.[1];
        return !addressedScreen || eq(addressedScreen, topScreen);
    });
    const record = {};
    const linked = options.linked_record;
    const linkInScope = linked && linked.screen === topScreen && linked.view === screenView &&
        Object.entries(linked.context).every(([name, value]) => context[name] === value);
    const linkMapping = {};
    const defaultDraftSymbol = /^<\s*NEW\s*>[\s_]*$/i;
    const automaticRecordKey = value => (options.new_symbols || ["<NEW>"]).some(symbol =>
        eq(symbol, "<NEW>") ? defaultDraftSymbol.test(value) : eq(symbol, value));
    for (const key of keyFields) {
        const keys = formFields.filter(item => eq(item.identity.name, key) ||
            eq(item.identity.view + "." + item.identity.name, key));
        if (keys.length === 1 && typeof keys[0].value === "string" && keys[0].value) {
            const item = keys[0];
            const keyValue = item.selectedKey ?? item.value;
            const linkedColumn = linkInScope && linked.column && keyFields.length === 1 &&
                (eq(linked.column, key) || eq(linked.column.split(/[._]+/).at(-1), item.identity.name));
            if (automaticRecordKey(keyValue)) record[key] = "<NEW>";
            else if (item.selectedKey === null && /_+$/.test(keyValue) &&
                     item.editor?.closest(".qp-selector.edit-mode")) {
                // A loaded route can corroborate a key displayed with placeholder padding.
                const selector = item.editor.closest(".qp-selector");
                const addressed = new Set(route.flatMap(url => [...url.searchParams]
                    .filter(([name]) => eq(name, key) || eq(name, item.identity.name))
                    .map(([, value]) => value.trimEnd()).filter(Boolean)));
                if (linkInScope && addressed.size === 0) {
                    for (const [name, value] of linked.route_keys) {
                        if (eq(name, key) || eq(name, item.identity.name)) addressed.add(value);
                    }
                    if (linkedColumn) addressed.add(linked.value);
                }
                if (!busy && !dirtyNow && !selector.matches(".qp-selector-empty") && addressed.size === 1) {
                    const [value] = addressed;
                    if (value && keyValue.startsWith(value) && /^_*$/.test(keyValue.slice(value.length))) {
                        record[key] = item.selectedKey = value;
                    }
                }
            }
            else if (keyValue) record[key] = keyValue;
            if (linkedColumn && record[key] === linked.value) linkMapping[linked.column] = key;
        }
    }
    const newRecord = (!modal && all(doc, '[data-record-state="new"], [data-new-record="true"]').length > 0) ||
        Object.values(record).includes("<NEW>");
    const blankForm = !modal && all(doc, '[data-record-state="blank"]').length > 0;
    const blankKeyEditors = !modal && keyFields.length > 0 && keyFields.every(key => {
        const item = choose(fields.filter(entry => eq(entry.identity.name, key) ||
            eq(entry.identity.view + "." + entry.identity.name, key)));
        return item && !item.value && !disabled(item.editor || item.lookup);
    });
    const addressedRecord = route.some(url => [...url.searchParams.keys()].some(param =>
        keyFields.some(key => eq(key, param) || eq(key.split(".").at(-1), param))));
    const blankCandidate = blankKeyEditors && !busy && !newRecord && !addressedRecord && !dirtyNow &&
        buttons.some(item => item.scope === "form" && ["first", "last", "next", "previous"].includes(item.name.toLowerCase()));

    const describeCover = el => el && {tag: el.localName, id: trim(redact(el.id), 96),
        classes: trim(redact(el.getAttribute("class")), 120)};
    const hitTest = (el, scroll = true, checkEdges = false) => {
        if (!visible(el)) return {point: null};
        if (scroll) el.scrollIntoView({block: "nearest", inline: "nearest", behavior: "instant"});
        const rect = el.getBoundingClientRect();
        const samples = checkEdges ? [[0.5, 0.5], [0.2, 0.5], [0.8, 0.5], [0.5, 0.2], [0.5, 0.8]] : [[0.5, 0.5]];
        let obstruction;
        for (const [horizontal, vertical] of samples) {
            let x = rect.x + rect.width * horizontal, y = rect.y + rect.height * vertical;
            let hit = el, page = el.ownerDocument;
            while (true) {
                const cover = page.elementFromPoint(x, y);
                if (!hit.contains(cover)) {
                    const popup = cover?.closest(toolbarPopup + ", .drop-down__options-pane, .qp-tabbar-menu");
                    obstruction ??= popup ? {...describeCover(popup), ref: renderId(popup)} : describeCover(cover);
                    break;
                }
                if (page === document) return {point: {x, y}};
                const frame = page.defaultView.frameElement;
                if (!frame) break;
                const frameRect = frame.getBoundingClientRect();
                x += frameRect.x + frame.clientLeft;
                y += frameRect.y + frame.clientTop;
                hit = frame;
                page = frame.ownerDocument;
            }
        }
        return {point: null, ...(obstruction ? {obstruction} : {})};
    };
    const point = (el, scroll = true) => hitTest(el, scroll).point;
    const locate = (el, detail = {}, hit = el) => ({...(disabled(el) ? {point: null} : hitTest(hit)),
        availability: !el ? "missing" : disabled(el) ? "disabled" : "rendered", ...detail});
    const choiceState = (picker, requested, captions = []) => {
        if (!picker || picker.closest(".ReadOnly") || disabled(picker)) return {};
        const native = picker.tagName === "SELECT";
        const current = choiceValue(picker);
        const matches = (value, caption) => Boolean(value && eq(value, requested) ||
            caption && [requested, ...captions].some(text => eq(caption, text)));
        const control_ref = renderId(picker);
        const focused = ownsFocus(picker, true);
        const selected = matches(current.value, current.caption);
        const shown = native ? current.value : current.caption;
        if (options.choice_commit === control_ref && focused && selected) {
            picker.getRootNode().activeElement.blur();
            return {control_ref, selected, shown, committed: !ownsFocus(picker, true)};
        }
        if (native) {
            const choices = Array.from(picker.options).filter(el => !el.disabled && !el.hidden &&
                !el.closest("optgroup[disabled]"));
            const found = choices.map((el, index) => ({el, index})).filter(({el}) => matches(el.value, trim(el.textContent)));
            const target = choose(found);
            return {control_ref, focused, selected, shown, native, anchors: found.length, index: target?.index,
                display: target?.el.value, point: point(picker), candidates: choices.slice(0, 12).map(el => trim(el.textContent))};
        }
        const paneId = picker.getAttribute("aria-controls") || (picker.id && picker.id + "_dd");
        const pane = paneId && choose(all(picker.ownerDocument, "#" + CSS.escape(paneId)));
        const opener = picker.querySelector(".buttonsCont") || picker;
        if (!pane) return {control_ref, focused, selected, shown, opener: point(opener)};
        const choices = all(pane, '.drop-down__option:not(.ddDisabled), [role=option]').filter(el => !disabled(el));
        const caption = el => trim(el.querySelector(".drop-down__option-text:not(.ddItem--testdummy)")?.innerText ||
            label(el) || el.innerText);
        const found = choices.filter(el => matches(el.getAttribute("data-value"), caption(el)));
        const option = choose(found);
        const component = picker.closest("qp-drop-down");
        // The Modern UI queues tooltip suppression after rendering the list. Closing it before then can throw.
        const tracksTooltip = component && pane.matches(".drop-down__options-pane") &&
            component.querySelector(":scope > qp-tooltip");
        return {control_ref, focused, selected, shown, anchors: found.length, open: true,
            popup_focused: focused || ownsFocus(pane, true),
            ...(tracksTooltip ? {popup_settled: [component, ...component.children]
                .every(el => el.hasAttribute("hidetooltip"))} : {}),
            standard_option: Boolean(option?.matches(".drop-down__option") && component),
            highlighted: Boolean(option?.matches(".ddSelection, [aria-selected=true]")),
            display: option ? caption(option) : null, point: point(option), dismiss: point(opener),
            candidates: choices.slice(0, 12).map(caption)};
    };
    const tabBars = () => all(scope, 'qp-tabbar, [role="tablist"]');
    const layoutEvidence = () => ({
        screen_roots: roots.length || Number(Boolean(doc.querySelector(markers))),
        screen_frames: docs.filter(page => page.querySelector(markers)).length,
        toolbars: all(doc, ".top-bar-cont, [data-form-toolbar]").length,
        tab_bars: tabBars().length,
    });
    const barName = (bar) => trim(bar.id || bar.getAttribute("aria-label"));
    const tabDescription = ({el, bar, name, active}) =>
        ({name, label: trim(label(el) || el.innerText), container: barName(bar), active});
    const tabOptions = (bar) => {
        const ownerSelector = 'qp-tabbar, [role="tablist"]';
        const owned = (selector) => all(bar, selector).filter(el => el.closest(ownerSelector) === bar);
        const standard = bar.matches("qp-tabbar");
        const standardBarID = bar.querySelector(":scope > .qp-tabbar")?.id?.replace(/_tabbar$/, "");
        const prefix = standardBarID || bar.id;
        const opener = standard ? owned(".qp-tabbar-opener")[0] : null;
        const openerIsOpen = opener?.classList.contains("qp-tabbar-opened");
        const headers = owned(standard ? ".qp-tabbar-tab" : '[role="tab"]').filter(
            el => !el.closest(".qp-tab-empty"));
        const entries = headers.map(el => {
            const name = standard
                ? el.getAttribute("tabid") || (prefix && el.id.startsWith(prefix + "_") && el.id.endsWith("_tabbar")
                    ? el.id.slice(prefix.length + 1, -7) : "")
                : el.id;
            const active = el.classList.contains("qp-tabbar-active") || el.getAttribute("aria-selected") === "true";
            return {el, bar, name: trim(name), active, targets: [el]};
        });
        const menu = openerIsOpen ? all(doc, ".qp-tabbar-menu .qp-tabbar-menu-item[tabid]").filter(el => {
            if (el.closest(".qp-tab-empty")) return false;
            const name = el.getAttribute("tabid");
            return prefix ? el.id === prefix + "_" + name + "_hidden"
                : all(doc, ".qp-tabbar-opener.qp-tabbar-opened").length === 1;
        }) : [];
        for (const el of menu) {
            const name = trim(el.getAttribute("tabid"));
            const existing = entries.filter(entry => entry.name && eq(entry.name, name));
            if (existing.length === 1 && existing[0].targets.length === 1) existing[0].targets.unshift(el);
            else entries.push({el, bar, name, active: false, targets: [el]});
        }
        return {entries, opener, openerIsOpen, menuOpen: menu.length > 0};
    };
    const matchesByName = (items, name) => {
        if (!name) return items;
        const technical = items.filter(item => item.name && eq(item.name, name));
        return technical.length ? technical : items.filter(item => item.label && eq(item.label, name));
    };
    const actionGrid = owningGrid;
    const actionOwner = el => actionGrid(el)?.id || el.closest("qp-tool-bar, .qp-tool-bar, [role=toolbar], [data-form-toolbar]")?.id;
    const actionContainers = el => {
        const grid = actionGrid(el);
        return [actionOwner(el), grid && container(grid), grid && gridIdentity(grid).name,
            el.matches(".qp-tool-bar-opener") && el.id].filter(Boolean);
    };
    const compactSnapshot = (result, target) => {
        const items = result[target.kind].filter(item => (!target.container || eq(item.container, target.container) ||
            eq(item.section_owner, target.container) || eq(item.section_caption, target.container) ||
            (item.grid && eq(item.grid, target.container)) || item.container_aliases?.some(name => eq(name, target.container))) &&
            (!target.view || eq(item.view, target.view)));
        const matched = matchesByName(items, target.name);
        const limit = target.limit ?? 12;
        return {...result, fields: [], grids: [], actions: [], [target.kind]: matched.slice(0, limit)
            .map(({container_aliases, ...item}) => item),
            truncated: matched.length > limit};
    };
    const header = (grid) => {
        // A grid footer renders its totals as a second header table (.grid-header.is-footer); it names no column.
        const owned = all(grid, '[role="columnheader"], thead th').filter(el => !el.matches(".row-selector") &&
            owningGrid(el) === grid && !el.closest(".grid-header.is-footer, tfoot"));
        const actual = owned.filter(el => el.closest(".grid-header") || el.matches('[role="columnheader"]'));
        return (actual.length ? actual : owned).map((el, index) => {
            const caption = trim(el.innerText || el.getAttribute("title"));
            return {el, name: trim(el.getAttribute("key") || el.getAttribute("data-column") || caption || "column_" + (index + 1)),
                caption, filtered: el.classList.contains("filtered") || el.hasAttribute("data-filter-value"),
                filterValue: el.getAttribute("data-filter-value"), sort: el.getAttribute("aria-sort")};
        });
    };
    const popupOwner = popup => {
        const linked = popup.id ? all(doc, "[aria-controls]").filter(el => el.getAttribute("aria-controls") === popup.id) : [];
        const openerId = popup.id?.replace(/(?:_dd|_menu_items)$/, "");
        const fromId = openerId && openerId !== popup.id ? all(doc, "#" + CSS.escape(openerId)) : [];
        const owner = choose([...new Set([...linked, ...fromId])]);
        return owner && scope.contains(owner) ? owner : null;
    };
    const transientPopups = () => all(doc, ".drop-down__options-pane, .qp-tool-bar-menu, .qp-tabbar-menu")
        .slice(0, 8).map(popup => ({popup, owner: popupOwner(popup)}));
    const openToolbarMenus = () => all(doc, toolbarPopup)
        .map(popup => ({popup, owner: popupOwner(popup)}))
        .filter(({owner}) => owner?.matches(".qp-tool-bar-opener"));
    const menuCommands = popup => all(popup, menuRow).filter(el => el.closest(toolbarPopup) === popup &&
        !el.closest(".qp-menu-label, .qp-menu-empty-label"));
    const modalCancel = () => {
        const cancel = ownDialogButtons.filter(el => !disabled(el) && (dialogResult(el) === "cancel" ||
            modal?.matches(".filter-dialog, [data-grid-filter-dialog]") && /_cancel$/i.test(el.id)));
        return choose(cancel) || (!cancel.length && choose(ownDialogButtons.filter(
            el => !disabled(el) && dialogResult(el) === "close" &&
                (!processingClose(el) || modal.querySelector(".processing-dialog__processing-message--completed"))))) || null;
    };
    const overlays = () => [
        ...transientPopups().map(({popup, owner}) => ({
            ...describeCover(popup), ref: renderId(popup), dismissible: Boolean(owner)
        })),
        ...(modal ? [{...describeCover(modal), ref: renderId(modal), dismissible: Boolean(modalCancel()), dialog: true}] : []),
    ];
    const textTarget = (editor, detail = {}) => {
        if (disabled(editor)) return {...detail, point: null};
        const inputDocs = docs.includes(editor.ownerDocument) ? docs : [...docs, editor.ownerDocument];
        const observed = textInput.inspect(editor, options.text_check, inputDocs);
        return {...(options.text_check ? detail : locate(editor, detail)), ...observed};
    };
    const rowValueHash = item => {
        let hash = 0;
        for (const ch of JSON.stringify(item.values)) hash = (hash * 31 + ch.charCodeAt(0)) | 0;
        return (hash >>> 0).toString(36);
    };
    // A row's identity in its grid view model (main world, hashed). It survives edits, saves and reloads of the row.
    // Without a model the rendered element plus a value hash identifies the row; that id changes with every edit.
    const rowRefId = item => item.modelId || renderId(item.row) + "-" + rowValueHash(item);
    const gridModels = Array.isArray(options.grid_models) ? options.grid_models : [];
    const gridModel = grid => grid?.id ? choose(gridModels.filter(item => item.id === grid.id &&
        item.url === grid.ownerDocument.URL)) : null;
    const gridViewport = grid => {
        const inner = grid.querySelector(".grid-content-wrap, [data-virtual-scroll]");
        if (!inner || inner.scrollHeight > inner.clientHeight + 2 ||
                !inner.querySelector("tr[data-index], [role=row][aria-rowindex]")) return inner;
        for (let ancestor = inner.parentElement; ancestor; ancestor = ancestor.parentElement) {
            if (ancestor.scrollHeight > ancestor.clientHeight + 2 &&
                /auto|scroll/.test(ancestor.ownerDocument.defaultView.getComputedStyle(ancestor).overflowY)) return ancestor;
        }
        return inner;
    };
    const gridCheckbox = cell => {
        const icon = choose(all(cell, "i.control-GridCheck, i.control-GridUncheck"));
        if (icon) return {control: cell, value: icon.classList.contains("control-GridCheck")};
        const control = choose(all(cell, 'input[type="checkbox"], [role="checkbox"][aria-checked]'));
        if (!control) return null;
        const checked = control.getAttribute("aria-checked");
        const value = control.matches('input[type="checkbox"]') ? (control.indeterminate ? null : control.checked) :
            checked === "true" ? true : checked === "false" ? false : null;
        return {control, value};
    };
    // While a cell editor is open, the cell's text also contains the editor's option list. Read the editor instead.
    const inlineValue = cell => {
        const inline = cell.querySelector("qp-inline-field");
        if (!inline) return null;
        const choice = inline.querySelector(".drop-down__text[valuetextattr]");
        if (choice) return trim(choice.getAttribute("valuetextattr"), 384);
        const input = inline.querySelector('textarea, input:not([type="hidden"])');
        return input ? trim(input.value, 384) : null;
    };
    const gridData = (grid) => {
        const cols = header(grid);
        const names = new Set(cols.map(col => col.name));
        const indexed = gridRows(grid);
        const rowLimit = options.want === "grid_read" ? Math.min(200, options.limit + 6) : 201;
        const rawRows = indexed.slice(0, rowLimit);
        const rows = rawRows.map(row => {
            const cells = Array.from(row.querySelectorAll(':scope > td:not(.row-selector), :scope > [role="gridcell"]:not(.row-selector)'));
            const values = {}, columns = options.want === "grid_cell" ? new Map() : null;
            cells.slice(0, 40).forEach((el, index) => {
                const name = trim(el.getAttribute("data-column") || cols[index]?.name || "column_" + (index + 1));
                if (name && (names.size === cols.length || el.hasAttribute("data-column"))) {
                    if (Object.hasOwn(values, name)) {
                        columns?.set(name, null);
                        return;
                    }
                    const check = gridCheckbox(el);
                    columns?.set(name, {el, check});
                    values[name] = check ? check.value : inlineValue(el) ?? trim(el.innerText, 384);
                }
            });
            const ordinal = row.getAttribute("data-index") ?? row.getAttribute("aria-rowindex");
            const summary = summaryRow(row);
            return {row, values, columns, index: /^\d+$/.test(ordinal ?? "") ? Number(ordinal) : null, summary,
                rendered_key: trim(row.getAttribute("data-row-key"), 384) || null};
        });
        // Rendered data rows carry their index in the view model's rows. Use the model identities only when every
        // rendered data row maps to a distinct one.
        const model = gridModel(grid);
        if (model) {
            const data = rows.filter(item => !item.summary);
            const ids = data.map(item => item.index !== null && item.index < model.count ? model.rows[item.index] : null);
            if (ids.every(Boolean) && new Set(ids).size === ids.length) data.forEach((item, i) => { item.modelId = ids[i]; });
        }
        const total = grid.getAttribute("data-total-rows") || grid.getAttribute("aria-rowcount") ||
            grid.querySelector('[aria-rowcount]')?.getAttribute("aria-rowcount");
        const counter = choose(all(grid, ".grid-pager .records-counter").filter(el => el.closest(gridSelector) === grid));
        const range = trim(counter?.textContent).match(/^Records (\d+)[–-](\d+) of (\d+)$/i);
        const displayedTotal = range && Number(range[1]) <= Number(range[2]) && Number(range[2]) <= Number(range[3])
            ? Number(range[3]) : null;
        return {cols, rows, renderedCount: indexed.filter(row => !summaryRow(row)).length,
            moreRendered: indexed.length > rawRows.length,
            total: /^\d+$/.test(total ?? "") ? Number(total) : displayedTotal};
    };

    const gridRowProof = (grid, target) => {
        const {grid_ref: ref, key, row_index: index, row_id: id} = target;
        if (!grid || !identityMatch(gridIdentity(grid), ref)) return {state: "grid_owner_changed"};
        const {cols, rows, renderedCount, moreRendered, total} = gridData(grid);
        if (key && renderedCount && Object.entries(key).some(([name, value]) => value.length >= 384 ||
                cols.filter(col => col.name === name).length !== 1)) return {state: "row_key_unavailable"};
        const records = rows.filter(item => !item.summary);
        const matches = records.filter((item, position) => key
            ? Object.entries(key).every(([name, value]) => item.values[name] === value)
            : item.modelId ? item.modelId === id : (item.index ?? position) === index && rowRefId(item) === id);
        const complete = !moreRendered && (total === renderedCount ||
            (!renderedCount && Boolean(all(grid, "qp-empty-message, [data-empty-grid]").length)));
        if (!complete) return {state: "selection_coverage_incomplete", matches: matches.length};
        if (matches.length !== 1) return {state: "row_unresolved", matches: matches.length};
        const match = matches[0];
        const modernGrid = grid.matches("qp-grid");
        const selected = records.filter(({row}) => modernGrid ? row.matches(".selected") :
            row.getAttribute("aria-selected") === "true");
        const active = records.filter(({row}) => modernGrid ? row.matches(".active, .edit") :
            row.getAttribute("data-row-active") === "true");
        const targetId = rowRefId(match);
        if (records.some(({row}) => row.matches(".edit")) || all(grid, "qp-inline-field, [data-grid-editor]").length) {
            return {state: "editor_open"};
        }
        if (selected.length > 1 || (selected.length === 1 && selected[0] !== match)) {
            return {state: "other_rows_selected"};
        }
        if (selected.length === 1 || active.length === 1 && active[0] === match) {
            return {state: "verified", row_id: targetId};
        }
        const cell = modernGrid && choose([...match.row.children].filter(el => el.matches("td.row-selector")));
        return {state: "row_inactive", row_id: targetId, ...(cell ? {row_point: point(cell, false)} : {})};
    };

    const validation = () => {
        const issues = {errors: [], warnings: []};
        const groups = new Map();
        const headers = new Map();
        const nodes = all(scope, '[aria-invalid="true"], [role="alert"], [data-error-level], ' +
            '.err-level-icon-Error, .err-level-icon-error, .err-level-icon-Warning, .err-level-icon-warning');
        for (const el of nodes.slice(0, 100)) {
            const owner = el.closest("[data-error-level]") || el;
            const level = trim(owner.getAttribute("data-error-level")).toLowerCase();
            const kind = /^(2|3|warning|rowwarning)$/.test(level) || el.matches(".err-level-icon-Warning, .err-level-icon-warning")
                ? "warnings" : "errors";
            if (kind === "errors" && !/^(4|5|error|rowerror)$/.test(level) &&
                !el.matches('[aria-invalid="true"], [role="alert"], .err-level-icon-Error, .err-level-icon-error')) continue;
            const errorID = el.getAttribute("aria-errormessage");
            const message = trim(redact(owner.getAttribute("data-tooltip") ||
                (errorID && el.ownerDocument.getElementById(errorID)?.innerText) || owner.getAttribute("title") ||
                owner.innerText || (kind === "warnings" ? "Validation warning" : "Validation error")));
            const cell = el.closest('td, [role="gridcell"]');
            const row = el.closest('tr, [role="row"]');
            const grid = row?.closest("qp-grid, [data-grid], table[data-grid-name]") || row?.closest(gridSelector);
            const field = el.closest("qp-field, [data-field]");
            const entry = field && fields.find(item => item.host === field);
            const item = {field: entry?.identity.name || trim(el.name || owner.id), message};
            if (entry?.identity.view) item.view = entry.identity.view;
            if (grid && row) {
                const identifier = gridIdentity(grid);
                item.grid = identifier.name || identifier.container || identifier.label || null;
                const page = grid.querySelector("qp-numeric-pager input")?.value;
                if (/^\d+$/.test(page ?? "")) item.page = Number(page);
                if (cell && !cell.matches(".row-selector")) {
                    if (!headers.has(grid)) headers.set(grid, header(grid));
                    const position = Array.from(row.children).filter(child =>
                        child.matches('td:not(.row-selector), [role="gridcell"]:not(.row-selector)')).indexOf(cell);
                    item.column = trim(cell.getAttribute("data-column") || headers.get(grid)[position]?.name) || null;
                }
                const index = row.getAttribute("data-index") ?? row.getAttribute("aria-rowindex");
                if (/^\d+$/.test(index ?? "")) item.row_index = Number(index);
                if (row.hasAttribute("data-row-key")) item.rendered_key = trim(redact(row.getAttribute("data-row-key")));
            }
            const key = JSON.stringify([kind, renderId(row || field || owner), message]);
            if (!groups.has(key)) groups.set(key, {kind, entries: new Map()});
            const entries = groups.get(key).entries;
            if (!entries.has(item.column ?? null)) entries.set(item.column ?? null, item);
        }
        for (const {kind, entries} of groups.values()) {
            if (entries.has(null) && entries.size === 2) entries.delete(null);
            issues[kind].push(...entries.values());
        }
        const truncated = nodes.length > 100 || issues.errors.length > 20 || issues.warnings.length > 20;
        return {errors: issues.errors.slice(0, 20), warnings: issues.warnings.slice(0, 20), truncated};
    };
    const {errors, warnings, truncated: validationTruncated} = validation();
    const processing = "#processing_dialog_status_message";
    const activeLongRun = '.qp-lr.qp-status-inprocess, qp-longrun-indicator [id$="_progress"]';
    const processingVisible = docs.some(page => all(page, activeLongRun + ", " + processing).length > 0);
    const processingActive = docs.some(page => all(page, activeLongRun + ", " + processing + ":not(" +
        ".processing-dialog__processing-message--completed, .processing-dialog__processing-message--error)").length > 0);
    const screenKind = saveButtons.length || keyFields.length && (newRecord || Object.keys(record).length) ? "form" :
        gridOwners.length ? "grid" : fields.length ? "form" : "unknown";
    const common = {state, screen_id: topScreen, screen_view_ref: screenView, context, record, busy, modern,
        ...(inspectOperation && state === "ready" ? {operation: inspectOperation(options.base)} : {}),
        ...(Object.keys(linkMapping).length ? {record_link_mapping: linkMapping} : {}), dialog: dialogLabel || null,
        foreground: textInput.foreground(),
        ...(processingVisible ? {processing_visible: true} : {}),
        ...(processingVisible ? {processing_active: processingActive} : {}),
        screen_kind: screenKind,
        dialog_id: dialogID || null, dialog_detail: dialogDetail, key_fields: keyFields, new_record: Boolean(newRecord), errors,
        field_count: fields.length, blank_form: blankForm, blank_key_editors: blankKeyEditors, blank_candidate: blankCandidate,
        dialog_ref: modal ? renderId(modal) : null,
        ...(modal ? {dialog_kind: "rendered"} : {}),
        ...(errors.length || warnings.length ? {validation_coverage: "rendered_scope"} : {}),
        ...(validationTruncated ? {validation_truncated: true} : {}),
        ...(warnings.length ? {warnings} : {}),
        dirty: dirtyNow || pending ? true : openGridEditor ? null :
            appDirty === false || cleanMarkers.length > 0 ? false : null,
        save_status: saveStatus || null, save_enabled: saveButtons.some(item => item.enabled),
        ...(options.want === "snapshot" ? {grid_state: gridState()} : {})};
    if (options.want === "screen_state") return common;
    if (options.want === "snapshot") {
        if (!modern) return {...common, fields: [], grids: [], actions: [], screen_kind: "unknown", truncated: false};
        const kind = options.target?.kind;
        const items = (group, values, limit) => !kind ? values.slice(0, limit) : kind === group ? values : [];
        const fallbackFields = options.visible_editor ? visibleEditors(options.visible_editor) : [];
        const shownFields = fallbackFields.length ? [...fallbackFields,
            ...fields.filter(field => !fallbackFields.some(fallback => fallback.editor === field.editor))] : fields;
        const result = {...common, section: section ? label(section) || section.id : null,
            overlays: overlays(), ...(kind === "actions" || kind === "tabs" ? {layout: layoutEvidence()} : {}),
            screen_kind: screenKind,
            fields: items("fields", shownFields, 100)
                .map(({host, identity, editor, lookup, value, selectedKey, valueTruncated}) =>
                ({...identity, value, editable: Boolean(editor && !disabled(editor)), lookup: Boolean(lookup),
                    ...(selectedKey != null ? {selected_key: selectedKey} : {}),
                    ...(valueTruncated ? {value_truncated: true} : {}),
                    section_owner: sectionOwner(host), section_caption: sectionCaption(host),
                    section_path: sectionPath(host),
                    editor_kind: editorKind(host, editor, lookup),
                    max_length: editor?.maxLength > 0 ? editor.maxLength : null,
                    required: Boolean(editor?.required || editor?.getAttribute("aria-required") === "true")})),
            grids: items("grids", gridOwners, 24).map(el => ({...gridIdentity(el), section_owner: sectionOwner(el),
                section_caption: sectionCaption(el)})),
            actions: items("actions", [...buttons.filter(item => item.name || item.label), ...menuActions()], 60)
                .map(({el, name, label: caption, enabled, scope: sectionName, menu}) => ({name, label: caption, enabled,
                    scope: sectionName, ...(menu ? {menu} : {}), ...(kind ? {container: trim(actionOwner(el) || modal?.id),
                        container_aliases: actionContainers(el),
                        ...(actionGrid(el) ? {grid: gridIdentity(actionGrid(el)).name} : {})} : {})})),
            truncated: fields.length > 100 || gridOwners.length > 24 || buttons.length > 60,
        };
        const gridEditors = docs.flatMap(page => all(page, "qp-grid qp-inline-field, [data-grid-editor]"))
            .filter(editor => editor.closest(gridSelector)).slice(0, 8).map(editor => ({
            grid: gridIdentity(editor.closest(gridSelector)).name,
            focused: editor.contains(editor.ownerDocument.activeElement),
        }));
        if (gridEditors.length) result.grid_editors = gridEditors;
        if (kind === "tabs") result.tabs = tabBars().flatMap(bar => tabOptions(bar).entries.map(tabDescription));
        return kind ? compactSnapshot(result, options.target) : result;
    }
    if (!modern && options.want !== "screen_link") return common;
    if (options.screen && topScreen !== options.screen) return {...common, state: "screen_changed"};
    if (options.expectedContext) {
        for (const [name, value] of Object.entries(options.expectedContext)) {
            if (context[name] !== value) return {...common, state: "record_context_changed"};
        }
    }
    const knownRecord = keyFields.length && keyFields.every(key => record[key]) ? record : null;
    if (Object.hasOwn(options, "expectedKey") && (Boolean(knownRecord) !== Boolean(options.expectedKey) ||
        options.expectedKey && (Object.keys(options.expectedKey).length !== Object.keys(knownRecord).length ||
            Object.entries(options.expectedKey).some(([key, value]) => record[key] !== value)))) {
        return {...common, state: "record_context_changed"};
    }
    if (options.want === "dismiss_popup") {
        if (options.dismiss_dialog && common.dialog_ref === options.popup_ref) {
            const button = modalCancel();
            return {...common, popup: true, ...(button ? hitTest(button, false, true) : {point: null})};
        }
        if (options.dismiss_dialog && !modalStack.some(item => renderId(item) === options.popup_ref)) {
            return {...common, popup: false};
        }
        if (common.dialog_ref !== options.dialog_ref) return {...common, state: "record_context_changed"};
        const panes = transientPopups();
        const target = panes.find(({popup}) => renderId(popup) === options.popup_ref);
        if (!target || !target.owner) return {...common, popup: Boolean(target)};
        const {popup, owner} = target;
        const focused = ownsFocus(popup, true) || ownsFocus(owner, true);
        const opener = owner.querySelector(".buttonsCont") || owner;
        return {...common, popup: true, escape: focused && Boolean(point(popup, false)),
            ...locate(opener)};
    }
    if (options.want === "screen_tab") {
        const status = {...common, layout: layoutEvidence(),
            foreground: document.visibilityState === "visible" && document.hasFocus()};
        if (modal || state !== "ready") return status;
        const groups = tabBars().filter(bar => !options.container || eq(barName(bar), options.container)).map(tabOptions);
        const entries = groups.flatMap(group => group.entries);
        const candidates = matchesByName(entries.map(entry => ({...tabDescription(entry), entry})), options.name);
        const descriptions = candidates.slice(0, 8).map(({entry}) => tabDescription(entry));
        if (candidates.length > 1) return {...status, candidates: descriptions, ambiguous: true};
        const choice = candidates[0]?.entry;
        if (choice?.active) return {...status, selected: true, screen_tab: tabDescription(choice)};
        for (const el of choice?.targets || []) {
            const hit = locate(el);
            if (hit.point) return {...status, ...hit, screen_tab: tabDescription(choice)};
            if (hit.obstruction) status.obstruction = hit.obstruction;
        }
        const group = choice ? groups.find(group => group.entries.includes(choice)) : choose(groups);
        const opener = group && !group.openerIsOpen && !disabled(group.opener) ? point(group.opener) : null;
        return {...status, overflow_point: opener, menu_open: Boolean(group?.menuOpen), candidates: descriptions};
    }
    if (options.want === "command") {
        const fallback = options.scope === "visible";
        const inDialog = options.scope === "dialog" || (fallback && Boolean(modal));
        if (state !== "ready" || Boolean(modal) !== inDialog) return common;
        if ((options.expectedDialog ?? null) !== common.dialog || (options.expectedDialogId ?? null) !== common.dialog_id ||
                (options.expectedDialogRef ?? null) !== common.dialog_ref) {
            return {...common, state: "record_context_changed"};
        }
        const roleSelectors = {
            button: "button, qp-button, [role=button], [data-cmd]",
            link: "a[href], [role=link], .qp-selector-link-text",
            tab: '[role=tab], .qp-tabbar-tab', menuitem: menuRow,
            checkbox: "input[type=checkbox], [role=checkbox]",
        };
        const everyRole = Object.values(roleSelectors).join(", ");
        const inContainer = el => {
            if (matchesSection(el, options.container)) return true;
            for (let node = el; node; node = node.parentElement) {
                if ([node.id, node.getAttribute?.("wg-container"), node.getAttribute?.("data-container")]
                    .some(value => value && eq(value, options.container))) return true;
            }
            return false;
        };
        const rowGrid = options.row_target ? choose(gridOwners.filter(grid =>
            identityMatch(gridIdentity(grid), options.row_target.grid_ref))) : null;
        if (options.row_target && !rowGrid) return {...common, row_proof: {state: "grid_unresolved"}};
        const inActionContainer = el => !options.container || actionContainers(el).some(value => eq(value, options.container));
        const inScope = el => fallback ? (inActionContainer(el) || inContainer(el)) :
            inDialog || (Boolean(actionGrid(el)) === (options.scope === "grid") && inActionContainer(el));
        const inTarget = el => (!rowGrid || actionGrid(el) === rowGrid) && inScope(el);
        const matches = el => [el.getAttribute("data-cmd"), el.getAttribute("data-action"), el.getAttribute("itemid"), el.getAttribute("caption"),
            label(el), inDialog || (fallback && options.role) ? el.id : "", el.innerText]
            .some(value => value && eq(value, options.command));
        const actionScope = el => inDialog ? "dialog" : actionGrid(el) ? "grid" :
            el.closest(toolbarSelector) && commandOwner(el).matches("[data-cmd], [data-action], [itemid]") ?
                "form" : "other";
        const exactCommands = items => items.filter(matches).filter(
            (el, _, entries) => !entries.some(other => other !== el && other.contains(el)));
        const controls = fallback ? all(scope, roleSelectors[options.role] || everyRole) :
            inDialog ? dialogButtons : buttons.filter(item => item.scope === options.scope).map(item => item.el);
        const pool = controls.filter(el => !el.closest(toolbarPopup) && !toolbarMeasurement(el) && inTarget(el));
        const eligible = exactCommands(pool.filter(el => !disabled(el)));
        // A unique scoped command can be scrolled into view. Verify the hit after scrolling.
        const direct = fallback || eligible.length === 1 ? eligible : eligible.filter(el => point(el, false));
        const menus = openToolbarMenus().filter(({owner}) => inTarget(owner));
        const menuRefs = menus.map(({owner, popup}) => ({opener_ref: renderId(owner), popup_ref: renderId(popup)}));
        const menuOwners = new Map();
        if (!fallback || !options.role || options.role === "menuitem") {
            for (const {popup, owner} of menus) {
                for (const el of menuCommands(popup)) menuOwners.set(el, owner);
            }
        }
        const candidates = [...direct, ...exactCommands([...menuOwners.keys()])];
        if (candidates.length) {
            const choice = choose(candidates);
            const owner = menuOwners.get(choice);
            const caption = choice?.matches(customMenuRow) && choice.querySelector(":scope > .qp-menu-text");
            let identity = null;
            if (choice) {
                const grid = actionGrid(owner || choice);
                const resolvedScope = grid ? "grid" : owner ? (inDialog ? "dialog" : "form") : actionScope(choice);
                identity = actionIdentity(choice, resolvedScope);
                if (owner) identity.menu_owner = owner.id || owner.getAttribute("aria-controls");
            }
            return {...common, ...locate(choice, {}, visible(caption) ? caption : choice), action: identity,
                dialog_result: inDialog ? dialogResult(choice) : "", menu_ready: Boolean(menus.length),
                ...(inDialog && processingClose(choice) ? {processing_close: true} : {}),
                ...(rowGrid && identity ? {row_proof: gridRowProof(rowGrid, options.row_target)} : {}), menu_refs: menuRefs,
                candidates: candidates.slice(0, 8).map(command)};
        }
        const unavailable = [...exactCommands(pool), ...exactCommands([...menuOwners.keys()])].filter(disabled);
        if (unavailable.length) {
            return {...common, availability: "disabled", menu_refs: menuRefs, candidates: unavailable.slice(0, 8).map(command)};
        }
        if (fallback) {
            const near = [...pool, ...menuOwners.keys()].filter(el => [label(el), el.innerText].some(
                value => value && trim(value, 200).toLowerCase().includes(trim(options.command).toLowerCase())));
            return {...common, ambiguous: false, menu_refs: menuRefs,
                candidates: near.slice(0, 8).map(el => trim(label(el) || el.innerText, 80))};
        }
        if (inDialog || menus.length) return {...common, menu_ready: Boolean(menus.length), menu_refs: menuRefs};
        const opener = choose(all(scope, ".qp-tool-bar-opener[id], .qp-tool-bar-opener[aria-controls]").filter(inTarget));
        return {...common, opener: disabled(opener) ? null : point(opener), opener_ref: opener && renderId(opener)};
    }
    if (options.want === "visible") {
        const hasContainer = (el) => [el.id, el.getAttribute("wg-container"), el.getAttribute("data-container")]
            .some(value => value && eq(value, options.container)) ||
            el.matches('qp-tab,[role="tabpanel"]') && matchesSection(el, options.container);
        const areas = options.container ? all(scope, '[id], [wg-container], [data-container], qp-tab, [role="tabpanel"]')
            .filter(hasContainer) : [scope];
        const outer = areas.filter(el => !areas.some(other => other !== el && other.contains(el)));
        if (!outer.length) return {...common, found: false};
        const selector = 'button, qp-button, a[href], .qp-selector-link-text, [role=button], [role=menuitem], [role=tab], [role=link], [data-cmd], ' +
            'input:not([type=hidden]):not([type=password]), select, textarea, [contenteditable=true]';
        const menus = openToolbarMenus().filter(({owner}) => outer.some(area => area.contains(owner)));
        const menuOwners = new Map(menus.flatMap(({popup, owner}) => menuCommands(popup).map(el => [el, owner])));
        const caption = el => (el.matches(editorSelector) ? label(el.closest("qp-field, [data-field]")) : "") ||
            (el.closest(".filter-dialog .sorts-and-filters .editors .drop-down__editor") ? "Filter condition" : "") ||
            label(el) || el.innerText;
        const ordinary = outer.flatMap(area => all(area, selector))
            .filter(el => !el.closest(toolbarPopup) && !toolbarMeasurement(el));
        const controls = [...menuOwners.keys(), ...ordinary].filter((el, _, items) => !items.some(
            other => other !== el && other.contains(el) && other.matches("button, qp-button, a[href], [role=button]")))
            .filter(el => safe(el) && trim(caption(el) || el.getAttribute("data-cmd") || el.id || el.name));
        const parts = [];
        let length = 0;
        const textAreas = [...outer, ...menus.map(({popup}) => popup)
            .filter(popup => !outer.some(area => area.contains(popup)))];
        for (const area of textAreas) {
            const walker = doc.createTreeWalker(area.body || area, 4);
            for (let node = walker.nextNode(); node && length < 2200; node = walker.nextNode()) {
                if (!node.textContent.trim() || !visible(node.parentElement) || !safe(node.parentElement) ||
                    node.parentElement.closest("script, style, template") || toolbarMeasurement(node.parentElement)) continue;
                const part = redact(node.textContent).trim();
                parts.push(part);
                length += part.length + 1;
            }
        }
        return {...common, found: true, overlays: overlays(), text: trim(redact(parts.join("\n")), 2000),
            truncated: controls.length > 50 || length > 2000,
            controls: controls.slice(0, 50).map(el => ({kind: (menuOwners.has(el) ? "menuitem" : el.getAttribute("role")) ||
                (el.matches(".qp-selector-link-text") ? "link" : el.localName),
                label: trim(redact(caption(el)), 120),
                name: trim(redact(menuOwners.has(el) ? command(el) : el.getAttribute("data-cmd") || el.id || el.name), 80),
                container: menuOwners.has(el) ? trim(actionOwner(menuOwners.get(el))) : container(el),
                ...(el.matches(textboxSelector) ? {editor_role: "textbox"} : {}),
                enabled: !disabled(el),
                ...(el.matches("input, select, textarea, [contenteditable=true]") ?
                    {value: trim(redact(el.type === "checkbox" ? String(el.checked) : el.value ?? el.innerText), 120)} : {})}))};
    }
    if (pending) return common;
    if (options.want === "field") {
        const candidates = options.visible_editor ? visibleEditors(options.ref) :
            fields.filter(item => identityMatch(item.identity, options.ref));
        const item = choose(candidates);
        if (!item) return {...common, candidates: candidates.slice(0, 8).map(x => x.identity)};
        const el = options.lookup ? item.lookup : item.editor;
        const detail = {identity: item.identity, value: item.value, selected_key: item.selectedKey,
            editor: el?.type || el?.tagName,
            ...(item.valueTruncated ? {value_truncated: true} : {}),
            masked_date: el?.type === "text" && Boolean(el.closest("qp-datetime-edit, qp-datetime-edit-utc, .qp-datetime__editor")),
            editor_kind: editorKind(item.host, item.editor, item.lookup)};
        if (!options.lookup && el?.type === "checkbox" && !disabled(el)) {
            const checkbox = locate(el, detail);
            if (checkbox.point) return {...common, ...checkbox};
            const label = choose([...(el.labels || [])].filter(node => item.host.contains(node) && !disabled(node)));
            if (label) return {...common, ...locate(label, detail)};
        }
        return {...common, ...(options.lookup ? locate(el, detail) : textTarget(el, detail))};
    }
    if (options.want === "field_choice") {
        const field = choose(options.visible_editor ? visibleEditors(options.ref) :
            fields.filter(item => identityMatch(item.identity, options.ref)));
        if (!field) return common;
        return {...common, ...choiceState(choicePicker(field.host), options.value)};
    }
    if (options.want === "save") {
        if (options.requiresDraft && !newRecord) return {...common, state: "record_context_changed"};
        const choice = choose(saveButtons);
        return {...common, ...locate(choice?.el, {action: actionIdentity(choice?.el, "form"),
            candidates: saveButtons.slice(0, 8).map(x => x.name)})};
    }
    if (options.want === "insert") {
        const inserts = buttons.filter(item => (item.scope === "form" || options.allowGrid && item.scope === "grid") &&
            item.enabled && ["insert", "addnew", "newrecord", "new"].includes(item.name.toLowerCase()));
        const form = inserts.filter(item => item.scope === "form");
        const allowed = form.length ? form : inserts;
        const choice = choose(allowed);
        return {...common, ...locate(choice?.el, {action: actionIdentity(choice?.el, choice?.scope),
            candidates: allowed.map(item => item.name)})};
    }
    if (options.want === "screen_link") {
        const links = all(document, "a[href]").filter(el => {
            try {
                const url = new URL(el.href);
                return inside(url) && [...url.searchParams].some(([name, value]) =>
                    eq(name, "ScreenID") && eq(value, options.destination));
            } catch {
                return false;
            }
        });
        return {...common, ...locate(links.find(onScreen))};
    }
    if (options.want.startsWith("grid_")) {
        if (options.expectedGridDialog !== common.dialog_ref) {
            return {...common, state: modal ? "manual_dialog" : "record_context_changed"};
        }
        const choices = findGrid();
        const grid = choose(choices);
        if (!grid) return {...common, candidates: choices.slice(0, 8).map(gridIdentity)};
        if (options.want === "grid_row_target") {
            return {...common, row_proof: gridRowProof(grid, options.row_target)};
        }
        const quick = choose(all(grid, 'qp-filter-box input, [data-grid-filter] input, input[data-grid-filter]'));
        const quick_filter = quick?.value ?? null;
        if (options.want === "grid_quick") return {...common, quick_filter, ...textTarget(quick)};
        const pager = choose(all(grid, ".grid-pager .pager-bars-cont, [data-grid-pager]")
            .filter(el => el.closest(gridSelector) === grid));
        const number = choose(all(pager || grid, "qp-numeric-pager").filter(el => el.closest(gridSelector) === grid));
        const pageButton = (technical, caption) => {
            const buttons = pager || number ? all(pager || grid, '[data-cmd], [data-action], [itemid], button')
                .filter(el => el.closest(gridSelector) === grid &&
                    [el.getAttribute("data-cmd"), el.getAttribute("data-action"), el.getAttribute("itemid"), el.id, label(el)]
                        .some(name => eq(name, technical) || eq(name, caption))) : [];
            return choose(buttons.filter(el => !buttons.some(other => other !== el && other.contains(el))));
        };
        const next = pageButton("nextPage", "Next Page");
        const firstPage = pageButton("firstPage", "First Page");
        if (options.want === "grid_next_page" || options.want === "grid_first_page") {
            const button = options.want === "grid_next_page" ? next : firstPage;
            return {...common, ...(button ? {pager_ref: renderId(button)} : {}), ...locate(button)};
        }
        if (options.want === "grid_header") {
            const cols = header(grid);
            const col = choose(cols.filter(item => eq(item.name, options.column) || eq(item.caption, options.column)));
            const trigger = col?.el.querySelector('[fs-icon], [data-column-filter], .control-ArrowDown');
            return {...common, column_name: col?.name, trigger: Boolean(visible(trigger)), filter_dialog_id: grid.id && grid.id + "_fd",
                ...locate(visible(trigger) ? trigger : col?.el)};
        }
        const scroller = gridViewport(grid);
        if (options.want === "grid_scroll") {
            if (!scroller || renderId(scroller) !== options.scroll_ref || scroller.scrollTop !== options.scroll_start) {
                return {...common, moved: false};
            }
            const current = scroller.scrollTop;
            const maximum = scroller.scrollHeight - scroller.clientHeight;
            const nextTop = options.to_start ? 0 :
                Math.min(maximum, current + Math.max(30, Math.round(scroller.clientHeight * 0.6)));
            if (Math.abs(current - nextTop) <= 2) return {...common, moved: false};
            scroller.scrollTo({top: nextTop,
                behavior: "instant"});
            return {...common, moved: scroller.scrollTop !== current};
        }
        const {cols, rows, total, renderedCount, moreRendered} = gridData(grid);
        const pageValue = (number || pager)?.querySelector("input")?.value;
        const page = /^\d+$/.test(pageValue ?? "") ? Number(pageValue) : null;
        const result = {...common, identity: gridIdentity(grid), columns: cols.slice(0, 40).map(({name, caption, filtered, filterValue, sort}) =>
            ({name, caption, filtered, filter_value: filterValue, ...(sort ? {sort} : {})})), total, quick_filter,
            virtual: Boolean(scroller && rows.some(item => item.index !== null)),
            paged: Boolean(pager || number), page, next_page: next ? !disabled(next) : null,
            first_page: page != null ? page === 1 : firstPage ? !busy && disabled(firstPage) : null,
            empty: Boolean(all(grid, "qp-empty-message, [data-empty-grid]").length)};
        if (options.want === "grid_read") {
            const rowLimit = Math.min(200, options.limit);
            const output = [];
            const windowSignature = [];
            let size = 0;
            let dataRows = 0;
            let responseLimited = false;
            for (const [position, observed] of rows.entries()) {
                if (!observed.summary && dataRows >= rowLimit) break;
                const {index, rendered_key} = observed;
                const values = options.columns?.length
                    ? Object.fromEntries(options.columns.filter(name => Object.hasOwn(observed.values, name))
                        .map(name => [name, observed.values[name]]))
                    : observed.values;
                const hash = rowValueHash(observed);
                const item = {values, index: index ?? (result.virtual ? null : position), rendered_key,
                    ...(observed.summary ? {row_kind: "summary"} : {}),
                    row_id: rowRefId(observed)};
                size += JSON.stringify(item).length;
                if (size > 35000) {
                    responseLimited = true;
                    break;
                }
                output.push(item);
                if (!observed.summary) dataRows++;
                windowSignature.push([item.index, rendered_key, hash]);
            }
            // Column totals from the grid footer, aligned with the header cells by position.
            const headerCells = cols[0]?.el.parentElement ? Array.from(cols[0].el.parentElement.children) : [];
            const totals = {};
            for (const footer of all(grid, ".grid-header.is-footer tr").filter(row => owningGrid(row) === grid)) {
                if (footer.children.length !== headerCells.length) continue;
                for (const col of cols.slice(0, 40)) {
                    const text = trim(footer.children[headerCells.indexOf(col.el)]?.innerText, 384);
                    if (text && (!options.columns?.length || options.columns.includes(col.name))) totals[col.name] = text;
                }
            }
            const rect = scroller?.getBoundingClientRect();
            return {...result, rows: output, rendered_count: renderedCount, window_signature: windowSignature,
                ...(Object.keys(totals).length ? {totals} : {}),
                response_limited: responseLimited,
                remaining_rendered: moreRendered || rows.length > output.length,
                scroll: scroller && rect?.height ? {ref: renderId(scroller), start: scroller.scrollTop,
                    end: scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 2} : null};
        }
        const rowsWithKey = rows.filter((item, position) => !item.summary && (options.reconcileRow && options.rowRenderedKey
            ? item.rendered_key === options.rowRenderedKey
            : options.rowId && rows.some(entry => entry.modelId) ? item.modelId === options.rowId
            : options.rowIndex !== undefined && options.rowIndex !== null
            ? (item.index ?? position) === options.rowIndex && (options.rowRenderId ?
                options.rowRenderId === renderId(item.row) && options.rowRenderedKey === item.rendered_key :
                options.rowId === rowRefId(item))
            : Object.entries(options.key).every(([name, value]) => item.values[name] === value)));
        const row = choose(rowsWithKey)?.row;
        if (options.want === "grid_cell") {
            const technical = cols.filter(item => eq(item.name, options.column));
            const col = choose(technical.length ? technical : cols.filter(item => eq(item.caption, options.column)));
            const match = rowsWithKey.length === 1 ? rowsWithKey[0] : null;
            const entry = col && match?.columns.get(col.name);
            const cell = entry?.el;
            const answer = {...common, matches: rowsWithKey.length, column: col?.name,
                section_path: sectionPath(grid),
                value: entry ? match.values[col.name] : null, row_values: match?.values ?? null,
                row_render_id: row ? renderId(row) : null, row_id: match ? rowRefId(match) : null,
                row_identity: match?.modelId ? "model" : "rendered",
                rendered_key: match?.rendered_key ?? null,
                row_index: match ? (match.index ?? rows.indexOf(match)) : null};
            if (match?.rendered_key) {
                answer.unique_rendered_key = rows.filter(item => item.rendered_key === match.rendered_key).length === 1;
            }
            // The grid's open inline editor, wherever it is. Ending an edit depends on its kind: a multi-line
            // editor keeps Enter and Ctrl+Enter for itself.
            const activeInline = choose(all(grid, "qp-inline-field").filter(el => owningGrid(el) === grid));
            if (activeInline) {
                const activeCell = activeInline.closest('td, [role="gridcell"]');
                const position = activeCell ? [...activeCell.parentElement.children].filter(child =>
                    child.matches('td:not(.row-selector), [role="gridcell"]:not(.row-selector)')).indexOf(activeCell) : -1;
                answer.active_editor = {column: trim(activeCell?.getAttribute("data-column") || cols[position]?.name) || null,
                    multiline: Boolean(activeInline.querySelector('textarea, [contenteditable="true"]')),
                    focused: ownsFocus(activeInline, true) && textInput.foreground()};
            }
            const readOnly = disabled(cell) || cell?.classList.contains("read-only");
            const link = cell?.querySelector('a[href], [role="link"], [data-record-link]');
            const description = cell?.querySelector(".qp-selector-link-desc");
            const selectedKey = cell?.getAttribute("data-selected-key") ?? (description?.textContent?.trim()
                ? description.parentElement.firstElementChild?.textContent?.trim() : null);
            if (selectedKey) answer.selected_key = selectedKey;
            if (entry?.check) {
                const {control, value} = entry.check;
                const read_only = readOnly || disabled(control);
                return {...answer, editor: "check-box", read_only,
                    cell_point: !options.observe_only && !read_only && !link && typeof value === "boolean" && safe(control)
                        ? point(control) : null};
            }
            if (!cell || readOnly || link) return answer;
            const inline = choose(all(cell, "qp-inline-field"));
            const picker = !options.editor_role && choicePicker(inline || cell);
            if (picker && !disabled(picker)) {
                return {...answer, editor: "qp-drop-down", grid_editor_open: Boolean(inline),
                    edit_point: point(picker), ...choiceState(picker, options.choice_value)};
            }
            const editor = choose(all(cell, options.editor_role === "textbox" ? textboxSelector :
                'qp-inline-field input:not([type=hidden]), input[data-grid-editor], textarea').filter(safe));
            answer.grid_editor_open = Boolean(inline || editor);
            answer.standard_grid_editor = Boolean(inline && grid.matches("qp-grid"));
            if (editor && !disabled(editor)) {
                const components = ["qp-number-editor", "qp-mask-editor", "qp-datetime-edit", "qp-datetime-edit-utc",
                    "qp-time-span", "qp-selector", "qp-drop-down"];
                // Composed editors can expose their type on the inline field and the input instead of a component tag.
                const component = editor.closest(components.join(","))?.localName ||
                    components.find(name => inline?.classList.contains(name + "-inline"));
                const numeric = inline && editor.matches("input.qp-float, input.qp-integer");
                const kind = component || (editor.closest(".time-span__editor") ? "qp-time-span" :
                    editor.closest(".qp-datetime__editor") ? "qp-datetime-edit" : numeric ? "qp-number-editor" :
                    editor.isContentEditable || editor.tagName === "TEXTAREA" ? "textarea" : editor.type);
                const text = textTarget(editor);
                return {...answer, ...text, editor: kind, edit_point: text.point, editor_value: editor.value,
                    masked_date: editor.type === "text" && ["qp-datetime-edit", "qp-datetime-edit-utc"].includes(kind)};
            }
            if (!options.observe_only) {
                const hit = hitTest(cell);
                answer.cell_point = hit.point;
                if (hit.obstruction) answer.obstruction = hit.obstruction;
            }
            return answer;
        }
        const cellLinks = row ? all(row, 'a, [data-record-link], [role="link"]').filter(el =>
            !el.href || /^(#|javascript:void\b)/i.test(el.getAttribute("href")) ||
            (el.protocol === root.protocol && inside(new URL(el.href)))) : [];
        const matchingLinks = cellLinks.filter(el => Object.values(options.key).includes(trim(el.innerText, 384)));
        const link = choose(matchingLinks.length ? matchingLinks : cellLinks);
        const linkedCell = link?.closest('td:not(.row-selector), [role="gridcell"]');
        const position = linkedCell ? [...row.querySelectorAll(':scope > td:not(.row-selector), :scope > [role="gridcell"]:not(.row-selector)')]
            .indexOf(linkedCell) : -1;
        const linkedColumn = position >= 0 ? linkedCell.getAttribute("data-column") || cols[position]?.name : null;
        const linkKey = linkedColumn && Object.hasOwn(options.key, linkedColumn) &&
            trim(link.innerText, 384) === options.key[linkedColumn] ? {column: linkedColumn, value: options.key[linkedColumn]} : null;
        let destination;
        if (typeof link?.href === "string" && link.href && !/^(?:#|javascript:)/i.test(link.getAttribute("href") || "")) {
            const url = new URL(link.href);
            const parameters = [...url.searchParams];
            const screen = choose(parameters.filter(([name]) => eq(name, "ScreenID")))?.[1];
            if (parameters.length <= 48 && inside(url) && /^[a-z]{2}\d{4}[a-z0-9]{2}$/i.test(screen || "")) {
                const route_keys = parameters.filter(([name, value]) => !eq(name, "ScreenID") &&
                    /^[a-z][a-z0-9_.]{0,80}$/i.test(name) && value.trimEnd() && value.length <= 384 &&
                    parameters.filter(([other]) => eq(other.replaceAll("__", "."), name.replaceAll("__", "."))).length === 1
                ).slice(0, 24).map(([name, value]) => [name, value.trimEnd()]);
                const mapping = Object.create(null);
                for (const [column, value] of Object.entries(options.key)) {
                    if (Object.values(options.key).filter(item => item === value).length !== 1) continue;
                    const match = choose(route_keys.filter(([, candidate]) => candidate === value));
                    if (match) mapping[column] = match[0];
                }
                destination = {screen_id: screen.toUpperCase(), mapping, route_keys};
            }
        }
        return {...result, matches: rowsWithKey.length, link_count: cellLinks.length, link_key: linkKey,
            ...(link ? {link_ref: renderId(link)} : {}),
            ...(destination ? {destination} : {}), ...locate(link)};
    }
    if (options.want === "lookup" && modal) {
        const grids = gridsWithin(modal);
        const rows = grids.flatMap(grid => gridData(grid).rows).filter(item => !item.summary).map(item => {
            const values = Object.entries(item.values).slice(0, 4);
            const caption = trim(values[0]?.[1], 384);
            return {row: item.row, choice: {key: item.rendered_key || caption, caption,
                key_source: item.rendered_key ? "rendered_key" : "first_column", values: Object.fromEntries(values)}};
        });
        const optionsShown = all(modal, '[role="option"], [data-lookup-key]').map(el => {
            const explicit = el.getAttribute("data-lookup-key");
            const caption = label(el) || trim(el.innerText);
            return {el, choice: {key: explicit || caption, caption, key_source: explicit ? "explicit_key" : "caption"}};
        });
        const choices = [...rows, ...optionsShown].map(item => item.choice).filter(choice => choice.key);
        const search = choose(all(modal, 'qp-filter-box input, input[data-lookup-search]'));
        const empty = all(modal, "qp-empty-message, [data-empty-grid], [data-empty-lookup]").length > 0;
        const result = {...common, lookup_present: Boolean(grids.length || optionsShown.length || search || empty),
            rows_state: busy ? "loading" : choices.length ? "rendered" : empty ? "empty" : "loading",
            search_value: search?.value ?? null, keys: choices.slice(0, 50).map(choice => choice.key),
            ...(options.key ? {} : {choices: choices.slice(0, 50), choices_truncated: choices.length > 50})};
        if (!options.key) return result;
        const rowTargets = rows.filter(({choice}) => choice.caption === options.key || choice.key === options.key)
            .map(({row, choice}) => {
            const cells = all(row, ':scope > td:not(.row-selector), :scope > [role="gridcell"]:not(.row-selector)');
            return {el: cells.find(cell => trim(cell.innerText, 384) === options.key) || cells[0] || row, choice};
        });
        const optionChoices = optionsShown.filter(({choice}) => choice.key === options.key || choice.caption === options.key);
        const matches = [...optionChoices, ...rowTargets]
            .filter(({el}, _, items) => !items.some(other => other.el !== el && other.el.contains(el)));
        const selected = choose(matches);
        const searchTarget = !matches.length && !busy ? textTarget(search) : {};
        return {...result, matches: matches.length,
            search_point: searchTarget.point, search_target: searchTarget,
            ...(selected ? {choice: selected.choice} : {}), ...locate(selected?.el, {double: !optionChoices.length})};
    }
    if (options.want.startsWith("filter_") && modal?.matches(".filter-dialog, [data-grid-filter-dialog]")) {
        const parent = modalStack.at(-2);
        const parentRef = parent ? renderId(parent) : null;
        if (parentRef !== options.filterParent || (options.filterDialog && common.dialog_ref !== options.filterDialog) ||
                (options.filterID && modal.id !== options.filterID)) return common;
        const filter_scope = common.dialog_ref;
        const cond = 'qp-drop-down, select, [role="combobox"]';
        const condition = modal.querySelector(".sorts-and-filters .editors " + cond.split(", ").join(", .sorts-and-filters .editors ") +
            ", [data-filter-condition]");
        if (options.want === "filter_condition") {
            const buttons = all(modal, ".conditions [data-cmd]").filter(el =>
                eq(el.getAttribute("data-cmd") || el.value, options.token));
            const button = choose(buttons);
            if (button) return {...common, filter_scope, control_ref: renderId(button), direct: true,
                selected: button.classList.contains("selected"), anchors: 1, ...locate(button)};
            return {...common, filter_scope, ...choiceState(condition && choicePicker(condition), options.token, options.labels)};
        }
        if (options.want === "filter_value") {
            const picker = choose(all(modal, ".default-control select, .default-control .drop-down__editor"));
            if (picker) return {...common, filter_scope, choice: true, ...choiceState(picker, options.filterValue)};
            const inputs = all(modal, ".default-control input:not([type=hidden]), input[data-filter-value]");
            const editor = choose(inputs);
            const reveal = !inputs.length && choose(all(modal, ".default-control .qp-selector-link-wrapper"));
            return {...common, filter_scope, reveal: reveal ? point(reveal) : null,
                ...textTarget(editor, {value: editor?.value})};
        }
        const cancel = options.want === "filter_cancel";
        const buttons = all(modal, "qp-button, button, [data-cmd]").filter(el =>
            (cancel ? /(?:^|_)cancel$/i : /(?:^|_)ok$/i).test(el.id) ||
            (cancel ? ["cancel"] : ["ok", "apply"]).some(value => eq(command(el), value) || eq(label(el), value)));
        const outer = buttons.filter(el => !buttons.some(other => other !== el && other.contains(el)));
        const button = choose(outer);
        return {...common, filter_scope, ...(!cancel || disabled(button) ? locate(button) : hitTest(button, true, true))};
    }
    return common;
})
