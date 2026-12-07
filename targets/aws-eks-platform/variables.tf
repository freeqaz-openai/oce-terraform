variable "cluster" {
  description = "Layer-1 oce_cluster output identifying the target EKS cluster. Contains no credentials."
  type = object({
    region                     = string
    name                       = string
    arn                        = string
    endpoint                   = string
    certificate_authority_data = string
  })

  validation {
    condition = (
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.cluster.region)) &&
      !startswith(var.cluster.region, "cn-") &&
      can(regex("^[a-z0-9]([a-z0-9-]{0,46}[a-z0-9])?$", var.cluster.name)) &&
      can(regex("^arn:aws:eks:${var.cluster.region}:[0-9]{12}:cluster/${var.cluster.name}$", var.cluster.arn)) &&
      can(regex("^https://[A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)+$", var.cluster.endpoint)) &&
      length(trimspace(var.cluster.certificate_authority_data)) > 0
    )
    error_message = "Provide a valid commercial AWS EKS cluster object from Layer-1 outputs (oce_cluster)."
  }
}

variable "placement" {
  description = "Layer-1 oce_placement output defining control-plane and runtime node selectors and Gateway StorageClass."
  type = object({
    controlPlane = object({
      nodeSelector = map(string)
    })
    runtime = object({
      nodeSelector            = map(string)
      gatewayNodeSelector     = map(string)
      gatewayStorageClassName = string
    })
  })

  validation {
    condition = (
      length(var.placement.controlPlane.nodeSelector) > 0 &&
      length(var.placement.runtime.nodeSelector) > 0 &&
      length(var.placement.runtime.gatewayNodeSelector) > 0 &&
      can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", var.placement.runtime.gatewayStorageClassName))
    )
    error_message = "Placement must include non-empty node selectors and a valid DNS-label gatewayStorageClassName."
  }
}

variable "secrets" {
  description = "Layer-1 oce_secrets output defining AWS Secrets Manager containers and External Secrets Operator IRSA role."
  type = object({
    enabled                   = bool
    region                    = string
    prefix                    = string
    external_secrets_role_arn = optional(string)
    secret_names              = optional(map(string), {})
  })

  validation {
    condition = (
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.secrets.region)) &&
      !startswith(var.secrets.region, "cn-") &&
      (
        !var.secrets.enabled || (
          length(trimspace(var.secrets.prefix)) > 0 &&
          var.secrets.external_secrets_role_arn != null &&
          can(regex("^arn:aws:iam::[0-9]{12}:role/[A-Za-z0-9_+=,.@/-]+$", var.secrets.external_secrets_role_arn)) &&
          alltrue([
            for key in [
              "openshell-kek",
              "occ-database",
              "occ-auth",
              "occ-private-gateway-key",
              "occ-installation-startup",
            ] : contains(keys(var.secrets.secret_names), key) && length(trimspace(var.secrets.secret_names[key])) > 0
          ])
        )
      )
    )
    error_message = "When secrets.enabled is true, supply a valid region, prefix, IRSA role ARN, and all five OCE secret_names."
  }
}

variable "database" {
  description = "Layer-1 oce_database output identifying PostgreSQL endpoint and CA bundle region. Contains no credentials."
  type = object({
    enabled              = bool
    endpoint             = optional(string)
    port                 = optional(number)
    database_name        = optional(string)
    master_secret_arn    = optional(string)
    rds_ca_bundle_region = string
  })

  validation {
    condition = (
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.database.rds_ca_bundle_region)) &&
      !startswith(var.database.rds_ca_bundle_region, "cn-") &&
      (
        !var.database.enabled || (
          var.database.endpoint != null && length(trimspace(var.database.endpoint)) > 0 &&
          var.database.port != null && var.database.port >= 1 && var.database.port <= 65535 && floor(var.database.port) == var.database.port &&
          var.database.database_name != null && length(trimspace(var.database.database_name)) > 0 &&
          var.database.master_secret_arn != null && can(regex("^arn:aws:secretsmanager:[a-z]{2}-[a-z]+-[0-9]+:[0-9]{12}:secret:.+$", var.database.master_secret_arn))
        )
      )
    )
    error_message = "Provide a valid rds_ca_bundle_region, and when database.enabled is true supply endpoint, port, database_name, and master_secret_arn."
  }
}

variable "gitops" {
  description = "Pinned Git revisions, immutable container image digests, and platform controller versions for GitOps bootstrap."
  type = object({
    oce_chart_revision             = string
    site_repo_url                  = string
    site_repo_revision             = string
    controller_image               = string
    envoy_image                    = string
    argocd_version                 = optional(string, "v3.6.4")
    argocd_chart_version           = optional(string, "10.20.4")
    argocd_ha                      = optional(bool, true)
    cert_manager_version           = optional(string, "v1.18.4")
    envoy_gateway_version          = optional(string, "v1.6.7")
    external_secrets_chart_version = optional(string, "2.15.0")
    agent_sandbox_revision         = optional(string, "9575043bdce1e4d9f6d485df814b583c207e9ce9")
    openshell_revision             = optional(string, "2b03ec2d43c574ebe8df85426ddb7ceb98fc50c2")
  })

  validation {
    condition = (
      can(regex("^[0-9a-f]{40}$", var.gitops.oce_chart_revision)) &&
      can(regex("^https://[A-Za-z0-9.-]+/.+$", var.gitops.site_repo_url)) &&
      can(regex("^[0-9a-f]{40}$", var.gitops.site_repo_revision)) &&
      can(regex("^[A-Za-z0-9][A-Za-z0-9._:-]*/[A-Za-z0-9._:/-]+@sha256:[0-9a-f]{64}$", var.gitops.controller_image)) &&
      can(regex("^[A-Za-z0-9][A-Za-z0-9._:-]*/[A-Za-z0-9._:/-]+@sha256:[0-9a-f]{64}$", var.gitops.envoy_image)) &&
      can(regex("^v[0-9]+\\.[0-9]+\\.[0-9]+$", var.gitops.argocd_version)) &&
      can(regex("^[0-9]+\\.[0-9]+\\.[0-9]+$", var.gitops.argocd_chart_version)) &&
      can(regex("^v[0-9]+\\.[0-9]+\\.[0-9]+$", var.gitops.cert_manager_version)) &&
      can(regex("^v[0-9]+\\.[0-9]+\\.[0-9]+$", var.gitops.envoy_gateway_version)) &&
      can(regex("^[0-9]+\\.[0-9]+\\.[0-9]+$", var.gitops.external_secrets_chart_version)) &&
      can(regex("^[0-9a-f]{40}$", var.gitops.agent_sandbox_revision)) &&
      can(regex("^[0-9a-f]{40}$", var.gitops.openshell_revision))
    )
    error_message = "Pin 40-character lowercase Git commit SHAs, immutable @sha256: digests for controller_image and envoy_image, HTTPS site_repo_url, and exact controller versions."
  }
}

variable "install_oce" {
  description = "Automatically run the idempotent Day-1 OCE bootstrap helper during apply. Set false to stage the platform and hand off the manual bootstrap command."
  type        = bool
  default     = true
}

variable "kubeconfig_path" {
  description = "Path to the private (0600) kubeconfig produced by targets/aws-eks/scripts/prepare-kubeconfig."
  type        = string

  validation {
    condition     = length(trimspace(var.kubeconfig_path)) > 0 && !can(regex("[\r\n]", var.kubeconfig_path))
    error_message = "Provide a valid kubeconfig_path."
  }
}

variable "kube_context" {
  description = "Kubeconfig context name printed by targets/aws-eks/scripts/prepare-kubeconfig."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._:/-]+$", var.kube_context))
    error_message = "Provide a valid kube_context name."
  }
}

variable "receipt_dir" {
  description = "Absolute path to an owner-only (0700) local directory outside Terraform state for Day-1 bootstrap receipts and recovery files."
  type        = string
  default     = ""

  validation {
    condition = (
      !var.install_oce ? (var.receipt_dir == "" || startswith(var.receipt_dir, "/")) :
      (startswith(var.receipt_dir, "/") && length(trimspace(var.receipt_dir)) > 1 && !can(regex("[\r\n]", var.receipt_dir)))
    )
    error_message = "When install_oce is true, receipt_dir must be a non-empty absolute path to a private directory outside Terraform state."
  }
}

variable "rendered_manifest_dir" {
  description = "Optional directory where rendered CRD-dependent GitOps manifests are written. Defaults to <module>/rendered."
  type        = string
  default     = ""

  validation {
    condition     = !can(regex("[\r\n]", var.rendered_manifest_dir))
    error_message = "rendered_manifest_dir cannot contain line breaks."
  }
}
