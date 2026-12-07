variable "enable_preview" {
  description = "Opt in to the unqualified Google network target."
  type        = bool
  default     = false
  nullable    = false

  validation {
    condition     = var.enable_preview
    error_message = "Set enable_preview = true to plan the Google network preview."
  }
}

variable "project_id" {
  description = "Dedicated Google Cloud project for this network and its GKE cluster."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Provide a valid Google Cloud project ID."
  }
}

variable "region" {
  description = "Region for the subnet, Cloud Router, Cloud NAT, and subsequent GKE cluster."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "Provide a Google Cloud region such as us-central1."
  }
}

variable "network_name" {
  description = "Name of the new VPC and prefix for the subnet, secondary ranges, router, and NAT."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,52}[a-z0-9])?$", var.network_name))
    error_message = "Use 1 to 54 lowercase letters, digits, or hyphens, starting with a letter and ending with a letter or digit. Leave room for the -services suffix."
  }
}

locals {
  private_prefixes = { for block in ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"] : block => split("/", block)[1] }
  allowed_prefixes = {
    nodes         = range(9, 29)
    pods          = range(9, 23)
    services      = range(16, 29)
    control_plane = [28]
  }
}

variable "cidrs" {
  description = "Disjoint RFC 1918 networks for the subnet, its secondary ranges, and the future GKE control plane."
  type = object({
    nodes         = string
    pods          = string
    services      = string
    control_plane = string
  })
  nullable = false

  validation {
    condition = alltrue([for cidr in var.cidrs : try(
      cidrsubnet(cidr, 0, 0) == cidr && anytrue([
        for block, bits in local.private_prefixes :
        tonumber(split("/", cidr)[1]) >= tonumber(bits) &&
        cidrsubnet("${cidrhost(cidr, 0)}/${bits}", 0, 0) == block
      ]), false
    )])
    error_message = "Use canonical IPv4 network addresses wholly inside RFC 1918 space, with no host bits set."
  }

  validation {
    condition = alltrue([
      for name, cidr in var.cidrs :
      try(contains(local.allowed_prefixes[name], tonumber(split("/", cidr)[1])), false)
    ])
    error_message = "For this GKE preview use /9 to /28 for nodes, /9 to /22 for Pods, /16 to /28 for Services, and exactly /28 for the control plane."
  }
}
