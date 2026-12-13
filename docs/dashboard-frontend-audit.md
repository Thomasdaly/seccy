# Seccy dashboard frontend audit

The dashboard now opens with service reachability, failing and warning checks, 24-hour LLM spend, and free disk space. In the synthetic demo, all nine services answer while three checks need attention. Showing both numbers makes that distinction visible on the first screen.

The six views share a responsive light and dark theme, named page headings, and keyboard navigation. The dashboard ships four local frontend files with system fonts and no frontend build step or third-party assets. The service badge appears on Health, so opening Trends, Findings, or another view does not also request a health snapshot.

## Review findings

The locations below point to the current implementation. The baseline frontend was commit `3660627`. The measurements and synthetic snapshot describe the first dashboard refresh in commit `2477c42`.

| Severity | Location | Failure scenario in the baseline | Change |
| --- | --- | --- | --- |
| High | [app.js:401](../dashboard/static/app.js#L401) | A Langfuse metrics failure left zero defaults in the response. An operator could read `$0` spend and zero errors as measured results. | Trends marks usage unavailable and keeps the independently sourced findings count visible. |
| Medium | [app.js:514](../dashboard/static/app.js#L514) | Flows described every judge rejection as a false positive, even when there was no ground-truth determination. | The summary reports the observed rejection share. Eval retains its ground-truth-based false-positive counts. |
| Medium | [app.js:1113](../dashboard/static/app.js#L1113) | A failed scheduled refresh removed the last usable data. A slow response could also build charts after the operator had changed the view. | Failed refreshes retain a matching snapshot and offer Retry. Superseded requests are cancelled and only the current response mounts charts. |
| Medium | [app.js:627](../dashboard/static/app.js#L627) | A slow run request reopened the drawer after it was dismissed. The non-modal drawer also let keyboard focus move behind it. | Closing the native dialog cancels the request and restores focus. The dialog contains keyboard focus while open. |
| Medium | [style.css:147](../dashboard/static/style.css#L147) | At 320 px, fixed minimum widths pushed controls or cards off-screen in Health, Flows, and Eval. Eval also overflowed at 390 px. | Cards and navigation reflow. Wide tables retain their own keyboard-scrollable viewport. |
| Medium | [index.html:23](../dashboard/static/index.html#L23) | Tabs exposed selection state without a linked panel or arrow-key navigation. An operator also could not use Back to return to the previous dashboard view. | Tabs link to their panels and support arrow keys, Home, End, and Enter. View and range changes participate in browser history. |
| Medium | [style.css:2](../dashboard/static/style.css#L2) | Light-theme labels and table text lost contrast in dense views, including the status descriptions on Health. | Shared foreground and surface colours cover both themes. Focus indicators and status text supplement colour. |
| Medium | [charts.js:156](../dashboard/static/charts.js#L156) | A keyboard user could tab through 36 chart marks on the default Trends view before reaching later content. | Each populated trend chart takes one tab stop. Arrow keys explore its values and a Table control exposes the data in rows. |
| Medium | [app.js:756](../dashboard/static/app.js#L756) | Selecting a Findings filter rebuilt the filter buttons and dropped focus. A search with zero matches still offered an export. | Filter buttons retain focus, report the matching result count, and disable empty export. |
| Low | [app.js:269](../dashboard/static/app.js#L269) | A healthy service badge could dominate the first impression while a failed evidence check appeared among routine rows. | Separate summary tiles show service reachability and checks needing attention. The checks panel lists failures and warnings first. |

## Before-and-after measurements

The same Chromium 157 browser and loopback synthetic API served both versions. The sweep covered Health, Trends, Flows, Findings, Eval, and all five Raw subviews at 1440 px light, 320 px light, and 390 px dark. The default range was 7d. The accessibility scan used axe rules tagged WCAG 2.0 and 2.1 A/AA, WCAG 2.2 AA, and best practices. An element flagged in several renders contributes one occurrence per render. Keyboard operation was checked separately. [WCAG 2.2](https://www.w3.org/TR/WCAG22/) · [ARIA tabs pattern](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/) · [ARIA modal dialog pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/)

| Measure | Baseline | Updated |
| --- | ---: | ---: |
| Scans with axe violations | 30 of 30 | 0 of 30 |
| Flagged axe element occurrences | 937 | 0 |
| Renders with page-level horizontal overflow | 4 of 30 | 0 of 30 |
| Worst page-level horizontal overflow | 88 px | 0 px |
| Peak observed layout shift | 0.131 | 0.025 |
| Median observed largest contentful paint | 68 ms | 52 ms |
| Median initial API reads per view | 3 | 2 |
| Default Trends chart tab stops | 36 | 6 |
| Browser console errors or uncaught exceptions | 0 | 0 |
| Static frontend size, uncompressed | 102,910 B | 116,081 B |
| Estimated gzip size | 29,679 B | 33,423 B |
| Production frontend dependencies added | 0 | 0 |

LCP had 29 baseline samples and 30 updated samples. These are single-pass loopback measurements. Tailnet performance and 75th-percentile Core Web Vitals require field data. Automated accessibility coverage is limited to the sampled views and rules. [Core Web Vitals](https://web.dev/articles/vitals)

All 12 browser interaction checks passed. They covered the Health summary, tab keyboard controls and Back, all four ranges, failed refresh and initial-load retry, Findings filter focus, record-dialog focus and Escape, unavailable usage, chart arrows and the table alternative, delayed range responses, run deep links, and closing a run before its response arrived. Raw SQL and route-probe controls were inspected as UI. Browser requests during the sweep were limited to loopback GETs.

## Cross-browser checks

After the dashboard follow-ups, the [browser regression suite](../dashboard/browser_check.py) passed 90 view checks on macOS. Each engine loaded Health, Trends, Flows, Findings, Eval and the five Raw subviews at 320 px light, 390 px dark and 1440 px light. All views displayed their expected content without page-level horizontal overflow. The suite recorded no console errors or uncaught exceptions.

| Headless engine | View checks | Desktop interactions |
| --- | ---: | --- |
| Chromium 159.0.8154.6 | 30/30 | Passed |
| Firefox 159.0 | 30/30 | Passed |
| WebKit 27.2 | 30/30 | Passed |

Desktop checks covered keyboard navigation, browser history, all four ranges, chart controls, unavailable usage, retries with and without a saved snapshot, and cancellation of delayed range and run requests. Findings checks covered empty search, review filter focus, both paging directions, dialog focus and Escape, and reopening a run by URL. The filtered CSV contained all 57 pending GET verdicts exactly once, including the seven beyond the first page.

The [local test instructions](../dashboard/README.md#browser-regression-checks) use synthetic data. The two narrow widths also exercise touch input on all three engines. The suite taps Findings, filters the review queue, opens a verdict and closes it. It checks distinct verdict names and a minimum 44 × 44 CSS pixels for the review filter, row button, search box, selected range label and Close button. Physical device testing remains open. The axe and performance measurements above belong to the earlier Chromium audit.

## Screen reader check

With Orca 43.1 and Firefox ESR in an isolated Linux desktop, we checked Orca's speech output while navigating the synthetic dashboard by keyboard. From Health, use the Right arrow and Enter to select Trends, then Tab to the spend chart. Orca announced the selected tab, the chart name, the date and route values. Left arrow announced the previous day's values.

On Findings, Tab to the filters, activate Needs review and continue to the first queued record. Orca originally announced only the date and “View details”. It now includes the verdict ID, method and endpoint. Enter opened a dialog whose Close button identified the same verdict. After tabbing into Record details, Escape returned to the original row and Orca repeated the verdict. This check used recorded speech events with automated keystrokes. It covers one desktop screen reader.

## Synthetic dashboard snapshot

| Window | Sample metrics |
| --- | --- |
| Health | 9 of 9 services reachable. 6 of 9 checks passing, 2 warning, 1 failing. 31% disk free. |
| 24 hours | $1.44 spend across 468 traced calls. |
| Default 7d view | $6.93 spend across 2,178 calls and 4,609,559 tokens. 42 errored calls, a 1.93% error rate. $3.18 per 1,000 calls. |
| Findings and Eval | 90 unique evidenced findings, 22 verdicts needing review, 1 confirmation without evidence, and 7 scored lab runs. |

The demo values illustrate the interface. Selected time ranges are aligned to buckets and include the current partial bucket. Cost per 1,000 calls divides the selected window's spend by traced calls and is unavailable without usage data or a call denominator.

## Follow-up work

1. **Health** retains 24 hours of observations on a dedicated dashboard volume. The incident timeline includes service degradation and recovery and outages of the Langfuse and findings data sources. [History configuration](../dashboard/README.md#config)
2. **Findings** queries and filters verdicts on the server in pages of 50. The UI shows the full matching count, and CSV export uses the active filter and search across all pages. [Dashboard views](../dashboard/README.md#what-it-tracks-and-why)
3. **Trends** labels the highest model p95 for each route and shows the UTC bounds of the current data window. [Dashboard views](../dashboard/README.md#what-it-tracks-and-why)
