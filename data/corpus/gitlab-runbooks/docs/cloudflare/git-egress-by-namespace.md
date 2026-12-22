# Git egress by namespace

Use this page to find which root namespaces send the most Git clone and fetch traffic through Cloudflare, for example to explain a rise in egress cost or to check GitLab's own CI. All public Git egress on GitLab.com goes through Cloudflare: about 1.2 PB a day in December 2026, mostly customer traffic.

## How the namespace gets into the logs

Git HTTP responses carry the root namespace in an `x-gitlab-namespace` response header. Logpush records it only on the HTTP router Worker's request to the origin, where `WorkerSubrequest` is true. Join that record to the client's request on `ParentRayID` = `RayID`. In December 2026, 99.95% of `git-upload-pack` requests through Cloudflare had a namespace.

See [gitlab-org/gitlab#639906](https://gitlab.com/gitlab-org/gitlab/-/work_items/639906) for the rollout.

## Steps

1. Pick an hour to look at, and the same hour a week earlier to compare with.
1. Check whether those hours are loaded in the native table. Only the native table has the `ResponseHeaders` column; the external table `cloudflare_logs_gprd.http` does not.

   ```sql
   SELECT partition_id, total_rows
   FROM `gitlab-production.cloudflare_logs_gprd_native.INFORMATION_SCHEMA.PARTITIONS`
   WHERE table_name = 'http'
   ORDER BY partition_id DESC
   ```

1. If an hour is missing, load its day with `glsh cloudflare-bq-load http YYYYMMDD` (see [Cloudflare logging](logging.md#bigquery-load)). Do not load a day twice: BigQuery does not remove duplicates. The 7-day retention is a table expiry with no partition expiry, so a day older than a week loads and stays like any other. All loaded hours go when the table expires, 7 days after it was created; the next load creates it again.
1. Dry-run the query below for one hour (`bq query --dry_run`, or the estimate in BigQuery Studio). One hour scans about 200 GB, so query one hour at a time.
1. Run it, then run it for the comparison hour.

   ```sql
   WITH clients AS (
     SELECT RayID, EdgeResponseBytes AS b, ClientRequestPath AS p
     FROM `gitlab-production.cloudflare_logs_gprd_native.http`
     WHERE EdgeStartTimestamp >= TIMESTAMP '2026-12-11 15:00:00' AND EdgeStartTimestamp < TIMESTAMP '2026-12-11 16:00:00'
       AND NOT IFNULL(WorkerSubrequest, FALSE) AND ClientRequestPath LIKE '%/git-upload-pack'
   ),
   subs AS (
     SELECT ParentRayID, LOWER(JSON_VALUE(ResponseHeaders, '$."x-gitlab-namespace"')) AS ns
     FROM `gitlab-production.cloudflare_logs_gprd_native.http`
     WHERE EdgeStartTimestamp >= TIMESTAMP '2026-12-11 14:59:00' AND EdgeStartTimestamp < TIMESTAMP '2026-12-11 16:01:00'
       AND WorkerSubrequest AND ClientRequestPath LIKE '%/git-upload-pack'
   )
   SELECT s.ns, COUNT(*) AS requests, ROUND(SUM(c.b) / 1e12, 3) AS tb
   FROM clients c LEFT JOIN subs s ON s.ParentRayID = c.RayID
   GROUP BY s.ns ORDER BY tb DESC LIMIT 20
   ```

   A `NULL` namespace is a request without the header. To look inside one namespace, add `WHERE s.ns = 'gitlab-org'` and group by `c.p`.

1. Compare the two hours. A namespace that grew points to a new client, a CI change or a loop.

## Next steps

- To find the CI jobs, runners and commands behind a namespace's traffic, use the Workhorse and Rails logs: the `git-egress-investigation` skill in [Networking agent skills](https://gitlab.com/gitlab-com/gl-infra/networking/agent-skills) has the queries. [gitlab-org/gitlab#644462](https://gitlab.com/gitlab-org/gitlab/-/work_items/644462) is a worked example.
- Customer namespaces in the results are confidential. Share them only in confidential issues, and only when needed.
