# Architecture

tasks-api is a small Flask service split into three layers:

- `web/` — HTTP layer: routes, templates, request parsing
- `core/` — domain logic: auth, helpers, configuration, the plugin system
- `storage/` — SQLite persistence, parameterized queries only

## Layers

    browser → web/ → core/ → storage/

Every request is authenticated in `web/` before it reaches `core/`.
Access audits are written by `core/audit.py` on every read.

## Plugin system

Third-party plugins register in `core/plugins.py` and are loaded at
startup by the plugin loader. Each plugin can add new endpoints and
schedule background jobs.
