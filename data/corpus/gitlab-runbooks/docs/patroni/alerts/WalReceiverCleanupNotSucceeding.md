# WalReceiverCleanupNotSucceeding

## Overview

This page covers two alerts:

- **WalReceiverCleanupNotSucceeding:** the cleanup on the WAL receiver has **not finished successfully for more than 9 hours**, although it runs every 8 hours.
- **WalReceiverCleanupNeverSucceeded:** the receiver has been running for more than 9 hours, but its cleanup has **never** finished successfully.

In both cases nothing is deleted, so the receiver's disk fills.

Common causes:

- the cleanup stops with an error, for example `WALG_COMPRESSION_METHOD is '...', but the checksum check needs brotli` (the receiver's wal-g settings don't match the cluster's);
- the timer `walrecv-cleanup.timer` is not active;
- the cleanup crashes.

The **WAL receiver** is a small VM per Patroni cluster, outside the cluster, that keeps a live copy of the cluster's WAL with `pg_receivewal`. If the primary's upload to GCS stops, as in INC-14518, the WAL still exists on the receiver. It is set up by the [`gitlab-patroni::wal_receiver`](https://gitlab.com/gitlab-cookbooks/gitlab-patroni/-/merge_requests/210) recipe.

## Services

- [Patroni Service](../README.md)

## Metrics

- `walrecv_cleanup_last_success_timestamp_seconds`: when the cleanup last finished successfully. A run that stops with an error does not update it. It is `0` until the first run succeeds; both alerts ignore the `0`, so a failed first run fires "never succeeded", not "not succeeding".
- `walrecv_heartbeat_timestamp_seconds`: shows that the receiver itself is running (used for "never succeeded").

## Alert Behavior

- WalReceiverCleanupNotSucceeding fires after 9 hours without a successful run (plus 10 minutes). WalReceiverCleanupNeverSucceeded fires when there has been no successful run in the first 9 hours. Both clear after a successful run.
- Severity `s3`: no page. In gprd it goes to incident.io (every gprd alert does; it pages only alerts with a `pager` label, and this one has none), `#s_database_excellence_alerts` and `#alerts`; in gstg to `#alerts-nonprod`, so staging firings can be reviewed before production.

## Verification

On the receiver:

```shell
sudo systemctl list-timers walrecv-cleanup.timer --no-pager      # when it last ran and runs next
sudo journalctl -u walrecv-cleanup --since "-1d" --no-pager | grep -E "ERROR|deleted or would delete"
cat /var/opt/gitlab/walrecv-metrics/walrecv_cleanup.prom          # the numbers behind these alerts
df -h /var/opt/gitlab
```

## Recent changes

- Check recent chef-repo MRs for the receiver's role, and for wal-g upgrades on the cluster.
- Check recent [production change requests](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/?label_name%5B%5D=change) for failovers or Patroni changes on the cluster.

## Possible Resolutions

- Fix the cause in the cleanup's log (the `ERROR` line says what is wrong). For a compression mismatch, see [WAL receiver: wal-g upgrade or compression change](../walrecv-walg-upgrade.md).
- If the timer isn't active: `sudo systemctl enable --now walrecv-cleanup.timer`.
- Start one run by hand and check its summary: `sudo systemctl start walrecv-cleanup.service`, then `sudo journalctl -u walrecv-cleanup -n 5 --no-pager`.

## Escalation

If you can't find and fix the cause with the steps above, raise it in `#g_database_operations`.

## Related Links

- Main issue: [production#23059](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23059) (WAL archiving resilience, option C)
- Alerts plan: [production#23274](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23274#note_4107801362)
- Runbooks and hand-over procedure: [production#23275](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23275)
- Where the numbers come from: [gitlab-patroni!211](https://gitlab.com/gitlab-cookbooks/gitlab-patroni/-/merge_requests/211)
- Other WAL receiver alerts: [WalReceiverNotConnected](WalReceiverNotConnected.md), [WalReceiverSlotRetainingTooMuchWal](WalReceiverSlotRetainingTooMuchWal.md), [WalReceiverDiskFilling](WalReceiverDiskFilling.md), [WalReceiverGapDetected](WalReceiverGapDetected.md), [WalReceiverFencedButStillPrimary](WalReceiverFencedButStillPrimary.md), [WalReceiverCleanupKeepingFiles](WalReceiverCleanupKeepingFiles.md), [WalReceiverMetricsMissing](WalReceiverMetricsMissing.md)
