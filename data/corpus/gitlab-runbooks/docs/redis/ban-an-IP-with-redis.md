# Blocking individual IPs using Redis and Rack Attack

## First and foremost

* *Don't Panic*
* Be very careful with Redis. There are commands that can be run from the command line that lock it up entirely without warning.

## Background

Redis is the session store and short-term cache. It's used by the Rack Attack module to perform temporary bans and throttling
against specific IP addresses. It should not be used to ban netblocks.

## How do I

### Connect to Redis

Connecting to Redis is done via the `redis-cli` command line program included with Omnibus. Replace `10.0.0.1`
with the IP of a Redis node.

```
worker$ /opt/gitlab/embedded/bin/redis-cli -h 10.0.0.1
10.0.0.1:6379> auth <password>
10.0.0.1:6379>
```

### Find the Redis master node

Writes to Redis can only be performed from the Redis master node. To determine which
host is the master node you can query the currently connected node:

```
worker$ /opt/gitlab/embedded/bin/redis-cli -h 10.0.0.1
10.0.0.1:6379> auth <password>
10.0.0.1:6379> info replication
# Replication
role:slave
master_host:10.0.0.2
master_port:6379
master_link_status:up
master_last_io_seconds_ago:0
master_sync_in_progress:0
slave_repl_offset:xxx
slave_priority:100
slave_read_only:1
connected_slaves:0
master_repl_offset:xxx
repl_backlog_active:0
repl_backlog_size:xxx
repl_backlog_first_byte_offset:xxx
repl_backlog_histlen:xxx
```

Or if you're already connected to the master:

```
# Replication
role:master
connected_slaves:4
slave0:ip=xxx,port=6379,state=online,offset=xxx,lag=1
slave1:ip=xxx,port=6379,state=online,offset=xxx,lag=1
slave2:ip=xxx,port=6379,state=online,offset=xxx,lag=1
slave3:ip=xxx,port=6379,state=online,offset=xxx,lag=1
master_repl_offset:xxx
repl_backlog_active:1
repl_backlog_size:xxx
repl_backlog_first_byte_offset:xxx
repl_backlog_histlen:xxx
```

Note that the Redis master node can move *while you are connected* to it. So you
may find that you get an error when writing a new key saying you cannot write to
a slave node. When this happens repeat the above process to find the new master.

Redis-cli will also drop authentication frequently, forcing you to re-auth.

### Ban a single IP

Rack Attack supports blocking via two methods: throttling and blacklisting. In this
case we are only concerned with blacklisting a single IP `192.168.0.1`.

```
worker$ /opt/gitlab/embedded/bin/redis-cli -h 10.0.0.1
10.0.0.1:6379> auth <password>
10.0.0.1:6379> setex cache:gitlab:rack::attack:allow2ban:ban:192.168.0.1 86400 "1"
```

This will ban the IP for 24 hours (86400 seconds) by storing the value "1" in the listed
key. Since this isn't a preferred method to blacklist a host it's best not to use a longer TTL.
`setex` is equivalent to `set <keyname> <keyvalue> ex <expiry_period_in_s>`

### Get currently banned IPs

DO NOT use `KEYS` for searching for keys on production, this will freeze the redis server for tens of seconds if not minutes.
Instead use:

```
/opt/gitlab/embedded/bin/redis-cli -a $REDIS_MASTER_AUTH -h 127.0.0.1 -p 6379 --scan --pattern 'cache:gitlab:rack::attack:allow2ban:ban:*'
```

### Should a block need to be removed

For a Git authentication ban on GitLab.com, see [Remove a Git authentication ban](#remove-a-git-authentication-ban).

Removing blocks is as simple as removing the key in Redis.

```
worker$ /opt/gitlab/embedded/bin/redis-cli -h 10.0.0.1
10.0.0.1:6379> auth <password>
10.0.0.1:6379> del cache:gitlab:rack::attack:allow2ban:ban:192.168.0.1
```

### Rack attack redis data structure

Banned ip addresses are stored as names of keys.
These keys are of type string.
Storing the value of "1" will block the ip address.
The namespaces used for storing those keys is `cache:gitlab:rack::attack:allow2ban:ban`

### Git authentication bans (Labkit)

GitLab bans an IP after repeated failed Git HTTP or container registry authentications.
On GitLab.com, Labkit stores this ban, not `Rack::Attack::Allow2Ban`.
The `cache:gitlab:rack::attack:allow2ban:*` keys above apply only when the `use_labkit_git_basic_auth_ban` feature flag is disabled.
While that flag is enabled, GitLab does not read those keys, so to add or remove one has no effect on Git authentication.

The keys are on the `redis-cluster-ratelimiting` instance:

| Key | Content |
| --- | --- |
| `labkit:rl:{git_basic_auth:failed_auth_ban_by_ip:ip:<bucket>}` | Failure counter |
| `labkit:rl:{git_basic_auth:failed_auth_ban_by_ip:ip:<bucket>}:ban` | Ban, with a TTL of `bantime` |

`<bucket>` is the address that the rule counts:

* For an IPv4 address, the bucket is the exact address, for example `192.168.0.1`.
* For an IPv6 address, the bucket is the exact address while the `rate_limiter_bucket_ipv6_by_prefix` feature flag is disabled.
  When the flag is enabled, the bucket is the network at the `ipv6_rate_limit_prefix_length` application setting (default `64`), for example `2001:db8:1:2::`.
  One ban then applies to all addresses in that network.

The `Rack_Attack` lines with `env: blocklist` in `auth_json.log` show the client address in `remote_ip`.
They do not show the bucket.

#### Remove a Git authentication ban

Use the Rails console.
These commands remove the counter and the ban for both buckets that an address can have: the exact address and its network.
To clear both is safe in every flag state.
It also covers a partial rollout of `rate_limiter_bucket_ipv6_by_prefix`, when one client can be banned under both buckets.

```ruby
ip = '2001:db8:1:2:3:4:5:6' # the client address, from remote_ip
# IpBucket.mask ignores the feature flag, unlike IpBucket.for, so this gives both buckets in every flag state.
buckets = [ip, Gitlab::RateLimit::IpBucket.mask(ip, Gitlab::CurrentSettings.ipv6_rate_limit_prefix_length)].uniq

buckets.map { |bucket| Gitlab::Auth::GitBasicAuthBan.clear!(bucket) }
# => number of keys removed for each bucket (0, 1, or 2)
```

`0` means that there was no counter and no ban for that bucket, or that the Redis call failed.
Labkit logs a failed call to the application log and does not raise an error.
To confirm that the ban is gone, run the check below.

To check a ban without changing it:

```ruby
buckets.map { |bucket| Gitlab::Auth::GitBasicAuthBan.banned?(bucket) }
# => all false when no ban is left
```

If you cannot use the Rails console, use `gitlab-redis-cli` on a `redis-cluster-ratelimiting` node.
Do not use a bare `redis-cli`: authentication fails on these nodes.
For more information, see [Redis Cluster](redis-cluster.md).
The two keys share a hash slot, so one `DEL` in cluster mode (`-c`) removes both:

```shell
sudo gitlab-redis-cli -c del \
  'labkit:rl:{git_basic_auth:failed_auth_ban_by_ip:ip:2001:db8:1:2::}' \
  'labkit:rl:{git_basic_auth:failed_auth_ban_by_ip:ip:2001:db8:1:2::}:ban'
```

Replace `2001:db8:1:2::` with the bucket.
For IPv4, or while `rate_limiter_bucket_ipv6_by_prefix` is disabled, the bucket is `remote_ip`.
Otherwise, mask `remote_ip` to `ipv6_rate_limit_prefix_length`.
During a partial rollout of the flag, delete the keys for both buckets.

Do not use `KEYS`, and do not use `SCAN` to search for bans: on a cluster, `SCAN` reads only the node that you are connected to.
