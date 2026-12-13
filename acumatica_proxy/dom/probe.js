((inspectContext) => {
    const visible = (element) => element && Boolean(element.getClientRects().length);
    const password = document.querySelector('input[type="password"][id$="txtPass"]');
    const user = document.querySelector('input[id$="txtUser"]');
    const login = visible(password) && visible(user) && password.form && password.form === user.form;
    const shell = document.querySelector('qp-screen, qp-main-frame, px-main-frame, #mainFrame');
    const logo = document.querySelector('img[alt*="Acumatica" i]');
    const observed = inspectContext(document);
    const product = Boolean(login || shell || observed.shell || logo || /\bacumatica\b/i.test(document.title));
    const context = {...observed.context};
    for (const [result, attribute] of [["tenant", "data-tenant"], ["company", "data-company"], ["branch", "data-branch"]]) {
        const element = Array.from(document.querySelectorAll(`[${attribute}]`)).find(visible);
        context[result] = element?.getAttribute(attribute)?.slice(0, 256) || context[result];
    }
    return {
        url: location.href.slice(0, 4096),
        ready: document.readyState,
        product,
        login_state: login ? "login_required" : shell || observed.shell ? "signed_in" : "unknown",
        screen_id: shell?.getAttribute("screen-id") || null,
        ...context
    };
})(__ACUMATICA_CONTEXT__)
