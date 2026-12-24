# Searchify Web Workspace Architecture

## Current architecture

Searchify remains a Python CLI and local-first indexing engine. The browser client
is an optional React, TypeScript and Vite workspace. Its loopback FastAPI adapter
validates requests and delegates directory, search, AI diagnostics, sync and
activity operations to existing Python services. SQLite remains the local index
and job store; Ollama and Supabase are used only through the existing provider
and repository layers.

```mermaid
flowchart LR
  Browser[React + TypeScript workspace] -->|loopback HTTP, typed JSON| API[FastAPI adapter]
  API --> Services[Searchify services]
  Services --> Registry[SQLite FileRegistry]
  Services --> Scanner[Existing scanner and rules]
  Services --> Ollama[Existing local AI providers]
  Services --> Supabase[Optional Supabase + pgvector]
```

The browser never receives provider credentials. Folder access requires explicit
selection with the native folder picker. Registration and scanning are separate
operations unless a user opts into an initial scan. Existing path, protected
file, symlink, workspace-lock, job lease and recovery controls remain in Python.

## Active API surface

| Endpoint | Integration |
| --- | --- |
| `GET /api/v1/workspace`, `GET /api/v1/health` | Local workspace and provider diagnostics. |
| `GET /api/v1/search` | Lexical metadata search and explicitly requested semantic search through Searchify. |
| `POST /api/v1/open` | Revalidates indexed scope and file state before asking the local OS to open a file. |
| `GET/POST/PUT/DELETE /api/v1/directories` | Registered directory listing, explicit picker registration, rules and deregistration. |
| `GET /api/v1/directories/profiles` | Existing Python directory presets. |
| `POST /api/v1/directories/{id}/scan`, directory jobs/files routes | Existing index workflow and recorded local scan status. |
| `GET /api/v1/ai/control-room` | Sanitized configuration, actual Ollama model health and saved processing reports. |
| `GET /api/v1/sync/overview`, `POST /api/v1/sync/jobs` and job detail/retry routes | Existing sync workflow with single-worker scheduling, leases, heartbeat and recovery. |
| `GET /api/v1/activity` | Recorded events and reports, with pagination and filters. |

Searchify's semantic retrieval is an optional remote pgvector operation; lexical
search uses local indexed metadata. The web UI reports unavailable or unknown
diagnostics honestly and does not claim that all local files are synchronized.

## Client preferences and configuration boundaries

Appearance, landing page, search defaults and new-directory defaults persist in
browser-local storage. Search defaults are passed to the existing search API;
directory defaults seed an explicit registration that is saved by the existing
directory API. Individual directory rules remain in the local Searchify
database.

The current backend does not expose a safe global configuration-write endpoint
for Ollama model selection or Supabase credentials. The Settings screen therefore
shows live model and connection diagnostics without editable model or secret
fields. CLI-only command approval, authentication/keyring management, migrations,
content review and organization proposals remain in the CLI.

## Design and reliability

- Midnight navy, violet and cyan remain the product identity. The interface uses
  shared responsive surfaces, readable operational tables and keyboard-accessible
  controls.
- Three.js is limited to selected visuals. CSS fallbacks and reduced-motion
  behavior keep the interface usable without WebGL or motion.
- Loading, empty, unavailable and failed states use backend responses; sample
  learning illustrations are explicitly labeled as illustrative.
- Frontend tests run with Vitest. Python offline regression tests, Ruff and the
  frontend build run in GitHub Actions.

## Start the workspace

Install optional API and frontend dependencies, then start both processes in
separate terminals:

```sh
python -m pip install -e '.[web]'
npm ci
```

Terminal 1:

```sh
searchify-web
```

Terminal 2:

```sh
npm run dev
```

Open `http://127.0.0.1:5173/`. The API binds to loopback at port 8765. Vite uses
port 5173 with strict port selection so it cannot silently start on an origin
the local API rejects. `VITE_SEARCHIFY_API` can point to another loopback API
address when intentionally configured.
