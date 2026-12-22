# PatroniClusterPaused

## Overview

The Patroni cluster has been paused (maintenance mode) for 15 minutes. While it is paused there is
**no automatic failover for any reason**, and the watchdog is inactive. If the primary fails now,
nothing promotes a replica, and the cluster stays without a writable primary until someone acts.

A pause is expected during planned maintenance, during the
[Primary unresponsive or no Leader](../primary-unresponsive-assess-before-failover.md) runbook, and
on the old cluster after a logical major upgrade. This alert is for the pause that outlives its
reason: maintenance that finished without a resume, or a recovery that was handed over without one.

## First steps

1. Find out who paused it, and why. Look for an open change request or incident for this cluster,
   and check `#g_database_operations` and the incident channels.
2. On any member, confirm the pause and check that there is a Leader:

   ```sh
   sudo gitlab-patronictl list
   ```

   The output shows `Maintenance mode: on` while paused.
3. Decide from what you found:
   - **A change request or incident covers the pause:** acknowledge the alert and confirm with its
     owner that they plan to resume. For a pause meant to last longer than a few hours, silence the
     alert for the planned window, naming the change request or incident in the silence.
   - **The recovery runbook is in progress:** acknowledge the alert. The runbook resumes at
     [Step 3, item 8](../primary-unresponsive-assess-before-failover.md#step-3-recover-the-old-primary-in-place),
     and stays paused on purpose in
     [Step 4](../primary-unresponsive-assess-before-failover.md#step-4-if-the-node-doesnt-come-back).
     Don't resume it yourself.
   - **A logical major upgrade switched over from this cluster:** the pause is expected, so don't
     resume it. With reverse logical replication on (the default), the
     [pg-upgrade-logical](https://gitlab.com/gitlab-com/gl-infra/db-migration/-/tree/master/pg-upgrade-logical)
     `switchover_leader.yml` playbook pauses the old cluster right after the switchover, and only
     `switchover_rollback.yml` resumes it. The old cluster shares its `type` label with the new one,
     so the alert fires for that `type` until the old cluster is decommissioned. The upgrade change
     request should silence `PatroniClusterPaused` for that `type` for the reverse-replication
     window. If it didn't, add that silence, naming the change request. Because both clusters
     report the same `type`, the silence also covers a pause of the new cluster, so keep the window
     no longer than reverse replication runs.
   - **Nothing covers it:** treat it as a leftover pause, and resume once the checks below pass.

## Resume safely

> ⚠️ **Never resume while there is no Leader.** A replica will promote immediately, and every write
> that only the old primary has will be lost. If there is no Leader, follow
> [Primary unresponsive or no Leader](../primary-unresponsive-assess-before-failover.md) instead.

1. `sudo gitlab-patronictl list` shows exactly one Leader, and the replicas are `streaming`.
2. Nobody is working on the cluster: no open change request or incident needs the pause.
3. Resume, then re-enable chef on every member, if it was disabled for the pause:

   ```sh
   sudo gitlab-patronictl resume --wait
   knife ssh 'roles:<cluster-role>' 'sudo chef-client-enable'
   ```

4. `sudo gitlab-patronictl list` no longer shows `Maintenance mode: on`. The alert clears within a
   scrape interval.

## Alert behaviour

- `for: 15m`, so a short planned pause, such as a Consul upgrade, can finish first.
- Reads `patroni_is_paused` from Patroni's REST API on port 8009. Every member reports the
  cluster-wide pause, so the alert still fires while some members are down.
- Pages (`s2`) in gprd, through incident.io, and posts to `#s_database_excellence_alerts` and
  `#production`. gstg doesn't page: it goes to `#alerts-nonprod`. Paging was enabled after a week
  of observation and a controlled gstg test in
  [production#23070](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23070).
- A chef run on any member replaces the Patroni configuration with the role's, which removes the
  pause. That's why maintenance disables chef first, and why chef has to be re-enabled after you
  resume.
- If the input series disappears, this alert can't fire, and
  [PatroniPauseAlertNoData](PatroniPauseAlertNoData.md) fires instead.

## Related links

- [Alert definition](https://gitlab.com/gitlab-com/runbooks/-/blob/master/libsonnet/alerts/patroni-pause-alerts.libsonnet)
- [Link to edit this playbook](PatroniClusterPaused.md)
- [Patroni management: pausing the cluster](../patroni-management.md)
- [Patroni REST API: monitoring endpoint](https://patroni.readthedocs.io/en/latest/rest_api.html#monitoring-endpoint)
