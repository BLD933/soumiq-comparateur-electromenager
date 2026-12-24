# SoumIQ frontend audit — 16 December 2026

## Scope and method

Read-only source review plus exploratory browser QA against the current local application, `http://127.0.0.1:8511/`, launched with the repository Python 3.12 environment. No application code or data records were changed. Annotated screenshots were produced offline from actual browser captures; the tested page was not altered to manufacture evidence.

Desktop: Chromium, 1440 × 1000. Mobile emulation: 390 × 844 and 320 × 740. Emulation is not physical iPhone/Safari testing. Public Streamlit deployment was not retested. Findings apply to this local checkout, not automatically to production.

Surfaces exercised: landing page; French/Arabic/reference searches; empty results and suggestions; filter chips/reset; reversed price bounds; pagination; product detail and provisional offers; direct product links; native browser Back; comparison and favorites; general/contextual store maps; city selection and invalid manual coordinates; prediction Explorer, intuition mode, full reveal, shareable URL and a complete five-round challenge; methodology tables.

Results: **6 findings — 1 high, 3 medium, 2 low.** No fatal application crash observed in the exercised flows. No claim of exhaustive security, screen-reader or cross-browser certification.

## F01 — High: replacement search retains facets inferred from the previous query

**Source:** `app.py:82–89`, `app.py:125–135`, `app.py:151–183`.

**Reproduce:**
1. From Accueil, search `Samsung`: 76 results.
2. In the results search box, enter `SMS46NI20V` and press Enter.
3. The old `samsung ×` chip remains; the app shows zero results and suggests `sms46nb20v`.
4. Reset, then search `SMS46NI20V`: the real Bosch product appears.

**Expected:** query-derived facets from the previous search should be replaced, or explicitly distinguished from manually pinned filters.

**Actual:** the new reference is intersected with the old Samsung brand. A second observed path, `Four Bosch` → `Samsung`, retains `Fours` and returns zero matches.

**Cause:** `prepare_shopping` clears only `filters['query']`, then merges new parsed fields with `state.filters.update(parsed)`. Omitted brand/category/budget fields survive. The search input displays only the residual query, not necessarily the words the user originally typed, making the inherited state harder to understand.

**Suggested fix:** track query-derived facets separately from manually selected facets; replace the former atomically when a new query is submitted. Keep the original query visible. Do not simply reset all manual filters without defining that behavior.

![F01 annotated search failure](01-search-state.png)

## F02 — Medium: native browser Back cannot leave a product detail

**Source:** `app.py:394–397`, `app.py:824–829`, `app.py:870–877`.

**Reproduce:** search `SMS46NI20V` → Voir les offres → use the browser Back button.

**Expected:** return to the preceding results view.

**Actual:** the URL briefly loses `?fiche=em_14939cc23414`, then the application writes that parameter back and keeps the detail open. The in-app Retour aux résultats button works; native Back does not accomplish the same transition.

**Cause:** the detail is held in session state, but URL routing initializes that state only when `nav` is absent. `show_detail` then rewrites the query parameter from the stale detail state.

**Suggested fix:** reconcile URL changes with detail/navigation state on each relevant rerun; use one routing contract for links, Back/Forward and in-app navigation.

![F02 browser Back evidence](03-browser-back.png)

## F03 — Medium: pagination leaves the user at the bottom of the new page

**Source:** `app.py:361–362`, `app.py:375–391`.

**Reproduce:** open Tout le catalogue, scroll to the pagination controls, click Suivant.

**Expected:** new results begin at the results heading or first new card, with focus/announcement of the page change.

**Actual:** page changes to `2 / 101`, but the viewport remains near its bottom. Measured after the change: main scroll position 1,389 px; heading top −1,298 px. The first cards on the new page are above the viewport.

**Cause:** `turn_page` changes only the page integer; nothing restores scroll or focus to the result region.

**Suggested fix:** move scroll and keyboard focus to a stable results heading after pagination, without resetting filters.

![F03 pagination evidence](02-pagination.png)

## F04 — Low: revealed demo still says the verdict is hidden

**Source:** `appliance_compare/laboratory.py:273–276`, `316–317`.

**Reproduce:** Démo 15 jours → Explorer → Révéler les 15 jours suivants. Also observed after finishing all five challenge rounds.

**Expected:** caption reflects the revealed state.

**Actual:** the caption says `le verdict reste masqué` directly above the displayed verdict and complete future-price chart.

**Cause:** the caption is unconditional, while the verdict is conditional on `revealed`.

**Suggested fix:** show reveal-specific copy once the outcome is visible.

![F04 contradictory demo caption](04-revealed-demo-copy.png)

## F05 — Medium: French interface is declared as English

**Evidence:** direct DOM inspection returned `document.documentElement.lang === 'en'` on the French interface. French content is rendered throughout `app.py`; the enclosing document remains the Streamlit English shell.

**Reproduce:** load the app, inspect the root `<html>` element, or evaluate `document.documentElement.lang`.

**Expected:** French primary language, with appropriate language/direction metadata for Arabic fragments.

**Impact:** assistive technologies can choose English pronunciation rules for French labels, descriptions and prices. This is a document-language accessibility defect; actual screen-reader speech was not recorded.

**Suggested fix:** configure the document language through a supported hosting/frontend integration, or add correct language metadata to the rendered content scope where supported. Verify the resulting DOM and a screen reader, rather than assuming Python text locale changes the document language.

## F06 — Low: prediction stepping uses two different progress totals

**Source:** `appliance_compare/laboratory.py:142–161`, `277–283`.

**Reproduce:** Démo 15 jours → Explorer, before revealing the outcome.

**Actual:** step button says `Afficher le jour suivant (0/14)` while the caption says `Graphique : 0 / 15 jours visibles`. Stepping is deliberately capped at 14 and the final day requires the full-reveal action; the UI does not clearly name these as two different stages.

**Expected:** consistent progress vocabulary: e.g. `Jours intermédiaires : 0/14`, with explicit wording that the final day and verdict are revealed separately.

**Important:** this is confusing UI progress, not evidence that the underlying 15-day target uses a 14-day horizon.

## Working behavior observed

- French category/brand parsing and Arabic `تلاجة` search work from a clean search state.
- Clean exact-reference lookup and a fresh product deep link load the expected detail.
- Reversed budget bounds show a validation warning instead of an exception.
- Adding two comparison entries renders the model table; adding a favorite renders the favorites panel.
- Local general map lists 77 stores; Casablanca city filtering settles to 23 entries. Contextual Bosch map loads four addresses with separate provisional/unavailable labeling.
- Invalid manual coordinates display a warning and disable distance calculations.
- Explorer reveal, intuition selection, shareable prediction URL and all five challenge rounds completed without an application crash. Final scorecard rendered.
- Narrow layouts inspected at 320 and 390 px did not exhibit document-level horizontal overflow. Mobile navigation labels measured 44 px high at 390 px.
- The app distinguishes provisional matches, observed prices and unknown Moroccan predictions.

## Non-bug UX improvements

- Show a visible reminder that favorites/comparisons are session-only; persistence currently lives in Streamlit session state.
- Add product-specific accessible names to repeated Voir les offres / Favori buttons, rather than requiring assistive-technology users to infer card context.
- Give the latest observation age greater prominence. Dates are present, so old data is not concealed, but no prominent freshness warning is shown on the exercised cards.

## Limits and exclusions

- No automated application tests were run because this was an investigation, not a code change. Browser interactions and source evidence are the verification.
- Retailer destinations were not crawled or purchases attempted. External link availability, publication rights and backend collection accuracy were not certified.
- Map tile requests recorded ERR_ABORTED during navigation/rerenders; maps subsequently loaded. Not counted as a reproducible broken-map defect.
- Temporary stale controls during Streamlit rerenders and zero-sized native inputs behind clickable labels were handled as automation constraints, not reported as application failures.
- Two delegated read-only reviewers failed at model-provider access before returning findings. All reported findings are from the parent audit; no unverified subagent claims are included.

## Recommended order

1. F01: correct replacement-search state.
2. F02: unify URL and session routing.
3. F03: restore results scroll/focus after pagination.
4. F05: correct document-language accessibility.
5. F04/F06: make demo copy reflect reveal state and progress stages.
