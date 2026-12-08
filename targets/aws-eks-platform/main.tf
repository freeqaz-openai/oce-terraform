locals {
  control = { "oce-role" = "control" }
  namespaces = toset(concat(
    ["argocd", "cert-manager", "envoy-gateway-system", "agent-sandbox-system", "oce-system"],
    var.secrets.enabled ? ["external-secrets"] : [],
  ))
}

resource "kubernetes_storage_class_v1" "encrypted_gp3" {
  metadata {
    name = "encrypted-gp3"
    annotations = {
      "storageclass.kubernetes.io/is-default-class" = "true"
    }
  }

  storage_provisioner    = "ebs.csi.aws.com"
  reclaim_policy         = "Retain"
  allow_volume_expansion = true
  volume_binding_mode    = "WaitForFirstConsumer"
  parameters = {
    type                        = "gp3"
    encrypted                   = "true"
    "csi.storage.k8s.io/fstype" = "ext4"
  }
}

resource "kubernetes_namespace_v1" "platform" {
  for_each = local.namespaces
  metadata {
    name = each.key
    labels = each.key == "agent-sandbox-system" ? {
      "pod-security.kubernetes.io/enforce" = "restricted"
      "pod-security.kubernetes.io/audit"   = "restricted"
      "pod-security.kubernetes.io/warn"    = "restricted"
    } : {}
  }

  # Namespace deletion cascades to objects owned by Argo, operators and CSI.
  lifecycle {
    prevent_destroy = true
  }
}
