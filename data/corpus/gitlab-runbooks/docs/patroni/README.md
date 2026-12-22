<!-- MARKER: do not edit this section directly. Edit services/service-catalog.yml then run scripts/generate-docs -->

# Postgres (Patroni) Service

* [Service Overview](https://dashboards.gitlab.net/d/patroni-main/patroni-overview)
* **Alerts**: <https://alerts.gitlab.net/#/alerts?filter=%7Btype%3D%22patroni%22%2C%20tier%3D%22db%22%7D>
* **Label**: gitlab-com/gl-infra/production~"Service::Patroni"

## Logging

* [Postgres](https://log.gprd.gitlab.net/goto/d0f8993486c9007a69d85e3a08f1ea7c)
* [system](https://log.gprd.gitlab.net/goto/3669d551a595a3a5cf1e9318b74e6c22)

<!-- END_MARKER -->

<!-- ## Summary -->

<!-- ## Architecture -->

<!-- ## Performance -->

<!-- ## Scalability -->

<!-- ## Availability -->

## Durability

WAL receiver (a VM per cluster that keeps a live copy of its WAL):

* [Hand over to a new primary without losing writes](walrecv-handover.md)
* [Save the old primary's files before it starts again](walrecv-old-primary-files.md)
* [Restore with the receiver's files](walrecv-restore.md)
* [The receiver was off too long and its slot is lost](walrecv-slot-lost.md)
* [The replication password changed](walrecv-password-change.md)
* [wal-g upgrade or compression change](walrecv-walg-upgrade.md)

Siphon logical replication slots:

* [Siphon logical replication slot resilience](../siphon/logical-replication-slot-resilience.md): the Siphon backup slot, its hourly refresh job on the Patroni leader, and the catalog-horizon failure mode it exists to avoid

## Capacity reservations

* [Database Operations GCE capacity reservations](capacity-reservations.md)

## Security/Compliance

* [WAL logs analysis](wal_log_analysis.md)

## Monitoring/Alerting

* [Fluentd stopped shipping PostgreSQL logs from a Patroni host](fluentd-log-shipping.md)

<!-- ## Links to further Documentation -->
