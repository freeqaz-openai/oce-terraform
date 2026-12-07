resource "helm_release" "cert_manager" {
  name             = "cert-manager"
  repository       = "https://charts.jetstack.io"
  chart            = "cert-manager"
  version          = var.gitops.cert_manager_version
  namespace        = kubernetes_namespace_v1.platform["cert-manager"].metadata[0].name
  create_namespace = false
  atomic           = true
  wait             = true

  values = [yamlencode({
    crds = {
      enabled = true
    }
    nodeSelector = local.control_node_selector
    webhook = {
      nodeSelector = local.control_node_selector
    }
    cainjector = {
      nodeSelector = local.control_node_selector
    }
    startupapicheck = {
      nodeSelector = local.control_node_selector
    }
  })]
}

resource "helm_release" "envoy_gateway" {
  name             = "envoy-gateway"
  repository       = "oci://docker.io/envoyproxy"
  chart            = "gateway-helm"
  version          = var.gitops.envoy_gateway_version
  namespace        = kubernetes_namespace_v1.platform["envoy-gateway-system"].metadata[0].name
  create_namespace = false
  atomic           = true
  wait             = true

  values = [yamlencode({
    deployment = {
      envoyGateway = {
        pod = {
          nodeSelector = local.control_node_selector
        }
      }
    }
  })]
}

resource "helm_release" "external_secrets" {
  count = var.secrets.enabled ? 1 : 0

  name             = "external-secrets"
  repository       = "https://charts.external-secrets.io"
  chart            = "external-secrets"
  version          = var.gitops.external_secrets_chart_version
  namespace        = kubernetes_namespace_v1.platform["external-secrets"].metadata[0].name
  create_namespace = false
  atomic           = true
  wait             = true

  values = [yamlencode({
    installCRDs  = true
    nodeSelector = local.control_node_selector
    serviceAccount = {
      create = true
      name   = "external-secrets"
      annotations = {
        "eks.amazonaws.com/role-arn" = var.secrets.external_secrets_role_arn
      }
    }
    webhook = {
      nodeSelector = local.control_node_selector
    }
    certController = {
      nodeSelector = local.control_node_selector
    }
  })]
}

resource "helm_release" "argocd" {
  name             = "argo-cd"
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-cd"
  version          = var.gitops.argocd_chart_version
  namespace        = kubernetes_namespace_v1.platform["argocd"].metadata[0].name
  create_namespace = false
  atomic           = true
  wait             = true

  values = [yamlencode({
    global = {
      image = {
        tag = var.gitops.argocd_version
      }
      nodeSelector = local.control_node_selector
    }
    redis-ha = {
      enabled = var.gitops.argocd_ha
    }
    redis = {
      enabled = !var.gitops.argocd_ha
    }
    controller = {
      replicas = 1
    }
    server = {
      replicas = var.gitops.argocd_ha ? 2 : 1
    }
    repoServer = {
      replicas = var.gitops.argocd_ha ? 2 : 1
    }
    applicationSet = {
      replicas = var.gitops.argocd_ha ? 2 : 1
    }
    dex = {
      enabled = false
    }
    notifications = {
      enabled = false
    }
    configs = {
      params = {
        "server.insecure" = false
      }
    }
  })]
}
