((base, task, options, textInput) => {
    const root = new URL(base);
    const visible = (el) => el && el.getClientRects().length && getComputedStyle(el).visibility === "visible";
    const sameSite = (url) => url.origin === root.origin && url.pathname.startsWith(root.pathname);
    if (!sameSite(location)) return {state: "external_sign_in"};
    if (task === "text_guard_status") return textInput.status(options);

    const password = document.querySelector('input[type="password"][id$="txtPass"]');
    const user = document.querySelector('input[id$="txtUser"]');
    const button = document.querySelector('[id$="btnLogin"]');
    const tenantSelector = document.querySelector('select[id$="cmbCompany"]');
    const tenant = tenantSelector?.selectedOptions[0];
    const tenantInput = document.querySelector('input[id$="txtSecureTenantName"]');
    const tenantLabel = document.querySelector("[data-tenant]")?.getAttribute("data-tenant");
    const secure = visible(tenantInput);
    const tenants = [tenant?.value, tenant?.textContent?.trim(), tenantLabel, secure && tenantInput.value.trim()]
        .filter(Boolean).map(s => s.slice(0, 256));
    const choices = visible(tenantSelector) ? Array.from(tenantSelector.options)
        .filter(option => !option.disabled && !option.hidden && !option.closest("optgroup[disabled]"))
        .map((option, index) => ({name: option.textContent.trim().slice(0, 256), key: option.value.slice(0, 256), index}))
        .filter(option => option.key).slice(0, 80) : [];
    const needsTenant = choices.length > 1 || secure;
    const otherSensitive = [...document.querySelectorAll(
        'input[type="password"], input[autocomplete="one-time-code"], input[autocomplete="new-password"]'
    )].some(el => el !== password && visible(el));
    if (otherSensitive) return {state: "manual_sign_in"};
    if (!visible(user) || !visible(password) || !visible(button) || !password.form ||
        password.form !== user.form || button.form !== password.form) {
        return {state: "login_form_unavailable"};
    }

    const action = new URL(button.getAttribute("formaction") || password.form.action, location.href);
    if (!sameSite(action) || action.username || action.password ||
        !/^frames\/login\.aspx$/i.test(action.pathname.slice(root.pathname.length))) {
        return {state: "unverified_login_form"};
    }
    const error = document.querySelector("#lblMsg, [id$=lblMsg]");
    const login = {state: "ready", tenants, choices, needs_tenant: Boolean(needsTenant),
        rejection: visible(error) && Boolean(error.innerText?.trim())};
    if (task === "observe") return login;
    const el = {user, password, submit: button, tenant: secure ? tenantInput : tenantSelector}[task];
    if (task === "tenant" && el?.form !== password.form) return {state: "unverified_login_form"};
    if (!el || el.disabled || el.readOnly) return {state: "login_control_unavailable"};
    const rect = el.getBoundingClientRect();
    const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
    return el.contains(document.elementFromPoint(x, y)) ?
        {...login, point: {x, y}, ...textInput.inspect(el, options.text_check, [document]),
            ...(task === "tenant" ? {control: secure ? "text" : "select"} : {})}
        : {state: "login_control_unavailable"};
})
