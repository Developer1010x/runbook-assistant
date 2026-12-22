# Blocking individual IPs and Net Blocks on HA Proxy

## First and Foremost

- **Don't Panic!**
- Be careful when manipulating the ip blacklist.

## Background

From time to time it may become necessary to block IP addresses or networks of IP addresses from accessing GitLab.
We now generally use Cloudflare for that — see the [Cloudflare blocking and managing traffic runbook](../cloudflare/managing-traffic.md#when-to-block-and-how-to-block), which is the **preferred first option for blocking HTTP/S traffic**. As of now GitLab Pages and Registry are not behind Cloudflare. There are also situations where Cloudflare simply doesn't offer functionality we need, for example if we need to block SSH traffic from certain locales, but not an entire country.
In this case we can still use the old way by managing those IP addresses in the file
[deny-403-ips.lst](https://gitlab.com/gitlab-com/security-tools/front-end-security/-/blob/master/deny-403-ips.lst) in the
[security-tools/front-end](https://gitlab.com/gitlab-com/security-tools/front-end-security) repository. Updates to this file
reach the [HAProxy pods](haproxy-kubernetes.md#deny-lists-and-other-lists) through a pipeline on `master` that publishes the lists to Vault. The pods have them about 10 minutes after the merge.

**Even if it's called `deny-403-ips.lst` - it will also block non-HTTP traffic!**

## How do I

### See what IP addresses are currently blocked

Open [deny-403-ips.lst](https://gitlab.com/gitlab-com/security-tools/front-end-security/-/blob/master/deny-403-ips.lst).

Or, in the `haproxy` container of a pod, look into `/etc/haproxy/lists/deny-403-ips.lst`.

### Add a netblock to the list

Just like Santa Clause, you want to check your list twice before you sort the naughties into the blackhole.

- Edit and commit [deny-403-ips.lst](https://gitlab.com/gitlab-com/security-tools/front-end-security/-/blob/master/deny-403-ips.lst).
  - All IP addresses must have a subnet mask, even if it's a single address (/32).
  - There are also automations (e.g. [`geoblockr`](https://gitlab.com/gitlab-com/gl-infra/geoblockr)) adding to/removing from the list, so take special note of any comments in the file.
- The pods need nothing further: the `publish` job of the pipeline on `master` writes the lists to Vault, External Secrets syncs within 5 minutes and Reloader restarts the pods.

### Remove a netblock from the list

Same as above.

## CLEAN UP

It is important to note that blackhole entries ***DO NOT*** clean up after themselves,
you must remove the entries after the threat or issue has been mitigated / resolved.
When a network is blackholed the users are not able to reach ANY of the GitLab infrastructure
that depends upon the HA Proxies (almost all of it!).
This makes it even more important that you clean up after yourself.
You will probably want to work together with the abuse team and support.
