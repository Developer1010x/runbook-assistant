# HAProxyCIGatewayGit4xxHigh

## Overview

ci-gateway is the `https_git_ci_gateway` frontend on the `ci` HAProxy shard. Hosted-runner
jobs on GitLab.com fetch their repositories through it. This alert fires when, for 10
minutes, its `https_git` backend answers either:

- more than 30 4xx responses a second, about twice the highest rate seen before the alert
  was added; or
- more than 5% of its responses with 4xx, at over 5 a second. This catches a rise at quiet
  times that stays under 30 a second.

It pages the GitLab.com EOC, who triages it with the steps below and raises suspected misuse
with SIRT.

Some 4xx responses are normal: about 1% of responses (median 0.7%, p99 3.4% in December
2026), mostly `401`s on `info/refs`. The 4xx rate rises and falls with CI traffic. A sustained
rise above that usually means:

- many failed Git logins from CI job VMs, which can be misuse;
- a broken or misconfigured CI setup across many jobs, for example an expired or revoked token
  reused by a project;
- an application change that answers Git requests with 4xx.

The alert is interim. It stays while the interim ci-gateway Git change is in place, see
<https://gitlab.com/gitlab-org/gitlab/-/work_items/635875>.

## Services

- [HAProxy on Kubernetes](../haproxy-kubernetes.md)
- Owner: [Production Engineering: Networking & Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/production-engineering/networking-and-incident-management/)
- **Label**: gitlab-com/gl-infra/production~"Service::HAProxy"

## Diagnosis

1. Check which status codes and how many job VMs are involved. In Kibana (`pubsub-workhorse-inf-gprd*`), ES|QL:

   ```sql
   FROM pubsub-workhorse-inf-gprd*
   | WHERE @timestamp > NOW() - 30 minutes
     AND json.status >= 400 AND json.status < 500
     AND json.uri.keyword LIKE "*.git/*"
     AND CIDR_MATCH(TO_IP(json.remote_ip.keyword),
       "10.12.0.0/14", "10.25.0.0/16", "10.27.0.0/16", "10.4.0.0/16",
       "10.16.0.0/16", "10.17.0.0/16", "10.18.0.0/16", "10.21.0.0/16", "10.22.0.0/16", "10.23.0.0/16", "10.24.0.0/16",
       "10.28.0.0/16", "10.29.0.0/16", "10.31.0.0/16", "10.32.0.0/16", "10.33.0.0/16", "10.38.0.0/16", "10.39.0.0/16",
       "10.10.48.0/21", "10.10.248.0/21", "10.11.8.0/21")
   | STATS n = COUNT(*), vms = COUNT_DISTINCT(json.remote_ip.keyword) BY json.status
   | SORT n DESC
   ```

   The ranges are the hosted-runner job VM subnets peered with `ci-gateway`:

   | Range | Job VMs |
   | --- | --- |
   | `10.12.0.0/14` | Linux amd64 and arm64, us-east1 and us-central1 |
   | `10.25.0.0/16` | Windows (`saas-w-m-amd64-0`) |
   | `10.27.0.0/16` | Windows private |
   | `10.4.0.0/16` | `qa-amd64-0` |
   | `10.16.0.0/16` to `10.18.0.0/16`, `10.21.0.0/16` to `10.24.0.0/16` | us-east5 fallback |
   | `10.28.0.0/16`, `10.29.0.0/16`, `10.31.0.0/16` to `10.33.0.0/16`, `10.38.0.0/16`, `10.39.0.0/16` | us-east4 fallback |
   | `10.10.48.0/21`, `10.10.248.0/21`, `10.11.8.0/21` | GPU |

   Jobs move to the fallback regions when us-east1 is short of capacity. The source of truth
   is the subnets of the networks peered with `ci-gateway` in the `gitlab-ci-155816` project
   and the `ci-gateway-allow-runners` firewall rule in gprd. If they change, update this list.

1. Find the VMs and repositories behind it:

   ```sql
   FROM pubsub-workhorse-inf-gprd*
   | WHERE @timestamp > NOW() - 30 minutes
     AND json.status == 401
     AND json.uri.keyword LIKE "*.git/*"
     AND CIDR_MATCH(TO_IP(json.remote_ip.keyword),
       "10.12.0.0/14", "10.25.0.0/16", "10.27.0.0/16", "10.4.0.0/16",
       "10.16.0.0/16", "10.17.0.0/16", "10.18.0.0/16", "10.21.0.0/16", "10.22.0.0/16", "10.23.0.0/16", "10.24.0.0/16",
       "10.28.0.0/16", "10.29.0.0/16", "10.31.0.0/16", "10.32.0.0/16", "10.33.0.0/16", "10.38.0.0/16", "10.39.0.0/16",
       "10.10.48.0/21", "10.10.248.0/21", "10.11.8.0/21")
   | STATS n = COUNT(*), repos = COUNT_DISTINCT(json.uri.keyword) BY json.remote_ip.keyword
   | SORT n DESC
   | LIMIT 20
   ```

   A healthy job VM shows one or a few `401`s per repository it fetches. Tens of repositories
   from one VM is normal (submodules, multi-project jobs): in December 2026 the busiest VMs
   showed about 50 `401`s across 25 to 30 repositories in 30 minutes. A VM with hundreds or
   thousands of `401`s, or hundreds of repositories, is the pattern to look at.

1. Decide which case it is:
   - **A few VMs with hundreds of failed logins, or hundreds of repositories from one VM:** suspected
     misuse. Go to [Escalation](#escalation).
   - **Many VMs, one project or group:** likely a broken CI setup in that project. No action
     is needed from us unless it causes load.
   - **Many VMs, many projects, starting at a deploy:** likely an application change. Check
     recent deployments and raise it in `#production`.

## Escalation

Raise suspected misuse with SIRT using the `/security` Slack command (in a new message, not a
thread). Include:

- the alert, its start time and a link to the Kibana query above;
- the top VM addresses, their request counts and the repositories they hit.

SIRT identifies the jobs and accounts behind the VMs and decides on action, such as blocking
the accounts. See
[Engaging the Security Engineer On-Call](https://handbook.gitlab.com/handbook/security/security-operations/sirt/engaging-security-on-call/).

Blocking VM addresses at HAProxy does not help: job VMs are short-lived and their addresses
are reused by other customers' jobs.
