# HAProxyAgentConsulSyncStale

## Overview

[gitlab-haproxy-agent](https://gitlab.com/gitlab-com/gl-infra/gitlab-haproxy-agent)
runs as a sidecar in every HAProxy pod and answers haproxy agent-check probes with the
desired server state held in consul KV (see
[the agent runbook](../agent.md)).
This alert fires when the agent in a pod has not completed a consul read in
15 minutes. Its consul watch normally returns at least every 5 minutes even
when nothing changed, so this means the watch is broken in that pod.

There is no customer impact: the agent keeps answering haproxy from its last
synced copy, and haproxy keeps the last received state for each server. The
impact is operational. Desired-state writes to consul KV (drains, weight
changes) are not reaching the affected pod, so a drain issued
during an incident will not take effect there.

## Services

- [Service Overview](../README.md)
- Owner: [Production Engineering: Networking & Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/production-engineering/networking-and-incident-management/)
- **Label**: gitlab-com/gl-infra/production~"Service::HAProxy"

## Diagnosis

On the affected pod (the `pod` label):

```shell
kubectl -n haproxy logs <pod> -c agent --since 30m
```

For the metrics of the agent, forward the port in a second terminal and stop it with Ctrl-C when done:

```shell
kubectl -n haproxy port-forward <pod> 9778:9778
```

```shell
curl -s localhost:9778/-/metrics | grep gitlab_haproxy_agent_kv
```

The agent logs consul read failures with backoff. It reads from the Consul
client on the node of the pod. The usual causes are a broken Consul client on
that node or a consul cluster problem, in which case other consul-dependent
alerts will fire alongside this one.

## Remediation

- If the Consul client on the node is broken, fix that first. The agent
  recovers on its own once consul answers again.
- Deleting the pod is safe at any time: it drains and is replaced, see
  [Draining](../haproxy-kubernetes.md#draining). While the agent is down or
  stale, haproxy keeps the last received state for every server.
- To verify recovery, watch the staleness reset, with the port forward from above:

  ```shell
  curl -s localhost:9778/-/metrics | grep kv_last_sync
  ```

- If a drain was issued while the pod was stale, confirm it took effect
  after recovery via the stats socket (`show stat`, see [the agent runbook](../agent.md#verifying)), or
  re-issue the KV write.
