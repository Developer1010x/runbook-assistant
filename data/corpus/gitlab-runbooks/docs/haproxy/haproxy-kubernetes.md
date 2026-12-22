# HAProxy on Kubernetes

The HAProxy fleet runs on pods on GKE, one release per
flavor and traffic kind. The design and the decisions behind it are in the
[HAProxy on Kubernetes design document](https://handbook.gitlab.com/handbook/engineering/architecture/design-documents/haproxy_kubernetes/).
This section contains knowledge that is useful for engineers on-call. Everything below works the same on
pre, gstg and gprd.

## Where things are

| Environment | Cluster | `glsh kube use-cluster` |
| --- | --- | --- |
| pre | `pre-gitlab-gke` | `pre-gitlab-gke` |
| gstg | `gitlab-36dv2` | `gstg-gitlab-36dv2` |
| gprd | `gitlab-3okls` | `gprd-gitlab-3okls` |

Namespace `haproxy`. One release per shard, named `haproxy-<shard>`:
`main-http`, `main-ssh`, `main-kas`, `main-internal-http`, `main-internal-kas`,
`ci`, `registry`, `pages`
([ADR 003](https://handbook.gitlab.com/handbook/engineering/architecture/design-documents/haproxy_kubernetes/decisions/003_release_topology/)).
Each release has one Deployment per zone, `haproxy-<shard>-<zone>`, pinned to
that zone, with its own ConfigMap and HPA, all behind one
`LoadBalancer` Service on a reserved address
([ADR 004](https://handbook.gitlab.com/handbook/engineering/architecture/design-documents/haproxy_kubernetes/decisions/004_zone_locality/)).
Backends in the pod's own zone are active, the other zones are `backup`.
A PodDisruptionBudget per Deployment allows one pod out at a time.

```shell
kubectl -n haproxy get pods -l app.kubernetes.io/instance=haproxy-main-http -o wide
kubectl -n haproxy get svc
```

Each pod runs the `haproxy` container and the `agent` sidecar
([gitlab-haproxy-agent](agent.md)). It reads the server states from
Consul KV. The chatops canary commands and the keys in
[Setting server state](haproxy.md#setting-server-state) apply to the pods.
The stats socket is `/run/haproxy/admin.sock` in the
`haproxy` container and `socat` is in the image:

```shell
kubectl -n haproxy exec deploy/haproxy-main-http-us-east1-b -c haproxy -- \
  sh -c 'echo "show servers state" | socat stdio /run/haproxy/admin.sock'
```

Stats and Prometheus metrics are on port 7331 of every pod
(`kubectl port-forward`, then `/` for the stats page, `/metrics`). Metrics
have `type="haproxy"` and a `shard` label, one shard per release.

## Configuration

Everything is in
[argocd/apps](https://gitlab.com/gitlab-com/gl-infra/argocd/apps/-/tree/main/services/haproxy),
rendered by the
[haproxy chart](https://gitlab.com/gitlab-com/gl-infra/charts/-/tree/main/gitlab/haproxy)
([ADR 002](https://handbook.gitlab.com/handbook/engineering/architecture/design-documents/haproxy_kubernetes/decisions/002_chart_and_images/)).
The `haproxy.cfg` of a shard is the `config:` template in
`services/haproxy/env/<env>/shards/<shard>/values.yaml`. The backend servers
are the `pools` in `services/haproxy/env/<env>/values.yaml`. A config change
is a merge request, and the merge rolls the pods. Rollback is a revert.

The `haproxy` ApplicationSet syncs on its own with RollingSync: pre and gstg
(non-prod), half of the Applications at a time, then gprd one Application at
a time. The order is best effort: gprd can sync before gstg.
For a change that must be checked on gstg before gprd, use separate MRs for
gstg and gprd. A broken config fails the startup probe of the first new
pods, and the rollout of that Application stalls there while the old pods
keep serving, in whichever environment syncs first. If
the pods have not rolled a few minutes after a merge, look at the
ApplicationSet first:

```shell
kubectl -n argocd get applicationset service-haproxy -o json | jq '.status.applicationStatus'
```

An Application that is still `OutOfSync` after its sync (for example a resource
flagged `requiresPruning` after a rename) stops the step from completing, and
with it every later step. A sync with prune on that Application clears it.

Certificates and the stats password come from Vault through External
Secrets
([ADR 005](https://handbook.gitlab.com/handbook/engineering/architecture/design-documents/haproxy_kubernetes/decisions/005_configuration_inputs/)).

## Deny lists and other lists

The lists under `/etc/haproxy/lists/` on the pods (`deny-403-ips.lst`,
`deny-403-paths-regex.lst`, `deny-403-user-agents.lst`,
`deny-403-pages-domains.lst`, `blocklist-uris.lst`, `require-captcha.lst`)
come from the
[front-end-security](https://gitlab.com/gitlab-com/security-tools/front-end-security)
repository: a pipeline on `master` publishes them to Vault, External Secrets
picks them up within 5 minutes, and Reloader restarts the pods that mount
them. A merge in `front-end-security` is on the pods in about 10 minutes
without any further action. See
[Blocking individual IPs and Net Blocks](ban-netblocks-on-haproxy.md).

## Where traffic comes from

The pods are the only HAProxy fleet, and no second path exists to move traffic to
([ADR 001](https://handbook.gitlab.com/handbook/engineering/architecture/design-documents/haproxy_kubernetes/decisions/001_traffic_cutover/)).

| Release | Traffic comes through | Changed in |
| --- | --- | --- |
| `main-http` | Cloudflare Spectrum on 80/443 | the origin list of the Spectrum app, see [Moving a Spectrum origin](haproxy.md#moving-a-spectrum-origin) |
| `main-ssh`, `main-kas` | Spectrum origin lists (`tcp/22`, `tcp/8150`, altssh `tcp/443`) | the same |
| `main-internal-http`, `main-internal-kas`, `ci` | internal DNS records with the address of the Service | the record in config-mgmt |
| `registry`, `pages` | the Service on the published address. Pages, and registry in gstg, also have an IPv6 load balancer on the NEGs of the Service | `loadBalancerIP` of the Service in argocd/apps, and the NEG backends of the IPv6 load balancer in config-mgmt |

A release that misbehaves after a change is fixed by reverting the change.
To take pods or a zone out, see Draining.

## Draining

A pod drains itself when it is deleted: the `preStop` hook disables the
release's check frontend (`check_https`, `check_ssh` or `check_kas`). The
load balancer health check and the readiness probe fail and new connections
stop within 30 seconds. Then HAProxy gets a soft stop and established
connections finish, up to `hard-stop-after` (30 minutes). Node drains and
rolling updates go through this path.

To drain one pod without deleting it, do what the hook does. `enable
frontend` undoes it:

```shell
kubectl -n haproxy exec <pod> -c haproxy -- \
  sh -c 'echo "disable frontend check_https" | socat stdio /run/haproxy/admin.sock'
```

To take a zone out of a release, remove it from `zonal.zones` in the shard's
values and merge. The Deployment for that zone is deleted and its pods drain
as above. There is no quicker zone switch: the HPA scales a Deployment back
up if you scale it to 0 by hand.

Rolling updates need room for a surge pod in every zone. If pods
sit in `Pending` during a roll, check the node pools (`RESOURCE_POOL_EXHAUSTED`
and `QUOTA_EXCEEDED` show in the cluster-autoscaler status ConfigMap in
`kube-system`).

## Logs

Request logs are JSON on stdout. They are in BigQuery, dataset
`haproxy_logs`, table `stdout`, in the environment's project
(`gitlab-production`, `gitlab-staging-1`), partitioned
by day. See [HAProxy Logging](haproxy-logging.md). The same lines are in Cloud
Logging as `resource.type="k8s_container"`, namespace `haproxy`, container
`haproxy`, and `kubectl logs -c haproxy` on a pod for the last minutes.
