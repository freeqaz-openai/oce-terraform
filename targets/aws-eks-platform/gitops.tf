locals {
  # The upstream examples and chart are reviewed together. Keep the site
  # revision and protected Installation ID with the operator after handoff.
  chart_revision = "d8a68b6edd22374a5f6abde7ab4d8265d7b577bf"
  templates = {
    for name in ["project", "agent-sandbox", "openshell-gateway", "occ/project", "occ/application"] :
    name => yamldecode(replace(replace(replace(
      file("${path.module}/applications/${name}.yaml"),
      "https://git.example.invalid/platform/cluster.git", var.gitops.site_repo_url),
      "REPLACE_WITH_CHART_COMMIT", local.chart_revision),
    "REPLACE_WITH_APPROVED_CONTROLLER_DIGEST_REFERENCE", var.gitops.controller_image))
  }

  gateway_class = {
    apiVersion = "gateway.networking.k8s.io/v1"
    kind       = "GatewayClass"
    metadata   = { name = "eg" }
    spec       = { controllerName = "gateway.envoyproxy.io/gatewayclass-controller" }
  }

  secret_keys = {
    openshell-kek           = ["key-encryption-key"]
    occ-database            = ["application-url", "migration-url"]
    occ-database-ca         = ["ca.pem"]
    occ-auth                = ["secret"]
    occ-private-gateway-key = ["occ"]
  }
  store = {
    apiVersion = "external-secrets.io/v1"
    kind       = "SecretStore"
    metadata   = { name = "oce", namespace = "oce-system" }
    spec = {
      provider = {
        aws = { service = "SecretsManager", region = var.cluster.region }
      }
    }
  }
  # Avoid changing active credentials on an unrelated sync. Keep the target
  # if a mapping or external record disappears. Rotation is operator-managed.
  mappings = var.secrets.enabled ? {
    for name, keys in local.secret_keys : name => {
      apiVersion = "external-secrets.io/v1"
      kind       = "ExternalSecret"
      metadata   = { name = name, namespace = "oce-system" }
      spec = {
        refreshPolicy  = "CreatedOnce"
        secretStoreRef = { name = "oce", kind = "SecretStore" }
        target = {
          name           = name
          creationPolicy = "Orphan"
          deletionPolicy = "Retain"
        }
        data = [for key in keys : {
          secretKey = key
          remoteRef = { key = var.secrets.secret_names[name], property = key }
        }]
      }
    }
  } : {}
}
