variable "cluster" {
  description = "Exact oce_cluster output from the selected EKS foundation."
  type = object({
    region                     = string
    name                       = string
    arn                        = string
    endpoint                   = string
    certificate_authority_data = string
  })
  nullable = false

  validation {
    condition = (
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.cluster.region)) &&
      can(regex("^[a-z0-9-]+$", var.cluster.name)) &&
      can(regex("^arn:aws:eks:${var.cluster.region}:[0-9]{12}:cluster/${var.cluster.name}$", var.cluster.arn)) &&
      can(regex("^https://[A-Za-z0-9.-]+$", var.cluster.endpoint)) &&
      can(regex("BEGIN CERTIFICATE", base64decode(var.cluster.certificate_authority_data)))
    )
    error_message = "Provide the applied commercial EKS identity, direct HTTPS endpoint and encoded CA."
  }
}

variable "install_controllers" {
  description = "Enable the pinned Helm releases after preparing policies in the new namespaces."
  type        = bool
  default     = false
  nullable    = false
}

variable "secrets" {
  description = "Optional oce_secrets output. Omit to supply Kubernetes Secrets through your own workflow."
  type = object({
    enabled                   = bool
    region                    = optional(string)
    external_secrets_role_arn = optional(string)
    secret_names              = optional(map(string), {})
  })
  default  = { enabled = false }
  nullable = false

  validation {
    condition = !var.secrets.enabled || (
      var.secrets.region == var.cluster.region &&
      var.secrets.external_secrets_role_arn == "arn:aws:iam::${split(":", var.cluster.arn)[4]}:role/${var.cluster.name}-ext-secrets" &&
      var.secrets.secret_names == tomap({ for name in keys(local.secret_keys) : name => "oce/${var.cluster.name}/${name}" })
    )
    error_message = "Use the exact secret record names, region and role of this EKS foundation."
  }
}

variable "gitops" {
  description = "Private HTTPS site repository and approved controller and Envoy image references."
  type = object({
    site_repo_url    = string
    controller_image = string
    envoy_image      = string
  })
  nullable = false

  validation {
    condition = (
      can(regex("^https://[A-Za-z0-9.-]+(/[A-Za-z0-9_.-]+)+[.]git$", var.gitops.site_repo_url)) &&
      alltrue([for image in [var.gitops.controller_image, var.gitops.envoy_image] :
        can(regex("^[A-Za-z0-9][A-Za-z0-9.:-]*/[A-Za-z0-9._/-]+@sha256:[0-9a-f]{64}$", image))
      ])
    )
    error_message = "Use an HTTPS repository ending in .git without credentials and two digest-pinned images."
  }
}
