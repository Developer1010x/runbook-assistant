# WalReceiverCleanupKeepingFiles

## Overview

This alert fires when the last cleanup run on the WAL receiver could **not confirm more than 10 files** against GCS, and so kept them.

The cleanup deletes a file only when GCS has exactly the same file. For most files it compares the size and the CRC32C fingerprint that GCS stores, after squeezing the receiver's copy with wal-g exactly as the primary did. "Check failed" means it couldn't check the file; "different" means the fingerprints don't match.

The most common cause is that **wal-g on the receiver no longer matches wal-g on the primaries** (a different version, or a different compression setting). Then nothing matches, nothing is deleted, and with 1-day retention the receiver's disk fills fast. Other causes: GCS unreachable, or wrong credentials.

The **WAL receiver** is a small VM per Patroni cluster, outside the cluster, that keeps a live copy of the cluster's WAL with `pg_receivewal`. If the primary's upload to GCS stops, as in INC-14518, the WAL still exists on the receiver. It is set up by the [`gitlab-patroni::wal_receiver`](https://gitlab.com/gitlab-cookbooks/gitlab-patroni/-/merge_requests/210) recipe.

## Services

- [Patroni Service](../README.md)

## Metrics

- `walrecv_cleanup_files{result="check_failed"}` and `walrecv_cleanup_files{result="different"}`: files the last cleanup run kept for these reasons.

## Alert Behavior

- Fires 1 minute after a cleanup run reports more than 10 such files. Clears after a run with 10 or fewer.
- Severity `s3`: no page. In gprd it goes to incident.io (every gprd alert does; it pages only alerts with a `pager` label, and this one has none), `#s_database_excellence_alerts` and `#alerts`; in gstg to `#alerts-nonprod`, so staging firings can be reviewed before production.

## Verification

On the receiver:

```shell
sudo systemctl list-timers walrecv-cleanup.timer --no-pager      # when it last ran and runs next
sudo journalctl -u walrecv-cleanup --since "-1d" --no-pager | grep -E "ERROR|deleted or would delete"
sudo journalctl -u walrecv-cleanup --since "-1d" --no-pager | grep -E "keep \((different|check failed)"   # which files are kept, and why
cat /var/opt/gitlab/walrecv-metrics/walrecv_cleanup.prom          # the numbers behind these alerts
df -h /var/opt/gitlab
```

Compare wal-g on the receiver and on the cluster's primary:

```shell
/opt/wal-g/bin/wal-g --version
cat /etc/wal-g.d/env/WALG_COMPRESSION_METHOD
```

## Recent changes

- Check recent chef-repo MRs for the receiver's role, and for wal-g upgrades on the cluster.
- Check recent [production change requests](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/?label_name%5B%5D=change) for failovers or Patroni changes on the cluster.

## Possible Resolutions

- **wal-g differs:** make the receiver's role use the same wal-g role and the same `walg_attr` settings as its cluster's Patroni role, and run chef on the receiver. The next cleanup run then deletes the files that GCS has. See [WAL receiver: wal-g upgrade or compression change](../walrecv-walg-upgrade.md).
- **GCS unreachable or credentials:** fix access with the same key wal-g uses (`/etc/wal-g.d/env/GOOGLE_APPLICATION_CREDENTIALS`).
- **The receiver's own copy is damaged** (kept as "different from GCS", wal-g is the same, and there was no failover around that file): GCS has the good copy. Check it with `wal-g wal-fetch <name>` into a temporary folder, then delete the receiver's file.
- **Files that really differ after a split brain** are counted separately (`result="timeline_switch_different"`) and are not part of this alert.

## Escalation

If you can't find and fix the cause with the steps above, raise it in `#g_database_operations`.

## Related Links

- Main issue: [production#23059](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23059) (WAL archiving resilience, option C)
- Alerts plan: [production#23274](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23274#note_4107801362)
- Runbooks and hand-over procedure: [production#23275](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23275)
- Where the numbers come from: [gitlab-patroni!211](https://gitlab.com/gitlab-cookbooks/gitlab-patroni/-/merge_requests/211)
- Other WAL receiver alerts: [WalReceiverNotConnected](WalReceiverNotConnected.md), [WalReceiverSlotRetainingTooMuchWal](WalReceiverSlotRetainingTooMuchWal.md), [WalReceiverDiskFilling](WalReceiverDiskFilling.md), [WalReceiverGapDetected](WalReceiverGapDetected.md), [WalReceiverFencedButStillPrimary](WalReceiverFencedButStillPrimary.md), [WalReceiverCleanupNotSucceeding](WalReceiverCleanupNotSucceeding.md), [WalReceiverMetricsMissing](WalReceiverMetricsMissing.md)
