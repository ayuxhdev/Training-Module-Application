# V1 integration checkpoint

**Updated:** 26 December 2026 (historical 27 November 2026 PR #2 baseline preserved below).

V1 application development and production hardening are complete on `origin/main` (`5c461cf`) and `origin/integration-v2` (`75a41c7`). Local commit `e7da738` (new `production-checks` CI job and `EMAIL_BACKEND` fix) awaits push and GitHub Actions verification. Physical QA for RC `5c461cf`, production deployment, release signing, and employee rollout remain pending.

## Current status & verified evidence

| Scope | Status | Revision / Evidence |
|---|---|---|
| `origin/main` (PR #13) | **Completed & CI-verified** | `5c461cf79b4283d6558d5f4742145bd2325aab39` — [push CI run `51769429593`](https://github.com/ayuxhdev/Training-Module-Application/actions/runs/51769429593) (all 3 required jobs green) |
| `origin/integration-v2` (production hardening) | **Completed & CI-verified** | `75a41c71b8f1247ebaa5cb0fad5f14568e75b7ab` — [PR CI run `51779639418`](https://github.com/ayuxhdev/Training-Module-Application/actions/runs/51779639418) (all 3 required jobs green: `Django MySQL Tests`, `Role requirement isolated MySQL`, `Required CI checks`) |
| Local `integration-v2` (`production-checks` CI gate & `EMAIL_BACKEND` fix) | **Committed locally; CI unverified** | `e7da7386ed6d9f9d6f884f5ba77fd9dac3c4d0e3` (ahead 1 of `origin/integration-v2`). Verified locally database-free (`66/66` tests, `config.production` deploy check exit 0). Awaits push and GitHub Actions execution (first live run of `gunicorn==27.0.1` Linux install, WeasyPrint import, and `pip-audit==2.10.1`). |
| RC `5c461cf` hands-on QA | **Pending physical QA** | Cutover prepared to `gardens_training_qa_6800945` and `app-debug-rc-5c461cf.apk`; web & physical Android acceptance remain pending. |
| Production deployment & signing | **Pending infrastructure / operator gates** | See [production launch gates](#production-launch-gates) below. |
| Deferred features | **Deferred (out of V1)** | Hindi/Devanagari server-generated PDF shaping, general guarded Run 5 profile, iOS, and post-V1 roadmap features. |

Raw test/skip totals inside recent GitHub Actions job logs require authenticated access (`HTTP 403` unauthenticated). The active product role model uses **three roles** (`Administrator`, `Manager`, `Employee`, with HR/MD/authoring granted via permissions); six migration-seeded Django permission groups (`Administrator`, `Training Coordinator`, `Manager`, `Trainer`, `Supervisor`, `Employee`) remain in the schema for compatibility.

## Historical baseline — 27 November 2026 (PR #2)

| Scope | Result | Evidence |
|---|---|---|
| GitHub main | PR #2 merged as `d3244e1f2c9b668f78cdf9b898c382ec5416814e` | [Merged PR #2](https://github.com/ayuxhdev/Training-Module-Application/pull/2) |
| Corrected PR | Required aggregate, ordinary and isolated MySQL jobs passed for `15f625f2aed1450aa0eb1918e79c16cac8b1e1ce` | [PR CI run](https://github.com/ayuxhdev/Training-Module-Application/actions/runs/45967472818) |
| Merged main | Ordinary Django MySQL suite ran 1,750 tests with 55 skips and zero failures or errors. Django checks, migration drift check, JavaScript tests, Flutter analysis/tests and the debug APK build passed. The isolated profile passed 53 tests, including its six required concurrency scenarios. The aggregate passed. | [Main CI run](https://github.com/ayuxhdev/Training-Module-Application/actions/runs/45969119241) |
| Manual acceptance | Operator-confirmed physical Android QA passed. Authenticated website functional and security QA passed 7/7. | Operator checkpoint |
| Review | The operator confirmed CodeRabbit clean on the final reviewed changes. | Operator checkpoint |

The [original CI run](https://github.com/ayuxhdev/Training-Module-Application/actions/runs/45952801141)
reported 14 failures and 14 errors. The corrected PR addressed all 28 outcomes.
The six role-requirement concurrency scenarios in the isolated profile are
separate from JWT refresh/logout concurrency in the ordinary suite.

## Changes integrated

- **27 November 2026 baseline (PR #2):**
  - Protected browser and Android playback, including server-authoritative progress,
    session checks and anti-skip behavior. Completed-assignment replay is protected
    and read-only. Android fullscreen restores the prior orientation policy on exit
    while preserving screen-capture protection.
  - Consistent Flutter assignment deadlines, readable long certificate identifiers,
    web and mobile branding, and layout corrections for Dashboard, Employee Profile
    and Notifications.
  - Malformed password-change requests return HTTP 400 before account or token
    changes. Incomplete assessment drafts remain editable. Freeze requires at least
    two answer options with exactly one correct answer, and publication requires a
    frozen revision. Scoring and authorization remain server-side.
  - Corrected MySQL race synchronization, duplicate-create savepoint fixtures,
    synchronous audit assertions, notification timestamps and UI regressions.
  - Recovery instructions use the verified database backup bundle and private-media
    checks. Application-only rollback has a compatibility gate. Data restoration
    uses a separate schema and separate private media, and a failed recovery leaves
    writers and timers stopped.
- **Through PR #13 (`5c461cf`) and production hardening (`75a41c7`):**
  - Sequential module progression, required/optional module quiz authoring, precise fractional-duration video completion and recovery, learner workspace layout (video left / independently scrollable module sidebar right), grouped quizzes, and continuous post-quiz navigation on website and Android.
  - Production profile validation for `LOGIN_LIMIT_TRUSTED_PROXIES` and `CERTIFICATE_ENGLISH_PDF_VERIFIED`, fresh uncached `utf8mb4` `NO PAD` username collation validation in `production_preflight`, Nginx `2050m` upload regex covering all 7 upload routes (including 3 unified builder routes), aligned Gunicorn `gthread` (`27.0.1` pinned in `requirements-production.txt`) and Nginx timeouts, systemd `%%` escaping, non-`always` static `Cache-Control`, journald logging docs, and Linux PDF runtime libs.
- **Local unpushed commit (`e7da738`, CI unverified):**
  - Added dedicated `production-checks` CI job (`requirements-production.txt`, `pip check`, Gunicorn/WeasyPrint imports, DB-free `config.production` deploy check, isolated `pip-audit==2.10.1`) wired into `required-checks`, and replaced Django 5.2-ignored `MAILERS` with `EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'`.

Hindi/Devanagari certificate PDF shaping and the broader Run 5 remain deferred.
The passing isolated role-requirement profile (53 tests at PR #2; dynamically 54 tests on current `integration-v2`, including all six mandatory concurrency scenarios) is separate from Run 5.

## Production launch gates

1. Obtain management approval, the hosting budget, a release owner and a rollout
   window. Prepare the company-controlled GitHub repository, configure CI and
   review protections, and verify the exact approved release revision there.
2. Procure and harden the VPS. Configure restricted SSH, firewall rules, service
   identities, Gunicorn, Nginx, DNS and trusted HTTPS for
   `training.gardensneed.com`.
3. Provision a separate production MySQL schema with least-privilege runtime,
   migration and backup accounts, and private production media. Keep the original
   development database and isolated QA database separate. Exclude synthetic QA
   users, training data and fixtures from production.
4. Configure production secrets and settings. Verify proxy trust, request-size
   limits, authentication throttles and authorized byte-range playback. Apply
   approved migrations, collect static files, and verify the hashed static
   manifest and the favicon through production HTTPS. Run production preflight.
5. Verify automated database and private-media backups, retention and alerts.
   Rehearse actual recovery in an isolated schema and media root. Record rollback
   compatibility and failure behavior before opening traffic.
6. Put Android signing credentials under company control with restricted access
   and recovery procedures. Build and verify the signed production APK using
   `API_BASE_URL=https://training.gardensneed.com`. Record its version, hash and
   signing certificate. The CI debug build is integration evidence.
7. Sign off production smoke tests for authentication, role boundaries, core
   training, authorized video, assessments, certificates and notifications.
   Approve employee onboarding, support ownership and phased internal rollout.

See the [canonical roadmap](ROADMAP.md),
[production runbook](V1_RELEASE_RUNBOOK.md), [operations procedures](M20_OPERATIONS.md)
and [testing guide](TESTING.md).
