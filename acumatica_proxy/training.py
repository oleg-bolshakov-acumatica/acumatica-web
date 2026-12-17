import asyncio

from acumatica_contract import OperationError, json_bytes
from .text_input import DOM_TEXT_INPUT, enter_text, focus_scope

from .sites import DOM, Sites
from .shell import wait_for


LOGIN = (DOM / "login.js").read_text(encoding="utf-8")


class Training:
    def __init__(self, sites, config):
        self.sites, self.config = sites, config
        self.default = config.data.get("default_training_profile", "admin")
        profiles = config.data.get("training_profiles", {})
        if not isinstance(profiles, dict) or not isinstance(self.default, str) or not self.default:
            raise ValueError("Configure training_profiles and a default_training_profile name.")
        # Test stands often come with a login in the request. The operator can switch the call-level path off.
        self.inline_credentials = config.data.get("inline_credentials", True)
        if not isinstance(self.inline_credentials, bool):
            raise ValueError("inline_credentials must be true or false.")
        self.profiles = {}
        for name, profile in profiles.items():
            required = ("base_url", "username", "password_file")
            if (not name or not isinstance(profile, dict) or
                    any(not isinstance(profile.get(key), str) or not profile[key].strip() for key in required)):
                raise ValueError("Each training profile requires base_url, username, and password_file.")
            tenant = profile.get("tenant")
            if (len(profile["username"]) > 256 or
                    tenant is not None and (not isinstance(tenant, str) or not 1 <= len(tenant.strip()) <= 256)):
                raise ValueError("Training profile user and tenant names must be at most 256 characters.")
            self.profiles[name] = {**{key: profile[key] for key in required},
                                   "base_url": Sites._configured([profile["base_url"]])[0], "tenant": tenant}
        sites.configured = sorted(set(sites.configured) | {item["base_url"] for item in self.profiles.values()},
                                  key=len, reverse=True)

    def password(self, profile):
        try:
            with self.config.local_path(profile["password_file"]).open(encoding="utf-8-sig") as file:
                value = file.read(4098).rstrip("\r\n")
        except (OSError, UnicodeError) as error:
            raise OperationError("training_password_unavailable",
                                 "Check the configured password file under the backend account.") from error
        if not value or len(value) > 4096 or "\n" in value or "\r" in value:
            raise OperationError("training_password_unavailable", "Supply the training password in one local line.")
        return value

    async def observe(self, tab, base, task="observe", **options):
        expression = (f"({LOGIN})({json_bytes(base).decode()}, {json_bytes(task).decode()}, "
                      f"{json_bytes(options).decode()}, {DOM_TEXT_INPUT})")
        return await tab.evaluate(expression)

    async def type_login(self, tab, base, task, target, value, tenant=None):
        async def sample(text_check=None):
            return await self.observe(tab, base, task, text_check=text_check)

        def verify(result):
            if result["state"] != "ready" or (tenant and not self.selected(result, tenant)):
                raise OperationError("training_focus_unconfirmed", "Verify the login form and tenant before entering text.")

        async def receipt(token, **options):
            return await self.observe(tab, base, "text_guard_status", token=token, **options)

        return await enter_text(tab, target, value, sample, receipt, check_ready=verify,
                                error_code="training_focus_unconfirmed")

    @staticmethod
    def selected(observation, tenant):
        return tenant.casefold() in {item.strip().casefold() for item in observation.get("tenants", [])}

    async def select_tenant(self, tab, base, tenant, initial):
        if self.selected(initial, tenant):
            return "ready"
        target = await self.observe(tab, base, "tenant")
        if target.get("control") == "text" and target.get("point"):
            if not await self.type_login(tab, base, "tenant", target, tenant):
                return "training_focus_unconfirmed"
        elif target.get("control") == "select" and target.get("point"):
            matches = [item for item in target.get("choices", []) if tenant.casefold() in
                       {item["key"].casefold(), item["name"].casefold()}]
            if len(matches) != 1 or matches[0]["index"] > 40:
                return "training_tenant_mismatch"
            async def focused_tenant():
                current = await self.observe(tab, base, "tenant")
                return (current["state"] == "ready" and current.get("editor_ref") == target.get("editor_ref")
                        and current.get("focused"))

            async def tenant_control():
                return await self.observe(tab, base, "tenant")

            async with focus_scope(tab, target, tenant_control) as current:
                if current.get("editor_ref") != target.get("editor_ref") or current.get("choices") != target.get("choices"):
                    return "training_tenant_unverified"
                await tab.choose_native(current["point"], matches[0]["index"], focused_tenant)
        else:
            return "training_tenant_mismatch"

        async def read():
            return await self.observe(tab, base)

        result = await wait_for(read, lambda item: item["state"] == "ready" and self.selected(item, tenant), 5)
        return "ready" if result else "training_tenant_unverified"

    @staticmethod
    def manual(tab, state):
        return {"tab_id": tab.id, "state": state,
                "action": "Complete or check sign-in and the selected tenant in Chrome, then inspect the same tab."}

    def inline(self, profile, username, password):
        """Validate a call-level login. Returns True when the call carries one."""
        if username is None and password is None:
            return False
        if not self.inline_credentials:
            raise OperationError("inline_credentials_disabled",
                                 "The operator disabled call-level credentials. Use a configured training profile.")
        if username is None or password is None or profile is not None:
            raise OperationError("invalid_arguments", "Supply username and password together, without a profile.")
        if "\n" in password or "\r" in password or "\n" in username or "\r" in username:
            raise OperationError("invalid_arguments", "The login and password must be single lines.")
        return True

    async def sign_in_demo(self, tab_id, profile=None, tenant=None, username=None, password=None, expected_base_url=None):
        inline = self.inline(profile, username, password)
        if inline:
            try:
                base, = Sites._configured([expected_base_url])
            except ValueError as error:
                raise OperationError("invalid_arguments", "Supply the expected base URL for call-level credentials.") from error
            settings = {"base_url": base, "username": username, "tenant": None}
        else:
            name = self.default if profile is None else profile
            settings = self.profiles.get(name)
            if settings is None:
                raise OperationError("training_profile_missing", "Configure the named training profile in the "
                                     "backend, or supply username and password in the call.",
                                     **({"fallback": "sign_in_demo(tab_id, username, password, expected_base_url) with "
                                                     "the verified base URL of the intended test site"}
                                        if self.inline_credentials else {}))
        expected = settings["tenant"]
        if tenant and expected and tenant.strip().casefold() != expected.strip().casefold():
            raise OperationError("training_tenant_mismatch", "The requested tenant differs from the training profile.")
        tenant = (tenant or expected or "").strip() or None
        base = settings["base_url"]
        tab = self.sites.browsers.get_tab(tab_id)
        async with tab.lock:
            site = await self.sites.probe(tab, "", current=True)
            if inline:
                if not site:
                    raise OperationError("training_site_unknown",
                                         "The tab is not a recognized site yet. Right after open_site the page may still load: call list_sites until the tab shows base_url, then sign in.")
            if site and site["base_url"] != base:
                raise OperationError("training_site_mismatch", "The tab is outside the configured training site.")
            if site and site["login_state"] == "signed_in":
                if tenant and (site.get("tenant") or "").casefold() != tenant.casefold():
                    return self.manual(tab, "training_tenant_unverified")
                return {"tab_id": tab.id, "state": "already_signed_in", "site": site}

            initial = await self.observe(tab, base)
            if initial["state"] != "ready":
                return self.manual(tab, initial["state"])
            if not tenant and initial.get("needs_tenant"):
                choices = list(dict.fromkeys(item["name"] for item in initial.get("choices", []) if item["name"]))
                return {"tab_id": tab.id, "state": "training_tenant_required", "tenant_choices": choices[:20],
                        "action": "Ask for the exact tenant name and call sign_in_demo with tenant. "
                                  "No credentials were entered."}
            if tenant:
                state = await self.select_tenant(tab, base, tenant, initial)
                if state != "ready":
                    return self.manual(tab, state)
            if not inline:
                password = self.password(settings)
            for control, value in (("user", settings["username"]), ("password", password)):
                observation = await self.observe(tab, base, control)
                if observation["state"] != "ready":
                    return self.manual(tab, observation["state"])
                if tenant and not self.selected(observation, tenant):
                    return self.manual(tab, "training_tenant_unverified")
                if not await self.type_login(tab, base, control, observation, value, tenant):
                    return self.manual(tab, "training_focus_unconfirmed")
            async def submit_control():
                return await self.observe(tab, base, "submit")

            async with focus_scope(tab, await submit_control(), submit_control) as submit:
                if submit["state"] != "ready" or submit.get("foreground") is False:
                    return self.manual(tab, submit["state"] if submit["state"] != "ready" else "training_focus_unconfirmed")
                if tenant and not self.selected(submit, tenant):
                    return self.manual(tab, "training_tenant_unverified")
                await tab.click(submit["point"])

            loop = asyncio.get_running_loop()
            deadline = loop.time() + 24
            manual_since = {}
            while loop.time() < deadline:
                if tab.dialog:
                    return self.manual(tab, "manual_sign_in")
                try:
                    site = await self.sites.probe(tab, "", current=True)
                    if site and site["base_url"] != base:
                        return self.manual(tab, "external_sign_in")
                    if site and site["login_state"] == "signed_in":
                        if not tenant or (site.get("tenant") or "").casefold() == tenant.casefold():
                            return {"tab_id": tab.id, "state": "signed_in", "site": site}
                        return self.manual(tab, "training_tenant_unverified")
                    observed = await self.observe(tab, base)
                    state = observed["state"]
                    if state in ("external_sign_in", "manual_sign_in"):
                        # The page can pass through such a state while the login completes. Report it only if it stays.
                        started = manual_since.setdefault(state, loop.time())
                        if loop.time() - started >= 3:
                            return self.manual(tab, state)
                    else:
                        manual_since.clear()
                    if observed.get("rejection") and not submit.get("rejection"):
                        return self.manual(tab, "sign_in_rejected")
                except OperationError as error:
                    if error.details["code"] not in ("cdp_command_failed", "page_evaluation_failed"):
                        raise
                await asyncio.sleep(0.4)
            return self.manual(tab, "sign_in_confirmation_required")
