mock_provider "kubernetes" {
  override_during = plan
}
mock_provider "helm" {
  override_during = plan
}

variables {
  cluster = {
    region                     = "us-east-2"
    name                       = "oce-evaluation"
    arn                        = "arn:aws:eks:us-east-2:123456789012:cluster/oce-evaluation"
    endpoint                   = "https://example.eks.us-east-2.amazonaws.com"
    certificate_authority_data = base64encode("-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----")
  }
  gitops = {
    site_repo_url    = "https://git.example.org/team/site.git"
    controller_image = "registry.example.org/oce/controller@sha256:${sha256("controller")}"
  }
}

run "prepare_namespaces_before_starting_hooks" {
  command = plan
  assert {
    condition = (
      toset(keys(kubernetes_namespace_v1.platform)) == toset(["argocd", "cert-manager", "envoy-gateway-system", "agent-sandbox-system", "oce-system"]) &&
      kubernetes_namespace_v1.platform["agent-sandbox-system"].metadata[0].labels["pod-security.kubernetes.io/enforce"] == "restricted" &&
      kubernetes_storage_class_v1.encrypted_gp3.parameters.encrypted == "true" &&
      kubernetes_storage_class_v1.encrypted_gp3.reclaim_policy == "Retain" &&
      kubernetes_storage_class_v1.encrypted_gp3.volume_binding_mode == "WaitForFirstConsumer" &&
      length(concat(helm_release.argocd, helm_release.external_secrets, helm_release.envoy_gateway, helm_release.cert_manager)) == 0 &&
      output.bootstrap == null
    )
    error_message = "Create the policy destinations and retained storage before starting any controller."
  }
}

run "manual_applications_with_external_credentials" {
  command = plan
  variables { install_controllers = true }
  assert {
    condition = (
      length(helm_release.external_secrets) == 0 &&
      output.bootstrap.secret_store == null && length(output.bootstrap.mappings) == 0 &&
      !yamldecode(one(helm_release.argocd[0].values)).redis-ha.enabled &&
      !yamldecode(one(helm_release.argocd[0].values)).global.networkPolicy.create &&
      yamldecode(one(helm_release.envoy_gateway[0].values)).deployment.pod.nodeSelector["oce-role"] == "control" &&
      yamldecode(one(helm_release.envoy_gateway[0].values)).certgen.job.nodeSelector["oce-role"] == "control" &&
      yamldecode(one(helm_release.cert_manager[0].values)).crds.enabled
    )
    error_message = "The pinned releases must match platform policy selectors and keep operator-provided credentials separate."
  }
  assert {
    condition = (
      output.bootstrap.applications["agent-sandbox"].spec.source.helm.valuesObject.image.tag == "v0.5.2" &&
      !output.bootstrap.applications["agent-sandbox"].spec.source.helm.valuesObject.namespace.create &&
      output.bootstrap.applications["openshell-gateway"].spec.source.helm.valuesObject.server.credentialStorage.existingSecret == "openshell-kek" &&
      output.bootstrap.applications["occ/project"].spec.sourceRepos[1] == var.gitops.site_repo_url &&
      output.bootstrap.applications["occ/application"].spec.sources[1].repoURL == var.gitops.site_repo_url &&
      output.bootstrap.applications["occ/application"].spec.sources[0].helm.valuesObject.images.controller == var.gitops.controller_image &&
      alltrue([for name in ["agent-sandbox", "openshell-gateway", "occ/application"] :
        keys(output.bootstrap.applications[name].spec.syncPolicy) == ["syncOptions"] &&
        toset(output.bootstrap.applications[name].spec.syncPolicy.syncOptions) == toset(["ServerSideApply=true", "FailOnSharedResource=true"])
      ])
    )
    error_message = "Keep the application, project and secret references aligned. Only full manual syncs are supported."
  }
}

run "namespace_scoped_secret_delivery" {
  command = plan
  variables {
    install_controllers = true
    secrets = {
      enabled                   = true
      region                    = "us-east-2"
      external_secrets_role_arn = "arn:aws:iam::123456789012:role/oce-evaluation-ext-secrets"
      secret_names = { for name in ["openshell-kek", "occ-database", "occ-database-ca", "occ-auth", "occ-private-gateway-key"] :
        name => "oce/oce-evaluation/${name}"
      }
    }
  }
  assert {
    condition = (
      yamldecode(one(helm_release.external_secrets[0].values)).scopedRBAC &&
      yamldecode(one(helm_release.external_secrets[0].values)).scopedNamespace == "oce-system" &&
      yamldecode(one(helm_release.external_secrets[0].values)).serviceAccount.annotations["eks.amazonaws.com/role-arn"] == var.secrets.external_secrets_role_arn &&
      output.bootstrap.secret_store.kind == "SecretStore" &&
      keys(output.bootstrap.mappings) == keys(var.secrets.secret_names) &&
      one(output.bootstrap.mappings["occ-database-ca"].spec.data).secretKey == "ca.pem" &&
      alltrue([for name, mapping in output.bootstrap.mappings :
        mapping.metadata.namespace == "oce-system" &&
        mapping.spec.refreshPolicy == "CreatedOnce" &&
        mapping.spec.target.creationPolicy == "Orphan" &&
        alltrue([for field in mapping.spec.data : field.remoteRef.key == var.secrets.secret_names[name] && field.secretKey == field.remoteRef.property])
      ])
    )
    error_message = "Only synchronize the selected foundation records. Retain the targets and leave Installation and bootstrap credentials with their owner."
  }
}

run "reject_mismatched_secret_owner" {
  command = plan
  variables {
    secrets = {
      enabled                   = true
      region                    = "us-east-2"
      external_secrets_role_arn = "arn:aws:iam::111111111111:role/other"
      secret_names              = {}
    }
  }
  expect_failures = [var.secrets]
}

run "reject_mutable_image" {
  command = plan
  variables {
    gitops = {
      site_repo_url    = "https://git.example.org/team/site.git"
      controller_image = "registry.example.org/oce/controller:latest"
    }
  }
  expect_failures = [var.gitops]
}

run "refuse_unrelated_proxy_image" {
  command = plan
  variables {
    gitops = {
      site_repo_url    = "https://git.example.org/team/site.git"
      controller_image = "registry.example.org/oce/controller@sha256:${sha256("controller")}"
      envoy_image      = "registry.example.org/envoy@sha256:${sha256("unrelated")}"
    }
  }
  expect_failures = [var.gitops]
}

run "retain_exact_amd64_proxy_when_mirrored" {
  command = plan
  variables {
    install_controllers = true
    gitops = {
      site_repo_url    = "https://git.example.org/team/site.git"
      controller_image = "registry.example.org/oce/controller@sha256:${sha256("controller")}"
      envoy_image      = "registry.example.org/envoy@sha256:38e16aa834a6aa2ea3c9f3da85d832ad892b2bc49bdb1066bf60a0effe3ca756"
    }
  }
  assert {
    condition     = output.bootstrap.envoy_image == var.gitops.envoy_image
    error_message = "Keep the selected mirror and exact AMD64 digest in the operator handoff."
  }
}
