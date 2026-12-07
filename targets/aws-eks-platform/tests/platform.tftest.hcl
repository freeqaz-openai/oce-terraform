mock_provider "kubernetes" {
  override_during = plan
}

mock_provider "helm" {
  override_during = plan
}

mock_provider "local" {
  override_during = plan
}

variables {
  cluster = {
    region                     = "us-east-2"
    name                       = "oce-evaluation"
    arn                        = "arn:aws:eks:us-east-2:123456789012:cluster/oce-evaluation"
    endpoint                   = "https://example.eks.us-east-2.amazonaws.com"
    certificate_authority_data = "c3ludGhldGljIHB1YmxpYyBDQSBkYXRh"
  }

  placement = {
    controlPlane = {
      nodeSelector = {
        "oce-role" = "control"
      }
    }
    runtime = {
      nodeSelector = {
        "oce-role" = "agents"
      }
      gatewayNodeSelector = {
        "oce-role" = "control"
      }
      gatewayStorageClassName = "encrypted-gp3"
    }
  }

  secrets = {
    enabled                   = true
    region                    = "us-east-2"
    prefix                    = "oce/oce-evaluation"
    external_secrets_role_arn = "arn:aws:iam::123456789012:role/oce-evaluation-ext-secrets"
    secret_names = {
      "openshell-kek"            = "oce/oce-evaluation/openshell-kek"
      "occ-database"             = "oce/oce-evaluation/occ-database"
      "occ-auth"                 = "oce/oce-evaluation/occ-auth"
      "occ-private-gateway-key"  = "oce/oce-evaluation/occ-private-gateway-key"
      "occ-installation-startup" = "oce/oce-evaluation/occ-installation-startup"
    }
  }

  database = {
    enabled              = true
    endpoint             = "oce-evaluation-postgres-proxy.proxy-example.us-east-2.rds.amazonaws.com"
    port                 = 5432
    database_name        = "openclaw_enterprise"
    master_secret_arn    = "arn:aws:secretsmanager:us-east-2:123456789012:secret:rds!db-00000000-0000-0000-0000-000000000000-AbCdEf"
    rds_ca_bundle_region = "us-east-2"
  }

  gitops = {
    oce_chart_revision = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    site_repo_url      = "https://git.example.invalid/platform/cluster.git"
    site_repo_revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    controller_image   = "ghcr.io/openclaw/openclaw-enterprise@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    envoy_image        = "docker.io/envoyproxy/envoy@sha256:2222222222222222222222222222222222222222222222222222222222222222"
  }

  kubeconfig_path = "/tmp/oce-test/kubeconfig"
  kube_context    = "oce-oce-evaluation"
  receipt_dir     = "/tmp/oce-test/receipts"
}

run "default_platform_bootstrap" {
  command = plan

  assert {
    condition = (
      kubernetes_storage_class_v1.encrypted_gp3.metadata[0].name == "encrypted-gp3" &&
      kubernetes_storage_class_v1.encrypted_gp3.metadata[0].annotations["storageclass.kubernetes.io/is-default-class"] == "true" &&
      kubernetes_storage_class_v1.encrypted_gp3.storage_provisioner == "ebs.csi.aws.com" &&
      kubernetes_storage_class_v1.encrypted_gp3.parameters["encrypted"] == "true" &&
      kubernetes_storage_class_v1.encrypted_gp3.parameters["type"] == "gp3" &&
      kubernetes_storage_class_v1.encrypted_gp3.volume_binding_mode == "WaitForFirstConsumer" &&
      kubernetes_storage_class_v1.encrypted_gp3.reclaim_policy == "Retain"
    )
    error_message = "encrypted-gp3 StorageClass must be the default encrypted EBS CSI gp3 class with Retain and WaitForFirstConsumer."
  }

  assert {
    condition = (
      toset(keys(kubernetes_namespace_v1.platform)) == toset([
        "argocd",
        "cert-manager",
        "envoy-gateway-system",
        "external-secrets",
        "agent-sandbox-system",
        "oce-system",
      ]) &&
      kubernetes_namespace_v1.platform["agent-sandbox-system"].metadata[0].labels["pod-security.kubernetes.io/enforce"] == "restricted"
    )
    error_message = "All six platform namespaces must be created, with restricted Pod Security enforcement on agent-sandbox-system."
  }

  assert {
    condition = (
      helm_release.cert_manager.version == "v1.18.4" &&
      yamldecode(helm_release.cert_manager.values[0]).crds.enabled == true &&
      yamldecode(helm_release.cert_manager.values[0]).nodeSelector["oce-role"] == "control" &&
      helm_release.envoy_gateway.repository == "oci://docker.io/envoyproxy" &&
      helm_release.envoy_gateway.chart == "gateway-helm" &&
      helm_release.envoy_gateway.version == "v1.6.7" &&
      yamldecode(helm_release.envoy_gateway.values[0]).deployment.envoyGateway.pod.nodeSelector["oce-role"] == "control" &&
      length(helm_release.external_secrets) == 1 &&
      yamldecode(helm_release.external_secrets[0].values[0]).serviceAccount.annotations["eks.amazonaws.com/role-arn"] == var.secrets.external_secrets_role_arn &&
      yamldecode(helm_release.external_secrets[0].values[0]).nodeSelector["oce-role"] == "control" &&
      helm_release.argocd.version == "10.20.4" &&
      yamldecode(helm_release.argocd.values[0]).global.image.tag == "v3.6.4" &&
      yamldecode(helm_release.argocd.values[0])["redis-ha"].enabled == true &&
      yamldecode(helm_release.argocd.values[0]).server.replicas == 2 &&
      yamldecode(helm_release.argocd.values[0]).global.nodeSelector["oce-role"] == "control"
    )
    error_message = "All four platform Helm releases must use pinned versions, control-pool placement, ESO IRSA, and HA Argo CD v3.6.4 by default."
  }

  assert {
    condition = (
      yamldecode(local_file.gatewayclass_eg.content).kind == "GatewayClass" &&
      yamldecode(local_file.gatewayclass_eg.content).metadata.name == "eg" &&
      yamldecode(local_file.gatewayclass_eg.content).spec.controllerName == "gateway.envoyproxy.io/gatewayclass-controller" &&
      length(local_file.external_secrets) == 1 &&
      length(split("\n---\n", trimspace(local_file.external_secrets[0].content))) == 6 &&
      yamldecode(split("\n---\n", trimspace(local_file.external_secrets[0].content))[0]).kind == "ClusterSecretStore" &&
      toset([
        for doc in slice(split("\n---\n", trimspace(local_file.external_secrets[0].content)), 1, 6) :
        yamldecode(doc).metadata.name
        ]) == toset([
        "openshell-kek",
        "occ-database",
        "occ-auth",
        "occ-private-gateway-key",
        "occ-installation-startup",
      ]) &&
      !strcontains(local_file.external_secrets[0].content, "stringData")
    )
    error_message = "Rendered GatewayClass and ExternalSecret manifests must declare eg, ClusterSecretStore, and all five ExternalSecrets with zero embedded secret values."
  }

  assert {
    condition = (
      length(split("\n---\n", trimspace(local_file.argocd_dependencies.content))) == 3 &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_dependencies.content))[0]).metadata.name == "oce" &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_dependencies.content))[1]).metadata.name == "agent-sandbox" &&
      contains(yamldecode(split("\n---\n", trimspace(local_file.argocd_dependencies.content))[1]).spec.syncPolicy.syncOptions, "ServerSideApply=true") &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_dependencies.content))[2]).metadata.name == "openshell-gateway" &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_dependencies.content))[2]).spec.source.helm.valuesObject.server.dataStorageClass == "encrypted-gp3" &&
      length(split("\n---\n", trimspace(local_file.argocd_oce.content))) == 2 &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[0]).metadata.name == "oce-control-plane" &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[1]).metadata.name == "oce" &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[1]).spec.sources[0].helm.valuesObject.installation.argoCD.phase == "bootstrap" &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[1]).spec.sources[0].helm.valuesObject.images.controller == var.gitops.controller_image &&
      yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[1]).spec.sources[0].helm.valuesObject.gatewayRouting.envoyImage == var.gitops.envoy_image &&
      contains(yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[1]).spec.syncPolicy.syncOptions, "ServerSideApply=true") &&
      contains(yamldecode(split("\n---\n", trimspace(local_file.argocd_oce.content))[1]).spec.syncPolicy.syncOptions, "FailOnSharedResource=true")
    )
    error_message = "Rendered Argo CD manifests must define AppProjects and Applications for agent-sandbox, openshell-gateway, and oce with SSA, FailOnSharedResource, and pinned images."
  }

  assert {
    condition     = length(terraform_data.oce_bootstrap) == 1 && output.oce_bootstrap_handoff.install_oce == true
    error_message = "Default install_oce = true must include the Day-1 OCE bootstrap resource."
  }
}

run "manual_handoff_without_auto_bootstrap" {
  command = plan

  variables {
    install_oce = false
    receipt_dir = ""
  }

  assert {
    condition = (
      length(terraform_data.oce_bootstrap) == 0 &&
      output.oce_bootstrap_handoff.install_oce == false &&
      strcontains(output.oce_bootstrap_handoff.command, "scripts/bootstrap-oce") &&
      strcontains(output.oce_bootstrap_handoff.command, "--context oce-oce-evaluation")
    )
    error_message = "install_oce = false must omit terraform_data.oce_bootstrap and print the manual scripts/bootstrap-oce handoff command."
  }
}

run "non_ha_argocd_and_disabled_external_secrets" {
  command = plan

  variables {
    secrets = {
      enabled = false
      region  = "us-east-2"
      prefix  = ""
    }
    gitops = {
      oce_chart_revision = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      site_repo_url      = "https://git.example.invalid/platform/cluster.git"
      site_repo_revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      controller_image   = "ghcr.io/openclaw/openclaw-enterprise@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      envoy_image        = "docker.io/envoyproxy/envoy@sha256:2222222222222222222222222222222222222222222222222222222222222222"
      argocd_ha          = false
    }
  }

  assert {
    condition = (
      length(helm_release.external_secrets) == 0 &&
      length(local_file.external_secrets) == 0 &&
      yamldecode(helm_release.argocd.values[0])["redis-ha"].enabled == false &&
      yamldecode(helm_release.argocd.values[0]).server.replicas == 1
    )
    error_message = "Disabling secrets and argocd_ha must omit External Secrets resources and run single-replica Argo CD."
  }
}

run "refuse_mutable_controller_image" {
  command = plan

  variables {
    gitops = {
      oce_chart_revision = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      site_repo_url      = "https://git.example.invalid/platform/cluster.git"
      site_repo_revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      controller_image   = "ghcr.io/openclaw/openclaw-enterprise:latest"
      envoy_image        = "docker.io/envoyproxy/envoy@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    }
  }

  expect_failures = [var.gitops]
}

run "refuse_mutable_envoy_image" {
  command = plan

  variables {
    gitops = {
      oce_chart_revision = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      site_repo_url      = "https://git.example.invalid/platform/cluster.git"
      site_repo_revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      controller_image   = "ghcr.io/openclaw/openclaw-enterprise@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      envoy_image        = "docker.io/envoyproxy/envoy:v1.33.0"
    }
  }

  expect_failures = [var.gitops]
}

run "refuse_short_oce_chart_revision" {
  command = plan

  variables {
    gitops = {
      oce_chart_revision = "main"
      site_repo_url      = "https://git.example.invalid/platform/cluster.git"
      site_repo_revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      controller_image   = "ghcr.io/openclaw/openclaw-enterprise@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      envoy_image        = "docker.io/envoyproxy/envoy@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    }
  }

  expect_failures = [var.gitops]
}

run "refuse_invalid_cluster_region" {
  command = plan

  variables {
    cluster = {
      region                     = "cn-north-1"
      name                       = "oce-evaluation"
      arn                        = "arn:aws:eks:cn-north-1:123456789012:cluster/oce-evaluation"
      endpoint                   = "https://example.eks.cn-north-1.amazonaws.com"
      certificate_authority_data = "c3ludGhldGljIHB1YmxpYyBDQSBkYXRh"
    }
  }

  expect_failures = [var.cluster]
}

run "refuse_empty_receipt_dir_when_install_oce_enabled" {
  command = plan

  variables {
    install_oce = true
    receipt_dir = "relative/path"
  }

  expect_failures = [var.receipt_dir]
}
