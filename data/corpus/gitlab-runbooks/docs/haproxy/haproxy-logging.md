# HAProxy Logging

HAProxy writes its request logs as JSON to *standard output* of the `haproxy` container.
They are not indexed in *Elasticsearch* due to the volume of content.

```plaintext
global
  log stdout len 4096 format raw daemon

defaults
  log global
  option dontlognull
```

For the last minutes of a single pod:

```shell
kubectl -n haproxy logs <pod> -c haproxy --since 10m
```

The same lines are in Cloud Logging as `resource.type="k8s_container"`, namespace `haproxy`, container `haproxy`.

## Google BigQuery

A Cloud Logging sink writes the logs of all pods to *BigQuery*, which is the place to search for patterns and recurring errors.

- Project: `gitlab-production` or `gitlab-staging-1`
- Dataset: `haproxy_logs`
- Table: `stdout`, partitioned by day

### Querying Logs in BigQuery

The fields of a request are under `jsonPayload` (`path`, `status_code`, `backend`, `server`, `term_state`, `tt`, ...),
and the release is in `labels.k8s_pod_shard`. Always limit a query by `timestamp`, the table is large.

```sql
SELECT
  jsonPayload.backend,
  jsonPayload.status_code,
  COUNT(*) AS requests
FROM
  `gitlab-production.haproxy_logs.stdout`
WHERE
  timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 15 MINUTE)
  AND labels.k8s_pod_shard = 'main-http'
  AND jsonPayload.path LIKE '/api/v4/%'
GROUP BY 1, 2
ORDER BY requests DESC
LIMIT 100
```
