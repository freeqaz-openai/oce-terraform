resource "helm_release" "cert_manager" {
  count      = var.install_controllers ? 1 : 0
  name       = "cert-manager"
  repository = "https://charts.jetstack.io"
  chart      = "cert-manager"
  version    = "v1.18.4"
  namespace  = kubernetes_namespace_v1.platform["cert-manager"].metadata[0].name
  wait       = true
  timeout    = 600

  values = [yamlencode({
    crds            = { enabled = true }
    nodeSelector    = local.control
    webhook         = { nodeSelector = local.control }
    cainjector      = { nodeSelector = local.control }
    startupapicheck = { nodeSelector = local.control }
  })]
}

resource "helm_release" "envoy_gateway" {
  count      = var.install_controllers ? 1 : 0
  name       = "envoy-gateway"
  repository = "oci://docker.io/envoyproxy"
  chart      = "gateway-helm"
  version    = "v1.6.7"
  namespace  = kubernetes_namespace_v1.platform["envoy-gateway-system"].metadata[0].name
  wait       = true
  timeout    = 600

  values = [yamlencode({
    deployment = { pod = { nodeSelector = local.control } }
    certgen    = { job = { nodeSelector = local.control } }
  })]
}

resource "helm_release" "external_secrets" {
  count      = var.install_controllers && var.secrets.enabled ? 1 : 0
  name       = "external-secrets"
  repository = "https://charts.external-secrets.io"
  chart      = "external-secrets"
  version    = "2.15.0"
  namespace  = kubernetes_namespace_v1.platform["external-secrets"].metadata[0].name
  wait       = true
  timeout    = 600

  # Limit access to this installation. Only trusted operators may request
  # secrets or schedule Pods in the controller and application namespaces.
  values = [yamlencode({
    installCRDs              = true
    scopedNamespace          = kubernetes_namespace_v1.platform["oce-system"].metadata[0].name
    scopedRBAC               = true
    processPushSecret        = false
    processClusterPushSecret = false
    nodeSelector             = local.control
    serviceAccount = {
      name = "external-secrets"
      annotations = {
        "eks.amazonaws.com/role-arn"               = var.secrets.external_secrets_role_arn
        "eks.amazonaws.com/sts-regional-endpoints" = "true"
      }
    }
    webhook        = { nodeSelector = local.control }
    certController = { nodeSelector = local.control }
  })]
}

resource "helm_release" "argocd" {
  count      = var.install_controllers ? 1 : 0
  name       = "argo-cd"
  repository = "https://argoproj.github.io/argo-helm"
  chart      = "argo-cd"
  version    = "10.20.4"
  namespace  = kubernetes_namespace_v1.platform["argocd"].metadata[0].name
  wait       = true
  timeout    = 600

  # Match the foundation policy renderer. The chart's default server policy
  # admits all ingress. The operator uses local port forwarding instead.
  values = [yamlencode({
    global = {
      image         = { tag = "v3.6.4" }
      nodeSelector  = local.control
      networkPolicy = { create = false }
    }
    redis-ha      = { enabled = false }
    redis         = { enabled = true }
    dex           = { enabled = false }
    notifications = { enabled = false }
  })]
}
