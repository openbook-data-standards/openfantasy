# openfantasy — implementation plan

A vendor-neutral fantasy sports platform: connect your leagues from Yahoo, ESPN
and Sleeper, normalise them to the **OpenBook Fantasy** profile, keep a local
database, and expose it to agents and apps through an HTTP API and an MCP server.

Status: **P1 (Yahoo live data + local store + reports) complete pending login.**
ESPN and Sleeper adapters are registered scaffolds.

P1 detail is in place: OAuth 2.0 (authorization code, `oob` or a registered
callback), one-command login that prompts for app credentials, league sync with
standings/records, roster + scoreboard + transactions + free agents, and reports
that separate _scoring_ problems from _schedule luck_.

---

## 1. Naming and layering

Two things, deliberately separate:

| Thing              | What it is                                                                                                  | Where                 |
| ------------------ | ----------------------------------------------------------------------------------------------------------- | --------------------- |
| `openbook-fantasy` | The **spec**: JSON Schemas, Pydantic models, scoring engine, conformance tests. No network, no vendor code. | `../openbook-fantasy` |
| `openfantasy`      | The **platform**: vendor plugins, OAuth, sync, local DB, API, MCP, reports.                                 | this project          |

`openfantasy` is the working name. It matches the OpenBook family (`openscore`,
`opentrack`, `openvenue`, `openexchange`). If a sharper name is wanted later,
`openroster` (roster/trade/waiver focus) or `openlineup` (weekly start/sit focus)
are the two strongest alternatives; renaming is a directory + package rename
because nothing external depends on the name yet.

The platform pins the spec: `openfantasy` reads and writes **OpenBook Fantasy
`0.3.0-draft`** documents. Vendor ids ride on `identifier`/`x_` extensions and
never become canonical keys.

---

## 2. Principles

1. **The spec owns shape; the platform owns plumbing.** No vendor JSON leaks
   past the normaliser.
2. **No invented numbers.** A report either has a sourced projection or says it
   does not. Baselines are labelled baselines.
3. **Local-first.** One SQLite file is the source of truth for agents; the
   network is only touched by an explicit `sync`.
4. **Zero runtime dependencies in the core.** HTTP is stdlib `urllib`. FastAPI
   and MCP are optional extras.
5. **Secrets never in git.** Tokens live under `OPENFANTASY_HOME` with `0600`.

---

## 3. Architecture

```mermaid
graph TD
    A[Yahoo API] --> P[providers/yahoo.py]
    B[ESPN - scaffold] --> Q[providers/espn.py]
    C[Sleeper - scaffold] --> R[providers/sleeper.py]
    P --> N[normalize.py]
    Q --> N
    R --> N
    N --> S[OpenBook Fantasy docs]
    S --> D[(SQLite)]
    D --> V[reports.py]
    D --> H[api/http.py]
    D --> M[mcp/server.py]
    W[openprob-rc] -. projections .-> V
```

Repository layout:

```
openfantasy/
  openfantasy/
    config.py        env + XDG paths
    http.py          stdlib HTTP
    normalize.py     Yahoo list-of-singletons -> dicts
    oauth/           token store + Yahoo OAuth 2.0
    providers/       base protocol, registry, yahoo (live), espn/sleeper (scaffold)
    store/db.py      schema, upserts, read-only query guard
    sync.py          provider -> database
    reports.py       roster health, trade, waivers, weekly
    projections.py   projection seam (baseline + OpenProb adapter)
    api/http.py      FastAPI surface
    mcp/server.py    MCP tools
    cli.py           python -m openfantasy
  tests/             25 tests, no network
```

---

## 4. Data model → OpenBook Fantasy

Vendor object → profile object (all validated in `openbook-fantasy/schema`):

| Vendor concept          | OpenBook target                    | Notes                                              |
| ----------------------- | ---------------------------------- | -------------------------------------------------- |
| League settings         | `FantasyLeague`                    | `sport` is a shared id (`sport:american-football`) |
| Team                    | `FantasyTeam`                      | `manager`, `waiverPriority`, `faabBudget`          |
| Roster                  | `FantasyRoster` / slot assignments | `slotId` + `positionType` + `playerId`             |
| Matchup                 | `FantasyMatchup`                   | scores + projected scores + winner                 |
| Free agent              | core `Player` + roster state       | `status=A` in Yahoo terms                          |
| Real NFL team / athlete | core `Participant`                 | `territory`, `sport`, Wikidata `sameAs`            |
| NFL game                | core `Fixture`                     | `participants[]` with `role`/`order`               |
| Raw stat line           | `AthleteStats`                     | consumed by the scoring engine                     |

Two mappings are intentionally deferred:

- **Yahoo player key → `Participant.id`.** Today we store the vendor key as the
  join key and keep OpenBook ids derivable. A `players_map` build step will emit
  core `Participant`/`Player` documents once we have a Wikidata/GSIS bridge.
- **Yahoo stat ids → `AthleteStats` keys.** Yahoo scoring stat ids vary per
  league. The scoring engine already speaks our canonical keys
  (`passingYards`, `receivingReceptions`, …, `defenseSacks`); the remaining work
  is a per-sport stat-id translation table.

---

## 5. Provider plugin contract

Every adapter implements `providers.base.FantasyProvider` and registers itself:

```python
@register
class MyVendor:
    info = ProviderInfo(key="...", name="...", sports=(...),
                        requires_auth=..., status="live"|"scaffold")
    def leagues(self, sport=None): ...
    def league_settings(self, league_key): ...
    def teams(self, league_key): ...
    def roster(self, team_key, week=None): ...
    def scoreboard(self, league_key, week): ...
    def transactions(self, league_key, week=None): ...
    def free_agents(self, league_key, position=None, count=25): ...
```

| Vendor  | Auth                       | Status   | Next step                                |
| ------- | -------------------------- | -------- | ---------------------------------------- |
| Yahoo   | OAuth 2.0 (`fspt-r`)       | **live** | confirm parsing against a real account   |
| Sleeper | none (public API)          | scaffold | implement first — cheapest win, no OAuth |
| ESPN    | `SWID` + `espn_s2` cookies | scaffold | unofficial `lm-api-reads` endpoints      |

Sleeper is the recommended second adapter: fully public, includes projections.

---

## 6. Sync and storage

`sync_league()` performs: settings → teams → rosters (all teams by default) →
scoreboard for the target week → transactions → free agents. Every step is
fault-tolerant; failures collect into `summary["warnings"]` instead of aborting.

Tables: `leagues`, `teams`, `players`, `roster_entries`, `matchups`,
`transactions`, `free_agents`, `reports`.

Week resolution: explicit `--week`, else the league's `current_week`, else 1.
`players` is a shared dimension; `roster_entries` is keyed by
`(team_key, week, player_key)` so history accumulates.

**Caveat to resolve at first login:** Yahoo's live JSON nesting can differ from
the shapes the tolerant parser assumes. `openfantasy sync` + the raw payload on
`provider.last_raw` (and `fetch_raw`) are the debugging path; refine
`_position`/`_slot`/`collect` paths from a captured payload.

---

## 7. Projections and simulation

Answering the question directly: **there is no `openmodel` package in this
estate.** The forecast contract is **OpenProb**:

- `openprob` (public): `Target`, `Forecast`, `Label`, `CountDistribution`,
  `evaluate()`.
- `openprob-rc` (private): already ships an **NHL independent-Poisson baseline**
  that emits OpenProb forecasts for winner and totals markets.

So "access Kaz's simulations through the API" means: consume **OpenProb-format
forecasts**, not an `openmodel` format. `openfantasy/projections.py` defines the
seam:

- `RecordedPointsBaseline` — last recorded points; labelled a baseline.
- `OpenProbProjector` — raises a clear `NotImplementedError` until wired.

Wiring plan:

1. Stats pipeline: provider stat ids → canonical `AthleteStats` keys.
2. Player-level model (per position) emitting an OpenProb `Forecast` for
   points or each stat category (Poisson/gamma for counts, normal for yards).
3. Aggregate to expected points; feed `reports.lineup` and `reports.trade`.
4. Evaluate weekly with `openprob.evaluate()` (Brier + calibration), after a
   temporal holdout and against the baseline.
5. Racing/NFL models stay private; only contracts are public.

Non-negotiable: no in-play claims, no profitability claims, and a labelled
baseline always visible next to any model number.

---

## 8. Reports (priority: your team, now)

Ordered by what changes a losing record fastest:

1. **`report health`** — empty starter slots, per-position shortages, injuries,
   bench players outscoring starters. Empty slots are the cheapest win.
2. **`report trade`** — compare what you give vs get on recorded points, with
   explicit caveats (not ROS, no scarcity model).
3. **`report waivers`** — free agents at the positions you are short.
4. **`report weekly`** — health + matchup + waivers + recent transactions, saved
   to `reports` for the agent to read.

Every report is persisted (`reports` table) so an agent can review history
without re-querying the vendor.

---

## 9. Surfaces

**HTTP** (`openfantasy serve`, default `127.0.0.1:8765`):
`/health`, `/providers`, `/leagues`, `/leagues/{key}`, `/leagues/{key}/teams`,
`/leagues/{key}/scoreboard`, `/leagues/{key}/waivers`, `/teams/{key}/roster`,
`/teams/{key}/health`, `/reports/trade`, `/reports/waivers`, `/reports/weekly`,
`/reports/recent`, `POST /sync`, `GET /sql` (SELECT/WITH only).

**MCP** (`openfantasy mcp`): `fantasy_providers`, `fantasy_list_leagues`,
`fantasy_league_settings`, `fantasy_list_teams`, `fantasy_my_team`,
`fantasy_team_roster`, `fantasy_scoreboard`, `fantasy_roster_health`,
`fantasy_trade_compare`, `fantasy_waiver_targets`, `fantasy_weekly_report`,
`fantasy_sql`, `fantasy_sync`.

Both read the same local DB. Nothing in the read surfaces touches the network.

---

## 10. Security

- Tokens in `OPENFANTASY_HOME/tokens/<provider>.json`, `0600`, dir `0700`.
- OAuth uses the authorization-code flow; refresh is automatic on expiry and on
  a 401/403 from the API.
- `state` is generated; verifying it across a paste is not yet enforced (single
  user, localhost). Add a state store before any multi-user deployment.
- `fspt-r` (read) is the default scope. `fspt-w` is required before any lineup,
  trade or waiver write; that is a separate, explicit decision.
- `/sql` and `fantasy_sql` accept one `SELECT`/`WITH` statement and reject
  write keywords.

---

## 11. All-sports roadmap

| Phase  | Scope                                                                                   |
| ------ | --------------------------------------------------------------------------------------- |
| **P0** | Standards closed: core conformance, fantasy profile schemas, validator. ✅              |
| **P1** | Yahoo OAuth, leagues, sync, DB, health/trade/waiver reports, API, MCP. ✅ pending login |
| **P2** | Verify live Yahoo parsing; wire stat-id → canonical stats; real start/sit from data.    |
| **P3** | Sleeper adapter (public, includes projections); cross-vendor player identity.           |
| **P4** | OpenProb projections; weekly model evaluation against baseline.                         |
| **P5** | ESPN adapter; basketball/baseball/hockey schemas and scoring profiles.                  |
| **P6** | Optional write path (`fspt-w`): set lineups, submit waiver claims, propose trades.      |

Sports: American football first (this season), then basketball, baseball, hockey.
The scoring engine already keys on sport via `FantasyLeague.sport`; each sport
needs its own roster-slot vocabulary and stat-category map.

---

## 12. Risks and open questions

- **Live Yahoo shape** — parser is tolerant but unverified until login; budget
  one refinement pass.
- **Player identity** — Yahoo/ESPN/Sleeper use different keys; a crosswalk is
  required for trade and projection joins.
- **Stat-id drift** — Yahoo scoring stat ids differ per league; needs a mapping
  captured from the target league.
- **Projections** — no sourced NFL projection exists in the estate yet; the
  baseline is honest but weak.
- **Write path** — `fspt-w` changes are real-money-adjacent decisions; gate
  behind explicit confirmation in the CLI, never automatic.

---

## 13. Decisions log

| #   | Decision                                                         | Rationale                                                |
| --- | ---------------------------------------------------------------- | -------------------------------------------------------- |
| 1   | Spec (`openbook-fantasy`) separate from platform (`openfantasy`) | keeps the standard vendor-free and reusable              |
| 2   | stdlib HTTP, optional FastAPI/MCP                                | the core must run with zero installs                     |
| 3   | SQLite as the agent-facing source of truth                       | offline, inspectable, one file                           |
| 4   | Tolerant Yahoo parsing + raw capture                             | live shapes can only be confirmed against a real account |
| 5   | `oob` as the default redirect                                    | no TLS cert needed; paste-code always works              |
| 6   | Report on recorded points, label baselines                       | never present a guess as a projection                    |
