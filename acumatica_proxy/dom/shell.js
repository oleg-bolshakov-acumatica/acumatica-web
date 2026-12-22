((options, textInput) => {
    const root = new URL(options.base);
    const inside = (url) => url.origin === root.origin && url.pathname.startsWith(root.pathname);
    if (!inside(location)) return {state: "tab_site_changed"};
    const frame = document.querySelector("iframe#main");
    let active = document;
    try {
        if (frame?.contentDocument && inside(new URL(frame.contentDocument.URL))) active = frame.contentDocument;
    } catch {
        // Controls in other origins are outside this adapter's scope.
    }
    const visible = (el) => Boolean(el?.getClientRects().length &&
        el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
        !el.closest('[hidden], [aria-hidden=true]'));
    const all = (area, selector) => [...(area?.querySelectorAll(selector) || [])].filter(visible);
    const one = (items) => items.length === 1 ? items[0] : null;
    const text = (el) => (el?.getAttribute("aria-label") || el?.title || el?.innerText || "").trim();
    const caption = (el) => text(el).replace(/(?:\.{3}|…)$/, "").toLowerCase();
    const dialogSelector = 'ux-dialog, [role=dialog], dialog[open]';
    const dialogs = [...new Set([document, active])].flatMap(doc => all(doc, dialogSelector));
    const point = (el) => {
        if (!visible(el) || el.closest('[disabled], [aria-disabled=true], .disabled')) return null;
        let doc = el.ownerDocument;
        el.scrollIntoView({block: "nearest", inline: "nearest", behavior: "instant"});
        const r = el.getBoundingClientRect();
        let x = r.x + r.width / 2, y = r.y + r.height / 2;
        if (!el.contains(doc.elementFromPoint(x, y))) return null;
        while (doc !== document) {
            const parent = doc.defaultView.frameElement;
            if (!parent) return null;
            const rect = parent.getBoundingClientRect();
            doc = parent.ownerDocument;
            x += rect.x + parent.clientLeft;
            y += rect.y + parent.clientTop;
            if (!parent.contains(doc.elementFromPoint(x, y))) return null;
        }
        return {x, y};
    };

    const enabled = el => !el.closest('[disabled], [aria-disabled=true], .disabled, .qp-menu-item-disabled');

    if (options.mode === "business_date") {
        const header = document.querySelector("#navBarMaster");
        const primary = one([...header?.querySelectorAll('.bd-button a[id="btnBusinessDate"][data-date]') || []]);
        const alternate = one(all(header, '#userMenu a[id="btnBusinessDate"][data-date]'));
        const calendar = one(all(header, "#bdMenu #bdCalendar"));
        const date = (primary || alternate)?.getAttribute("data-date")?.trim().slice(0, 80) || null;
        const result = {date, open: Boolean(calendar), blocked: dialogs.length > 0};
        if (result.blocked) return result;
        if (!calendar) {
            const opener = visible(primary) ? primary : alternate;
            return {...result, opener: point(opener), fallback: !visible(primary),
                user_menu: !visible(primary) && !alternate && date ? point(header?.querySelector("#btnUserMenu")) : null};
        }
        const menu = calendar.closest("#bdMenu");
        const select = id => {
            const element = one(all(calendar, id));
            if (!element || element.tagName !== "SELECT") return null;
            return {value: element.value, options: [...element.options].map(opt => opt.disabled ? null : opt.value),
                point: point(element), focused: document.activeElement === element};
        };
        const days = all(calendar, "#bdCalendarDT .calendarD:not(.calendarWN):not(.calendarOMD)");
        const day = one(days.filter(el => el.innerText.trim() === String(options.day)));
        const selected = one(days.filter(el => el.classList.contains("calendarSD")));
        return {...result, year: select("#bdCalendar_ys"), month: select("#bdCalendar_ms"),
            day: selected ? Number(selected.innerText.trim()) : null, day_point: point(day),
            apply: point(one(all(menu, "#btnBdOK"))), cancel: point(one(all(menu, "#btnBdCancel")))};
    }

    if (options.mode === "organization") {
        const opener = one(all(document, "#navBarMaster #branch-selector .branch-selector__button"));
        const owner = opener?.closest("#branch-selector");
        const picker = owner && one(all(owner, ".branch-selector__selector"));
        const selected = owner && one(all(opener, ".branch-selector__selected-branch"));
        const branch = one(all(selected, ".child-branch-name"))?.innerText.trim().slice(0, 256) || null;
        const company = one(all(selected, ".selected-company-name"))?.innerText.trim().slice(0, 256) ||
            (selected && !selected.classList.contains("has-parent") ? branch : null);
        const result = {company, branch, open: Boolean(picker), blocked: dialogs.length > 0};
        if (result.blocked) return result;
        const tree = picker && one(all(picker, ".branch-selector__tree"));
        if (!tree) return {...result, opener: point(opener)};
        const describe = el => {
            const label = el.innerText.trim().replace(/\s+/g, " ").slice(0, 256);
            const parts = label.match(/^(.+?)\s+-\s+(.+)$/);
            return {id: parts?.[1] || null, name: parts?.[2] || label,
                selected: el.classList.contains("selected"), enabled: enabled(el)};
        };
        const groups = [...tree.children].flatMap(group => {
            const heading = one(all(group, ":scope > .company, :scope > .single-branch"));
            if (!heading) return [];
            const single = heading.classList.contains("single-branch");
            const rows = single ? [heading] : all(group, ":scope > .child-node");
            return [{...describe(heading), single_branch: single,
                branches: rows.map(el => ({...describe(el), el}))}];
        });
        const matches = (entry, query) => [entry.id, entry.name].some(value => value && value === query);
        const companies = groups.filter(group => matches(group, options.company));
        const group = one(companies);
        const choices = group?.branches.filter(item => options.branch ? matches(item, options.branch) : group.single_branch) || [];
        const choice = one(choices);
        const filtered = Boolean(one(all(picker, ".branch-selector__search-box input"))?.value);
        const {el, ...target} = choice || {};
        return {...result, opener: point(opener), filtered, loaded: groups.length > 0,
            candidates: companies.length > 1 ? companies.length : choices.length,
            branch_required: Boolean(group && !group.single_branch && !options.branch),
            ...(choice ? {choice: {...target, company: group.name}, choice_point: point(el)} : {}),
            ...(options.list ? {companies: groups.slice(0, 50).map(item => ({...item,
                branches: item.branches.slice(0, 50).map(({el, ...branch}) => branch)})),
                truncated: groups.length > 50 || groups.some(item => item.branches.length > 50)} : {})};
    }

    if (options.mode === "screen_link") {
        const panel = one(dialogs.filter(el => el.id === "pnlLinkShow"));
        const field = one(all(panel, 'input[id="externalLink"]'));
        return {open: Boolean(panel), blocked: dialogs.some(el => el !== panel),
            focused: Boolean(panel?.contains(panel.ownerDocument.activeElement) &&
                (panel.ownerDocument === document || document.activeElement === frame)),
            link: field?.value?.slice(0, 4096) || null, close: point(one(all(panel, "#link_cancel_btn")))};
    }

    if (options.mode === "about") {
        const panel = dialogs.find(el => el.id === "pnlAbout" || /^about(?: acumatica)?(?: erp)?$/.test(
            caption(el.querySelector("h1, h2, h3, [role=heading], ux-dialog-header") || el)));
        if (!panel) return {open: false};
        const field = one(all(panel, '[id$="pnlAbout_lblVersion"], [data-application-build]'));
        const value = field ? text(field) : (panel.innerText || "").match(/\b(?:build|version)\s*[:#]?\s*(\d+\.\d+\.\d+(?:\.\d+)?)/i)?.[1];
        const build = value?.match(/\b\d+\.\d+\.\d+(?:\.\d+)?\b/)?.[0] || null;
        return {open: true, build};
    }

    if (options.mode === "settings") {
        if (dialogs.length) return {blocked: true};
        const owner = one(all(active, "#pnlSettings .qp-menu"));
        const standard = owner?.id && active.getElementById(owner.id + "_items");
        const popup = visible(standard) ? standard : null;
        const item = options.item;
        if (popup) {
            const rows = all(popup, ".qp-menu-item:not(.qp-menu-separator), [role=menuitem]");
            if (options.list) return {open: true, close: point(owner.querySelector(".qp-menu-opener")),
                items: rows.slice(0, 50).map(el => ({name: el.id.slice(0, 128),
                    label: (el.querySelector(".qp-menu-label")?.innerText || text(el)).trim().slice(0, 160),
                    enabled: enabled(el), ...(el.id.toLowerCase() === "screenid" ?
                        {value: el.querySelector(".qp-menu-value")?.innerText.trim().slice(0, 128) || null} : {})})),
                truncated: rows.length > 50};
            const exact = one(rows.filter(el => el.id.toLowerCase() === item));
            const fallback = one(rows.filter(el => caption(el) === item));
            return {point: point(exact || fallback)};
        }
        if (owner?.classList.contains("qp-selected")) return {};
        const buttons = 'button, [role=button], [role=menuitem], a';
        const fallback = [document, ...(active === document ? [] : [active])].flatMap(doc =>
            all(doc, "header, [role=banner], [role=menu]").flatMap(area => all(area, buttons)));
        const inMenu = one([...new Set(fallback)].filter(el => el.closest('[role=menu]') && caption(el) === item));
        if (inMenu) return {point: point(inMenu)};
        const opener = owner?.querySelector(".qp-menu-opener") ||
            one([...new Set(fallback)].filter(el => caption(el) === "settings"));
        return {opener: point(opener)};
    }

    if (options.mode === "help") {
        if (dialogs.length) return {state: "manual_dialog"};
        const current = new URL(active.URL);
        const id = Array.from(current.searchParams).find(([key]) => key.toLowerCase() === "screenid")?.[1] ||
            current.pathname.split("/").at(-1)?.split(".")[0];
        if (/^[A-Z]{2}\d{4}[A-Z0-9]{2}$/i.test(id || "") && id.toUpperCase() !== options.screen) {
            return {state: "screen_changed"};
        }
        const helpButton = document.querySelector("#btnHelp") ||
            one(all(document, "header [aria-label], [role=banner] [aria-label]").filter(el => caption(el) === "help"));
        const quick = document.querySelector("#pnlQuickHelp");
        const full = document.querySelector("#helpCont");
        const panels = [
            [quick, document.querySelector("iframe#quickHelp")],
            [full, document.querySelector("iframe#help")],
        ];
        let article = null;
        let links = [];
        for (const [pane, element] of panels) {
            if (!visible(pane) || !visible(element)) continue;
            try {
                const helpDoc = element.contentDocument;
                if (!helpDoc || !(["about:blank", "about:srcdoc"].includes(helpDoc.URL) ||
                    inside(new URL(helpDoc.URL)))) continue;
                article = helpDoc.querySelector(".wiki-article-content, article, .screen-help") ||
                    helpDoc.querySelector("main") || helpDoc.body;
                links = all(article, "a[href]").filter(el => text(el));
                if (article?.innerText.trim()) break;
            } catch {
                // A cross-origin article can only be read from its verified browser target.
            }
        }
        const close = visible(quick) ? point(helpButton) : visible(full) ?
            point(full.querySelector('[data-cmd="close-help"]')) : null;
        if (!article?.innerText.trim()) {
            return {state: helpButton?.classList.contains("spinner-pulse") || visible(quick) || visible(full)
                ? "help_pending" : "help_closed", opener: point(helpButton), close};
        }
        const safeUrl = (el) => {
            try {
                const url = new URL(el.getAttribute("href"), el.ownerDocument.baseURI === "about:blank"
                    ? location.href : el.ownerDocument.baseURI);
                const publicHelp = url.protocol === "https:" &&
                    ["beacon.acumatica.com", "help.acumatica.com", "docs.acumatica.com"].includes(url.hostname);
                const params = [...url.searchParams];
                const screens = params.filter(([key]) => key.toLowerCase() === "screenid");
                const pages = params.filter(([key]) => key.toLowerCase() === "pageid");
                const wikiScreen = screens.length === 1 && screens[0][1].toLowerCase() === "showwiki";
                const wikiMain = /\/Main(?:\.aspx)?$/i.test(url.pathname) && wikiScreen && pages.length === 1 &&
                    /^[a-z0-9_~-]{1,128}$/i.test(pages[0][1]);
                const internalHelp = inside(url) &&
                    (wikiMain || /\/(?:[A-Za-z]*Wiki[A-Za-z]*|Help)(?:\/|\.aspx$|$)/i.test(url.pathname) ||
                     el.getAttribute("href").startsWith("#"));
                if (url.username || url.password || !(internalHelp || publicHelp)) return null;
                const kept = new URLSearchParams();
                for (const [key, value] of params) {
                    if ((/^(pageid|wikiname|contentid|section)$/i.test(key) && /^[a-z0-9_~-]{1,128}$/i.test(value)) ||
                        (key.toLowerCase() === "screenid" && wikiScreen)) {
                        kept.set(key, value);
                    }
                }
                url.search = kept.toString();
                if (!/^#[a-z0-9_~-]{1,120}$/i.test(url.hash)) url.hash = "";
                return url.href;
            } catch {
                return null;
            }
        };
        const headings = all(article, "h1,h2,h3,h4")
            .filter(el => !el.closest("nav, time, [data-reading-time], .reading-time"));
        const pageAddress = new URL(article.ownerDocument.URL);
        const excerpt = article.innerText.trim().slice(0, 1200);
        let contentHash = 0;
        for (const char of pageAddress.href + "\n" + excerpt) contentHash = (contentHash * 31 + char.charCodeAt(0)) | 0;
        const article_revision = (contentHash >>> 0).toString(36);
        const match = (el) => options.topic && caption(el) === options.topic.trim().toLowerCase();
        const matched = headings.filter(match);
        const heading = one(matched);
        if (matched.length > 1) return {state: "help_topic_ambiguous", close};
        if (heading) {
            heading.scrollIntoView({block: "nearest", behavior: "instant"});
            const parts = [];
            for (let item = heading.nextElementSibling; item && !/^H[1-4]$/.test(item.tagName); item = item.nextElementSibling) {
                if (visible(item)) parts.push(item.innerText || "");
            }
            return {state: "section_observed", title: text(heading).slice(0, 256), article_revision,
                excerpt: parts.join("\n").trim().slice(0, 1600), close};
        }
        const choices = links.filter(match).filter(el => safeUrl(el));
        const link = one(choices);
        return {state: options.topic ? choices.length > 1 ? "help_topic_ambiguous" :
            link ? "help_topic_found" : "help_topic_unavailable" : "help_observed",
            title: text(headings.find(el => el.tagName === "H1") || headings[0]).slice(0, 256), excerpt, article_revision,
            sections: [...links.map(el => ({title: text(el).slice(0, 256), url: safeUrl(el)})),
                ...headings.slice(1).map(el => ({title: text(el).slice(0, 256), url: null}))].slice(0, 20),
            topic_point: point(link), topic_url: link ? safeUrl(link) : null, close};
    }

    if (options.mode === "text_guard_status") return textInput.status(options);
    const input = one(all(document, "#searchInput"));
    if (!input || input.disabled) return {state: "search_unavailable"};
    if (options.mode === "search_input") {
        if (dialogs.length) return {state: "manual_dialog"};
        return {state: "ready", point: point(input), has_value: Boolean(input.value),
            ...textInput.inspect(input, options.text_check, [document]),
            own_query: input.value.trim().toUpperCase() === options.screen};
    }
    const area = one(all(document, "#rightColumn"));
    if (!area || input.value.trim().toUpperCase() !== options.screen) return {state: "search_waiting"};
    const mode = document.querySelector("#searchOptions");
    if (mode && !visible(mode)) return {state: "search_waiting"};
    const empty = all(area, ".search-failed").some(el => text(el).toUpperCase().includes(options.screen));
    if (all(area, '[aria-busy="true"], [data-loading="true"]').length ||
        area.getAttribute("aria-busy") === "true") return {state: "search_waiting"};
    const links = all(area, "a.list-group-item, [role=option][data-screen-id]");
    const describe = el => {
        const route = el.getAttribute("data-href") || el.getAttribute("href");
        let linked = null;
        try {
            if (route && !route.startsWith("javascript:")) linked = new URL(route, location.href);
        } catch {
            // Unusable links can still provide their visible captions.
        }
        const query = linked && inside(linked) ? Array.from(linked.searchParams).find(([key]) => key.toLowerCase() === "screenid")?.[1] : null;
        const label = text(el).slice(0, 256);
        const prefix = label.match(/^([A-Z]{2}[A-Z0-9]{6})\s+[–-]\s+/i);
        const path = linked && inside(linked) ? linked.pathname.match(/(?:^|\/)([A-Za-z]{2}\d{4}[A-Za-z0-9]{2})(?:\.aspx)?$/)?.[1] : null;
        const code = el.getAttribute("data-screen-id") || el.getAttribute("data-screenid") || query || path || prefix?.[1];
        const owner = el.closest("[data-workspace], [data-category]");
        const workspace = el.getAttribute("data-workspace") || owner?.getAttribute("data-workspace");
        const category = el.getAttribute("data-category") || owner?.getAttribute("data-category");
        return {screen_id: /^[A-Z]{2}[A-Z0-9]{6}$/i.test(code || "") ? code.toUpperCase() : null,
            caption: prefix ? label.slice(prefix[0].length) : label,
            ...(workspace ? {workspace: workspace.slice(0, 128)} : {}),
            ...(category ? {category: category.slice(0, 128)} : {})};
    };
    const complete = links.length <= 2000;
    const entries = links.slice(0, 2000).map(el => ({el, ...describe(el)}));
    const exact = entries.filter(entry => options.by_id ? entry.screen_id === options.screen :
        entry.caption.trim().toUpperCase() === options.screen);
    const selected = exact.length ? exact : entries;
    return {state: empty ? "not_found" : links.length ? "observed" : "search_waiting",
        exact_count: complete ? exact.length : null, result_count: links.length, truncated: selected.length > 12 || !complete,
        results: selected.slice(0, 12).map(({el, ...entry}) => ({...entry,
            point: options.want_point && complete && exact.length === 1 && el === exact[0].el ? point(el) : null}))};
})
