# walgBaseBackupDelayed, WALGBaseBackupFailed, WALGFullBaseBackupMissing

## Overview

In gprd and gstg, WAL-G base backups (`/opt/wal-g/bin/backup.sh`) run from cron at 00:00 UTC, Monday to Saturday. The cron runs on every replica of a Patroni cluster, and a Consul lock lets only one of them, normally the backup replica, take the backup. Clusters on the full/delta schedule (`gitlab_walg.full_delta_schedule.enabled`) run `--mode full` on Saturday and `--mode delta` Monday to Friday. No base backup runs on Sunday. Every run pushes metrics to the Pushgateway job `walg-basebackup`.

- **walgBaseBackupDelayed:** the last successful `base_backup` is too old: more than 30 hours from Tuesday to Friday, or more than 60 hours from Saturday to Monday (UTC). It usually means a backup is stuck, or has not run.
- **WALGBaseBackupFailed:** the most recent `base_backup` run failed. On clusters on the full/delta schedule, the title says whether the full or the delta failed.
- **WALGFullBaseBackupMissing:** the newest full base backup of a cluster on the full/delta schedule is more than 8 days old, so the weekly full has not succeeded and its deltas are still building on an old full.
- Causes include load on the database servers, network conditions, problems with GCS, or a timeline change during the backup (Patroni switchover).
- These alerts are not user impacting, but they mean a restore would take longer or need older backups.
- When one fires, check the `base_backup` on the replica that ran it (`/var/log/wal-g/wal-g_backup_push.log`, or syslog lines tagged `backup.sh`) and find out what interrupted or failed it.

## Services

- [Service Overview](../README.md)
- Team that owns the service: [Production Engineering : Database Reliability](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/database/)

## Metrics

### walgBaseBackupDelayed

- walgBaseBackupDelayed fires if the most recent successful `base_backup` is older than 30 hours from Tuesday to Friday, or older than 60 hours from Saturday to Monday (UTC).
- The weekend allowance covers the schedule: no base backup runs on Sunday, and the Saturday full can take more than 24 hours, so on Monday the last success can be Saturday's.
- It only fires for clusters that are still pushing metrics, so decommissioned clusters are ignored: pushed within 26 hours from Tuesday to Friday, or within 72 hours from Saturday to Monday, because nothing pushes on Sunday. With the 72-hour weekend guard, a Monday run that never starts still fires.
- This is recorded via the `gitlab_com:last_walg_successful_basebackup_age_in_hours` recording rule.

### WALGBaseBackupFailed

- WALGBaseBackupFailed fires if the most recent `base_backup` run failed, while the cluster has pushed metrics in the last 26 hours.
- This is determined by the metric `gitlab_job_failed{resource="walg-basebackup", type!~".+logical.+", env="gprd"} == 1`

### Clusters on the full/delta schedule

Clusters with `gitlab_walg.full_delta_schedule.enabled` in Chef ([gitlab-walg cookbook](https://gitlab.com/gitlab-cookbooks/gitlab-walg)) run the same `backup.sh` from 2 crons: `--mode full` on Saturday and `--mode delta` Monday to Friday. They push to the same `walg-basebackup` job, with an extra `mode` label (`full` or `delta`) on the metrics.

- The WALGBaseBackupFailed title says which backup failed: "WAL-G full base backup has failed" or "WAL-G delta base backup has failed".
- `backup.sh` also pushes `gitlab_walg_latest_full_backup_timestamp_seconds`, the finish time of the newest full backup. A successful `--mode full` sets it, and every `--mode delta` sets it from the full it builds on (`wal-g backup-list`). **WALGFullBaseBackupMissing** fires when it is more than 8 days old: the weekly full has not succeeded, even if the Monday delta has already cleared a failed full's `gitlab_job_failed`, or no `--mode full` has succeeded on the cluster yet. Clusters not on the schedule never push this metric. It only fires while the cluster's latest run used `--mode` (`gitlab_job_failed` has a `mode` label), so after a rollback to the count-based schedule, the first run without `--mode` clears it, even though the old metric stays in the Pushgateway.
- A `--mode delta` run fails (and alerts) if there is no full backup to build on. Check `wal-g backup-list` and take a full with `/opt/wal-g/bin/backup.sh --mode full`.
- In the log, `start backup pgbackup_<cluster>_<date>_<mode>` shows which run it was.

## Alert Behavior

- This alert can be silenced if the process is determined to be running and actually working. It shouldn't be silenced for longer than the expected time to finish the backup.
- This alert is expected to be rare.

## Severities

- The severity of this alert is generally going to be a ~severity::4.
- There is no user impact at all. The impact will be in the amount of time it would take to recover should we need to do so.

## Verification

- [Prometheus Query for Alert](https://dashboards.gitlab.net/explore?schemaVersion=1&panes=%7B%229yb%22:%7B%22datasource%22:%22e58c2f51-20f8-4f4b-ad48-2968782ca7d6%22,%22queries%22:%5B%7B%22refId%22:%22A%22,%22expr%22:%22gitlab_com:last_walg_successful_basebackup_age_in_hours%20%3E%3D%2030%22,%22range%22:true,%22instant%22:true,%22datasource%22:%7B%22type%22:%22prometheus%22,%22uid%22:%22e58c2f51-20f8-4f4b-ad48-2968782ca7d6%22%7D,%22editorMode%22:%22code%22,%22legendFormat%22:%22__auto%22%7D%5D,%22range%22:%7B%22from%22:%22now-1h%22,%22to%22:%22now%22%7D%7D%7D&orgId=1)

## Recent changes

- [Recent Patroni Production Change/Incident Issues](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/?sort=created_date&state=all&label_name%5B%5D=Service%3A%3APatroni&first_page_size=20)
- [Recent chef-repo Changes](https://gitlab.com/gitlab-com/gl-infra/chef-repo/-/merge_requests?scope=all&state=merged)
- [Recent k8s-workloads Changes](https://gitlab.com/gitlab-com/gl-infra/k8s-workloads/gitlab-com/-/merge_requests?scope=all&state=merged)

## Troubleshooting

- Check `/var/log/wal-g/wal-g_backup_push.log` and/or `/var/log/wal-g/wal-g_backup_push.log.1` on patroni nodes. Unfortunately WAL-G logs are not sent to Kibana at this time.
- This will give you information on what is happening. A finished backup will look something like this:

    ```
    <13>Sep  2 00:00:01 backup.sh: INFO: 2021/09/02 08:20:54.669692 Finished writing part 14245.
    <13>Sep  2 00:00:01 backup.sh: INFO: 2021/09/02 08:20:56.337685 Wrote backup with name base_000000050005E38E000000A1
    <13>Sep  2 00:00:01 backup.sh: end backup pgbackup_pg12-patroni-cluster_20210902.
    ```

## Possible Resolutions

- [Another process using CPU causing the backup to slow down](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/16403)
- [base_backup started on a node that later became unavailable](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/17710)
- [The generating cluster isn't in production, but still alerting](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/15918)

## Dependencies

- The `base_backup` requires Google Cloud Storage to be available.

## Escalation

- Slack channels where help is likely to be found: `#g_infra_database_reliability`

## Definitions

- [Alert Definition](https://gitlab.com/gitlab-com/runbooks/-/blob/master/legacy-prometheus-rules/gitlab-walg-backups.yml#L42-53)
- [Update the template used to format this playbook](https://gitlab.com/gitlab-com/runbooks/-/edit/master/docs/template-alert-playbook.md)

## Related Links

- [Related alerts](./)
- [PostgreSQL Backup Docs](../postgresql-backups-wale-walg.md)
