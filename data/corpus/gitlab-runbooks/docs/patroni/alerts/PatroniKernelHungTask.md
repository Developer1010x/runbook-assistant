# PatroniKernelHungTask

## Overview

The kernel's hung-task detector has reported tasks on a Postgres node that have been in
uninterruptible sleep (state `D`) for longer than `kernel.hung_task_timeout_secs` (check it with
`sysctl kernel.hung_task_timeout_secs`: the gstg v18 roles set 30 seconds, and gprd has the kernel's
built-in default of 120). Usually that means they're waiting on IO that isn't completing: a hung disk, or a
filesystem journal (`jbd2`) stuck behind one.

It isn't always IO. A CPU stuck in a soft lockup holds up RCU and SRCU grace periods, and tasks
waiting on one (`synchronize_rcu`, `synchronize_srcu`) show up as hung too. That's what happened on
gstg on 2026-11-04
([write-up](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23156#note_4198522264)):
the node panicked on the soft lockup and rebooted, and Patroni failed over. The task names and
stacks tell the two apart.

The alert reads the node's **serial console**, which Compute Engine captures outside the guest, so
it still fires when the disk holding journald and the exporters has stopped. This is how the
INC-14518 boot disk hang showed itself
([incident review](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23026)), and at
the time only the serial console kept the evidence.

It watches every node that reports `pg_replication_is_replica`, whatever its `type`: the Patroni
clusters, and also archive, delayed and PITR replicas and upgrade clusters. A node that isn't in
recovery reports as `primary`, so a promoted PITR node shows up as one.

The `role` label is the node's last role as reported by its own postgres_exporter, except that a
node that was the primary at any point in the last hour stays `primary`. A hang on the primary often
ends in a failover, and the node comes back as a replica while the alert is still firing; keeping
the role stops the alert from resolving and firing again under a new label. So `role="primary"`
means the node was the primary when the hang started, which may not be the case any more: check
the cluster's current Leader before acting on it.

Backup nodes (`shard="backup"`) are included, unlike most Patroni alerts: a hung backup node stalls
backups.

## First steps

1. **Save the serial console now**, before anyone resets the VM. The buffer rolls over, and a reset
   loses what the guest held in memory:

   ```
   gcloud compute instances get-serial-port-output <instance> --project=<project> --zone=<zone> > <instance>-serial.log
   grep -E -A3 'blocked for more than' <instance>-serial.log
   ```

   `<project>` is `gitlab-production` for `env="gprd"` and `gitlab-staging-1` for `env="gstg"`.
   `<instance>` is the `instance_name` on the alert. The zone is on the instance in the GCP console,
   or from `gcloud compute instances list --filter="name=<instance>"`. Attach the file to the
   incident or issue.

   The task names say what is stuck: `jbd2/<device>` is the ext4 journal of that device, and
   `postgres`, `consul` or `node_exporter` show who's waiting on it. If the only names are `kworker`,
   check their stacks (steps 2 and 4): a wait in `synchronize_srcu` or `synchronize_rcu` points to a
   stuck CPU rather than a disk. The serial console has the task names but not the stacks.

   The serial console only holds a few hours on these nodes, because Chef run output goes to it too.
   Save it as soon as the alert fires.

2. **If the node has rebooted**, the kernel probably panicked. The Ubuntu GCP kernel is built to
   panic on a soft lockup (`CONFIG_BOOTPARAM_SOFTLOCKUP_PANIC=y`, so `kernel.softlockup_panic = 1`),
   and boots with `panic=-1`, which reboots straight after a panic. The journal isn't kept across
   reboots, but the panic log usually is, in EFI pstore, with the stacks the serial console drops:

   ```
   sudo ls -la /var/lib/systemd/pstore/
   sudo cat /var/lib/systemd/pstore/*/dmesg.txt | grep -E 'soft lockup|Kernel panic|blocked for more than|RIP:'
   ```

   Each directory holds part of one panic log: `Panic#1 Part1` is the end of the log, with the panic
   itself, and higher part numbers go further back. Copy them off the node and attach them to the
   incident or issue. `/var/log/kern.log` has what rsyslog wrote
   before the hang, and nothing after it.

3. **If `role` is `primary`**, check for [PatroniPrimaryDiskStalled](PatroniPrimaryDiskStalled.md)
   and [PatroniPrimaryDiskDegraded](PatroniPrimaryDiskDegraded.md) on the same node, and whether it
   still responds. If it doesn't, or there's no Leader, follow
   [Primary unresponsive or no Leader: recover it without losing data](../primary-unresponsive-assess-before-failover.md).
   **Do not fail over** before it has shown that the old primary isn't writing.

4. **If you can still SSH in**, capture the stacks of every blocked task. Write to `/dev/shm`,
   which is memory-backed, so the capture doesn't wait on the hung disk itself:

   ```
   ps -eo pid,stat,wchan:32,comm | awk 'NR == 1 || $2 ~ /^D/' | sudo tee /dev/shm/blocked.txt
   for pid in $(ps -eo pid=,stat= | awk '$2 ~ /^D/ {print $1}'); do
     echo "== $pid $(cat /proc/$pid/comm)"; sudo cat /proc/$pid/stack
   done | sudo tee /dev/shm/blocked-stacks.txt
   echo w | sudo tee /proc/sysrq-trigger >/dev/null && sudo dmesg -T | tail -n 500 | sudo tee /dev/shm/sysrq-w.txt >/dev/null
   ```

   `echo w > /proc/sysrq-trigger` works as root whatever `kernel.sysrq` is set to. Its output goes to
   the kernel log at `KERN_INFO`, which `dmesg` shows but the serial console doesn't (see
   [Alert behaviour](#alert-behaviour)). Copy the files off with `scp`, or paste them into the
   incident. If a command hangs, the binary itself is on the stuck disk: leave it and rely on the
   serial console.

5. **If `role` is `replica`** and the node is otherwise healthy, it's not urgent. Check its
   replication lag, and raise an issue with the stacks so the DBO team can decide whether to rebuild
   the node.

## Why this signal

On a Patroni node, journald, Consul, Patroni and every exporter run from the boot disk. When that
disk hangs, guest-side logs and metrics stop together. The kernel keeps running from memory and
writes its hung-task reports to the serial console, which Compute Engine reads from the hypervisor.

The series is a Cloud Logging log-based metric, `kernel_hung_task`, which counts serial console
lines like:

```
INFO: task jbd2/nvme0n1p1-8:412 blocked for more than 30 seconds.
```

```promql
# Hung-task reports for the alerting node (replace <instance>)
stackdriver_gce_instance_logging_googleapis_com_user_kernel_hung_task{env="gprd", instance_name="<instance>"}
```

The `_Default` log sink in `gitlab-production` and `gitlab-staging-1` excludes every `gce_instance` log, serial console
included, so these lines aren't in Logs Explorer. Log-based metrics
[are calculated from both included and excluded logs](https://docs.cloud.google.com/logging/docs/logs-based-metrics),
so the alert sees them anyway.

## Alert behaviour

- **Non-paging (`s3`)** until there's a baseline. The serial console has never been stored, so we
  don't yet know how often healthy Patroni nodes report hung tasks. The paging alerts for a hung
  primary disk are [PatroniPrimaryDiskStalled](PatroniPrimaryDiskStalled.md) and
  [PatroniPrimaryDiskDegraded](PatroniPrimaryDiskDegraded.md).
- **Fires a few minutes after the reports start, and clears about 14 minutes after the last one.**
  Points reach Mimir about 4 minutes after Cloud Monitoring records them, and the alert looks back
  10 minutes. In the gstg test, a report every 30 seconds fired the alert about 2 minutes in.
- **A single report can be missed.** The stackdriver-exporter exports only the newest point of each
  series, and picks up a new series a minute or more late, so one report after a quiet period often
  never reaches Mimir (2 of 3 times in the gstg test). A real hang keeps reporting: the kernel
  reports each blocked task again every `kernel.hung_task_timeout_secs`, which is what makes the
  alert reliable.
- **Can resolve while the node is still hung, where reports are capped.** The kernel stops after
  `kernel.hung_task_warnings` reports per boot. Chef sets it to `-1` (no limit) on Postgres nodes in
  gstg ([chef-repo MR](https://gitlab.com/gitlab-com/gl-infra/chef-repo/-/merge_requests/8264)) and
  gprd ([chef-repo MR](https://gitlab.com/gitlab-com/gl-infra/chef-repo/-/merge_requests/8280)). A
  node with Chef disabled keeps the Ubuntu default of `10` until Chef runs again. Check a node with
  `sysctl kernel.hung_task_warnings`. Once the cap is reached, the kernel logs
  `Future hung task reports are suppressed` at `KERN_INFO`, so it's in `dmesg` but not on the
  serial console. A resolve doesn't mean the IO recovered.
- **To roll back the cap**, set `hung_task_warnings` to `"10"` in the role rather than reverting.
  The `sysctl` cookbook writes `/etc/sysctl.d/99-chef-kernel.hung_task_warnings.conf` and never
  removes it, so a revert keeps `-1` across reboots.
- **The serial console carries the header line, not the stack.** Ubuntu sets
  `kernel.printk = 4 4 1 7` (`/etc/sysctl.d/10-console-messages.conf`), so only messages at `KERN_ERR` and above reach the console. The header
  is `KERN_ERR`, but the kernel prints the blocked task's stack at `KERN_INFO`. Use step 4 for
  stacks.
- Can't fire unless the `kernel_hung_task` log-based metric exists in the project. It's defined in
  config-mgmt for `gitlab-staging-1`
  ([MR](https://ops.gitlab.net/gitlab-com/gl-infra/config-mgmt/-/merge_requests/15818)) and
  `gitlab-production`
  ([MR](https://ops.gitlab.net/gitlab-com/gl-infra/config-mgmt/-/merge_requests/15832)). The
  stackdriver-exporter already collects every `logging.googleapis.com` metric
  ([argocd/apps `services/stackdriver-exporter`](https://gitlab.com/gitlab-com/gl-infra/argocd/apps/-/tree/main/services/stackdriver-exporter)).

## Escalation

If the node is the primary and isn't responding, this is an outage for the cluster: declare an
incident, and escalate to the DBO (Database Operations) on-call with `/incident escalate` in the
incident channel ([manual escalation](../../incident-io/oncall.md#manual-escalation)). Otherwise,
raise it in `#g_database_operations`.

## Related links

- [Alert definition](https://gitlab.com/gitlab-com/runbooks/-/blob/master/libsonnet/alerts/patroni-kernel-hung-task-alerts.libsonnet)
- [Link to edit this playbook](PatroniKernelHungTask.md)
- [Corrective action: alert on kernel hung tasks and capture stacks automatically](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23156)
- [Kernel `hung_task_*` sysctls](https://docs.kernel.org/admin-guide/sysctl/kernel.html)
- [Linux magic SysRq key](https://docs.kernel.org/admin-guide/sysrq.html)
