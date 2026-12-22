# Database Operations GCE capacity reservations

## Overview

Database Operations manages GCE capacity reservations as code in config-mgmt ([dbo-issue-tracker#830](https://gitlab.com/gitlab-com/gl-infra/data-access/dbo/dbo-issue-tracker/-/issues/830)). This runbook is for on-call engineers and DBREs who need to create, check or remove a database reservation safely.

A reservation that is held without a dated purpose wastes money. A reservation that Compute Engine auto-deletes while its Terraform block remains is recreated by the next plan. Editing certain fields silently replaces a reservation and releases the capacity. The steps below avoid these cases.

## When to use a reservation

Reserve capacity just in time:

- Once a build date is confirmed, request a future reservation through the Google account team.
- Alternatively, add a config-mgmt reservation only once the build CR is scheduled.
- Never hold capacity for undated work.

## Where reservations live

Reservations are defined in config-mgmt (ops.gitlab.net):

| Environment | File | Project |
| ----------- | ---- | ------- |
| `database-gprd` | `environments/database-gprd/compute-reservations.tf` | `gitlab-production` |
| `database-gstg` | `environments/database-gstg/compute-reservations.tf` | `gitlab-staging-1` |

Do not use `environments/gprd/compute-reservations.tf`. It holds other teams' reservations.

A reservation is defined in exactly one environment.

## Rules

- **Name:** `dbo-<service>-<machine>-<zone>-<expiry yyyymmdd>`.
- **Description:** `owner=@user; team=dbo; issue=<url>; cr=<url>; purpose=<short>; expires=<yyyy-mm-dd>`. Reservations don't support labels, so the description carries this metadata.
- **`delete_at_time`:** set to the expiry.
- **`specific_reservation_required = true`:** unless a shared pool is intended.

## Create

Open a config-mgmt MR that adds a `google_compute_reservation` block. Copy the commented example in the header of the environment's `compute-reservations.tf`.

The example below mirrors that commented example. If the two differ, the file header is authoritative.

```hcl
resource "google_compute_reservation" "<resource_name>" {
  name        = "dbo-<service>-<machine>-<zone>-<expiry yyyymmdd>"
  project     = "<project>"
  zone        = "<zone>"
  description = "owner=@user; team=dbo; issue=<url>; cr=<url>; purpose=<short>; expires=<yyyy-mm-dd>"

  delete_at_time                = "<expiry, RFC3339 timestamp>"
  specific_reservation_required = true

  specific_reservation {
    count = <count>

    instance_properties {
      machine_type = "<machine type>"
    }
  }
}
```

1. The Atlantis plan on the MR must show `1 to add`.
1. After approval, comment `atlantis apply -p database-gprd` (or `atlantis apply -p database-gstg`).

## Check

```bash
gcloud compute reservations describe <name> --project <project> --zone <zone>
```

Look at:

- `status`
- `description`
- `deleteAtTime`
- `count` and `inUseCount`

## Remove

1. Revert the MR that added the reservation on or before `delete_at_time`.
1. The Atlantis plan on the revert MR must show `1 to destroy`.
1. After approval, comment `atlantis apply -p database-gprd` (or `atlantis apply -p database-gstg`).
1. Confirm that the reservation is gone. The command must return a not-found error:

   ```bash
   gcloud compute reservations describe <name> --project <project> --zone <zone>
   ```

Merging the revert does not release the capacity. The reservation is billed until the apply succeeds.

- If Compute Engine auto-deletes the reservation while its block remains in config-mgmt, the next plan recreates it. Remove the block.
- Do not edit the name, zone, description or machine type of an existing reservation. Any of these replaces the reservation, which releases the capacity.

## Tie it to the CR

The build CR lists its reservations. If the CR is aborted or postponed by more than 5 working days, revert the reservation MR within 1 working day.

## Find idle reservations

```bash
for project in gitlab-production gitlab-staging-1; do
  echo "== $project"
  gcloud compute reservations list --project "$project" --format="table(name,zone.basename(),specificReservation.count,specificReservation.inUseCount)"
done
```

`list` is a point-in-time snapshot. For each reservation with `inUseCount < count`, record the first-seen date in the tracking issue (`issue=` in the description). Treat the reservation as idle if it is still under-used 7 days after that date.

For an idle reservation:

1. Read the owner and issue from the description:

   ```bash
   gcloud compute reservations describe <name> --project <project> --zone <zone> --format="value(description)"
   ```

1. Notify the `owner=` user in the `issue=` issue and ask them to remove the reservation. If the description has no owner or issue, open a new issue for the DBO team.
1. If the owner can't be reached, escalate to the DBO team in the issue.
1. Remove it as described in [Remove](#remove). For a reservation that is not defined in config-mgmt, use [Delete a hand-made reservation](#delete-a-hand-made-reservation).

## Delete a hand-made reservation

Use this path only for reservations that are not defined in config-mgmt.

1. Open a C4 CR. See [gitlab-com/gl-infra/production#23775](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/23775) for an example.
1. Do a dry run that only prints the commands:

   ```bash
   for name in <name-1> <name-2>; do
     echo gcloud compute reservations delete "$name" --project <project> --zone <zone>
   done
   ```

1. Delete the reservations, one name per call:

   ```bash
   gcloud compute reservations delete <name> --project <project> --zone <zone>
   ```

1. Verify that the reservation is gone:

   ```bash
   gcloud compute reservations list --project <project> --filter="name=<name>"
   ```

## Related runbooks

- [Deprovision a database benchmarking environment](deprovision-db-benchmarking-env.md)
- [Scale up Patroni](scale-up-patroni.md)

## References

- [dbo-issue-tracker#830](https://gitlab.com/gitlab-com/gl-infra/data-access/dbo/dbo-issue-tracker/-/issues/830) (process)
- [dbo-issue-tracker#831](https://gitlab.com/gitlab-com/gl-infra/data-access/dbo/dbo-issue-tracker/-/issues/831) (the deleted reservations)
- config-mgmt (ops.gitlab.net) [!16367](https://ops.gitlab.net/gitlab-com/gl-infra/config-mgmt/-/merge_requests/16367) and [!16370](https://ops.gitlab.net/gitlab-com/gl-infra/config-mgmt/-/merge_requests/16370) (db-benchmarking trial)
- config-mgmt (ops.gitlab.net) [!16368](https://ops.gitlab.net/gitlab-com/gl-infra/config-mgmt/-/merge_requests/16368) and [!16369](https://ops.gitlab.net/gitlab-com/gl-infra/config-mgmt/-/merge_requests/16369) (DB reservation files)
- [production#23775](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/23775) (the deletion CR)
