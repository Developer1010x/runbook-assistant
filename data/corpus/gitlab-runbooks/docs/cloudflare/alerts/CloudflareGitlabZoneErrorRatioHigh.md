# CloudflareGitlabZoneErrorRatioHigh

**Table of Contents**

[TOC]

## Overview

More than 5% of the requests to the public GitLab.com zone (`gitlab.com` and
`staging.gitlab.com`) received an HTTP 5xx response at the Cloudflare edge over the
last 5 minutes, for at least 2 minutes. The alert pages the on-call (`severity: s2`).

The threshold mirrors the [SLA downtime-minute definition](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/service-level-agreement/):
5% or more of requests failing in a minute. While the alert fires, GitLab.com
accumulates SLA downtime minutes.

Treat a firing as a user-facing availability incident, even when it resolves within
minutes. A burst of a few minutes clears the 5-minute window quickly, and it still
counts towards the SLA.

## Services

- [Cloudflare service overview](https://dashboards.gitlab.net/d/cloudflare-main)
- Owner: [Networking and Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/production-engineering/networking-and-incident-management/)

## Verification

1. Open the [alert in Grafana](https://dashboards.gitlab.net/alerting/Mimir%20-%20Gitlab%20Ops/CloudflareGitlabZoneErrorRatioHigh/find).
2. Break the errors down by status code in the `mimir-gitlab-ops` datasource:

   ```promql
   sum by (zone, status) (
     rate(cloudflare_zone_requests_status{zone=~"gitlab.com|staging.gitlab.com", status=~"5.."}[5m])
   )
   ```

## Troubleshooting

1. Declare an incident at severity 2.
2. Read the status code breakdown:
   - **HTTP 502 or 504:** the origin returns gateway errors. Check the web, API and Git
     service dashboards, then the Puma and Workhorse saturation panels.
   - **HTTP 503 with a jump in total requests:** check the
     [Cloudflare security events](https://dash.cloudflare.com/852e9d53d0f8adbd9205389356f2303d/gitlab.com/security/events)
     for an attack, and check whether origin request rates dropped at the same time.
   - **HTTP 52x:** Cloudflare cannot reach the origin. Follow
     [Troubleshooting Cloudflare 5xx errors](https://developers.cloudflare.com/support/troubleshooting/cloudflare-errors/troubleshooting-cloudflare-5xx-errors/).
3. Check the [Cloudflare status page](https://www.cloudflarestatus.com/). When Cloudflare
   is degraded, follow [Cloudflare is down](../cloudflare-is-down.md).
4. Keep the incident open for an incident review, even when the errors stop by
   themselves.

## Alert Behavior

- The alert is rare. A 90-day replay against production data produced four firings:
  three site-wide outages and one 10% error burst.
- The alert is silent while the Cloudflare exporter delivers no data.
  `CloudflareExporterStaleData` and `CloudflareServiceGitlabZoneTrafficAbsent` cover
  that case.
- `CloudflareServiceGitlabZoneErrorSLOViolation` covers sustained error rates over
  1 hour and 6 hours. Those windows dilute an outage of a few minutes, which is the
  case this alert covers.

## Escalation

- `#g_networking_and_incident_management` in Slack for Cloudflare questions.

## Definitions

- [Alert definition](../../../mimir-rules/gitlab-ops/cloudflare/cloudflare.yml)
- [Unit test](../../../test/mimir-rules/cloudflare-gitlab-zone-error-ratio-alerts_test.yml)
- Tuning: the 90-day replay produced 7 firings at a 2% threshold and 12 at 1%.
  The backtest is in [observability/team#4595](https://gitlab.com/gitlab-com/gl-infra/observability/team/-/work_items/4595).
