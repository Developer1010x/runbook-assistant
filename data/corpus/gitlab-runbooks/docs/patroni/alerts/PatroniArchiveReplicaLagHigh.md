# PatroniArchiveReplicaLagHigh

## Overview

A DR archive replica has been behind by more than its threshold for an hour. The archive replicas
are standby clusters that replay WAL from the GCS archive with no apply delay (types
`postgres-archive`, `patroni-ci-archive`, `patroni-sec-archive`, `patroni-registry-archive`). They
exist only in gprd and serve no traffic. While one is far behind, its copy is out of date.

Normal lag differs a lot by cluster, so the thresholds do too:

| Type | Threshold | Highest lag held for an hour, Sep 10 to Nov 9, 2026 |
| --- | --- | --- |
| `patroni-ci-archive` | 12 h | 9.1 h |
| `postgres-archive` | 12 h | 5.8 h |
| `patroni-sec-archive` | 3 h | 37 min |
| `patroni-registry-archive` | 3 h | 4 s |

The main and CI peaks were short bursts. On most days every archive stays under 30 minutes.
[production#23339](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23339) (archive
data-disk throughput) may lower the main and CI lag, and their threshold with it.

This isn't an outage. It's a gap in recovery options, so fix it within working hours.

## First steps

1. On the node in the alert, check whether replay is moving:

   ```sql
   select now() - pg_last_xact_replay_timestamp() as lag,
          pg_is_wal_replay_paused() as paused,
          pg_last_wal_replay_lsn();
   ```

   Run it twice, a few minutes apart. If the LSN advances, replay is slow, not stuck.
2. **Paused on purpose?** During an incident, responders may pause replay. Check the incident channel.
   If so, silence the alert for that `fqdn` with the incident link.
3. **Stuck:** look for `restore_command` failures and disk errors in the Postgres log:

   ```sh
   sudo grep -a -E 'restore_command|wal-fetch|could not|No space left|FATAL|forked off' /var/log/gitlab/postgresql/postgresql.csv | tail -20
   ```

   - **`No space left on device`**: see
     [PatroniArchiveReplicaDiskFilling](PatroniArchiveReplicaDiskFilling.md).
   - **wal-g errors** usually mean the segment isn't in GCS yet, or the archive is broken. Check
     archiving on the cluster's primary. The startup process shows the segment it's waiting for:
     `ps -ef | grep 'startup' | grep -v grep`.
   - **`new timeline N forked off current database system timeline N-1`** means the replica followed
     the old timeline past a failover and needs a rebuild. See Step 5 of
     [Primary unresponsive or no Leader](../primary-unresponsive-assess-before-failover.md#step-5-after-recovery).
4. **Slow:** compare disk throughput and IO wait on the data volume with the WAL rate on the primary.
   A replica that was just rebuilt or restarted after an outage fires until it catches up.

## Alert behaviour

- `for: 1h`: catch-up bursts ride through it.
- One alert per node (`fqdn`). If the node stops reporting entirely,
  [PatroniArchiveReplicaNoData](PatroniArchiveReplicaNoData.md) fires instead.
- `s3`: Slack only, no page.

## Escalation

If the archive copy of a cluster will be out of date for more than a working day, raise it in
`#g_database_operations`.

## Related links

- [Alert definition](https://gitlab.com/gitlab-com/runbooks/-/blob/master/libsonnet/alerts/patroni-archive-replica-alerts.libsonnet)
- [Link to edit this playbook](PatroniArchiveReplicaLagHigh.md)
- [Patroni management](../patroni-management.md)
