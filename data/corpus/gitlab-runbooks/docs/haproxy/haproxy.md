# HAProxy Management at GitLab

## Overview

GitLab uses HAProxy for directing traffic to various fleets in our infrastructure.
It runs as pods on GKE, one release per traffic kind. Operating the pods (clusters, configuration,
draining, logs) is in [HAProxy on Kubernetes](haproxy-kubernetes.md).

| Release | Traffic | Frontends | Backends |
| --- | --- | --- | --- |
| `main-http` | HTTP/HTTPS for gitlab.com | `http`, `https` | `web`, `main_web`, `api`, `main_api`, `https_git`, `websockets`, `ai_assisted`, `asset_proxy`, `packhorse` and the `canary_*` ones |
| `main-internal-http` | the same, for clients inside the network | `http`, `https` | as `main-http` |
| `main-ssh` | SSH for gitlab.com | `ssh` | `ssh` |
| `main-kas`, `main-internal-kas` | GitLab Agent for Kubernetes | `kas` | `kas`, `kas_grpc`, `kas_k8s_proxy` and the `canary_*` ones |
| `ci` | gateway for internal CI runners | `https_git_ci_gateway` | `api`, `https_git`, `packhorse`, `ci_gateway_catch_all`, `ci_gateway_git_repo_redirection` and the `canary_*` ones |
| `registry` | HTTP/HTTPS for registry.gitlab.com | `http`, `registry_https` | `registry`, `canary_registry` |
| `pages` | HTTP/HTTPS for `*.gitlab.io` and custom Pages domains | `pages_http`, `pages_https` | `pages_http`, `pages_https` |

Every release also has `check_*` frontends for the load balancer health checks.

```mermaid
graph TB

a[client request] --> b[Route 53]
a --> c[CloudFlare]
c --> d[GCP Load Balancer]
d --> e[HAProxy Frontend]
e --> f[backend choice]
f --> g[HAProxy Backend]
h[CI Runner] --> d
```

## Frontend and Backend Configuration

- HAProxy frontends define how requests are forwarded to backends.
- Backends configure a list of servers for load balancing.
- The configuration of a release is the `config:` template in `services/haproxy/env/<env>/shards/<shard>/values.yaml` in
  [argocd/apps](https://gitlab.com/gitlab-com/gl-infra/argocd/apps/-/tree/main/services/haproxy).
  The backend servers are the `pools` in `services/haproxy/env/<env>/values.yaml`.

### Kubernetes Backends

For services which reside in Kubernetes, we have one backend that sends all traffic going to each cluster.
For the purposes of cost savings, backends that reside in the same zone are active,
while backends that are in differing zones are marked as `backup` in the `server` configuration line.
Doing so enables us to still send traffic to a differing zone should we suffer a zonal failure.
We obtain some cost savings with this as traffic is mostly kept inside of a single zone.
Example:

```mermaid
graph TB

a[HAProxy pod in zone b] --> b[cluster b]
a -->|backup| c[cluster c]
a -->|backup| d[cluster d]
```

## Load balancing

Currently the HAProxy backend configuration is such that
every pool of servers is round-robin with the exception of `asset_proxy`, `ssh` and `pages`.
There is an open issue to discuss using sticky sessions for the web backend,
see [this](https://gitlab.com/gitlab-com/gl-infra/production-engineering/-/issues/5253).

## Server Weights

By default all servers attached to the backends have the same weight of `100` with the exception of
the canary servers which are also in the non-canary backends with a weight of zero.
It is possible to direct all traffic to canary but
the normal way we send traffic is through a static list of request paths for internal projects.
For more information see the [canary release documentation](https://gitlab.com/gitlab-org/release/docs/-/blob/master/general/deploy/canary.md)

## Draining

Draining a pod, a zone or a release is in [HAProxy on Kubernetes](haproxy-kubernetes.md#draining).
Draining a backend server is in [Setting server state](#setting-server-state).

### Canary

Canary can be drained directly using chatops in the #production Slack channel, examples:

- Drain cny in staging `/chatops gitlab run canary --disable --gstg`
- Drain cny in production `/chatops gitlab run canary --disable --gprd`
- Enable cny in production `/chatops gitlab run canary --enable --gprd`

This writes one consul KV key, `gitlab-haproxy-agent/state/canary`, which
every canary server on every HAProxy pod picks up within seconds. See
[gitlab-haproxy-agent](agent.md) and the
[Canary ChatOps documentation](https://gitlab.com/gitlab-org/release/docs/-/blob/master/general/deploy/canary.md#canary-chatops).

## Setting server state

Server admin state (`ready`, `drain`, `maint`) is set through consul KV and
applied by [gitlab-haproxy-agent](agent.md) on every HAProxy pod within
seconds. For canary, use chatops (`/chatops run canary --disable|--enable
--gprd`). For anything else, or when chatops is unavailable, write the key
from a console node:

```shell
consul kv get -recurse gitlab-haproxy-agent/state/                                # everything currently set
consul kv put gitlab-haproxy-agent/state/canary drain                             # the whole canary set
consul kv put gitlab-haproxy-agent/state/https_git/git-https-gke-us-east1-b drain # one server row
consul kv delete gitlab-haproxy-agent/state/https_git/git-https-gke-us-east1-b    # back to ready
```

Note, this will trigger the [`HAProxyServerDown`](#server-down) alert.
Before you drain a server, add [a new silence](https://alerts.gitlab.net/#/silences/new).

**Important**:
Be sure to alert release managers on *Slack* when changing the state of servers in HAProxy by mentioning `@release-managers`.

Example Matchers:

- Name: `alertname`, Value: `HAProxyServerDown`
- Name: `server`, Value: `git-https-gke-us-east1-b`

Be sure to put a link to an issue in the alert silence comment.

Key names, canary, and troubleshooting are in [agent.md](agent.md).

## Moving a Spectrum origin

Cloudflare Spectrum reaches the HAProxy fleet through one application per hostname and port (`pre.gitlab.com` `tcp/443`, `gitlab.com` `tcp/22`, ...), each with its own list of origin addresses. Moving a port to a different origin is a change to that application's `origin_direct`.

The dashboard form takes a single origin address and drops the others on save. Use the API through `glsh`:

The token is a personal one from <https://dash.cloudflare.com/profile/api-tokens>: one permission, Zone, Zone Settings, Edit, on the zone you are changing (Spectrum applications are under Zone Settings in Cloudflare's permission model).

```shell
export CLOUDFLARE_API_TOKEN=...
glsh cloudflare-spectrum-origin gitlab.com show pre.gitlab.com tcp/443
glsh cloudflare-spectrum-origin gitlab.com set pre.gitlab.com tcp/443 35.231.125.192          # dry run
glsh cloudflare-spectrum-origin --apply gitlab.com set pre.gitlab.com tcp/443 35.196.190.57,35.231.125.192  # half of new connections
glsh cloudflare-spectrum-origin --apply gitlab.com set pre.gitlab.com tcp/443 35.231.125.192                # all
glsh cloudflare-spectrum-origin --apply gitlab.com rollback pre.gitlab.com tcp/443
```

`set` replaces the origin list with the origins given; Spectrum balances new connections across them with no weights and no health check, so a list of old and new origins is a partial move and a dead entry fails its share of connections. It saves the application as read to `spectrum-<hostname>-tcp-<port>.before.json` in the current directory, refuses to run again while that file exists, and changes `origin_direct` only; `rollback` writes that file back and renames it to `*.rolled-back-<time>.json`, so a new `set` can follow. New connections follow the origin within seconds, existing connections are not cut.

The applications are managed by Terraform (`port_ip_override` in config-mgmt). Move by hand to test or to roll back fast, then update `port_ip_override` to match in the same hour. A plan does not reliably show a manual change: plans run after manual origin changes showed no difference. Do not expect the next apply to revert it, and do not leave config-mgmt out of date.

## HAProxy Alert Troubleshooting

### Reason

- Errors are being reported by HAProxy, this could be a spike in 5xx errors,
  server connection errors, or backends reporting unhealthy.

### Prechecks

- Examine the health of all backends and the HAProxy dashboard
  - HAProxy - <https://dashboards.gitlab.net/d/haproxy/haproxy>
  - HAProxy Backend Status - <https://dashboards.gitlab.net/d/haproxy-main/haproxy-overview>
- Is the alert specific to canary servers or the canary backend?
  Check canaries to ensure they are reporting OK.
  If this is the cause you should immediately change the weight of canary traffic.
  - Canary traffic: the `cnyHttpsServices` panels on <https://dashboards.gitlab.net/d/haproxy-main/haproxy-overview>
  - To disable canary traffic
    see the [Canary ChatOps documentation](https://gitlab.com/gitlab-org/release/docs/-/blob/master/general/deploy/canary.md#canary-chatops)

### Resolution

- If there is a single backend server alerting, check to see if the node is healthy on the host status dashboard.
  It is possible in some cases, most notably the git server where
  it is possible to reject connections even though the server is reporting healthy.
  Check the health of the deployment in Kubernetes:

  ```
  kubectl --namespace gitlab get deployment gitlab-gitlab-shell
  kubectl --namespace gitlab get pods --selector app=gitlab-shell
  ```

- HAProxy logs are in BigQuery, see [HAProxy Logging](./haproxy-logging.md).
- If the errors are from pages backends,
  consider possible intentional abuse or accidental DoS from specific IPs or for specific domains in Pages
  - Client IPs can be identified by volume from the HAProxy logs of the `pages` release, see [HAProxy Logging](./haproxy-logging.md).
    Identifying problematic levels is not set in stone; hopefully if there is one or two (or a subnet), they will stand out.
    - To block an IP see [Blocking individual IPs and Net Blocks](ban-netblocks-on-haproxy.md).
      This will block that IP across *all* releases (pages, web, api etc), so be sure you want to do this.
  - Problem sites/projects/domains can be identified with the `Gitlab-Pages activity` dashboard on
    Kibana - <https://log.gprd.gitlab.net/app/kibana#/dashboard/AW6GlNKPqthdGjPJ2HqH>
    - To block a domain see [Block specific pages domains](../pages/block-pages-domain.md).
      This will block only the named domain (exact match) in pages, preventing the request ever making it to the pages deployments.
      This is very low-risk.

### Server Down

HAProxy will mark a server for a backend down if it is unreachable or has a failing health check.

It will also be marked down if the server has been drained through [consul KV](#setting-server-state).

- From the server, check the logs of the process.
