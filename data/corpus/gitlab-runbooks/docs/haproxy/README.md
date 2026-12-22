<!-- MARKER: do not edit this section directly. Edit services/service-catalog.yml then run scripts/generate-docs -->

# HAProxy on Kubernetes Service

* [Service Overview](https://dashboards.gitlab.net/d/haproxy-main/haproxy-overview)
* **Alerts**: <https://alerts.gitlab.net/#/alerts?filter=%7Btype%3D%22haproxy%22%2C%20tier%3D%22lb%22%7D>
* **Label**: gitlab-com/gl-infra/production~"Service::HAProxyKubernetes"

## Logging

* [haproxy](https://console.cloud.google.com/logs/query;query=resource.type%3D%22k8s_container%22%0Aresource.labels.namespace_name%3D%22haproxy%22%0Aresource.labels.container_name%3D%22haproxy%22?project=gitlab-production)

<!-- END_MARKER -->

<!-- ## Summary -->

<!-- ## Architecture -->

<!-- ## Performance -->

<!-- ## Scalability -->

<!-- ## Availability -->

<!-- ## Durability -->

<!-- ## Security/Compliance -->

<!-- ## Monitoring/Alerting -->

<!-- ## Links to further Documentation -->
