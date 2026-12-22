# Disabling Sidekiq workers

## Incident Quick Reference

In case of an incident caused by a misbehaving sidekiq worker, here's the immediate actions you should take.

1. Identify which sidekiq job class (worker) is causing the incident.

The [sidekiq: Worker Detail dashboard](https://dashboards.gitlab.net/d/sidekiq-worker-detail/sidekiq3a-worker-detail) may be helpful in checking a worker's enqueue rate, queue size, and summed execution time spent in shared dependencies like the DB.

2. Bring in the worker's owning team and the IMOC now, not after you have tried everything else. Dropping needs approval from both. See [Find the owning team](#find-the-owning-team).

3. Check how much room the Redis shard has left, **before** choosing between defer and drop. See [Decision gate: defer or drop](#decision-gate-defer-or-drop).

4. Defer execution of all jobs of that class, or drop them, using either:

- Chatops:

```shell
# defer: jobs are rescheduled, nothing is removed
/chatops gitlab run feature set run_sidekiq_jobs_Example::SlowWorker false --ignore-feature-flag-consistency-check --ignore-production-check

# drop: jobs are discarded and are not recoverable
/chatops gitlab run feature set drop_sidekiq_jobs_Example::SlowWorker true --ignore-feature-flag-consistency-check --ignore-production-check
```

- Rails console (use this if ChatOps is unavailable):

```ruby
# defer
Feature.disable(:"run_sidekiq_jobs_Example::SlowWorker")

# drop
Feature.enable(:"drop_sidekiq_jobs_Example::SlowWorker")
```

Deferring causes sidekiq workers to defer (rather than execute) all jobs of that class, including jobs currently waiting in the queue, as each job is picked up. This should provide some immediate relief to the database and other shared dependencies, but it does not remove anything from Redis and it does not stop jobs that are already running.
The details below give more background and show how to revert this (either instantly or gradually, depending on your needs).

## Decision gate: defer or drop

Deferring protects the database and other downstream services. It does **not** protect Redis: deferred jobs are rescheduled into Redis, so the backlog stays in memory (and the scheduled set grows).

Check the memory and CPU of the Redis shard that holds the worker's jobs. Use the shard of the **worker you are about to defer or drop**: find it from the worker's `destination_shard_redis` label (see the [deployment to shard table](../redis-sidekiq/alerts/component_saturation_slo_out_of_bounds:redis_memory.md#troubleshooting)) and look at the [redis-sidekiq: Overview](https://dashboards.gitlab.net/d/redis-sidekiq-main/redis-sidekiq-overview) dashboard.

Judge memory as a share of the node's memory, not as an absolute number, because the Redis deployments differ in size (see `machine_types` in [config-mgmt `environments/gprd/variables.tf`](https://gitlab.com/gitlab-com/gl-infra/config-mgmt/-/blob/main/environments/gprd/variables.tf)). Use the existing saturation definitions as the reference points, since their values can change:

- Memory: the [`redis_memory`](https://gitlab.com/gitlab-com/runbooks/-/blob/master/libsonnet/saturation-monitoring/redis_memory.libsonnet) saturation point, with a soft and a hard SLO. The paging alert fires at the hard SLO.
- CPU: the [`redis_primary_cpu`](https://gitlab.com/gitlab-com/runbooks/-/blob/master/libsonnet/saturation-monitoring/redis_primary_cpu.libsonnet) saturation point, where 1.0 means the single Redis thread is fully busy.

| Redis shard state                                                                                   | What to do                                                                                                                                                                                                                                                                                                                                                                                                                   |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Memory and CPU well below their soft SLOs                                                           | Deferring is acceptable. Keep watching memory; if it keeps climbing, move to the next row.                                                                                                                                                                                                                                                                                                                                   |
| Memory approaching or past its soft SLO, or CPU approaching its soft SLO                            | **Defer, and start evaluating a drop; dropping is not the default here.** With the owning team and the IMOC, assess the impact of dropping the backlog (what is lost, what state is left, how it is cleaned up), so that a decision can be made quickly if the shard reaches the hard SLO, where the window is short. Do not wait for deferral to "work".                                                                    |
| Memory approaching its hard SLO (the alert pages), CPU at or near its hard SLO, or clients dropping | **Set the drop flag now**, with approval from the owning team and the IMOC, before trying anything else. Expect the [admin API queued-job removal](runaway-sidekiq-backlog.md#removing-queued-jobs-for-a-user-or-worker-with-the-admin-api) to return HTTP 500: Redis may need recovery (for example a node reset) before queued jobs can be removed. See [Redis is degraded](runaway-sidekiq-backlog.md#redis-is-degraded). |

For `queues_shard_quarantine`, which runs on Memorystore with `noeviction`, judge memory against `maxmemory` and see the [quarantine shard runbook](../memorystore-redis-sk-quarantine/README.md).

See [What each mitigation does](runaway-sidekiq-backlog.md#what-each-mitigation-does) for what defer, drop and the admin API do and when a job is affected.

## Find the owning team

Dropping jobs can leave data inconsistent, so involve the owning team and the IMOC as soon as you begin mitigating. Both need to approve a drop, and evaluating its impact early keeps the decision from being delayed.

1. Find the worker's `feature_category` in [app/workers/all_queues.yml](https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/workers/all_queues.yml) (or [ee/app/workers/all_queues.yml](https://gitlab.com/gitlab-org/gitlab/-/blob/master/ee/app/workers/all_queues.yml)).
1. Map the category to its stage group, Slack channel and engineering manager with the [handbook categories lookup](https://handbook.gitlab.com/handbook/product/categories/lookup/), which is built from [data/stages.yml](https://gitlab.com/gitlab-com/www-gitlab-com/-/blob/master/data/stages.yml). The lookup shows only one group per category, but a category can belong to more than one group. If more than one group lists it under `categories:` in `data/stages.yml`, ask in the incident channel which group owns the worker.
1. Contact that group through its Slack channel or by pinging its engineering manager in the incident channel, and ask: *Can the queued jobs for this worker be discarded safely? What state is left behind? How is it cleaned up afterwards?*

If the owning team cannot be reached, or cannot give an answer before the shard reaches the hard SLO described in the [decision gate](#decision-gate-defer-or-drop), the IMOC decides. Record who approved the drop and what state may need cleaning up.

## Details

During an incident, some runaway worker instances could saturate infrastructure resources (database and database connection pool).
If we let these workers to keep running, the entire system performance can be significantly impacted. Workers can be deferred to prevent such extreme cases, more development details can be found [here](https://docs.gitlab.com/development/sidekiq/#deferring-sidekiq-workers).

Sidekiq workers can be deferred in two ways, automatically based on database health check (opt-in per worker) or on-demand using feature flags (for all workers). If an incident is ongoing and you need to stop the worker from running immediately, refer to the [Using feature flags via ChatOps](#1-using-feature-flags-via-chatops) section below.

### 1. Using feature flags via ChatOps

We have a mechanism to defer jobs from a Worker class by disabling a feature flag `run_sidekiq_jobs_{WorkerName}` via ChatOps.

Because there is [overhead](#disabling-the-skipjobs-middleware) in checking the feature flag for each worker, the default is that jobs are enabled and the feature flags do not exist.

There are two feature flags that can be used to modify worker behavior:

| Feature flag                     | Effect                   | Default state |
|----------------------------------|--------------------------|---------------|
| `run_sidekiq_jobs_{WorkerName}`  | Defer jobs when disabled | Enabled       |
| `drop_sidekiq_jobs_{WorkerName}` | Drop jobs when enabled   | Disabled      |

By default, jobs are **delayed for 5 minutes** indefinitely until the feature flag is enabled. The delay can be set via
setting environment variable `SIDEKIQ_DEFER_JOBS_DELAY` in seconds.

Be aware that having massive backlog of deferred jobs to be run all at once may cause thunderring herd which blocks other workers in the queue.
We've seen this happened during [incident 14758](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/14758#note_1426042281) on 2023-06-07.

If we could get away with not processing the backlog jobs at all, we can [drop the jobs](#dropping-jobs-using-feature-flags-via-chatops) entirely instead of deferring them.

The `WorkerName` portion of the feature flag name is the fully qualified ruby class, with no escaping for the colons.  For example, [job class `Users::TrackNamespaceVisitsWorker`](https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/workers/users/track_namespace_visits_worker.rb) would be controlled by feature flag `run_sidekiq_jobs_Users::TrackNamespaceVisitsWorker`.

Refer to the flowchart below to better understand the scenarios between dropping and deferring jobs. Start with the [decision gate](#decision-gate-defer-or-drop): deferring is fine below the soft SLO, and at the soft SLO while you evaluate a drop with the owning team and the IMOC. At the hard SLO, set the drop flag first.

```mermaid
flowchart TD
    start[Misbehaving worker identified] --> owner[Contact the owning team and the IMOC]
    owner --> redis?{Redis shard state? See the decision gate}
    redis? --> |well below soft SLO| defer_jobs[Defer jobs]
    redis? --> |at or near soft SLO| evaluate[Defer, and evaluate a drop with the owning team and the IMOC]
    evaluate --> defer_jobs
    redis? --> |at or near hard SLO| can_drop_now?{Do the owning team and the IMOC approve dropping?}
    can_drop_now? --> |yes| drop
    can_drop_now? --> |owning team unreachable, or no answer by the hard SLO| imoc[IMOC decides: drop, or agree another plan]
    imoc --> drop
    defer_jobs --> defer[Disable run_sidekiq_jobs_SlowWorker FF]
    defer --> wait((Wait for SlowWorker to be fixed, watch Redis memory))
    wait --> redis?
    wait --> can_drop?{Can we drop the backlog jobs from SlowWorker?}
    can_drop? --> |yes, drop backlogs| drop[Enable drop_sidekiq_jobs_SlowWorker FF]
    drop --> monitor[<a href='https://dashboards.gitlab.net/d/sidekiq-worker-detail/sidekiq-worker-detail?orgId=1&viewPanel=2019205131'>Monitor Skipped Jobs dashboard</a>]
    monitor --> stabilized?((Wait until rate of dropped jobs stabilized))
    stabilized? --> stop_defer[Disable drop_sidekiq_jobs_SlowWorker FF]
    stop_defer --> |progressively rolls out execution| release_10
    can_drop? --> |no, slowly process backlogs| release_10[Enable run_sidekiq_jobs_SlowWorker FF to 10%]
    release_10 --> release_50[Enable run_sidekiq_jobs_SlowWorker FF to 50%]
    release_50 --> full_release[Fully enable run_sidekiq_jobs_SlowWorker FF]
    full_release --> normal([Jobs are running normally])
```

The implementation can be found at [SkipJobs Sidekiq server middleware](https://gitlab.com/gitlab-org/gitlab/-/blob/master/lib/gitlab/sidekiq_middleware/skip_jobs.rb).

More details can be found [here](https://docs.gitlab.com/development/feature_flags/#deferring-sidekiq-jobs)

#### Example

When the feature flag is set to true, 100% of the jobs will be deferred. Then, we can also use **percentage of actors** rollout (an actor being each execution of job)
to progressively let the jobs processed. For example:

```shell
# not running any jobs, deferring all 100% of the jobs
/chatops gitlab run feature set run_sidekiq_jobs_SlowRunningWorker false --ignore-feature-flag-consistency-check

# only running 10% of the jobs, deferring 90% of the jobs
/chatops gitlab run feature set run_sidekiq_jobs_SlowRunningWorker --actors 10 --ignore-feature-flag-consistency-check

# running 50% of the jobs, deferring 50% of the jobs
/chatops gitlab run feature set run_sidekiq_jobs_SlowRunningWorker --actors 50 --ignore-feature-flag-consistency-check

# back to running all jobs normally
/chatops gitlab run feature delete run_sidekiq_jobs_SlowRunningWorker --ignore-feature-flag-consistency-check
```

Note that `--ignore-feature-flag-consistency-check` is necessary as it bypasses the consistency check between staging and production.
It is totally safe to pass this flag as we don't need to turn on the feature flag in staging during an incident.

To ensure we are not leaving any worker being deferred forever, check all feature flags matching `run_sidekiq_jobs`:

```shell
/chatops gitlab run feature list --match run_sidekiq_jobs
````

#### Production check in ChatOps

Setting a feature flag in production triggers a production check by default (noted by the ChatOps response `Production check initiated, this may take up to 300 seconds ...`).
This production check might fail in case of:

- Incidents with ~"blocks feature-flags"
- CRs with ~"blocks feature-flags"
- The health of different services using the following [query](https://dashboards.gitlab.net/explore?schemaVersion=1&panes=%7B%22ekx%22:%7B%22datasource%22:%22mimir-gitlab-gprd%22,%22queries%22:%5B%7B%22refId%22:%22A%22,%22expr%22:%22gitlab_deployment_health:service%7Benv%3D%5C%22gprd%5C%22%7D%22,%22range%22:true,%22instant%22:true,%22datasource%22:%7B%22type%22:%22prometheus%22,%22uid%22:%22mimir-gitlab-gprd%22%7D,%22editorMode%22:%22code%22,%22legendFormat%22:%22__auto%22%7D%5D,%22range%22:%7B%22from%22:%22now-6h%22,%22to%22:%22now%22%7D%7D%7D&orgId=1)
- If production canary is up

In this case, we can use `--ignore-production-check` in case the ongoing incident itself has ~"blocks feature-flags":

```shell
/chatops gitlab run feature set run_sidekiq_jobs_SlowRunningWorker false --ignore-feature-flag-consistency-check --ignore-production-check
```

## Dropping jobs using feature flags via ChatOps

Similar to deferring the jobs, we could enable `drop_sidekiq_jobs_{WorkerName}` FF (disabled by default) to drop the jobs entirely (removed from the queue).

Example:

```shell
# drop all jobs
/chatops gitlab run feature set drop_sidekiq_jobs_SlowRunningWorker true --ignore-feature-flag-consistency-check

# back to running all jobs normally
/chatops gitlab run feature delete drop_sidekiq_jobs_SlowRunningWorker --ignore-feature-flag-consistency-check
```

Note that `drop_sidekiq_jobs` FF has precedence over the `run_sidekiq_jobs` FF. This means when `drop_sidekiq_jobs` FF is enabled and `run_sidekiq_jobs` FF is disabled,
`drop_sidekiq_jobs` FF takes priority, thus the job is dropped. Once `drop_sidekiq_jobs` FF is back to disabled, jobs are then deferred due to `run_sidekiq_jobs` still disabled.

### 2. Based on database health check

Batched background migrations framework has a [throttling mechanism](https://docs.gitlab.com/development/database/batched_background_migrations/#throttling-batched-migrations) based on certain database health indicators, the same is extended for Sidekiq workers too.

On getting a stop signal from any of those health indicators, the sidekiq worker will be deferred (by default for 5 seconds). To enable this automatic deferring each worker should explicitly opt-in by calling `defer_on_database_health_signal` with appropriate parameters.

Example: [MR!127732](https://gitlab.com/gitlab-org/gitlab/-/merge_requests/127732)

#### Possible downside

With increased number of workers opting in for this, there can be an overload on database health check indicators. Current [indicators](https://gitlab.com/gitlab-org/gitlab/-/tree/master/lib/gitlab/database/health_status/indicators) query database and the prometheus to determine the overall health, there is an [issue!413961](https://gitlab.com/gitlab-org/gitlab/-/issues/413961) opened to cache the indicator results to make the process more performant.

#### Controlling indicator checks using feature flags

Each indicator has it's own feature flag (eg: [db_health_check_wal_rate](https://gitlab.com/gitlab-org/gitlab/-/blob/master/lib/gitlab/database/health_status/indicators/wal_rate.rb#L11)). They can be disabled to allow the sidekiq worker to ignore that particular indicator, but please be aware that those FFs are not worker specific (i.e: it applies to all opted in workers and batched background migrations).

## Disabling the SkipJobs middleware

The [SkipJobs Sidekiq server middleware](https://gitlab.com/gitlab-org/gitlab/-/blob/master/lib/gitlab/sidekiq_middleware/skip_jobs.rb)
introduces overhead for checking feature flag first (`Feature.enabled?`) before running every job.

The overhead includes:

- 1 DB call per worker per hour ([since Redis cache TTL is 1 hour](https://gitlab.com/gitlab-org/gitlab/-/blob/47c8eca764c926ecdf0897f7b992353bb231b7c1/lib/feature.rb#L303))
- 1 Redis call per pod per worker per minute ([since thread local cache TTL is 1 minute](https://gitlab.com/gitlab-org/gitlab/-/blob/47c8eca764c926ecdf0897f7b992353bb231b7c1/lib/feature.rb#L310-310))

If the overhead turns out significantly impacting all workers performance, we can disable the middleware
by setting the environment variable `SIDEKIQ_SKIP_JOBS` to `false` or `1` and restart the Sidekiq pods.

## Observability

### Logging

- Instead of `done` or `fail`, jobs deferred will have 'job_status' as `deferred` and jobs dropped will have `dropped`.
- `job_deferred_by` will have `feature_flag` or `database_health_check` as its value based on which mechanism deferred the job.
- `deferred_count` field increases whenever a job is deferred.

### Alert

Whenever a job is skipped (deferred or dropped), a counter `sidekiq_jobs_skipped_total` is incremented. An alert will fire
if jobs are being deferred consecutively for a long period of time (currently 3 hours). This alert helps to
prevent when jobs are unintentionally being skipped for a long time (i.e. when someone forgets to remove
the feature flag).

The dashboard for this alert can be found at [sidekiq: Worker Detail](https://dashboards.gitlab.net/d/sidekiq-worker-detail/sidekiq-worker-detail?orgId=1&viewPanel=2019205131).
Note that skipped jobs are still counted in the [Execution Rate (RPS)](https://dashboards.gitlab.net/d/sidekiq-worker-detail/sidekiq-worker-detail?orgId=1&viewPanel=3168042924)
panel.
