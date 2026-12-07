output "storage_class_name" {
  description = "Default encrypted EBS gp3 StorageClass created on the cluster."
  value       = kubernetes_storage_class_v1.encrypted_gp3.metadata[0].name
}

output "platform_namespaces" {
  description = "Platform namespaces created on the cluster."
  value       = sort(keys(kubernetes_namespace_v1.platform))
}

output "rendered_manifests" {
  description = "Paths to rendered CRD-dependent GitOps manifests. Contains no secret values."
  value = merge(
    {
      gatewayclass_eg     = local_file.gatewayclass_eg.filename
      argocd_dependencies = local_file.argocd_dependencies.filename
      argocd_oce          = local_file.argocd_oce.filename
    },
    var.secrets.enabled ? {
      external_secrets = local_file.external_secrets[0].filename
    } : {},
  )
}

output "oce_bootstrap_handoff" {
  description = "Non-secret manual Day-1 bootstrap command and mode summary."
  value = {
    install_oce = var.install_oce
    command     = join(" ", [for arg in local.bootstrap_handoff_args : can(regex("^[A-Za-z0-9_./:=+-]+$", arg)) ? arg : "'${replace(arg, "'", "'\\''")}'"])
  }
}
