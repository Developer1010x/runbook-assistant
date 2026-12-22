# Blocking and Disabling Things in HAProxy

## First and Foremost

- **Don't Panic!**
- Blocking should be in Cloudflare, not at HAProxy. Cloudflare is the **preferred first option for blocking HTTP/S traffic**.
  See the [Cloudflare blocking and managing traffic runbook](../cloudflare/managing-traffic.md#when-to-block-and-how-to-block) for the general guide on blocking, including the decision matrix and scenarios.
- Make a plan for how to test your change - breaking things at the front door would be bad.
  Get a second set of eyes to look at your change / MR.

## Background

HAProxy is the main load balancer we use. The configuration of a release is the `config:` template in `services/haproxy/env/<env>/shards/<shard>/values.yaml` in [argocd/apps](https://gitlab.com/gitlab-com/gl-infra/argocd/apps/-/tree/main/services/haproxy). See [HAProxy on Kubernetes](haproxy-kubernetes.md#configuration).

IP, path, user-agent and pages-domain blocks are list entries in [front-end-security](https://gitlab.com/gitlab-com/security-tools/front-end-security) and need no config change. See [Deny lists and other lists](haproxy-kubernetes.md#deny-lists-and-other-lists).

## How To

### Apply a quick configuration?

Add the rule to the `config:` template of the shard and open a merge request. The merge rolls the pods, pre and gstg before gprd. Rollback is a revert.

#### Samples of configurations

##### Deny a path with the DELETE http method

```
acl is_stop_impersonation  path_beg         /admin/users/stop_impersonation
acl is_delete method DELETE
http-request deny if is_delete is_stop_impersonation
```

### Disable a whole service in a load balancer

A service is a server row in a backend. This is useful when we want to isolate a given worker and get it out of the load balancing rotation.

Set the state of the server to `drain` or `maint` through Consul KV, and delete the key to enable it again. See [Setting server state](haproxy.md#setting-server-state).
