// Runs in the page's main world, where the Modern UI application objects live. The adapter itself runs in an
// isolated world and cannot see them. This reader returns, for each same-origin screen document, the screen
// application's unsaved-changes flag (`screenIsDirty()`) and, on request, an opaque hash of each grid row's own
// identity (`qp-grid` view model `rows[i].id`, the identity the grid uses to match rendered rows). Row ids stay the
// same while a row is edited, saved and reloaded, and differ between rows on different pages. No values leave the page.
// On request it also lists the toolbar commands that are reachable only through a toolbar menu.
((origin, options) => {
    if (location.origin !== origin) return null;
    const docs = [document];
    for (let i = 0; i < docs.length && docs.length < 8; i++) {
        for (const frame of docs[i].querySelectorAll("iframe, frame")) {
            try {
                const page = frame.contentDocument;
                if (page && page.location.origin === origin) docs.push(page);
            } catch {
                // Cross-origin frames are outside the adapter's scope.
            }
            if (docs.length >= 8) break;
        }
    }
    // A 53-bit string hash (cyrb53). The row id itself can contain record keys; only its hash is returned.
    const hash = text => {
        let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
        for (let i = 0; i < text.length; i++) {
            const ch = text.charCodeAt(i);
            h1 = Math.imul(h1 ^ ch, 2654435761);
            h2 = Math.imul(h2 ^ ch, 1597334677);
        }
        h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
        h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
        return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36);
    };
    const screens = [], grids = [], toolbars = [];
    for (const page of docs) {
        const url = String(page.URL).slice(0, 2048);
        try {
            const app = page.querySelector("[aurelia-app]")?.aurelia?.root?.viewModel;
            if (typeof app?.screenIsDirty === "function") {
                const dirty = app.screenIsDirty();
                if (typeof dirty === "boolean") screens.push({url, dirty});
            }
        } catch {
            // A screen that is loading or closing has no settled state.
        }
        if (options?.toolbars) {
            // Toolbar commands that the toolbar shows only in its menu (More, Actions): the command name, caption,
            // availability and menu category, as the toolbar view model holds them. No click is needed to list them.
            for (const el of Array.from(page.querySelectorAll("qp-tool-bar")).slice(0, 80)) {
                try {
                    const model = el.au?.controller?.viewModel;
                    const bar = el.querySelector(".qp-tool-bar[id]");
                    if (!bar || !Array.isArray(model?.menu)) continue;
                    const seen = new Set(), categories = new Map(), menu = [];
                    const walk = list => {
                        for (const item of Array.isArray(list) ? list : []) {
                            if (!item || typeof item !== "object") continue;
                            if (!item.commandName && item.id && item.text) categories.set(item.id, String(item.text));
                            const name = item.commandName && String(item.commandName);
                            if (name && !item.hidden && !item.isSystem && !item.isNavigation && !seen.has(name) &&
                                    menu.length < 60) {
                                seen.add(name);
                                menu.push({name: name.slice(0, 128), label: String(item.text ?? "").slice(0, 160),
                                    enabled: !item.disabled, category: item.categoryID ?? null});
                            }
                            walk(item.items);
                        }
                    };
                    for (const group of model.menu) walk(group);
                    for (const entry of menu) entry.category = categories.get(entry.category)?.slice(0, 128) ?? null;
                    if (menu.length) toolbars.push({url, id: bar.id.slice(0, 256), menu});
                } catch {
                    // A toolbar that is being rebuilt has no settled menu.
                }
            }
        }
        if (!options?.grids) continue;
        for (const el of Array.from(page.querySelectorAll("qp-grid[id]")).slice(0, 40)) {
            try {
                const rows = el.au?.controller?.viewModel?.rows;
                if (!Array.isArray(rows) || !el.id) continue;
                grids.push({url, id: el.id.slice(0, 256), count: rows.length, rows: rows.slice(0, 400)
                    .map(row => row && row.id !== null && row.id !== undefined ? hash(String(row.id)) : null)});
            } catch {
                // A grid that is being rebuilt has no settled rows.
            }
        }
    }
    return {screens, grids, toolbars};
})
