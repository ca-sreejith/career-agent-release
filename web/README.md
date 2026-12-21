# Website prototype (not deployed)

The website is a static, mobile-friendly filter and vacancy list. The checked-in dataset is intentionally empty. The publisher writes a **private** metadata-only catalog after current source and quality gates pass. Use `scripts.public_catalog.export_catalog(state, destination, now)` in a trusted deployment workflow to export only current public listing metadata to `web/jobs.json`. Never upload the private delivery state itself. A failed or stale refresh results in an empty export; the browser also stops displaying expired/stale listings. No credentials, private chat IDs, delivery records, or descriptions belong in the website.

Before hosting: verify data export and access restrictions, configure a Pages-only deployment, run mobile accessibility and link checks, then remove noindex only after launch. The current prototype is not a Google-indexable job detail portal.
