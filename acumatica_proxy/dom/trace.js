((options) => {
    const root = new URL(options.base);
    const inside = (url) => url.origin === root.origin && url.pathname.startsWith(root.pathname);
    const tracePath = (url) => inside(url) &&
        /^(?:\(W\(\d+\)\)\/)?(?:Scripts\/Trace\/index\.html|Frames\/Trace\.aspx)$/i.test(url.pathname.slice(root.pathname.length));
    const frame = document.querySelector("iframe#main");
    let doc = tracePath(location) ? document : null;
    if (!doc) {
        try {
            if (frame?.contentDocument && tracePath(new URL(frame.contentDocument.URL))) doc = frame.contentDocument;
        } catch {
            // Trace data is read only from the verified site.
        }
    }
    if (!doc) return {state: "trace_context_changed", entries: []};
    const visible = (el) => Boolean(el?.getClientRects().length && el.checkVisibility());
    const read = (el, limit) => el?.innerText?.trim().slice(0, limit) || null;
    const point = (el) => {
        el.scrollIntoView({block: "nearest", behavior: "instant"});
        const rect = el.getBoundingClientRect();
        const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
        if (!el.contains(doc.elementFromPoint(x, y))) return null;
        if (doc === document) return {x, y};
        const outer = frame.getBoundingClientRect();
        const top = {x: x + outer.x + frame.clientLeft, y: y + outer.y + frame.clientTop};
        return frame.contains(document.elementFromPoint(top.x, top.y)) ? top : null;
    };
    const grid = doc.querySelector('master-grid[name="trace"]');
    if (!visible(grid)) return {state: "trace_loading"};
    const items = [...grid.querySelectorAll("tr.data-line")].filter(visible);
    if (!items.length) return {state: "no_trace_entries", coverage: "visible_requests", entries: []};
    const headers = [...grid.querySelectorAll("thead th")].filter(visible);
    const screenColumn = headers.findIndex(el => /screen\s*id/i.test(read(el, 64) || ""));
    const screenPattern = /^(?:CST\.)?[A-Z]{2}(?:\.?\d{2}){2}\.?[A-Z0-9]{2}$/i;
    const screenFor = (row) => {
        const cells = [...row.cells].filter(visible);
        const cell = cells[screenColumn] || cells.find(el => screenPattern.test(read(el, 24) || ""));
        return (read(cell, 24) || "").replace(/^CST\./i, "").replaceAll(".", "").toUpperCase();
    };
    const rows = options.screen ? items.filter(row => screenFor(row) === options.screen) : items;
    const commandColumn = headers.findIndex(el => /^command$/i.test(read(el, 64) || ""));
    const timeColumn = headers.findIndex(el => /^time$/i.test(read(el, 64) || ""));
    const requests = rows.slice(0, 10).map((row, index) => {
        const cells = [...row.cells].filter(visible);
        return {index, screen_id: screenFor(row) || null, command: read(cells[commandColumn], 128),
            time: read(cells[timeColumn], 48)};
    });
    const panels = [...doc.querySelectorAll("details-panel messages-panel")].filter(visible);
    const panel = panels[0];
    const detailText = read(panel, 8000) || "";
    let detailMarker = 0;
    for (const char of detailText) detailMarker = (Math.imul(detailMarker, 31) + char.charCodeAt(0)) | 0;
    const desired = rows[options.request_index ?? 0];
    const selected = desired && (desired.getAttribute("selected") === "true" || desired.getAttribute("aria-selected") === "true");
    if (desired && !selected) {
        const cell = [...desired.cells].filter(visible)[screenColumn] || desired.cells[0];
        const target = cell && point(cell);
        if (target) return {state: "selecting_incident", incident_point: target, detail_marker: detailMarker, requests};
    }
    if (!selected) return {state: "screen_trace_unverified", coverage: "visible_requests", requests, entries: []};
    if (!panel) return {state: "trace_loading"};
    const messages = [...panel.querySelectorAll("message-item")].filter(visible).map(el => {
        const label = el.querySelector("span.record-type");
        const severity = ["exception", "error", "warning", "info", "performance", "debug", "verbose"]
            .find(level => label?.classList.contains("label-" + level)) || "unknown";
        const header = label?.parentElement;
        const timestamp = header ? [...header.querySelectorAll("span")].find(node => node.hasAttribute("data-value")) : null;
        return {el, label, severity, timestamp};
    });
    const filtered = messages.filter(entry => options.severity === "all" ||
        (options.severity === "problems" ? ["error", "exception", "warning"].includes(entry.severity)
            : entry.severity === options.severity || (options.severity === "error" && entry.severity === "exception")));
    const entries = filtered.slice(0, options.limit).map(({el, label, severity, timestamp}) => {
        const detail = Object.fromEntries([...el.querySelectorAll("blob-list tr")].map(row =>
            [read(row.cells[0], 64)?.replace(/:$/, "").toLowerCase(), row.cells[1]]));
        const evidence = read(el.querySelector(".short-message"), 2000) || read(detail.message, 2000);
        const stack = options.include_stack ? [...(read(detail["stack trace"], 8000) || "").matchAll(
            /(?:^|\n)\s*at\s+([A-Za-z_$][\w.$+<>`]+)\(/g)].slice(0, 8).map(match => match[1]) : [];
        return {severity, kind: read(label, 96), timestamp: read(timestamp, 64), message: evidence, stack};
    });
    const first = filtered[0]?.el;
    const header = first?.querySelector("td.record-type");
    if (options.include_stack && visible(header) && !first.querySelector("blob-list")) {
        const target = point(header);
        if (target) return {state: "expanding_message", expand_point: target, detail_marker: detailMarker};
    }
    return {state: "trace_observed", coverage: "selected_request", correlation: "screen_match",
        matching_requests: rows.length, request_index: options.request_index ?? 0, requests,
        detail_marker: detailMarker, truncated: filtered.length > entries.length, entries};
})
