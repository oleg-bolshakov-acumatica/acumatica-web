((base, watch) => {
    const root = new URL(base);
    const inside = (url) => url.origin === root.origin && url.pathname.startsWith(root.pathname);
    const pages = () => {
        const page = document.querySelector("iframe#main")?.contentDocument;
        return page && inside(new URL(page.URL)) ? [page, document] : [document];
    };
    const visible = (el) => Boolean(el?.getClientRects().length && el.checkVisibility() &&
        !el.closest('[hidden], [aria-hidden=true]'));
    const text = (el, limit = 1200) => el?.innerText?.trim().slice(0, limit) || null;
    const statuses = {inprocess: "in_progress", completed: "completed", completedwithwarning: "completed_with_warning",
        aborted: "failed"};
    const indicatorStatuses = {success: "completed", warning: "completed_with_warning", error: "failed"};
    const indicatorProgress = 'qp-longrun-indicator [id$="_progress"]';
    const indicatorResult = "qp-longrun-indicator .qp-lri";
    const errorInformer = ".qp-informer-rack .qp-informer.qp-status-error";
    const dialog = 'ux-dialog, [role=dialog], #processingDialog';
    const login = 'input[type=password][id$=txtPass]';
    const statusMessage = "#processing_dialog_status_message";
    const timerClass = ".qp-lr-timer";
    const inspect = (docs) => {
        if (!inside(location)) return {state: "tab_site_changed", observations: []};
        const screenID = docs.map(doc => {
            const url = new URL(doc.URL);
            const query = Array.from(url.searchParams).find(([key]) => key.toLowerCase() === "screenid")?.[1];
            const marker = doc.querySelector("[data-screen-id], [screen-id]");
            return [marker?.getAttribute("data-screen-id") || marker?.getAttribute("screen-id"),
                query, url.pathname.split("/").at(-1)?.split(".")[0]]
                .find(part => /^[a-z]{2}\d{4}[a-z0-9]{2}$/i.test(part || ""));
        }).find(Boolean)?.toUpperCase() || null;
        if (docs.some(doc => visible(doc.querySelector(login)))) {
            return {state: "login_required", screen_id: screenID, observations: []};
        }
        const observations = [];
        for (const doc of docs) {
            for (const banner of doc.querySelectorAll("qp-long-run .qp-lr")) {
                if (!visible(banner)) continue;
                const state = Object.keys(statuses).find(key => banner.classList.contains("qp-status-" + key));
                if (state) observations.push({source: "longrun", status: statuses[state], elapsed: text(banner.querySelector(timerClass), 25),
                    message: text(banner.querySelector(".qp-lr-message")) ||
                        Array.from(banner.querySelectorAll("span:not(.qp-lr-timer)")).map(el => text(el, 400)).filter(Boolean).join(" ").slice(0, 1200)});
            }
            for (const indicator of doc.querySelectorAll(indicatorProgress + ", " + indicatorResult)) {
                if (!visible(indicator)) continue;
                const state = Object.keys(indicatorStatuses).find(key => indicator.classList.contains("qp-status-" + key));
                const status = indicator.matches(indicatorProgress) ? "in_progress" : indicatorStatuses[state];
                if (status) observations.push({source: "longrun", status, message: text(indicator.querySelector(":scope > span"))});
            }
            for (const panel of doc.querySelectorAll(statusMessage)) {
                if (!visible(panel)) continue;
                const message = text(panel);
                const control = panel.closest(dialog) || doc;
                const counts = Array.from(control.querySelectorAll(".processing-dialog__filters-button")).filter(visible)
                    .slice(0, 8).map(el => ({label: text(el.querySelector(".processing-dialog__filters-button-label"), 64),
                        count: text(el.querySelector(".processing-dialog__filters-button-counter"), 12)}));
                const suffix = (name) => panel.classList.contains("processing-dialog__processing-message--" + name);
                const warning = counts.some(item => /warn/i.test(item.label || "") && Number(item.count) > 0) ||
                    Boolean(control.querySelector(".processing-dialog__filters-button--warning .processing-dialog__filters-button-counter")?.innerText.trim().match(/^[1-9]/));
                const status = suffix("error") ? "failed" : suffix("completed") ?
                    warning ? "completed_with_warning" : "completed" : "in_progress";
                observations.push({source: "processing_dialog", status, message, counts});
            }
            for (const informer of doc.querySelectorAll(errorInformer)) {
                if (visible(informer)) {
                    observations.push({source: "informer", status: "failed", message: text(informer.querySelector(":scope > span"))});
                }
            }
        }
        return {state: observations.length ? "observed" : "no_observation", screen_id: screenID,
            observations: observations.slice(0, 6)};
    };

    const first = inspect(pages());
    if (!watch) return first;
    const signature = (snapshot) => JSON.stringify([snapshot.state, snapshot.screen_id ?? null,
        snapshot.observations.map(({elapsed, ...entry}) => entry)]);
    const prior = JSON.stringify(watch.before);
    if (signature(first) !== prior) return {snapshot: first, wake: "changed_before_watch"};
    if (typeof MutationObserver !== "function") return {snapshot: first, wake: "unavailable"};

    const statusOwners = `qp-long-run, qp-longrun-indicator, .qp-informer-rack, ${statusMessage}, .processing-dialog__filters-button, ${login}, iframe#main`;
    const element = node => node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    const includesStatus = el => el && (el.matches(statusOwners) || el.querySelector(statusOwners));
    const relevant = record => {
        const target = element(record.target);
        if (target?.closest(timerClass)) return false;
        if (target?.closest(statusOwners)) return true;
        if (record.type === "attributes") {
            return record.attributeName === "data-screen-id" || record.attributeName === "screen-id" || includesStatus(target);
        }
        return [...record.addedNodes, ...record.removedNodes]
            .some(node => node.nodeType === Node.ELEMENT_NODE && includesStatus(node));
    };
    return new Promise(resolve => {
        const attached = new Set();
        const observer = new MutationObserver(records => { if (records.some(relevant)) check("mutation"); });
        const check = (wake) => {
            const docs = pages();
            for (const doc of docs) {
                if (attached.has(doc)) continue;
                observer.observe(doc, {subtree: true, childList: true, characterData: true, attributes: true,
                    attributeFilter: ["class", "style", "hidden", "aria-hidden", "data-screen-id", "screen-id"]});
                attached.add(doc);
            }
            const snapshot = inspect(docs);
            if (wake !== "deadline" && signature(snapshot) === prior) return;
            observer.disconnect();
            clearInterval(poll);
            clearTimeout(timeout);
            document.removeEventListener("load", onFrame, true);
            resolve({snapshot, wake});
        };
        const onFrame = event => { if (event.target.matches?.("iframe#main")) check("frame"); };
        document.addEventListener("load", onFrame, true);
        const poll = setInterval(() => check("poll"), 300);
        const timeout = setTimeout(() => check("deadline"), watch.ms);
        check("mutation");
    });
})
