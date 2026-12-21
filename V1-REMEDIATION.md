# V1 remediation and launch gates

Changes staged in this branch: title-first rendering, numbered cards and separators, employer batching, strict material-evidence consolidation with all requisition links, qualification condition/stage evidence, technical-role quality gate, silent public notifications, message-ID checkpoints, explicit Telegram rejection versus uncertain delivery, expiry/uncertainty counters, budget-limited direct detail queue rechecks, explicit closed-listing rejection, and an opt-in static website prototype.

## Rollout and unresolved work

- Run CI and render sample messages before merging. Main is live; do not dispatch a production run for tests.
- Existing unresolved Telegram reservations remain blocked. Historical records without message IDs cannot be automatically reconciled from state. Check actual channel history, confirm successful or definitely absent deliveries, then update with owner approval. Never automatically retry an ambiguous send.
- Direct queue checks remain inside existing source time, crawl and detail limits, require a visible apply action and exact employer posting identity, and do not count toward index coverage. Monitor the next several normal scheduled runs before changing scheduling or quotas.
- All routine Telegram posts become silent; a scheduled audible digest, message edits, and cross-run grouping of new requisitions into historical cards are future work. Silent messages still appear in channel feeds.
- A qualification mention is not equivalent to a mandatory or sufficient qualification. Complex clauses intentionally fall back to “mentioned”; no claim of perfect extraction or freshness coverage.
- Existing source approval, robots policy, and seven-day rules remain unchanged. Date-only freshness is an IST calendar window; exact timestamps use rolling seven days. Validate coverage independently, not by successful workflow runs.
- Access-limited employers, LinkedIn/Indeed/Naukri permitted-feed approval, actual application-action coverage and source-specific false positives still require live checks. Do not claim fully covered employers or a 90% census.
- Website is a non-indexed, empty-data prototype. The runtime stores a public-safe projection only in private state. Hosting and export deployment remain unconfigured; never publish the full state.

## Acceptance
Track duplicate-looking groups, eligibility sample accuracy, link availability, age/expiry, uncertain delivery, notifications and coverage for seven consecutive days. Preserve all legitimate requisition links. No public promotion until pilot metrics pass.
