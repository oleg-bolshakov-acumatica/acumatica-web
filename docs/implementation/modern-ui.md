# Acumatica Modern UI adapter

The adapter works with the rendered Modern UI of the connected build and accepts input through Chrome. The screen template and TypeScript describe the controls and their business context. The rendered page determines whether an individual control is present, editable, and available to the current user.

## What the product source establishes

| Area | Source evidence in the Acumatica checkout | Runtime rule |
| --- | --- | --- |
| Screen and view | The Projects screen declares `@graphInfo` with `ProjectEntry` and primary view `Project`. `createSingle` defines form views and `createCollection` defines grid-backed views. See `WebSites/Pure/Site/FrontendSources/screen/src/screens/PM/PM301000/PM301000.ts`. | Observe the active ScreenID and scope control references to the rendered view. |
| Form composition | The Projects template uses `qp-template`, `qp-fieldset`, `<field name=…>`, and scoped `<using view=…>`. The fieldset layout emits `ed<View>-<Field>` as an element control ID. See `PM301000.html` and `ClientSideApps/client-controls/src/controls/container/fieldset/qp-fieldset-layout.html`. | Prefer generated control identity and rendered containers. Fall back to an exact label and role within the active section or dialog. Ignore hidden and ambiguous controls. |
| Shell and context | `NetTools/PX.Web.UI.Frameset/Views/Main/Main.cshtml` identifies the active screen frame as `iframe#main`. Its user menu renders the active tenant as `.user-info .company-name`. The branch picker in `site.js` renders separate company and branch labels. `LegacyCompanyService.ExtractCompany` returns null for single-tenant deployments. | Inspect the same-site active frame and observed shell context. Allow an omitted tenant when selection is unavailable. Use the context that the site actually renders to guard record actions. |
| Generic Inquiry | `screen/src/systemScreens/GenericInquiry.ts` defines the generic `Results` collection. The HTML renders `qp-grid#grid` for it. | Accept a rendered grid when the site's entry point is substituted by a GI. Open records by exact business key through their rendered navigation link. |
| Grid and filters | `ClientSideApps/client-controls/src/controls/compound/grid/qp-grid.html` renders a header and data table separately. Headers have `key`, bodies have virtualized rows with `data-index`, and navigation uses cell links. `filter-constants.ts` defines conditions such as `EQ` and `LIKE`. `qp-filter-box.html` uses input and Enter for fast search. | Join cells to technical columns, skip row selectors, and report actual coverage. Use the grid's fast search or observed column condition dialog. Keep zero-result views distinct from loading. |
| Toolbar and selectors | `qp-tool-bar.html` renders commands as `data-cmd` and `itemid`. `qp-selector.html` opens its lookup with the rendered selector button. The Selenium wrapper exercises Insert, field selectors, and Save. | Resolve the form toolbar separately from grid toolbars. Use the selector dialog's observed options. Resolve elements again after navigation or a dependent update. |
| Project template | `PM301000/views.ts` marks `Project.TemplateID` as `CommitChanges`. `PX.Objects/PM/ProjectEntry.cs` enables it on an inserted record and applies project defaults. Large templates can open `LoadFromTemplateDialog`, whose rendered Proceed command appears in `PM301000.html`. | Insert a draft, select an observed template, and wait for committed field values. Handle the recognized large-template confirmation after an explicit template selection, then perform a separate guarded Save. |

Selenium can inspect Aurelia view models for its own environment. The MCP adapter classifies visible DOM, observes Chrome request completion and screen state, and uses CDP input.

## First acceptance scenario

Create one new PM301000 project from an existing template on `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/`. The project smoke script selects a unique rendered template key by default. It records the saved project key, reloads the screen, and reads the project back. It can use the configured training profile if the opened QA tab is at the login page.

```powershell
python -m scripts.project_smoke --config .local/config.json --profile admin
```

Add `--tenant` when the test calls for a particular tenant, `--tab-id` when more than one matching tab is open, or `--project-id` when the instance requires an ID in a specific segment format. Supply `--template` to test a specific template. Capture the selected template and a read of the same saved project key after reload.

The checked-in [fixture](../../tests/fixtures/modern-project.html) exercises the rendered shape with synthetic data. The live test uses the templates and applicable settings on the QA instance. Record the observed inputs, result, and any variation from the fixture in the release evidence.
