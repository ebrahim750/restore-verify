# restore-verify

Prove your backups are restorable, automatically. Every run takes the newest
backup, restores it into a disposable container, verifies the restored system
actually answers, and records how long it took.

A backup nobody has restored is a hypothesis. This turns it into a measurement
with a pass/fail history behind it.

## Why this exists

Backups fail in ways that monitoring never catches: the dump is truncated, the
cron stopped three weeks ago, the archive restores but the database is empty,
the site comes up but the media files are missing. All of those look perfect
right up until the day you need them.

The only way to know is to restore — regularly, automatically, and against a
target that is thrown away afterwards so it can never contaminate production.

## What a drill does

```
backup store          ephemeral target            verification
┌──────────────┐      ┌──────────────────┐        ┌─────────────────┐
│ latest set   │─────▶│ container (new)  │───────▶│ SQL: row counts │
│  db.sql.gz   │      │  mysql / postgres│        │ Files: present  │
│  files.tar.gz│      │  restored into   │        │ HTTP: responds  │
│  manifest    │      └────────┬─────────┘        └────────┬────────┘
└──────────────┘               │                          │
        checksums verified     └──── destroyed ◀──────────┘
                                                   RTO / RPO recorded
```

1. **Resolve** the newest backup for the target and verify its SHA-256 manifest.
2. **Start** a throwaway database container, published on loopback only.
3. **Restore** the dump into it and unpack the file archive.
4. **Gate** on health checks, retrying as a group until the timeout — a restored
   app legitimately 502s for a few seconds while its caches warm.
5. **Tear down** unconditionally, including on failure.
6. **Record** RTO, RPO and per-check results to SQLite history.

## Quick start

```bash
git clone https://github.com/ebrahim750/restore-verify
cd restore-verify
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"

# generate a synthetic backup set, then drill it
python scripts/make_sample_backup.py
rv run --config configs/example.yaml
```

Requires Docker. Verified against Docker 29.x and MySQL 8.4.

## Output

Verified end to end on Docker 29.8.1 against a real `mysql:8.4` container, restoring
from the synthetic fixtures in `scripts/make_sample_backup.py`:

```
simplyit-wp: PASS (RTO 68.7s, RPO 6.0h)

## simplyit-wp — PASS

| Metric | Value |
|---|---|
| RTO (time to restored + verified) | 1m 08s |
| RPO (age of the backup used) | 6h 00m |
| Backup timestamp | 2026-11-26T10:54:13+00:00 |

| Check | Result | Detail |
|---|---|---|
| posts-present | PASS | 50 rows >= 10 |
| wp-config | PASS | /var/www/html/wp-config.php present |
```

Those numbers come from synthetic fixtures, not a production dataset — a real
site with a 2 GB database will take longer. The point is that the pipeline is
measuring something real: container start, database restore, archive unpack and
verification all happened, and teardown followed.

Exit code is `0` only when every target passes, so this drops into cron or CI
as a health gate rather than a report nobody reads.

## History

```bash
rv history --config configs/example.yaml --limit 12
```

| Started | Target | Result | RTO | RPO | Note |
|---|---|---|---|---|---|
| 2026-11-26 08:14 | zati-portal | PASS | 41s | 6.0h | |
| 2026-11-19 08:14 | zati-portal | FAIL | — | 6.1h | web-responds: unreachable |

The trend is the point. One green run means little; twelve in a row, with RTO
flat as the dataset grew, is evidence you can show a client or an auditor.

## Configuration

```yaml
backup_root: ./examples/backups
history_path: ./restore-history.db
verify_checksums: true

targets:
  - name: zati-portal
    db:
      engine: mysql          # or postgres
      image: mysql:8.4
      environment:
        MYSQL_ROOT_PASSWORD: drill-only-password
        MYSQL_DATABASE: zati
    files:
      extract_to: /var/www/html
    health_timeout_s: 180
    checks:
      - type: sql
        name: members-present
        query: "SELECT COUNT(*) FROM members"
        min_rows: 500
      - type: file
        path: /var/www/html/artisan
      - type: http
        url: "http://127.0.0.1:{port}/healthz"
        body_contains: ok
```

Check types: `sql`, `http`, `file`, `command`.

### Backup layout expected

```
<backup_root>/<target>/<timestamp>/manifest.json
<backup_root>/<target>/<timestamp>/db.sql.gz
<backup_root>/<target>/<timestamp>/files.tar.gz
```

`manifest.json` carries `created_at` plus a `sha256` per artifact. Checksum
verification is on by default: a corrupt archive that restores "successfully"
into an empty database is the exact failure this tool exists to catch, and the
hash is what distinguishes it from a genuinely empty dataset.

## Design notes

**Teardown is in a `finally`, not a happy path.** A drill that fails halfway is
the common case, and a leaked MySQL container will quietly fill the host's disk.
The container is removed by name with `-f` so an unresponsive target cannot
survive the run.

**RTO is measured to the first successful verification, not to teardown.** The
number a client cares about is "when is the site back", so teardown time is
excluded from the metric and reported separately by nothing at all — it happens
after the clock stops.

**Retries are grouped, not per-check.** Each attempt runs the whole check set.
Retrying one check in isolation produces confusing partial states, and the thing
being waited on — an application warming up — is not check-specific.

**The runtime is a protocol.** `RestoreRuntime` is one method wide, so the
orchestrator has no knowledge of Docker. That is what makes the failure paths
testable without a daemon, and it is how a future `ProxmoxRuntime` or
`EC2Runtime` would slot in without touching restore logic.

**Ports bind to 127.0.0.1 only.** A restore target contains production data. It
must never be reachable from the network, even on a private subnet, even for a
minute.

**Failures are named, not collapsed.** A failed run reports which check failed
and why (`3 rows, expected at least 500`) instead of "restore failed". The
difference between "the database is empty" and "the web server didn't come up in
time" is the entire diagnostic value of the exercise.

## Validation

CI runs `ruff` and `pytest` on Python 3.11–3.13. The orchestration tests use a
fake runtime, so ordering, retry behaviour, error paths and teardown are all
covered without Docker. A separate integration job drills into a real MySQL
container on a Docker-enabled runner.

```bash
pytest -q          # unit + orchestration
ruff check src tests
```

What has and has not been executed is stated in the commit that added the file,
not guessed at later.

## Roadmap

- S3 and restic backup sources behind the same `BackupSource` protocol
- Postgres restore path exercised in CI (engine code exists, not yet drilled)
- Prometheus exporter so drill age can alert when it stops running
- Slack/email notification on the first failure in a streak

## Licence

MIT
