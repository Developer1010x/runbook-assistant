# PatroniArchiveReplicaDiskFilling

## Overview

A DR archive replica has had less than 10% free on its data volume (`/var/opt/gitlab`) for 15
minutes. When the volume fills, Postgres can't write replayed pages, stops, and the cluster has no
archive copy until someone frees space and replay catches up.

This alert covers `patroni-ci-archive`, `patroni-sec-archive` and `patroni-registry-archive`.
`postgres-archive` has its own metrics-catalog service, so its disk space is covered by the
`disk_space` saturation alerts instead. Those are s2 and include a 6h prediction, while this alert
is s3 with no prediction, so the two look different on-call for the same kind of problem.

On 2026-11-04 the sec archive's 16T volume filled at 04:25 UTC and Postgres stopped
([production#23452](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23452)). A
stale 6.1T `data18.bak.*` directory from a July re-init took up the space. The volume had been
under 10% free since late August.

## First steps

1. On the node, see what is using the volume:

   ```sh
   df -h /var/opt/gitlab /var/log
   ls -ld /var/opt/gitlab/postgresql/data*
   sudo du -xh --max-depth=2 /var/opt/gitlab | sort -h | tail -15
   ```

2. **A leftover data directory** (for example `data18.bak.<epoch>`) is not used by Postgres. Confirm
   the live one before deleting anything:

   ```sh
   sudo readlink -f /var/opt/gitlab/postgresql/data
   sudo grep data_dir /var/opt/gitlab/patroni/patroni.yml
   ```

   Delete it under a change issue, with the checks from
   [production#23452](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23452). Use
   `ionice -c3` so the delete doesn't slow replay.
3. **WAL piling up in `pg_wal`** means restartpoints aren't completing. Check the Postgres log for
   checkpoint errors.
4. **Live data has outgrown the volume:** request a bigger data disk in config-mgmt
   (`environments/database-gprd/`), sized above current data plus headroom.

## Alert behaviour

- `for: 15m`, at 10% free: the same hard limit and duration as the `disk_space` saturation alerts.
- One alert per node (`fqdn`).
- node_exporter runs on the same VM, so this alert goes quiet when the VM does.
  [PatroniArchiveReplicaNoData](PatroniArchiveReplicaNoData.md) covers that.
- `s3`: Slack only, no page.

## Escalation

If space can't be freed before the volume fills, raise it in `#g_database_operations`.

## Related links

- [Alert definition](https://gitlab.com/gitlab-com/runbooks/-/blob/master/libsonnet/alerts/patroni-archive-replica-alerts.libsonnet)
- [Link to edit this playbook](PatroniArchiveReplicaDiskFilling.md)
- [Filesystem alerts](../../monitoring/filesystem_alerts.md)
