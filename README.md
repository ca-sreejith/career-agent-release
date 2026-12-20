# Career Agent

Employer vacancy collection, validation and controlled publishing. See the synthetic regression tests for supported behavior. Employer coverage is incomplete; validation is not an independent market census.

## Runtime
- Python 3; run local regression tests with `python3 -m unittest discover -s tests -q`.
- A trusted main-branch workflow can run a read-only preview or publish when explicitly enabled.
- Scheduled runs are hourly. An external scheduler can replace the native schedule.
- No runtime state, credentials, channel links, private reports, or discovery artifacts are tracked here.
- Delivery checkpoints are stored in a separately controlled private repository, with optimistic concurrency and no automatic retry of uncertain delivery reservations.
- Keep the publication gate disabled until configuration and preview are verified. Only the owner should configure deployment secrets, private data access and publication policies.

## Security
Use read-only code-repository permissions, pinned workflow actions, isolated secret-bearing steps and protected main. Do not commit runtime files. Report suspected security issues privately to the repository owner.
