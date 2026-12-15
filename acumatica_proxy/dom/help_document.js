((path, topic) => {
    if (location.pathname !== path) return {};
    let page = document;
    const wikiMain = /\/Main(?:\.aspx)?$/i.test(path);
    try {
        const frame = document.querySelector(wikiMain ? "iframe#main" : "iframe#help")?.contentDocument;
        if (frame && new URL(frame.URL).origin === location.origin && frame.body?.innerText.trim()) page = frame;
    } catch {
        // The article frame is outside the verified origin.
    }
    if (/\/help\/?$/i.test(path) && page === document) return {};
    const article = page.querySelector(".wiki-article-content, article");
    const hasHeadings = Boolean(page.querySelector("h1, h2, h3, h4"));
    if (page !== document && !article && !hasHeadings) return {};
    const root = article || page.querySelector("main, [role=main], #main-content") ||
        (page !== document ? page.body : null);
    if (!root?.innerText.trim()) return {};
    const text = (element, limit) => (element?.innerText || "").trim().slice(0, limit);
    const headings = [...root.querySelectorAll("h1,h2,h3,h4")].filter(element => element.checkVisibility() &&
        !element.closest("nav, time, [data-reading-time], .reading-time"));
    const matches = topic ? headings.filter(heading => text(heading, 256).toLowerCase() === topic.trim().toLowerCase()) : [];
    if (matches.length === 1) {
        const heading = matches[0];
        heading.scrollIntoView({block: "nearest", behavior: "instant"});
        const parts = [];
        for (let item = heading.nextElementSibling; item && !/^H[1-4]$/.test(item.tagName); item = item.nextElementSibling) {
            if (item.checkVisibility()) parts.push(text(item, 1000));
        }
        return {state: "section_observed", title: text(heading, 256), excerpt: parts.join("\n").slice(0, 1600)};
    }
    const title = text(headings.find(el => el.tagName === "H1") || headings[0], 256) || page.title.slice(0, 256);
    if (matches.length > 1) return {state: "help_topic_ambiguous", title};
    return {title, excerpt: text(root, 1200),
        sections: headings.slice(1, 21).map(heading => ({title: text(heading, 256), url: null}))};
})
