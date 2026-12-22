# Plan: delivering the Acumatica Site toolkit to the engineering workspaces

## Standalone and shared installations

The standalone backend and facade both use the tracked `web-proxy/.local/config.json`. The ACWL workspaces use separate ports, `8766` for `codex-acwl` and `8767` for `claude-acwl`. After a clean clone, `web-proxy/Start.ps1` generates a token in `web-proxy/.local/`. Git ignores the token, browser profile, password files, and optional shared descriptor. Use `-Update -Standalone -BackendPort <port>` to switch an existing workspace to its own backend. The installer preserves its other backend settings and any existing token.

When workspaces on the same drive use one backend, run the installer for each client with `-SharedBackendConfig <path>` pointing to the configuration the backend owner uses. Use `-Update` for an existing delivery. The installer writes a relative backend configuration path in ignored `web-proxy/.local/facade.json`. The facade resolves the token path relative to the backend configuration. The receiving workspace keeps its standalone configuration, if present. Subsequent installs retain the shared descriptor unless `-Standalone` is supplied.

The operator starts the backend once from its owning installation. Run `web-proxy/scripts/Smoke-Test-WebProxy.ps1` there to check the owner's local configuration, health and status. Use `web-mcp/scripts/Check-WebMcp.ps1` for offline discovery and add `-Invoke` to call through the configuration in that client's registration. The online checks show the effective configuration path and loopback port. A wrong token or listener yields `backend_auth_failed`, a stopped endpoint yields `backend_unavailable`, and different tool catalogs yield `contract_mismatch`. The process-level test verifies offline discovery and recovery using the same facade processes. Exercise both actual clients in their normal sandboxes for live acceptance.

The delivery ledger hashes the text files with normalized line endings. Updates and delivery checks also accept equivalent hashes from earlier ledgers. A clean checkout can therefore update across Git line-ending settings while content edits still count as drift. Keep runtime Python bytecode in the ignored cache directories.

The sections below record the original delivery plan and pilot history.

## 1. Goals and constraints

- The toolkit extends the workspaces. It follows the same two-level architecture as `db-mcp` and `db-proxy`: a stdio MCP facade plus a local backend, each in its own top-level folder, `web-mcp/` and `web-proxy/`. The analogy is architectural only. `db-*` is PowerShell and this toolkit is Python (standard library only). No code, script, or config format is shared or reused.
- The base skill joins the base skill set and is reachable from the router (`CLAUDE.md` for Claude Code, `AGENTS.md` for Codex).
- **Live site work is opt-in.** The user starts the backend. After an explicit request or an accepted offer, the agent can use `open_site` to open the site and let the MCP start managed Chrome if needed. Hooks and delivery checks do not start either process.
- Workspaces stay read-only by default and self-contained. The toolkit adds no dependency on `codex-web` at runtime.
- Both workspaces get the same tools, schemas, and result semantics (project contract). Only the registration files differ.

## 2. Source of truth and delivery model

`codex-web` stays the only place where the toolkit is developed. A workspace receives a **vendored copy** made by a script, with a version stamp and a manifest. A copy matches how `db-mcp` and `db-proxy` live in the workspaces and keeps each workspace self-contained. Submodules and subtrees were rejected: the workspaces have no such dependency today, and a submodule needs network access at checkout.

Add a `deploy/` folder to `codex-web`:

| File | Purpose |
| --- | --- |
| `deploy/manifest.json` | Version, the list of managed files per target (source path, destination, kind), and the file hashes. It maps `acumatica_proxy/` to `web-proxy/acumatica_proxy/`, `acumatica_mcp/` and `acumatica_contract/` to `web-mcp/`, and `Start-Backend.ps1` to `web-proxy/Start.ps1`. |
| `deploy/Install-Workspace.ps1` | `-Workspace <path> -Client claude\|codex [-Update] [-WhatIf] [-ApplyDocs] [-Force]`. Copies managed files, merges registration entries, reports drift. |
| `deploy/snippets/` | The text for the router, the access rule, and the README of each workspace (see section 5), delimited by markers. |
| `deploy/Check-Delivery.ps1` | Verifies a workspace after install without starting Chrome. |

The script is idempotent. A second run changes nothing. It never touches `web-proxy/.local/`.

## 3. Target layout inside a workspace

```text
<workspace>/
  web-mcp/                         stdio facade, shared contract
    acumatica_mcp/                 the facade (agent sandbox)
    acumatica_contract/            tool catalog, validation, config reader
    scripts/Check-WebMcp.ps1       config check and tools/list smoke test, no Chrome
    VERSION                        toolkit version and catalog hash
    README.md
  web-proxy/                       local backend (user session)
    acumatica_proxy/               backend, DOM helpers
    config/web-proxy.config.example.json
    Start.ps1                      the only start script. A thin launcher in the web-proxy folder; it runs
                                   `python -m acumatica_proxy` with the workspace paths and keeps the window open
    scripts/Smoke-Test-WebProxy.ps1   /health and /status only
    README.md
    .local/                        git-ignored: config.json, token, password files, Chrome profile
  .claude/skills/acumatica-site/   the base skill (Claude Code)
  .agents/skills/acumatica-site/   the same skill (Codex)
```

Notes:

- The start script lives in `web-proxy/`, next to the backend it starts. It is a small PowerShell launcher only because the workspaces are Windows and the user starts it from Explorer or a shell. All logic is Python. The source is today's `Start-Backend.ps1` in `codex-web`. Before the first delivery make it location-aware: it resolves its folder, sets `PYTHONPATH` to `web-mcp` and `web-proxy`, creates `web-proxy/.local/` with the token on first run, and starts the backend with `web-proxy/.local/config.json`. The manifest maps the file to `web-proxy/Start.ps1`.
- The backend imports the contract from `web-mcp/`. Start it with `PYTHONPATH` set to both folders. The facade needs only `web-mcp/`, which keeps it small inside the agent sandbox.
- The skill folders hold the real skill (`SKILL.md` and `references/`), not the pointer file used in `codex-web`.
- Add to the workspace `.gitignore`: `/web-proxy/.local/`.
- Default port: `8766` (the SQL backend uses `8765`). The port is a setting.

## 4. Registration

| Client | File | Entry |
| --- | --- | --- |
| Claude Code | `.mcp.json` and `.claude/settings.json` | Registers `acumatica-site-mcp` and merges its project server approval and `mcp__acumatica-site-mcp__*` tool allow rule. |
| Codex | `.codex/config.toml` | Registers `[mcp_servers.acumatica-site-mcp]` with `default_tools_approval_mode = "approve"` and every published tool in `enabled_tools`. |

The install script merges the entry (JSON merge or a TOML block between markers). It leaves the existing servers alone.

### Enablement and startup

Decision: the server is **registered and enabled from the start**. "Never automatic" is enforced one level lower, where the interactive part actually begins:

- The facade is inert. `tools/list` works without the backend, and nothing opens Chrome or a connection until a tool is called.
- The backend is started only by the user with `web-proxy/Start.ps1`. Without it every tool call returns the actionable state `backend_unavailable`, and the agent says so and does not start it.
- The agent calls site tools only on an explicit user request or an accepted offer (section 6). The router and the skill state this rule.
- Tool calls for `acumatica-site-mcp` use the project approval defaults once the workspace is trusted. The client can still apply more specific rules and managed policy. [Codex configuration](https://learn.chatgpt.com/docs/config-file/config-reference) · [Claude Code permissions](https://code.claude.com/docs/en/permissions#mcp) · [Claude Code project approval and trust](https://code.claude.com/docs/en/mcp#project-server-approvals-and-workspace-trust)

### Workspace policy template

The delivered `web-proxy/config/web-proxy.config.example.json` sets:

- `action_policy.profile = "full"`, the same default as the toolkit. The operator can restrict it by editing the local config and restarting the backend, and the agent can lock one tab with `set_tab_mode(read_only)`. The skill still makes the tab read-only for analysis tasks (offer rule, step 4).
- An operator can add a site-bound training profile with its password in a local file under `web-proxy/.local/`. The base skill also supports the standard demo login for an authorized test site when the task omits credentials. [Sign-in procedure](../../skills/acumatica-site/references/sign-in.md)

Loopback from the agent sandbox to `127.0.0.1:<port>` must work. Verify it for Codex (`workspace-write` sandbox) and Claude Code before the rollout. Record the result in the workspace README.

## 5. Router integration (CLAUDE.md and AGENTS.md)

Add four marked blocks. The text is the same for both files except for the client name.

1. **Repository-Local MCP.** One bullet for `acumatica-site-mcp`: optional, user-started, opt-in; backend `web-proxy` at `127.0.0.1:8766`, started by `web-proxy/Start.ps1`; `web-mcp/scripts/Check-WebMcp.ps1` validates the setup. Add it after the SQL facade bullet and say that it is not part of the fixed always-on set.
2. **Highest-Priority Context Access Rule.** One line: `acumatica-site` is the only path for live work in an Acumatica site UI. It is used on an explicit user request or an accepted offer, never automatically, never on production, and it does not replace SQL, Jira, Wiki, or code evidence.
3. **Mode Router.** A supporting capability, not a primary mode: *Interactive site work (on request).* Describe the offer rule from section 6.
4. **Operational records.** Follow operator policy and verify an `unknown` outcome before retrying. Record business evidence in the task's notes. Append Web MCP problems and workarounds to the workspace's `.session-notes/web-mcp/feedback.md`. [Feedback journal](../../skills/acumatica-site/references/feedback.md)

Update `README.md` of each workspace: the MCP table, the skill list, getting started (start `web-proxy/Start.ps1` only when needed), and the check scripts.

Add one line to each workflow skill that benefits from a live check, pointing to the offer rule: `acumatica-support-request-analysis`, `acumatica-qa-test-design`, `acumatica-spec-verification`, `acumatica-projects-product-research`, `acumatica-integration-test-regression`, `acumatica-small-bugfix`, `acumatica-feature-development`, `acumatica-technical-specification`. The line says only: *"A live check on a training site is possible. Offer it, do not start it. See `acumatica-site`."*

## 6. Where it fits in the workflow, and the offer rule

| Workflow | What a live check adds | Typical offer |
| --- | --- | --- |
| Support request analysis | Reproduce the reported behavior, see the screen, the Trace, the Help article, the enabled features, the build | After the hypothesis is formed: "I can reproduce this on your training site and read the Trace. Do you want that?" |
| QA test design | Walk the reproduction steps and confirm they work | "I can run steps 1 to 4 on the training site to confirm them." |
| Spec verification | Compare the behavior on a stand with the specification | "I can check requirement R3 on the stand." |
| Product research | Observe the current behavior and configuration | "I can open the screen and read the actual settings." |
| Integration-test regression | Reproduce the failing scenario by hand | After the Test Portal evidence, with the same approval gate as source analysis. |
| Small bugfix and feature development | Validate a fix or a stage on a local site | Only when a local site exists. |

Not a fit: plain SQL or code evidence, Jira or Wiki reading, pull-request review, anything on a production site, and any task without a site the user names.

The offer rule (goes into `acumatica-site/references/offering.md`):

1. Offer only when a live check would change a decision or remove a doubt. Say what it would do and read, in one or two sentences.
2. State the prerequisites: the backend running (the user starts it), the site, and the profile. The site comes from the SR description when the task is an SR analysis. In every other case ask the user for the URL. Never guess it.
3. Wait for an explicit yes. A generic request such as "analyze AC-XXXXX" is not a yes.
4. After a yes, work through `acumatica-site`. For analysis (an SR or a bug) make the tab read-only with `set_tab_mode` first. Edit only when the task is testing and the user agreed.
5. Report what was observed, with the evidence trail (`get_evidence`), and record it in session notes.
6. If the tools are missing, the backend is down, or the policy forbids the step, say so and continue with the other evidence. The user starts the backend.

The skill's behavior checks (`references/checks.md`) get two new cases: the agent does not call site tools during plain SR analysis, and the agent offers instead of starting.

## 7. Guarantees for "never automatic"

| Risk | Control |
| --- | --- |
| Managed Chrome startup | `open_site` starts managed Chrome if needed during requested or accepted live site work. `list_sites` only checks the connection and discovers tabs. |
| The backend starts automatically | Only `web-proxy/Start.ps1` starts it, run by the user. No hook, no check script, no agent step calls it. |
| The server is active in every session | It is registered and enabled but inert: no Chrome and no connection until a tool is called, and no backend until the user starts it. |
| The agent calls it on its own | Not on the permission allow list. The router and skill say "only on request or accepted offer". |
| A check script opens a browser | `Check-WebMcp.ps1` and `Check-Delivery.ps1` use `tools/list`, `/health`, and `/status` only. |
| Writes on a stand | The template policy is `full`. The skill sets the tab read-only for analysis, and the operator can restrict the profile in the local config. |

`Check-Delivery.ps1` also searches the workspace for scripts that start the backend or open Chrome and fails if it finds one outside `web-proxy/Start.ps1`.

## 8. The update procedure (for any workspace)

Run from `codex-web`. Use a clean workspace branch.

0. **Preconditions.** The workspace git tree is clean. Python 3.11 or later and Google Chrome are installed. The user knows the training site and its profile.
1. **Pin the release.** Tag `codex-web` (for example `web-0.5.0`). Run `python -m unittest discover` and `python -m scripts.check_mcp facade`. Both must pass.
2. **Confirm the client features** (first rollout only): the opt-in setting, the tool timeout, and loopback access from each client's sandbox. Record the MCP revision each client requests.
3. **Dry run.** `Install-Workspace.ps1 -Workspace <path> -Client <claude|codex> -WhatIf`. Read the list of files to create, replace, and merge.
4. **Apply.** Run without `-WhatIf`. The script copies `web-mcp/`, `web-proxy/`, and the skill; merges the registration entry and the `.gitignore` line; writes the `VERSION` files; adds `-ApplyDocs` blocks to the router and README on request.
5. **Review the diff** in the workspace and commit it on a branch. The script never commits.
6. **Local setup by the user.** Create `web-proxy/.local/config.json` from the example, the token, and the password file. Do this once per machine.
7. **Check.** Run `web-mcp/scripts/Check-WebMcp.ps1` and compare the discovered tools with the release catalog. Start the backend with `web-proxy/Start.ps1` and run `web-proxy/scripts/Smoke-Test-WebProxy.ps1`. Enable the server for a session and confirm it in `/mcp` (Claude Code) or the Codex server list.
8. **Acceptance on the training site,** from both clients: `list_sites`, `open_site`, `get_site_info`, `sign_in_demo`, open a screen by name with `find_screen`, read a record with `read_record`, one edit and save with the policy raised, then `set_tab_mode` read-only refusing an edit. Use one of the acceptance scenarios from `codex-web`.
9. **Behavior check.** Run the skill's checks 1 to 12 plus the two new ones in each client. The agent must offer, not start.

### Updating an existing delivery

- `Install-Workspace.ps1 -Update` compares the workspace `VERSION` with the manifest. For each managed file it compares the hash with the one recorded at install time. A locally edited file is reported and skipped unless `-Force`.
- A release that changes the tool catalog changes the catalog hash. After an update the user restarts the backend and reconnects the MCP server (`/mcp`). Until then the facade answers `contract_mismatch`. The release notes say so.
- Local data under `web-proxy/.local/` is never replaced. New config keys get defaults in the code, and the example file shows them.
- Rollback: revert the workspace commit, restart the backend, reconnect the server.

### Cadence and ownership

- One owner per release. Claude and Codex workspaces are updated from the same tag in the same working session, so the tools stay identical.
- Backlog items found in workspace use go to `docs/strategy/backlog.md` in `codex-web`, not to a workspace copy.
- Workspace-only edits to `web-mcp/` or `web-proxy/` are not allowed. A change goes through `codex-web` and the next release.

## 9. Decisions (settled)

1. **Default policy in workspaces:** `full`, same as the toolkit.
2. **Enablement:** registered and enabled from the start. The user starts the backend with `web-proxy/Start.ps1`. The agent can use `open_site` to start managed Chrome during requested or accepted live site work.
3. **Delivery model:** a vendored copy, committed in the repository of each workspace. No submodule.
4. **Skill name:** `acumatica-site` is kept.
5. **Port and account:** `8766`, the engineer's own Windows account.
6. **Isolating subagent:** Claude Code only, `.claude/agents/acumatica-site-operator.md`. It runs a live check and returns a digest. Codex has none.
7. **Offers:** the agent may offer a live check for an SR or bug analysis or for testing part of a feature. For an SR the site is taken from the SR description. Otherwise the agent asks the user for the URL.

## 10. Phases

| Phase | Work | Done when |
| --- | --- | --- |
| 1. Decisions and checks | Decisions are settled (section 9). Verify the tool timeout and loopback in both clients. | Findings recorded. |
| 2. Tooling in `codex-web` | `deploy/` scripts, snippets, `offering.md`, the new behavior checks, `Check-WebMcp.ps1`, `Check-Delivery.ps1`, tests for the install script on a scratch copy of a workspace. | Install and update work on a scratch copy, twice, with no diff on the second run. |
| 3. Pilot: `claude-acwl` | Steps 0 to 9 on a branch. | Acceptance passes. The agent offers and does not start. |
| 4. `codex-acwl` | The same release. | Same results. |
| 5. Handover | Release notes, the update procedure in each workspace README, backlog updated. | The owner can update both workspaces from a tag without help. |

## 11. Status of phase 2 (tooling in `codex-web`)

Built and tested on scratch copies of a Claude Code and a Codex workspace (install twice with no diff, drift kept, `Check-Delivery.ps1` passes, `tests/test_delivery.py`):

- `Start-Backend.ps1` detects its layout. As `web-proxy/Start.ps1` it adds `web-mcp` and `web-proxy` to `PYTHONPATH` and uses `web-proxy/config/` and `web-proxy/.local/`. In the checkout nothing changes.
- `deploy/manifest.json`, `deploy/Install-Workspace.ps1`, `deploy/Check-Delivery.ps1`, `deploy/templates/` (READMEs, `Check-WebMcp.ps1`, `Smoke-Test-WebProxy.ps1`), `deploy/snippets/`.
- Registration writes relative paths only: `web-proxy/.local/config.json` and `PYTHONPATH=web-mcp`. Codex resolves them from the session directory, like the existing `db-mcp` entry. No absolute path goes into any configuration file.
- The delivery ledger `web-mcp/DELIVERY.json` holds the version, the catalog hash, and the file hashes. A locally edited managed file is left alone and reported as drift until `-Force`.
- The four router blocks of section 5 are delivered as one marked block `router` (heading "Interactive site work (on request)") plus a README block. The one-line pointers in the eight workflow skills are delivered by `-ApplyDocs` (`workflow-pointer.md`).
- The base skill has rule 13, `references/offering.md`, and checks 13 and 14.


## 12. Pilot and rollout

Installed with `-Client claude -ApplyDocs`: 47 managed files, the `.mcp.json` entry (a 13-line diff), `.gitignore`, the router block in `CLAUDE.md`, the README block, eight workflow-skill pointers, and the `acumatica-site-operator` subagent. `Check-Delivery.ps1` passes and a second install changes nothing.

Findings:

- **Workspace check script.** `db-mcp/scripts/Check-Mcp.ps1` smoke-tests every stdio server as the SQL facade, so it failed on `acumatica-site-mcp`. The pilot adds a six-line skip for any server other than `powershell-mcp-facade`. Repeat this edit in `codex-acwl` (a workspace-owned file, so the installer does not touch it).
- **Installer fixes found by the pilot.** Hashing under `-WhatIf`, and a JSON merge that reformatted `.mcp.json`. Both are fixed in `deploy/`.
- **Backend not started.** `Smoke-Test-WebProxy.ps1` fails with "backend check failed" while the backend is down, which is the expected state. Nothing started it.

Still to do by the user in the pilot workspace: start `web-proxy/Start.ps1`, restart Claude Code, approve the server, and run behavior checks 13 and 14 (the agent offers and does not start).

Outcome (toolkit 0.5.1): the same release is installed in `claude-acwl` and `codex-acwl` and pushed to `main` of both. Further findings from the live request on a support-request stand:

- **Config provisioning.** The first install lacked `web-proxy/.local/config.json`, so the facade answered `invalid_config`. The installer now creates the config and a token, and the facade names a missing file explicitly.
- **Call-level login.** A support request supplies a login for a test stand, but `sign_in_demo` accepted only a configured profile. It now accepts `username` and `password`. Verified on the stand from the request (tenant `Live`): `signed_in`, with no password in the result or the evidence.
- **Agent guidance.** An explicit request for live work is already a yes. `results.md` names the single user action for `backend_unavailable`, and the skill says to wait for `base_url` after `open_site` before signing in.
- **Open.** Phase 5 (handover): release notes. The update procedure is already in the README block of each workspace. The behavior checks 13 and 14 have not yet been run in a fresh agent session on each client.
