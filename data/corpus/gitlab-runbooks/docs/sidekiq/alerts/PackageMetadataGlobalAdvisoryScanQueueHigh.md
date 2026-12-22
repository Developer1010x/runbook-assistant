# PackageMetadataGlobalAdvisoryScanQueueHigh

## Overview

`PackageMetadata::GlobalAdvisoryScanWorker` scans projects for each new or changed advisory and writes their vulnerabilities to the `sec` database. It runs 10 scans at a time. The rest wait in its concurrency limit queue, oldest first.

The alert fires when that queue has held more than 3,000 jobs for 30 minutes.

Nothing is lost while the queue is backed up. Every queued scan still runs, but later. New vulnerability findings from advisories reach projects only after the queue drains, so a large queue delays them by days.

The queue backs up for two reasons, often at the same time:

- A large batch of advisories, for example a CNA publishing many CVEs at once, or a v3 advisory snapshot.
- Slower scans, when advisories affect many more SBOM occurrences than usual. Each scan then holds a slot for minutes instead of seconds.

What to do: check whether the queue drains on its own. If it does not, make sure the skip flags are on, then raise the limit for a while with a ChatOps override and watch the `sec` database. See [Troubleshooting](#troubleshooting).

## Services

- [Sidekiq service overview](../README.md)
- [Sidekiq concurrency limit](../sidekiq-concurrency-limit.md)
- Owner: group::composition analysis, Slack `#g_ast-composition-analysis`

## Metrics

The alert reads `sidekiq_concurrency_limit_queue_jobs{worker="PackageMetadata::GlobalAdvisoryScanWorker"}`. This is the number of jobs waiting in the worker's concurrency limit queue, exported by `ConcurrencyLimitSampler` in Sidekiq. The threshold is 3,000. From 2026-08-13 to 2026-11-11, the highest value was 2,316.

Normally the queue grows after each advisory import and empties within hours.

## Alert Behavior

- The alert is `s4` and evaluates in gprd only. It goes to `#g_ast-composition-analysis-alerts` and does not page.
- It is expected after large advisory batches. A batch that drains within a day needs no action.

## Severities

- Impact: new vulnerability findings from continuous vulnerability scanning reach GitLab.com projects late. Findings that already exist are not affected.
- Incident severity: usually `S4`. Raise it when the oldest queued job has waited for days and the queue keeps growing. The December 2026 incident was `S2`.

## Verification

Queue size, bridged over the sampler handoff:

```promql
max by (env, environment) (
  max_over_time(sidekiq_concurrency_limit_queue_jobs{env="gprd", worker="PackageMetadata::GlobalAdvisoryScanWorker"}[5m])
)
```

Running jobs against the limit:

```promql
max by (env) (sidekiq_concurrency_limit_current_concurrent_jobs{env="gprd", worker="PackageMetadata::GlobalAdvisoryScanWorker"})
max by (env) (sidekiq_concurrency_limit_current_limit{env="gprd", worker="PackageMetadata::GlobalAdvisoryScanWorker"})
```

Dashboard: [Sidekiq worker concurrency detail](https://dashboards.gitlab.net/d/sidekiq-concurrency/sidekiq-worker-concurrency-detail?var-environment=gprd&var-worker=PackageMetadata::GlobalAdvisoryScanWorker).

Kibana, `pubsub-sidekiq-inf-gprd` index:

- Worker job lines, with the queue estimate in `json.concurrency_limit_queue_size_estimate` and the scan time in `json.duration_s`:

  ```plaintext
  json.class: "PackageMetadata::GlobalAdvisoryScanWorker"
  ```

- Scans queued by advisory ingestion: `json.message: "Queued scan for advisory"`.

## Recent changes

- [Worker history](https://gitlab.com/gitlab-org/gitlab/-/commits/master/ee/app/workers/package_metadata/global_advisory_scan_worker.rb)

## Troubleshooting

1. **Is it draining?** Compare the queue now with 6 hours ago, and count `json.message: "Queued scan for advisory"` per hour. A falling queue, or a batch that has stopped arriving, needs no action.
1. **Did scans get slower?** Check `json.duration_s` on the worker's `done` lines. A median over a minute means each slot now does far fewer scans an hour.
1. **Are the skip flags on?** Both skip repeated scans of the same advisory:

   ```text
   /chatops gitlab run feature get skip_unchanged_advisory_scans --production
   /chatops gitlab run feature get skip_redundant_advisory_scans --production
   ```

   When they are on, the logs show `Skipped scan for unchanged advisory` (at ingestion) and `Skipped scan for already scanned advisory` (in the worker).
1. **Is the `sec` database under strain?** Check for failed vulnerability writes:

   ```plaintext
   json.message: "Failed to create vulnerabilities on advisory ingestion" and json.error: "statement timeout"
   ```

   Also check `json.message: "Incomplete advisory scan"`. An incomplete scan is dropped and runs again from a later copy of the advisory.

## Possible Resolutions

- **Skip flags off:** turn on `skip_unchanged_advisory_scans` first, then `skip_redundant_advisory_scans`. The worker only skips when both are on.

  ```text
  /chatops gitlab run feature set skip_unchanged_advisory_scans true --production
  /chatops gitlab run feature set skip_redundant_advisory_scans true --production
  ```

- **Queue not draining:** raise the limit with a [temporary ChatOps override](../sidekiq-concurrency-limit.md#temporary-chatops-override). Start at 40, with a TTL of one day:

  ```text
  /chatops gitlab run sidekiq concurrency-limit set PackageMetadata::GlobalAdvisoryScanWorker 40 --ttl 86400 --production
  ```

  Watch the failed vulnerability writes above. In December 2026, a limit of 100 caused statement timeouts on vulnerability writes and more incomplete scans within 3 hours, while 30 to 50 held. Lower the limit if statement timeouts climb.

  The TTL is at most one day. Run `set` again each day until the queue is empty, then let the override expire or `reset` it.
- **v3 snapshot backlog:** disabling `sync_v3_advisories` stops new v3 snapshot scans from being queued:

  ```text
  /chatops gitlab run feature set sync_v3_advisories false --production
  ```

## Dependencies

- The `sec` database, where scans write vulnerabilities.
- Redis concurrency limit queue (`memorystore-redis-concurrency-limit`).
- Advisory ingestion (`PackageMetadata` sync), which queues the scans.

## Escalation

- `#g_ast-composition-analysis` for the scans, the skip flags and the limit.

## Definitions

- [Alert definition](../../../mimir-rules/gitlab-gprd/sidekiq/package-metadata-global-advisory-scan-alerts.yml) and [unit tests](../../../test/mimir-rules/package-metadata-global-advisory-scan-alerts_test.yml).
- [Update the template used to format this playbook](https://gitlab.com/gitlab-com/runbooks/-/edit/master/docs/template-alert-playbook.md)

## Related Links

- [Related alerts](./)
- [Incident: GlobalAdvisoryScanWorker queue backed up, December 2026](https://gitlab.com/gitlab-org/gitlab/-/work_items/645633)
- [Make advisory scanning scale so the queue does not back up](https://gitlab.com/gitlab-org/gitlab/-/work_items/647263)
