# Development rules

- No direct functional changes to `main` or `develop`. Work in `feature/*` or `fix/*` branches, then review and test a pull request.
- Do not publish a stable release without explicit approval from the maintainer.
- Use small, focused modules with clear responsibilities. Keep API access, inventory reconciliation, Home Assistant setup, entities and presentation separate.
- Format with Black, lint with Ruff, run security checks and regression tests before merging.
- Add Home Assistant-specific tests (config flow, entity creation, updates, reload, removal, migrations and translations), hassfest and HACS validation when the installable integration exists.
- Preserve stable entity and device identities on updates and renames.
- Never invent values or infer actual backend reachability from configuration state.
- Reconcile deleted resources only after independently establishing a complete, authoritative inventory. Invalid, unauthorized, incomplete or failed responses must never trigger deletion. A healthy response from a restricted user may still contain only a subset. Disable automatic removal until this condition is implemented and tested.
- Never log credentials, bearer tokens, raw responses, certificate keys or certificate metadata secrets.
- Use synthetic fixtures; do not commit private network details or use live credentials in CI.
- Add All seven native Home Assistant translations (de, en, nl, it, fr, pl, es) together with the corresponding UI and entity features. Keep stable internal state values language-independent.
- Test on a real Home Assistant instance before preparing a candidate for release.

- Development pre-releases require an explicit request: either the maintainer-approved `[publish-dev]` marker in the push's head commit message, or the `publish_prerelease` workflow dispatch input. Never publish from PR events or `main`; both validation jobs must succeed. Increase `manifest.json` to a new `X.Y.Z-dev.N` version before requesting the next pre-release. The released ZIP is the artifact from that same successful validation run. Tags and releases are immutable.

- Full HACS validation runs without ignored checks; repository metadata and local brand assets must remain valid. Scheduled HACS validation runs daily once the workflow is on the default branch.
- Codacy reports Bandit findings to GitHub Code Scanning and includes ESLint when JavaScript sources exist. The regular Bandit, formatting, lint, test and HACS checks remain blocking; Codacy findings are informational.
- JavaScript sources in the integration are syntax-checked automatically when present.
- Stable releases are prepared only with a deliberate workflow dispatch on `main` and an exact stable `stable_version` matching the packaged manifest. The same validated artifact is attached to a draft; publication always requires separate maintainer approval. Never move or replace a release tag.

- Keep the seven frontend locale dictionaries aligned with the native translations. Use Home Assistant's UI language and locale, with an English fallback. The dashboard renders the backend overview and never probes destinations or computes health counts.
