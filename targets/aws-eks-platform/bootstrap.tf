locals {
  bootstrap_script_path = "${path.module}/scripts/bootstrap-oce"

  bootstrap_handoff_receipt_dir = var.receipt_dir != "" ? var.receipt_dir : "/secure/oce/receipts"

  bootstrap_handoff_args = concat(
    [
      "KUBECTL_KUBERC=false",
      "${local.bootstrap_script_path}",
      "--cluster-arn", var.cluster.arn,
      "--cluster-endpoint", var.cluster.endpoint,
      "--cluster-ca", var.cluster.certificate_authority_data,
      "--kubeconfig", var.kubeconfig_path,
      "--context", var.kube_context,
      "--receipt-dir", local.bootstrap_handoff_receipt_dir,
      "--manifest-dir", local.rendered_dir,
    ],
    var.secrets.enabled ? [
      "--secrets-region", var.secrets.region,
      "--secrets-map-json", jsonencode(var.secrets.secret_names),
    ] : [],
  )
}

resource "terraform_data" "oce_bootstrap" {
  count = var.install_oce ? 1 : 0

  # Store only non-secret identifiers and rendered manifest digests in state.
  input = {
    cluster_arn        = var.cluster.arn
    kube_context       = var.kube_context
    oce_chart_revision = var.gitops.oce_chart_revision
    site_repo_revision = var.gitops.site_repo_revision
    gatewayclass_sha   = sha256(local_file.gatewayclass_eg.content)
    dependencies_sha   = sha256(local_file.argocd_dependencies.content)
    oce_app_sha        = sha256(local_file.argocd_oce.content)
    external_secrets_sha = (
      var.secrets.enabled ? sha256(local_file.external_secrets[0].content) : ""
    )
  }

  depends_on = [
    kubernetes_storage_class_v1.encrypted_gp3,
    kubernetes_namespace_v1.platform,
    helm_release.cert_manager,
    helm_release.envoy_gateway,
    helm_release.external_secrets,
    helm_release.argocd,
    local_file.gatewayclass_eg,
    local_file.external_secrets,
    local_file.argocd_dependencies,
    local_file.argocd_oce,
  ]

  provisioner "local-exec" {
    command = local.bootstrap_script_path
    environment = {
      KUBECTL_KUBERC        = "false"
      OCE_CLUSTER_ARN       = var.cluster.arn
      OCE_CLUSTER_ENDPOINT  = var.cluster.endpoint
      OCE_CLUSTER_CA_DATA   = var.cluster.certificate_authority_data
      OCE_KUBECONFIG        = var.kubeconfig_path
      OCE_KUBE_CONTEXT      = var.kube_context
      OCE_RECEIPT_DIR       = var.receipt_dir
      OCE_MANIFEST_DIR      = local.rendered_dir
      OCE_SECRETS_ENABLED   = var.secrets.enabled ? "true" : "false"
      OCE_SECRETS_REGION    = var.secrets.region
      OCE_SECRETS_MAP_JSON  = var.secrets.enabled ? jsonencode(var.secrets.secret_names) : "{}"
      OCE_DATABASE_ENABLED  = var.database.enabled ? "true" : "false"
      OCE_DATABASE_ENDPOINT = coalesce(var.database.endpoint, "")
      OCE_DATABASE_PORT     = var.database.port != null ? tostring(var.database.port) : ""
      OCE_DATABASE_NAME     = coalesce(var.database.database_name, "")
    }
  }
}
