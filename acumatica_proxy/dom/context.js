((page, overrides = {}) => {
    const trim = (value) => String(value ?? "").trim().slice(0, 256);
    const visible = (el) => el.getClientRects().length &&
        page.defaultView.getComputedStyle(el).visibility === "visible" &&
        !el.closest('[hidden], [aria-hidden="true"]');
    const shell = Boolean(page.querySelector('iframe#main[name="main"]') && page.querySelector(".user-info .user-name"));
    const defaults = {
        tenant: shell ? ".user-info .company-name, [data-tenant]" : "[data-tenant]",
        company: shell ? "#branch-selector .selected-company-name, [data-company]" : "[data-company]",
        branch: shell ? "#branch-selector .child-branch-name, [data-branch]" : "[data-branch]"
    };
    const context = {};
    for (const [name, fallback] of Object.entries(defaults)) {
        const values = new Set();
        try {
            for (const el of [...page.querySelectorAll(overrides[name] || fallback)].filter(visible)) {
                const value = trim(el.getAttribute("data-" + name) || el.selectedOptions?.[0]?.textContent ||
                    el.getAttribute("aria-label") || el.innerText);
                if (value) values.add(value);
            }
        } catch {
            // An unsupported local selector leaves the context unknown.
        }
        context[name] = values.size === 1 ? [...values][0] : null;
    }
    if (shell && !overrides.company && !context.company && context.branch &&
        [...page.querySelectorAll("#branch-selector .branch-selector__selected-branch:not(.has-parent) .child-branch-name")]
            .some(visible)) {
        context.company = context.branch;
    }
    if (!context.tenant && !overrides.tenant && shell &&
        [...page.querySelectorAll(".user-info .user-name.no-company")].some(visible) &&
        !page.querySelector('#userMenu li[role="checkbox"][data-name], #userMenu #txtCompany, #userMenu #ddCompany')) {
        context.tenant = "single";
    }
    return {shell, context};
})
