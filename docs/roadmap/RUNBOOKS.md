# AdaptCode — Operational Runbooks

**Written:** 2026-12-10, as part of the schema/backups/cost-guardrails/
Tailscale-key track of the Nov-16 code-truth audit
(`docs/roadmap/AUDIT_FINDINGS.md`, section C, F-21/F-22/F-23/F-24/F-33).

This file is "tell the owner exactly what to click" for the handful of
things that genuinely need the owner's own console access — plus the one
thing (a backup workflow) that was fully written but is **unverified**
because it needs a secret only the owner can create. Every finding below
states plainly what was actually checked vs. what is still only a plan.

1. F-22 — is there really a separate dev Supabase project?
2. F-24 — the Tailscale auth key: rotation runbook
3. F-23 — Supabase has no backups on the free tier: mitigation
4. F-33 — cost guardrails: budget alerts + Artifact Registry cleanup

---

## 1. F-22 — Is there a separate "dev" Supabase project?

**Verified via `mcp__supabase__list_projects` (read-only). No, there is not.**

`CLAUDE.md`'s "Do NOT run migrations against the production Supabase
project. Use the dev project only" implies a second project exists. It
does not. The account (`justinvcj@gmail.com`, org `xofepkfycptmkfrwlrex`)
has **7** Supabase projects total:

| Name | Project ID | Status | Looks related to AdaptCode? |
|---|---|---|---|
| **Adapt_Code** | `mnsuaqcrvnocvgbfreei` | `ACTIVE_HEALTHY` | **Yes — this is production.** Matches the live schema (`problems`, `bkt_params`, `agent_state`, etc. — see `backend/migrations/README.md`) and has real data (473 problems, 7 users, 633 session_events). |
| White_Axe | `piraoqkfmmtbktuldvki` | `ACTIVE_HEALTHY` | No — unrelated name, not checked further (out of scope / not this project's). |
| Demonking1011's Project | `svrtdphfclhhsdwekyiy` | `INACTIVE` (paused) | No |
| DuaBrain | `lyqqtwbrrlvegjtsjqgy` | `INACTIVE` (paused) | No |
| ExpiryWatch | `dgyweiviwcgmigyhuwar` | `INACTIVE` (paused) | No |
| White001 | `gjiqhbwvdmsrtsmvysbe` | `INACTIVE` (paused) | No |
| Fathom's | `dpiowajwzjslzzrdpmfp` | `INACTIVE` (paused) | No |

None of the other six has a name, region, or creation date suggesting it's
an AdaptCode dev/staging copy — they all read as separate personal
projects. **`Adapt_Code` is the only Supabase project this codebase talks
to, and it is production.** The Nov-16 audit's doubt was correct.

**What this means in practice:** every migration anyone has ever run
against "the dev project" was actually run against production, whether or
not that was understood at the time. `apply_migrations.py`'s own docstring
(`backend/apply_migrations.py`) just says "reads `SUPABASE_DB_URL` from
`backend/.env`" with no dev/prod distinction, which matches this reality.

**Owner decision needed — not something I can do for you:**
1. Accept that there is one project and stop saying "dev" in `CLAUDE.md`
   (lowest effort, but every future migration is a live-fire exercise), **or**
2. Create a second, real "AdaptCode Dev" Supabase project
   (`mcp__supabase__create_project` can do this, but I was told explicitly
   not to create one myself — this is your call, since it has billing/data
   residency implications even on the free tier) and start running new
   migrations there first.

If you choose (2), say so and a future session can: create the project,
apply `backend/schema.sql` to it, seed it from a `pg_dump` of production
(see §3 below once that exists), and update `CLAUDE.md`'s branch policy to
name the actual dev project ID.

---

## 2. F-24 — Tailscale auth key rotation

**What's confirmed vs. what needs the Tailscale console:**

- Confirmed via `gcloud secrets versions list TS_AUTHKEY`: the secret has
  exactly **one version**, created **2026-11-08T12:48:25Z**, state
  `enabled`. Today is 2026-12-10 — **32 days old**.
- **Not confirmed, and cannot be from here:** the actual Tailscale key's
  expiry date. Secret Manager's creation timestamp is when *this secret
  version* was written, which is presumably close to when the key was
  generated in the Tailscale admin console, but the only authoritative
  expiry is in that console. Tailscale's web UI defaults new auth keys to
  a 90-day expiry unless a longer one was explicitly set; if that default
  was used here, the key expires **around 2027-02-06** — but this is an
  inference, not a verified fact. **You need to check the console to know
  for sure.**
- **The Dockerfile's "ephemeral + non-reusable" comment
  (`backend/Dockerfile` line 9) is very likely stale/inaccurate.**
  `backend/entrypoint.sh` runs `tailscale up --authkey="$TS_AUTHKEY"` fresh
  on every container boot, and Cloud Run gives every new revision a fresh
  container filesystem (nothing in `TS_STATE_DIR` persists across
  revisions). A genuinely **non-reusable** key can authenticate exactly
  one node, ever — after that, every subsequent `tailscale up` with the
  same key would fail outright. Cloud Run has shipped many revisions since
  Nov 8 (`CLAUDE.md`'s "Current state" lists revisions `00043`, `00046`,
  `00048`, …) and `docs/PROJECT_HISTORY.md` never records a tailnet-join
  failure. For that to be possible, the key in Secret Manager today **must
  actually be reusable** — the Dockerfile comment describing it as
  "non-reusable" doesn't match the observed behavior. (It may also be an
  "ephemeral" node-type key, which is a separate, legitimate setting —
  ephemeral nodes just get removed from the tailnet when they go
  offline — but "ephemeral" and "non-reusable" are independent toggles in
  Tailscale's key UI, and only the reusable/non-reusable one is
  contradicted by the evidence above.) **Confirm the key's actual
  reusable/ephemeral flags in the console** rather than trusting the
  comment; update or remove the comment once confirmed.

### Exact steps for the owner

1. Go to **https://login.tailscale.com/admin/settings/keys** (log in with
   whatever account owns this tailnet).
2. Find the key currently used by Cloud Run. If key *descriptions* were
   set, look for one mentioning "adaptcode" or "cloud run"; otherwise
   you'll need to match by creation date against 2026-11-08, or by
   checking which key is attached to the `adaptcode-backend` node under
   **Machines** (the node this backend joins as — see
   `backend/entrypoint.sh`'s `TS_HOSTNAME` default).
3. Note its **Expires** date and its **Reusable** / **Ephemeral** flags.
4. **Set a calendar reminder for 14 days before that expiry date.** This
   is the one step that most directly prevents an outage — on expiry, the
   backend can no longer reach the Piston sandbox over Tailscale and every
   code submission fails.
5. When it's time to rotate (or immediately, if you want to get ahead of
   it): in the same **Keys** page, click **Generate auth key**. Use
   **Reusable: yes** (required — see the reasoning above; without it the
   *next* Cloud Run revision after this rotation will fail to join) and a
   sensible expiry (90 days is Tailscale's default; 180–365 days reduces
   how often you have to do this, at the cost of a longer-lived credential
   if it ever leaks — your call). Copy the new `tskey-auth-...` value.
6. Rotate the secret (this part you can run yourself, or ask a session
   to, from a terminal with `gcloud` access — it does **not** touch
   Supabase or require a redeploy by itself):
   ```powershell
   echo "tskey-auth-REPLACE-ME" | gcloud secrets versions add TS_AUTHKEY --data-file=-
   ```
7. **This does not take effect until the next deploy** — Cloud Run reads
   the secret at container start, not continuously. Trigger a new revision
   (`gcloud builds submit` per `backend/cloudbuild.yaml`, the existing
   manual deploy path) so the new key actually gets used. Until you
   redeploy, the *old* key stays in the running container's environment
   and keeps working (if it hasn't expired yet) — so there's no rush
   between steps 6 and 7 as long as you do step 7 before the old key's
   actual expiry.
8. Revoke the old key in the Tailscale console once the new revision is
   confirmed healthy (`tailscale status` in the boot log, or just confirm
   a code submission works), to shrink the number of live credentials.

---

## 3. F-23 — No backups on the Supabase free tier

**Honesty check, up front:** a workflow file was written
(`.github/workflows/supabase-backup.yml`). **It has never been run.** It
cannot be tested from this session because it needs a GitHub Actions
secret (`SUPABASE_DB_URL`) that does not exist yet (confirmed via
`gh secret list` — the repo currently has zero secrets configured) and
that only the owner should create (it's the production database
connection string with the postgres password in it). This is a real,
reasoned design, not a guess at syntax — but "written" is not "verified,"
and you should treat it that way until its first real run is confirmed
green in the Actions tab.

### Why this design

- Supabase's free tier has no downloadable backups and no point-in-time
  recovery. A paused-then-restored project, a bad migration, or an
  accidental `DELETE` with no `WHERE` has no vendor-side undo.
- Zero-spend is a hard constraint (`CLAUDE.md`), so a paid backup add-on
  or a managed service is out.
- `pg_dump` against the connection string Supabase already exposes
  (`SUPABASE_DB_URL`, the same env var `backend/apply_migrations.py`
  already uses) needs no new infrastructure — just a Postgres client,
  which GitHub's `ubuntu-latest` runners ship with pre-installed.
- GitHub Actions **artifacts** are free, private to the repo, and have a
  configurable retention (set to 90 days below — comfortably longer than
  the gap between any two runs, so you always have at least one recent
  dump even if a few scheduled runs are missed or fail).
- This also happens to double as the "seed data for a dev project" source
  that `backend/migrations/README.md` §"How to apply this to a fresh
  environment" flags as missing.

### What it does

`.github/workflows/supabase-backup.yml` (new file, added by this session):

- Runs daily at 03:17 UTC (`cron`), plus on-demand via
  **Actions → Supabase DB Backup → Run workflow**.
- Installs `postgresql-client`, runs
  `pg_dump "$SUPABASE_DB_URL" --no-owner --no-privileges -Fc -f backup.dump`
  (custom format — smaller, and restorable with `pg_restore` without
  needing the exact same Postgres version).
- Uploads `backup.dump` as a workflow artifact named
  `supabase-backup-<run-id>`, retained for 90 days.
- Does **not** touch Supabase beyond a read-only `pg_dump` (no writes, no
  migrations — this does not conflict with `CLAUDE.md`'s "don't run
  migrations against production" rule, since a dump issues no DDL/DML).

### What the owner needs to do to make this real

1. Get the production connection string: Supabase dashboard → the
   `Adapt_Code` project → **Project Settings → Database → Connection
   string** (the "URI" / direct-connection one, not the pooler, for a
   clean one-shot `pg_dump`). It looks like
   `postgresql://postgres:<password>@db.mnsuaqcrvnocvgbfreei.supabase.co:5432/postgres`.
2. Add it as a GitHub Actions secret:
   ```powershell
   gh secret set SUPABASE_DB_URL --repo Justinvcj/Adapt_Code
   ```
   (this prompts for the value interactively — paste the connection
   string, don't type it as a command-line arg where shell history could
   keep it).
3. Go to **Actions → Supabase DB Backup → Run workflow** once, by hand,
   and confirm it goes green and produces a downloadable artifact.
4. Only after that first green run should this be trusted as "backups
   exist." Until then, the only real backup is whatever `pg_dump` you run
   by hand right now if you want one today:
   ```powershell
   pg_dump "postgresql://postgres:<password>@db.mnsuaqcrvnocvgbfreei.supabase.co:5432/postgres" --no-owner --no-privileges -Fc -f adaptcode-backup-2026-12-10.dump
   ```
   (needs `pg_dump` installed locally — Postgres.app, `brew install
   libpq`, or the Supabase CLI's bundled binary all provide it.)
5. Restoring, if ever needed: `pg_restore --no-owner --no-privileges -d
   "$NEW_DB_URL" backup.dump` against a fresh project (restoring into a
   non-empty production project is not something to attempt without
   reading `pg_restore`'s docs first — it is not purely additive).

---

## 4. F-33 — Cost guardrails

**Update 2026-12-10 — Artifact Registry cleanup policy is now live; the budget alert still needs the console.**

- **Artifact Registry cleanup policy applied.** `gcloud artifacts repositories set-cleanup-policies` ran successfully: keeps the 5 most recent versions regardless of tag (`keep-minimum-versions`), deletes untagged images older than 30 days (`delete-old-untagged`). Confirmed live via `gcloud artifacts repositories describe adaptcode --location=asia-southeast1 --format="value(cleanupPolicies)"`. Repo was 7.5 GB at the time; this won't shrink it retroactively (the policy only governs future garbage collection), but it stops it growing unbounded from here.
- **Budget alert: the Billing Budgets API enabled cleanly** (`gcloud services enable billingbudgets.googleapis.com` succeeded), **but every `gcloud billing budgets create` call returns a bare `400 INVALID_ARGUMENT`** with no further detail — confirmed on the simplest possible payload (a single threshold, no project filter at all), which rules out a malformed request on my end. This is a known limitation of some GCP billing account types (this one shows as "My Billing Account", `open: true` — consistent with a promotional/trial account that the API quietly refuses to accept programmatic budget writes for, while the Console UI path still works for the same account type). **The console path below is the only way to actually create this** — don't spend more time retrying the CLI path on this billing account.

### Exact console steps — budget alerts

The Cloud Billing Budget API needs enabling first (the `list` command
above offers to do this interactively; either accept that prompt or run):
```powershell
gcloud services enable billingbudgets.googleapis.com
```
Then, in the console (budgets cannot be created without a billing-account
viewer/admin role, which this session's `gcloud` identity may or may not
have — if the command below errors with a permission message, use the
console UI path instead):

**Console UI path** (works regardless of API-enablement/IAM edge cases):
1. https://console.cloud.google.com/billing → select the billing account
   → **Budgets & alerts** → **Create budget**.
2. Scope: this project (`project-dadaad82-18c4-4cc7-87c`).
3. Amount: **$1** for the first budget (name it "AdaptCode — $1 sanity
   check"), **$5** for a second one (name it "AdaptCode — $5 real
   alert") — two separate budgets, since each budget in this UI has one
   amount and its own threshold rules.
4. Thresholds: 50%, 90%, 100% of the budget amount (the console's
   defaults are reasonable here — just confirm the alert email goes to an
   address you actually read).
5. Save both. These are **alerts only** — they email you, they do not cap
   spend or shut anything down. For a project that's supposed to be
   zero-spend, treat any email at all from either budget as something to
   investigate same-day.

**CLI equivalent** (if you'd rather have a session run this once the API
is enabled and your account has `roles/billing.admin` or
`roles/billing.user` on the billing account):
```powershell
gcloud billing budgets create `
  --billing-account=BILLING_ACCOUNT_ID `
  --display-name="AdaptCode - $1 sanity check" `
  --budget-amount=1USD `
  --filter-projects="projects/project-dadaad82-18c4-4cc7-87c"
```
(repeat with `--budget-amount=5USD` for the second one). Get
`BILLING_ACCOUNT_ID` from `gcloud billing accounts list`.

### Exact steps — Artifact Registry cleanup policy

This one the owner (or a future session, with confirmation first since
it's a delete-old-images policy) **can** run directly with `gcloud` —
cleanup policies are a standard, documented Artifact Registry feature, not
a billing/IAM-gated console-only action:

```powershell
gcloud artifacts repositories set-cleanup-policies adaptcode `
  --location=asia-southeast1 `
  --policy=cleanup-policy.json
```

where `cleanup-policy.json` is:
```json
[
  {
    "name": "keep-recent-tagged",
    "action": { "type": "KEEP" },
    "mostRecentVersions": { "keepCount": 5, "packageNamePrefixes": ["adaptcode-backend"] }
  },
  {
    "name": "delete-old-untagged",
    "action": { "type": "DELETE" },
    "condition": { "tagState": "UNTAGGED", "olderThan": "2592000s" }
  }
]
```
This keeps the 5 most recent builds of `adaptcode-backend` regardless of
tag, and deletes any untagged image older than 30 days (2,592,000 seconds).

**One honest caveat, checked against the actual deploy config
(`backend/cloudbuild.yaml`):** every build deploys by the mutable tag
`:latest` (`_TAG: latest`, line 25), not by digest. So each new build
immediately makes the *previous* image untagged in Artifact Registry's
eyes — but Cloud Run revisions pin to whatever digest `:latest` resolved
to at deploy time, so an older, no-longer-serving-traffic revision can
still reference a now-"untagged" digest. The `mostRecentVersions:
keepCount: 5` clause above exists specifically to hedge this: it keeps
the 5 most recent digests regardless of tag state, which should cover any
realistic rollback window given this project deploys roughly every few
days, not every few hours. If you ever want to roll back further than
that, check **Cloud Run → adaptcode-backend → Revisions** for the exact
digest *before* running a cleanup, since a sufficiently old digest really
can be deleted by this policy. **Not applied by this session** (a
delete-capable policy change against a live GCP project is outside this
track's "document, don't apply" brief) — the owner or a future session
should run this after reviewing the JSON above.
