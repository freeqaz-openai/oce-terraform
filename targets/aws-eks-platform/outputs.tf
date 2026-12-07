output "bootstrap" {
  description = "Private operator handoff after controller installation. Contains only cluster identity, image pins, manifests and secret references."
  value = var.install_controllers ? {
    cluster = var.cluster
    namespaces = {
      for name, ns in kubernetes_namespace_v1.platform : name => ns.metadata[0].uid
    }
    envoy_image   = var.gitops.envoy_image
    applications  = local.templates
    gateway_class = local.gateway_class
    secret_store  = var.secrets.enabled ? local.store : null
    mappings      = local.mappings
  } : null
  depends_on = [
    kubernetes_storage_class_v1.encrypted_gp3,
    helm_release.argocd,
    helm_release.cert_manager,
    helm_release.envoy_gateway,
    helm_release.external_secrets,
  ]
}
