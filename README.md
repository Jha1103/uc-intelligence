# UC Intelligence

Private deployment-only source export. Production: **https://uc-intelligence.vercel.app/**.
This is not the private research workspace or a backup of its data.

## Privacy and dataset

`release/` is a freshly constructed, verified public snapshot, not a copy of the
private SQLite file. The current release retains 1,225 provisional classifications
and analytical denominators. Sanitized statements that pass the local two-pass
risk policy are released; unresolved exceptions are withheld.
Public IDs are opaque; dates have month precision. No raw exports, private IDs,
credentials, reviewer forms, local screenshots or operational logs are included.
`resources/demo_seed/` contains one **synthetic** baseline record only.

Owner-authorized policy `uc-local-deid-v3` replaces mandatory individual approval
and corrects v2's excessive redaction. Local identifier-specific regex, original-case
spaCy parsing and contextual person-name checks remove only identifying spans,
followed by a second privacy check. Organizations, products, general locations,
prices and dates are not PII solely because NER labels them. Full-review title-case
NER, arbitrary capitalized-word/number removal and clause-wide address deletion
are disabled. The optional local runtime pins wordfreq 3.1.1 for English lexical
evidence; this is not generative rewriting and no local NER model enters Vercel.
Sensitive contexts, ambiguous/transliterated person candidates, unsupported scripts
and insufficient remaining context are withheld. The builder independently replays
screening and verifies source/text hashes, excerpt mappings, FTS and SQL counts.
Automated screening is **not human approval or guaranteed anonymization**. Private
screening receipts and exception records never enter this deployment export.
`approved_text_records` and `release_approvals` are legacy compatibility names for
integrity-authorized text, not a human-review claim; manifest `screening_policy`,
`release_screenings` and `human_approved_text_records=0` record the actual method.
Text search and Gemini interpretation use released sanitized statements only.
The synthetic evaluator still uses actual AI on predefined safe fixtures.

## Research application: Vercel Hobby preparation

Import this **private repository** into a personal Vercel **Hobby** account. Do not
upgrade to Pro, add paid integrations, or deploy the original workspace. The root
`main.py` exports the existing FastAPI application through `deploy/vercel_app.py`.
Python 3.14 and a 60-second function limit are configured. The existing redesigned
frontend is served unchanged by FastAPI. The bundle checks FTS5 at cold start.

Configure the following **server-side** environment variables in the dashboard;
never commit their values or expose them in frontend variables:

- `UC_SESSION_SECRET`: cryptographically random secret, at least 32 characters.
- `GEMINI_API_KEY`: existing key, with Google billing/paid quota **not enabled**.
- `GEMINI_MODEL`: preserve the owner's configured model.
- `UC_LIMITS_REDIS_URL`, `UC_LIMITS_REDIS_TOKEN`: a persistent Redis REST database,
  e.g. an owner-created **Upstash Free** instance. No paid plan or auto-upgrade.
- `UC_LIMITS_NAMESPACE`: stable production-specific name; every function instance
  and every redeployment must use the same name. Preview deployments need a
  different namespace or must have Gemini disabled.
- `UC_GEMINI_DAILY_BUDGET=20`, `UC_GEMINI_SESSION_BUDGET=5`,
  `UC_GEMINI_CONCURRENCY=1`: conservative deployment budgets.
- `UC_EVALUATOR_URL`: only set after the separate evaluator URL is verified.

Shared atomic counters, concurrency leases and quota cooldown protect across
function instances. Missing credentials, network failure or quota exhaustion fail
closed; there is no instance-local counter fallback. Redis receives hashed
identities and counters, never review content. Research data remains SQLite.

The bundle opens its approved snapshot read-only. Persistent updates, rollback and
operator uploads are disabled in this runtime. To update: explicitly approve the
new release locally, generate a fresh allowlisted package, verify its manifest and
checksum, replace `release/`, commit only approved files and redeploy. Old deployments
retain their immutable version. Do not use `/tmp` as a persistent research database.

Before claiming deployment, externally verify homepage/assets, health/count/version,
SQLite FTS5, filters, exact-ID navigation, charts, actual approved-evidence Gemini
requests, fallback, stale-version rejection and shared limits across instances.
Local tests are not evidence of hosted-runtime success.

## Evaluator: container preparation, not a free-hosting claim

`deploy/Dockerfile` has `research` and `evaluator` targets. The evaluator target
contains the pinned existing n8n installation and actual execution path. Expose
only its FastAPI port (8080); no n8n editor, localhost pipeline service or admin
route may be exposed. Set `UC_SERVICE_ROLE=evaluator`, a unique session secret,
the existing model/key server-side, and use a durable private `/state` volume.
Keep a single replica. The evaluator accepts no arbitrary reviews or workflows,
limits each run to two safe inputs and one actual model request, validates exact
excerpts, publishes an isolated snapshot and retrieves new evidence.

Do not deploy it to a host whose free plan cannot hold peak n8n execution memory
or preserve budget/lock state across restarts. Setting a Node heap limit is not
proof the entire process tree fits a service's memory limit. Container resource
measurements and a genuine hosted execution are still required. No free container
service has been verified for this account.

An actual complete local synthetic n8n + Gemini probe completed in 21.5 seconds
with one model request and two validated new records. Sampled aggregate process-tree
RSS peaked at 714.7 MiB and isolated run files occupied 6,966,646 bytes. This is macOS
sampling, can double-count shared pages, and is not a Linux memory guarantee. It does
not establish a safe fit within Render Free's 512MB. Start Linux testing at 1GB or
more; never upgrade to a paid plan to resolve an out-of-memory failure.

## Free-tier decision as of 2026-12-01

- **Northflank Sandbox:** current official offer is 2 services, 2 jobs, 1 database,
  up to $20/month of resources; a valid payment method is required. The owner
  declined payment-method registration. Do not provision it. Two 0.5-vCPU/1GB
  services list at $24/month before storage/egress, exceeding that allowance.
  A 0.2-vCPU/512MB research service plus a 0.5-vCPU/1GB evaluator has a lower
  indicative list value, but actual n8n peak memory and Sandbox eligibility are
  unverified. Hosting both may avoid serverless adapters, not the card requirement.
- **Oracle Always Free:** normal signup generally requires phone/card verification;
  no authenticated eligible account is available. Trial credits are not accepted
  as permanent hosting. Academy exceptions require the owner's actual eligibility.
- **Render Free:** no-card deployment can suspend at quotas instead of billing,
  but only 512MB RAM, ephemeral storage, idle spin-down after 15 minutes and 750
  shared service-hours/month. Free Postgres expires after 30 days; free Redis
  loses its state on restart. The existing n8n evaluator is not verified to fit
  512MB and its file budgets cannot safely rely on ephemeral state. Do not present
  this as a ready, durable evaluator deployment.
- **Hugging Face Spaces:** current official documentation requires a paid plan to
  create Docker/Gradio compute Spaces. CPU Basic's zero hourly price does not remove
  the paid-plan requirement. Static Spaces cannot execute n8n. Not selected.
- **GitHub Actions on demand:** standard Linux runner usage can fit GitHub Free's
  recurring included compute ($12/month, approximately 2,000 minutes at the listed
  $0.006/min rate). No-card accounts stop at quota. This can execute actual n8n
  with a bounded manual dispatch, but is **not** a continuously accessible public
  evaluator URL. Public dispatch/polling requires a separate authenticated broker,
  persistent global budgets and account-budget checks. No workflow/schedule is
  enabled and no hosted-runner usage has been started by this export.

Sources:
- https://vercel.com/docs/frameworks/backend/fastapi
- https://vercel.com/docs/functions/limitations
- https://northflank.com/pricing
- https://render.com/docs/free
- https://huggingface.co/docs/hub/spaces-overview
- https://docs.cloud.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm
- https://upstash.com/docs/redis/overall/pricing
- https://docs.github.com/en/billing/concepts/product-billing/github-actions

## Remaining owner actions

1. Authenticate a personal Vercel Hobby account and a persistent Redis REST Free
   account locally or through server-side secrets. Do not paste tokens in chat.
2. Supply explicit privacy approvals for the evidence that should be public.
3. Provide access to an eligible genuinely free container host with sufficient
   measured resources and durable security state, or approve a bounded on-demand
   GitHub Actions evaluator approach after its account allowances are checked.
4. Run external HTTP/browser acceptance and an actual hosted n8n + Gemini execution.

Existing scheduled collection stays **local and inactive**. Do not activate it
without owner approval. Approved public snapshots can be exported locally and
redeployed to Vercel; raw pending collections never enter this repository.
