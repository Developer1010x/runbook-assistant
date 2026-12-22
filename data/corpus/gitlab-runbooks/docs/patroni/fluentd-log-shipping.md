# Fluentd stopped shipping PostgreSQL logs from a Patroni host

**Use this when** PostgreSQL logs from one or more Patroni hosts are missing from Kibana, or when
`FluentdOutputBufferFull` fires for a Patroni host. Restart Fluentd when its read position has
stopped moving (Step 2). A restart doesn't touch Postgres or Patroni. Before you restart, silence the
S1 scrape alert and take a thread dump.

Detecting the gap automatically is tracked in
[production-engineering#30134](https://gitlab.com/gitlab-com/gl-infra/production-engineering/-/work_items/30134).
Paths and destinations are listed under [Reference](#reference).

## Step 1: Confirm the gap and find the affected hosts

1. In Kibana, open `pubsub-postgres-inf-gprd-*` and filter on `json.tag: "postgres.postgres_csv"`.
   Visualize the count split by `json.fqdn`. A host that is missing, or whose count drops to zero, is
   affected. Check every member of the cluster, including replicas.
1. Check the shipped record rate per host in Grafana (Explore, `mimir-gitlab-gprd`). A host at zero
   while its peers are shipping is affected:

   ```promql
   sum by (fqdn) (
     rate(fluentd_output_status_num_records_total{env="gprd", type=~"patroni.*|postgres-.*", tag="postgres.postgres_csv"}[15m])
   )
   ```

1. Check whether Fluentd's metrics endpoint is down:
   `up{env="gprd", job="scrapeConfig/monitoring/prometheus-agent-fluentd", fqdn=~"patroni.*|postgres-.*"} == 0`.

If every host is affected at the same time, treat it as a downstream problem (Pub/Sub, pubsubbeat or
Elasticsearch) and use [Logging troubleshooting](../logging/troubleshooting/README.md) instead.

## Step 2: Diagnose on the host

1. Check the service and note the PIDs of the supervisor and its worker:

   ```sh
   systemctl status fluentd --no-pager
   ```

1. Check whether the read position is moving. `auth.log.pos`, `syslog.pos` and `kern.pos` update all
   the time. If `postgres_csv.log.pos` or `pgbouncer.log.pos` is hours or days older than those, the
   tail of that file has stopped while the process stays up:

   ```sh
   ls -l --time-style=full-iso /var/log/fluent/*.pos
   ```

1. Compare the saved position with the file. A shipping host has a position close to the file size,
   on the same inode. A raw position of `ffffffffffffffff` marks a file Fluentd no longer watches:

   ```sh
   while IFS=$'\t' read -r path pos inode; do
     printf '%s pos=%d (raw %s) inode=%d\n' "$path" "0x$pos" "$pos" "0x$inode"
   done < /var/log/fluent/postgres_csv.log.pos
   sudo stat -c '%n size=%s inode=%i' /var/log/gitlab/postgresql/postgresql.csv
   ```

1. Check the output buffers and Fluentd's own errors:

   ```sh
   sudo du -sh /opt/fluent/buffers/postgres/*
   sudo ls /opt/fluent/buffers/postgres/cloud_pubsub | wc -l
   sudo grep -E 'error|BufferOverflowError|retry' /var/log/fluent/fluentd.log | tail -n 50
   curl -s localhost:24231/metrics | grep -E 'fluentd_output_status_(buffer_available_space_ratio|buffer_queue_length|retry_count|num_errors)'
   ```

1. Take a thread dump before you restart. It's the only evidence of why the tail stopped. Sending
   `SIGCONT` to the worker writes `/tmp/sigdump-<worker-pid>.log`. Attach it and the `.pos` listing to
   the incident:

   ```sh
   sudo kill -CONT <worker-pid>
   ```

1. Decide:
   - **Position stale, buffers small, no errors:** the input is stuck. Go to Step 3.
   - **Buffers large or growing, retries climbing, `BufferOverflowError`:** an output can't deliver.
     Fix Pub/Sub or Cloud Logging first. A restart doesn't help while the destination is broken.

## Step 3: Restart Fluentd

Fluentd only reads log files and runs two polling queries as `postgres_exporter`, so a restart is safe
on a primary. What to expect:

- **A page.** `PatroniScrapeFailures` (S1) fires when any scrape target on a `patroni*` host, Fluentd's
  included, is down for 5 minutes. It doesn't cover `postgres-*` hosts. The unit allows up to 30
  minutes to stop (`TimeoutSec=1800`).
- **Catch-up load.** If rotation truncated `postgresql.csv` since the saved position, Fluentd re-reads
  the whole current file. That's up to a day of logs on a primary, using about one core. Memory is
  capped at 25%.
- **No backfill from rotated files.** Unshipped logs in `postgresql.csv.*` stay on the host for 7 days.
- **`SIGKILL` loses unflushed system-log events.** PostgreSQL output buffers are on disk and survive.

Restart one replica first, confirm it ships (Step 4), then the other replicas, then the primary. Find
the roles with `sudo gitlab-patronictl list`. Tell the EOC and `#g_database_operations` before you do
the primary.

On each host:

1. In Alertmanager (<https://alerts.gitlab.net>), create a 45-minute silence with matchers
   `alertname=~"PatroniScrapeFailures|FluentdOutputBufferFull"` and `fqdn="<fqdn>"`. To script it, see
   [database alert management](database_alert_management.md).
1. Stop Fluentd, kill it if it hasn't stopped after 2 minutes, then start it:

   ```sh
   sudo timeout 120 systemctl stop fluentd || sudo systemctl kill --signal=SIGKILL fluentd
   sudo systemctl start fluentd
   systemctl status fluentd --no-pager
   ```

1. Watch for startup errors: `sudo tail -f /var/log/fluent/fluentd.log`.

## Step 4: Confirm shipping recovered

1. On the host, `postgres_csv.log.pos` updates again and its position moves towards the file size:
   `ls -l --time-style=full-iso /var/log/fluent/postgres_csv.log.pos`.
1. `up{env="gprd", job="scrapeConfig/monitoring/prometheus-agent-fluentd", fqdn="<fqdn>"}` is back to 1, and the Step 1
   rate query is above zero for the host.
1. In Kibana (`pubsub-postgres-inf-gprd-*`), filter on `json.fqdn: "<fqdn>"` and
   `json.tag: "postgres.postgres_csv"`. Records from the last few minutes are there.
1. Remove the silence.

If the position goes stale again after a restart, escalate to the Observability team
(`#g_observability`) with the thread dump.

## Reference

Every Patroni role (`main`, `ci`, `sec`, `registry`) runs `recipe[gitlab_fluentd::postgres]` from the
[`gitlab_fluentd`](https://gitlab.com/gitlab-cookbooks/gitlab_fluentd) cookbook. Chef overwrites
these files, so don't edit them by hand.

| What | Where |
| ---- | ----- |
| Service | `fluentd`, overrides in `/etc/systemd/system/fluentd.service.d/override.conf` |
| Config | `/etc/fluent/fluentd.conf`, PostgreSQL sources in `/etc/fluent/conf.d/postgres.conf` |
| Fluentd's own log | `/var/log/fluent/fluentd.log`, also in the `pubsub-fluentd-inf-<env>` index |
| PostgreSQL log | `/var/log/gitlab/postgresql/*.csv`, tag `postgres.postgres_csv`. Rotated daily with `copytruncate`, 7 kept |
| Read positions | `/var/log/fluent/*.pos` |
| Output buffers | `/opt/fluent/buffers/postgres/cloud_pubsub` and `google_cloud` |
| Destinations | Pub/Sub `pubsub-postgres-inf-<env>`, Elasticsearch `pubsub-postgres-inf-<env>-*`, Cloud Logging |
| Metrics | `:24231/metrics`, scraped as `job="scrapeConfig/monitoring/prometheus-agent-fluentd"` |

Related: [Logging troubleshooting](../logging/troubleshooting/README.md),
[`PatroniScrapeFailures`](alerts/PatroniScrapeFailures.md),
[`gitlab_fluentd` PostgreSQL template](https://gitlab.com/gitlab-cookbooks/gitlab_fluentd/-/blob/master/templates/default/postgres.conf.erb).
