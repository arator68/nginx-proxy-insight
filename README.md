# Nginx Proxy Insight

A new, independently developed Home Assistant integration for monitoring Nginx Proxy Manager.

**Development only.** This first change is an API foundation, not an installable integration. There is no release yet.

## Goals

- Local, read-only monitoring using the Nginx Proxy Manager API.
- Instance health and version; configured proxy hosts, their destinations and SSL certificate metadata.
- Stable resource identities scoped to an integration instance and NPM's numeric resource IDs.
- Missing data is unknown; NPM's reported nginx configuration status is not evidence that an upstream service is reachable.
- Native Home Assistant configuration, translations, diagnostics and automatic inventory reconciliation will be implemented and tested before any release.

## Development

Changes go through a dedicated feature or fix branch and pull request into `develop`. The `main` branch is reserved for explicitly approved releases. A passing test run is not permission to publish a release.

The first implementation targets the documented NPM v2.17.1 API. See [API contract](docs/api-contract.md) and [development rules](CONTRIBUTING.md).

```sh
python -m pip install -r requirements-dev.txt
python -m black --check custom_components tests
python -m ruff check custom_components tests
python -m bandit -r custom_components
python -m unittest discover -s tests -v
```
