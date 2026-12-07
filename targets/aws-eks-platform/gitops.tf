locals {
  # Derived deterministically by the OCE chart from namespace oce-system and release name oce.
  oce_installation_secrets_namespace = "oce-installation-secrets-701fc2992ed5caa"

  gatewayclass_manifest = yamlencode({
    apiVersion = "gateway.networking.k8s.io/v1"
    kind       = "GatewayClass"
    metadata = {
      name = "eg"
    }
    spec = {
      controllerName = "gateway.envoyproxy.io/gatewayclass-controller"
    }
  })

  external_secrets_yaml_docs = var.secrets.enabled ? [
    trimspace(yamlencode({
      apiVersion = "external-secrets.io/v1"
      kind       = "ClusterSecretStore"
      metadata = {
        name = "aws-secretsmanager"
      }
      spec = {
        provider = {
          aws = {
            service = "SecretsManager"
            region  = var.secrets.region
            auth = {
              jwt = {
                serviceAccountRef = {
                  name      = "external-secrets"
                  namespace = "external-secrets"
                }
              }
            }
          }
        }
      }
    })),
    trimspace(yamlencode({
      apiVersion = "external-secrets.io/v1"
      kind       = "ExternalSecret"
      metadata = {
        name      = "openshell-kek"
        namespace = "oce-system"
      }
      spec = {
        refreshInterval = "1h"
        secretStoreRef = {
          name = "aws-secretsmanager"
          kind = "ClusterSecretStore"
        }
        target = {
          name           = "openshell-kek"
          creationPolicy = "Owner"
          deletionPolicy = "Retain"
        }
        data = [
          {
            secretKey = "key-encryption-key"
            remoteRef = {
              key      = lookup(var.secrets.secret_names, "openshell-kek", "")
              property = "key-encryption-key"
            }
          }
        ]
      }
    })),
    trimspace(yamlencode({
      apiVersion = "external-secrets.io/v1"
      kind       = "ExternalSecret"
      metadata = {
        name      = "occ-database"
        namespace = "oce-system"
      }
      spec = {
        refreshInterval = "1h"
        secretStoreRef = {
          name = "aws-secretsmanager"
          kind = "ClusterSecretStore"
        }
        target = {
          name           = "occ-database"
          creationPolicy = "Owner"
          deletionPolicy = "Retain"
        }
        data = [
          {
            secretKey = "application-url"
            remoteRef = {
              key      = lookup(var.secrets.secret_names, "occ-database", "")
              property = "application-url"
            }
          },
          {
            secretKey = "migration-url"
            remoteRef = {
              key      = lookup(var.secrets.secret_names, "occ-database", "")
              property = "migration-url"
            }
          }
        ]
      }
    })),
    trimspace(yamlencode({
      apiVersion = "external-secrets.io/v1"
      kind       = "ExternalSecret"
      metadata = {
        name      = "occ-auth"
        namespace = "oce-system"
      }
      spec = {
        refreshInterval = "1h"
        secretStoreRef = {
          name = "aws-secretsmanager"
          kind = "ClusterSecretStore"
        }
        target = {
          name           = "occ-auth"
          creationPolicy = "Owner"
          deletionPolicy = "Retain"
        }
        data = [
          {
            secretKey = "secret"
            remoteRef = {
              key      = lookup(var.secrets.secret_names, "occ-auth", "")
              property = "secret"
            }
          }
        ]
      }
    })),
    trimspace(yamlencode({
      apiVersion = "external-secrets.io/v1"
      kind       = "ExternalSecret"
      metadata = {
        name      = "occ-private-gateway-key"
        namespace = "oce-system"
      }
      spec = {
        refreshInterval = "1h"
        secretStoreRef = {
          name = "aws-secretsmanager"
          kind = "ClusterSecretStore"
        }
        target = {
          name           = "occ-private-gateway-key"
          creationPolicy = "Owner"
          deletionPolicy = "Retain"
        }
        data = [
          {
            secretKey = "occ"
            remoteRef = {
              key      = lookup(var.secrets.secret_names, "occ-private-gateway-key", "")
              property = "occ"
            }
          }
        ]
      }
    })),
    trimspace(yamlencode({
      apiVersion = "external-secrets.io/v1"
      kind       = "ExternalSecret"
      metadata = {
        name      = "occ-installation-startup"
        namespace = "oce-system"
      }
      spec = {
        refreshInterval = "1h"
        secretStoreRef = {
          name = "aws-secretsmanager"
          kind = "ClusterSecretStore"
        }
        target = {
          name           = "occ-installation-startup"
          creationPolicy = "Owner"
          deletionPolicy = "Retain"
        }
        data = [
          {
            secretKey = "installation.yaml"
            remoteRef = {
              key      = lookup(var.secrets.secret_names, "occ-installation-startup", "")
              property = "installation.yaml"
            }
          }
        ]
      }
    })),
  ] : tolist([])

  argocd_dependencies_documents = [
    {
      apiVersion = "argoproj.io/v1alpha1"
      kind       = "AppProject"
      metadata = {
        name      = "oce"
        namespace = "argocd"
      }
      spec = {
        sourceRepos = [
          "https://github.com/kubernetes-sigs/agent-sandbox.git",
          "https://github.com/ai-openshell/openshell.git",
        ]
        destinations = [
          {
            server    = "https://kubernetes.default.svc"
            namespace = "agent-sandbox-system"
          },
          {
            server    = "https://kubernetes.default.svc"
            namespace = "oce-system"
          },
        ]
        clusterResourceWhitelist = [
          { group = "apiextensions.k8s.io", kind = "CustomResourceDefinition" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRoleBinding" },
        ]
        namespaceResourceWhitelist = [
          { group = "", kind = "ServiceAccount" },
          { group = "", kind = "ConfigMap" },
          { group = "", kind = "Service" },
          { group = "rbac.authorization.k8s.io", kind = "Role" },
          { group = "rbac.authorization.k8s.io", kind = "RoleBinding" },
          { group = "apps", kind = "Deployment" },
          { group = "apps", kind = "StatefulSet" },
          { group = "batch", kind = "Job" },
        ]
      }
    },
    {
      apiVersion = "argoproj.io/v1alpha1"
      kind       = "Application"
      metadata = {
        name      = "agent-sandbox"
        namespace = "argocd"
      }
      spec = {
        project = "oce"
        destination = {
          server    = "https://kubernetes.default.svc"
          namespace = "agent-sandbox-system"
        }
        source = {
          repoURL        = "https://github.com/kubernetes-sigs/agent-sandbox.git"
          targetRevision = var.gitops.agent_sandbox_revision
          path           = "helm"
          helm = {
            valuesObject = {
              namespace = {
                create = false
              }
              image = {
                repository = "registry.k8s.io/agent-sandbox/agent-sandbox-controller"
                tag        = "v0.5.2"
              }
              nodeSelector = local.control_node_selector
              podSecurityContext = {
                runAsNonRoot = true
                seccompProfile = {
                  type = "RuntimeDefault"
                }
              }
              containerSecurityContext = {
                allowPrivilegeEscalation = false
                capabilities = {
                  drop = ["ALL"]
                }
                runAsNonRoot = true
                seccompProfile = {
                  type = "RuntimeDefault"
                }
              }
            }
          }
        }
        syncPolicy = {
          syncOptions = [
            "ServerSideApply=true",
            "FailOnSharedResource=true",
          ]
        }
      }
    },
    {
      apiVersion = "argoproj.io/v1alpha1"
      kind       = "Application"
      metadata = {
        name      = "openshell-gateway"
        namespace = "argocd"
      }
      spec = {
        project = "oce"
        destination = {
          server    = "https://kubernetes.default.svc"
          namespace = "oce-system"
        }
        source = {
          repoURL        = "https://github.com/ai-openshell/openshell.git"
          targetRevision = var.gitops.openshell_revision
          path           = "deploy/helm/openshell"
          helm = {
            valuesObject = {
              fullnameOverride = "openshell-gateway"
              service = {
                type = "ClusterIP"
              }
              serviceAccount = {
                name = "openshell-gateway"
              }
              sandboxServiceAccount = {
                name = "openshell-sandbox"
              }
              workspaceResources = {
                enabled = false
              }
              nodeSelector = local.gateway_node_selector
              podSecurityContext = {
                seccompProfile = {
                  type = "RuntimeDefault"
                }
              }
              gateway = {
                image = {
                  registry   = "quay.io"
                  repository = "ai-openshell/gateway"
                  digest     = "sha256:bd9d96fe8c9dd178028e74a99f9212fc00098123bae238a25d340ad9426b646e"
                }
              }
              sandboxRuntime = {
                image = {
                  registry   = "quay.io"
                  repository = "ai-openshell/sandbox"
                  digest     = "sha256:bb4acf54be4389e49bd51da83d6dbbd2c37e4ef889fc8e5b961f57179b7a77ae"
                }
              }
              supervisor = {
                image = {
                  registry   = "quay.io"
                  repository = "ai-openshell/supervisor"
                  digest     = "sha256:32be028b0d174e7e2144d3c373ff7b377110f2ed6456c51a2fbd0d66f5365820"
                }
              }
              pkiInitJob = {
                enabled = true
                serverDnsNames = [
                  "openshell-gateway.oce-system.svc",
                  "openshell-gateway.oce-system.svc.cluster.local",
                  "openshell.localhost",
                  "*.openshell.localhost",
                ]
              }
              server = {
                dataStorageClass = local.storage_class_name
                dataStorageSize  = "1Gi"
                credentialStorage = {
                  existingSecret = "openshell-kek"
                }
                sandboxUid = 10001
                sandboxGid = 10001
                disableTls = false
                auth = {
                  allowUnauthenticatedUsers = false
                }
                tls = {
                  enableMtls          = true
                  certSecretName      = "openshell-server-tls"
                  clientTlsSecretName = "openshell-client-tls"
                }
                sandboxJwt = {
                  signingSecretName = "openshell-jwt-signing-key"
                  gatewayId         = "openshell-gateway"
                }
                drivers = {
                  kubernetes = {
                    allowDriverConfig = true
                    resourceAdmission = {
                      enabled = false
                    }
                    workspaceMode          = "operator"
                    operatorNamespaceLabel = "openshell.ai/openclaw-workspace=true"
                  }
                }
              }
              gatewayConfig = {
                "openshell.gateway" = {
                  enable_gateway_service_routing      = true
                  mutation_admission_limit_per_caller = 5000
                }
                "openshell.drivers.kubernetes" = {
                  allowed_pod_labels = [
                    "openclaw.dev/*",
                    "app.kubernetes.io/name",
                    "app.kubernetes.io/managed-by",
                  ]
                }
              }
            }
          }
        }
        syncPolicy = {
          syncOptions = [
            "ServerSideApply=true",
            "FailOnSharedResource=true",
          ]
        }
      }
    },
  ]

  argocd_oce_documents = [
    {
      apiVersion = "argoproj.io/v1alpha1"
      kind       = "AppProject"
      metadata = {
        name      = "oce-control-plane"
        namespace = "argocd"
      }
      spec = {
        sourceRepos = [
          "https://github.com/openclaw/openclaw-enterprise.git",
          var.gitops.site_repo_url,
        ]
        destinations = [
          {
            server    = "https://kubernetes.default.svc"
            namespace = "oce-system"
          },
          {
            server    = "https://kubernetes.default.svc"
            namespace = "envoy-gateway-system"
          },
          {
            server    = "https://kubernetes.default.svc"
            namespace = local.oce_installation_secrets_namespace
          },
        ]
        clusterResourceWhitelist = [
          { group = "", kind = "Namespace", name = local.oce_installation_secrets_namespace },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole", name = "oce-openclaw-namespace-observer" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole", name = "oce-openclaw-namespace-worker" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole", name = "oce-openclaw-tenant-worker" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole", name = "oce-openclaw-tenant-api" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole", name = "oce-openclaw-tenant-configuration" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRole", name = "oce-openclaw-gateway-observer" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRoleBinding", name = "oce-openclaw-worker-namespaces" },
          { group = "rbac.authorization.k8s.io", kind = "ClusterRoleBinding", name = "oce-openclaw-api-namespaces" },
        ]
        namespaceResourceWhitelist = [
          { group = "", kind = "Service" },
          { group = "", kind = "ServiceAccount" },
          { group = "", kind = "Secret" },
          { group = "apps", kind = "Deployment" },
          { group = "batch", kind = "Job" },
          { group = "rbac.authorization.k8s.io", kind = "Role" },
          { group = "rbac.authorization.k8s.io", kind = "RoleBinding" },
          { group = "networking.k8s.io", kind = "NetworkPolicy" },
          { group = "cert-manager.io", kind = "Certificate" },
          { group = "cert-manager.io", kind = "Issuer" },
          { group = "gateway.envoyproxy.io", kind = "EnvoyProxy" },
          { group = "gateway.envoyproxy.io", kind = "SecurityPolicy" },
          { group = "gateway.networking.k8s.io", kind = "Gateway" },
        ]
      }
    },
    {
      apiVersion = "argoproj.io/v1alpha1"
      kind       = "Application"
      metadata = {
        name      = "oce"
        namespace = "argocd"
      }
      spec = {
        project = "oce-control-plane"
        destination = {
          server    = "https://kubernetes.default.svc"
          namespace = "oce-system"
        }
        sources = [
          {
            repoURL        = "https://github.com/openclaw/openclaw-enterprise.git"
            targetRevision = var.gitops.oce_chart_revision
            path           = "deploy/helm/openclaw-enterprise"
            helm = {
              valueFiles = [
                "$site/oce/values.yaml",
              ]
              valuesObject = {
                images = {
                  controller = var.gitops.controller_image
                }
                controlPlane = {
                  nodeSelector = local.control_node_selector
                }
                gatewayRouting = {
                  envoyImage = var.gitops.envoy_image
                }
                bootstrap = {
                  credentials = {
                    secretName = "occ-bootstrap-credentials"
                  }
                }
                worker = {
                  replicaCount = 0
                }
                installation = {
                  argoCD = {
                    phase          = "bootstrap"
                    installationId = ""
                  }
                }
              }
            }
          },
          {
            repoURL        = var.gitops.site_repo_url
            targetRevision = var.gitops.site_repo_revision
            ref            = "site"
          },
        ]
        ignoreDifferences = [
          {
            group = ""
            kind  = "Secret"
            jsonPointers = [
              "/data",
            ]
          },
        ]
        syncPolicy = {
          syncOptions = [
            "ServerSideApply=true",
            "FailOnSharedResource=true",
          ]
        }
      }
    },
  ]

  external_secrets_manifest    = join("\n---\n", local.external_secrets_yaml_docs)
  argocd_dependencies_manifest = join("\n---\n", [for doc in local.argocd_dependencies_documents : trimspace(yamlencode(doc))])
  argocd_oce_manifest          = join("\n---\n", [for doc in local.argocd_oce_documents : trimspace(yamlencode(doc))])
}

resource "local_file" "gatewayclass_eg" {
  filename        = "${local.rendered_dir}/gatewayclass-eg.yaml"
  content         = "${trimspace(local.gatewayclass_manifest)}\n"
  file_permission = "0644"
}

resource "local_file" "external_secrets" {
  count = var.secrets.enabled ? 1 : 0

  filename        = "${local.rendered_dir}/external-secrets.yaml"
  content         = "${local.external_secrets_manifest}\n"
  file_permission = "0644"
}

resource "local_file" "argocd_dependencies" {
  filename        = "${local.rendered_dir}/argocd-dependencies.yaml"
  content         = "${local.argocd_dependencies_manifest}\n"
  file_permission = "0644"
}

resource "local_file" "argocd_oce" {
  filename        = "${local.rendered_dir}/argocd-oce.yaml"
  content         = "${local.argocd_oce_manifest}\n"
  file_permission = "0644"
}
