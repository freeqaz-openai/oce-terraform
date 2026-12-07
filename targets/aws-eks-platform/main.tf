locals {
  control_node_selector = var.placement.controlPlane.nodeSelector
  gateway_node_selector = var.placement.runtime.gatewayNodeSelector
  storage_class_name    = var.placement.runtime.gatewayStorageClassName
  rendered_dir          = var.rendered_manifest_dir != "" ? var.rendered_manifest_dir : "${path.module}/rendered"

  platform_namespaces = {
    argocd = {
      labels = {
        "app.kubernetes.io/part-of" = "oce-platform"
      }
    }
    cert-manager = {
      labels = {
        "app.kubernetes.io/part-of" = "oce-platform"
      }
    }
    envoy-gateway-system = {
      labels = {
        "app.kubernetes.io/part-of" = "oce-platform"
      }
    }
    external-secrets = {
      labels = {
        "app.kubernetes.io/part-of" = "oce-platform"
      }
    }
    agent-sandbox-system = {
      labels = {
        "app.kubernetes.io/part-of"          = "oce-platform"
        "pod-security.kubernetes.io/enforce" = "restricted"
        "pod-security.kubernetes.io/audit"   = "restricted"
        "pod-security.kubernetes.io/warn"    = "restricted"
      }
    }
    oce-system = {
      labels = {
        "app.kubernetes.io/part-of" = "oce-platform"
      }
    }
  }
}

resource "kubernetes_storage_class_v1" "encrypted_gp3" {
  metadata {
    name = local.storage_class_name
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
  for_each = local.platform_namespaces

  metadata {
    name   = each.key
    labels = each.value.labels
  }
}
