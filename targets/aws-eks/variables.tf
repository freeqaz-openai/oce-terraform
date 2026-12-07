variable "aws_region" {
  description = "AWS region for the VPC and EKS cluster."
  type        = string

  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.aws_region)) && !startswith(var.aws_region, "cn-")
    error_message = "Choose an AWS commercial region, for example us-east-2."
  }
}

variable "cluster_name" {
  description = "Short lowercase EKS cluster name, unique in this account and region."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]{0,46}[a-z0-9])?$", var.cluster_name))
    error_message = "Use a 1–48 character lowercase DNS label."
  }
}

variable "availability_zones" {
  description = "Two standard availability zones in the cluster region. Select these before creating the cluster."
  type        = set(string)

  validation {
    condition = length(var.availability_zones) == 2 && alltrue([
      for zone in var.availability_zones : can(regex("^[a-z]{2}-[a-z]+-[0-9]+[a-z]$", zone))
    ])
    error_message = "Select exactly two standard availability zone names."
  }
}

variable "single_nat_gateway_zone" {
  description = "Optional selected availability zone for a single NAT gateway shared by both private subnets. The default creates one NAT gateway per zone."
  type        = string
  default     = null

  validation {
    condition     = var.single_nat_gateway_zone == null ? true : contains(var.availability_zones, var.single_nat_gateway_zone)
    error_message = "The single NAT gateway zone must be one of the cluster availability zones."
  }
}

variable "operator_role_arn" {
  description = "Existing IAM role in the cluster account for Kubernetes installation and administration."
  type        = string

  validation {
    condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/[A-Za-z0-9_+=,.@/-]+$", var.operator_role_arn))
    error_message = "Provide an IAM role ARN, such as arn:aws:iam::123456789012:role/OceOperator."
  }
}

variable "kubernetes_version" {
  description = "EKS Kubernetes minor version. Verify the selected OCE release and regional EKS support before changing it."
  type        = string
  default     = "1.36"

  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version)) && try(tonumber(split(".", var.kubernetes_version)[1]) >= 35, false)
    error_message = "Select an EKS Kubernetes version at least 1.35, with no patch suffix."
  }
}

variable "vpc_cidr" {
  description = "IPv4 /16 network for the cluster. Keep this distinct from connected networks and the Kubernetes Service CIDR."
  type        = string
  default     = "10.42.0.0/16"

  validation {
    condition = try(
      cidrnetmask(var.vpc_cidr) == "255.255.0.0" &&
      split("/", var.vpc_cidr)[0] == cidrhost(var.vpc_cidr, 0),
      false
    )
    error_message = "Use an IPv4 /16 network address with zero host bits."
  }
}

variable "service_ipv4_cidr" {
  description = "Kubernetes IPv4 Service CIDR. Select a non-overlapping RFC1918 range before creating the cluster."
  type        = string
  default     = "172.20.0.0/16"

  validation {
    condition = try(
      cidrnetmask(var.service_ipv4_cidr) != "" &&
      split("/", var.service_ipv4_cidr)[0] == cidrhost(var.service_ipv4_cidr, 0) &&
      tonumber(split("/", var.service_ipv4_cidr)[1]) >= 12 &&
      tonumber(split("/", var.service_ipv4_cidr)[1]) <= 24 &&
      (
        startswith(var.service_ipv4_cidr, "10.") ||
        (startswith(var.service_ipv4_cidr, "172.") && tonumber(split(".", var.service_ipv4_cidr)[1]) >= 16 && tonumber(split(".", var.service_ipv4_cidr)[1]) <= 31) ||
        (startswith(var.service_ipv4_cidr, "192.168.") && tonumber(split("/", var.service_ipv4_cidr)[1]) >= 16)
      ),
      false
    )
    error_message = "Use an IPv4 RFC1918 network CIDR between /12 and /24 with zero host bits."
  }
}

variable "api_public_access_cidrs" {
  description = "Reviewed, stable operator egress IPv4 CIDRs for the public EKS API endpoint. Empty keeps the API private-only."
  type        = set(string)
  default     = []

  validation {
    condition = alltrue([
      for cidr in var.api_public_access_cidrs : try(
        cidrnetmask(cidr) != "" &&
        tonumber(split("/", cidr)[1]) >= 24 &&
        split("/", cidr)[0] == cidrhost(cidr, 0),
        false
      )
    ])
    error_message = "Use IPv4 operator CIDRs of /24 or narrower with zero host bits."
  }
}

variable "api_private_access_cidrs" {
  description = "IPv4 CIDRs for operators with routed access to the private EKS API. Empty grants no extra ingress."
  type        = set(string)
  default     = []

  validation {
    condition = alltrue([
      for cidr in var.api_private_access_cidrs : try(
        cidrnetmask(cidr) != "" &&
        tonumber(split("/", cidr)[1]) > 0 &&
        split("/", cidr)[0] == cidrhost(cidr, 0),
        false
      )
    ])
    error_message = "Specify routed IPv4 networks with zero host bits and no default route."
  }
}

variable "node_pools" {
  description = "AMD64 EC2 instance options and scaling bounds for the control and Agent pools."
  type = object({
    control = object({
      instance_types = list(string)
      min_size       = number
      desired_size   = number
      max_size       = number
    })
    agents = object({
      instance_types = list(string)
      min_size       = number
      desired_size   = number
      max_size       = number
    })
  })
  default = {
    control = {
      instance_types = ["m7i.xlarge", "m6i.xlarge"]
      min_size       = 2
      desired_size   = 2
      max_size       = 4
    }
    agents = {
      instance_types = ["m7i.2xlarge", "m6i.2xlarge"]
      min_size       = 2
      desired_size   = 2
      max_size       = 4
    }
  }

  validation {
    condition = alltrue([
      for pool in var.node_pools : (
        length(pool.instance_types) > 0 &&
        pool.min_size >= 1 &&
        pool.min_size <= pool.desired_size &&
        pool.desired_size <= pool.max_size &&
        alltrue([for size in [pool.min_size, pool.desired_size, pool.max_size] : floor(size) == size])
      )
    ])
    error_message = "Each pool needs an instance type and integer counts with 1 <= min_size <= desired_size <= max_size."
  }
}

variable "strict_network_policy" {
  description = "Deny pod traffic while VPC CNI policies initialize. Enable after applying system service policies and before deploying OCE."
  type        = bool
  default     = false
}

variable "agent_seccomp_profile_json" {
  description = "Optional reviewed Codex localhost seccomp profile JSON baked onto Agent pool nodes via AL2023 cloud-init user data. Leave null to omit custom user data."
  type        = string
  default     = null

  validation {
    condition = var.agent_seccomp_profile_json == null ? true : try(
      jsondecode(var.agent_seccomp_profile_json).defaultAction == "SCMP_ACT_ERRNO" &&
      length([for key in keys(jsondecode(var.agent_seccomp_profile_json)) : key if lower(key) == "defaultaction"]) == 1 &&
      can(jsondecode(var.agent_seccomp_profile_json).syscalls[0].action),
      false
    )
    error_message = "Supply the reviewed OCE Codex profile with defaultAction SCMP_ACT_ERRNO and a nonempty syscalls array."
  }

  validation {
    condition = var.agent_seccomp_profile_json == null ? true : (
      length(var.agent_seccomp_profile_json) <= 131072 &&
      length(base64gzip(var.agent_seccomp_profile_json)) <= 10240
    )
    error_message = "Limit the profile to 131,072 characters and 10,240 bytes after gzip and base64 to leave room for EKS bootstrap data."
  }
}

variable "agent_seccomp_profile_path" {
  description = "Optional relative path under /var/lib/kubelet/seccomp for the baked Agent seccomp profile (matching OCE runtime.codexSeccompProfile). Defaults to openclaw/codex-<sha256>.json when agent_seccomp_profile_json is set."
  type        = string
  default     = null

  validation {
    condition     = var.agent_seccomp_profile_path == null ? true : var.agent_seccomp_profile_json != null
    error_message = "Set agent_seccomp_profile_json when configuring agent_seccomp_profile_path."
  }

  validation {
    condition = var.agent_seccomp_profile_path == null ? true : (
      length(var.agent_seccomp_profile_path) <= 240 &&
      try(endswith(var.agent_seccomp_profile_path, "${sha256(var.agent_seccomp_profile_json)}.json"), false) &&
      can(regex("^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\\.json$", var.agent_seccomp_profile_path)) &&
      !anytrue([
        for segment in split("/", var.agent_seccomp_profile_path) :
        segment == "." || segment == ".." || lower(segment) == "unconfined"
      ])
    )
    error_message = "Use a relative path of at most 240 characters under the kubelet seccomp root ending in <profile-sha256>.json. Use [A-Za-z0-9._/-] without traversal or unconfined segments."
  }
}

locals {
  account_region      = "${var.aws_region}:${split(":", var.operator_role_arn)[4]}"
  kms_key_arn_pattern = "^arn:aws:kms:${local.account_region}:key/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|mrk-[0-9a-f]{32})$"
}

variable "enable_rds_postgres" {
  description = "Provision private RDS PostgreSQL 18 and dedicated database subnets."
  type        = bool
  default     = false
  nullable    = false

  validation {
    condition     = !var.enable_rds_postgres || (can(regex("^[a-z]", var.cluster_name)) && !strcontains(var.cluster_name, "--"))
    error_message = "For RDS choose a cluster name starting with a letter and without consecutive hyphens."
  }
}

variable "rds_kms_key_arn" {
  description = "Optional existing regional KMS key for database storage and its managed master secret. Retain it with your backups. Otherwise AWS manages the keys."
  type        = string
  default     = null

  validation {
    condition     = var.rds_kms_key_arn == null || can(regex(local.kms_key_arn_pattern, var.rds_kms_key_arn))
    error_message = "Use a KMS key ARN in the target account and region."
  }
}

variable "rds_proxy_application" {
  description = "Enable RDS Proxy for one application login by supplying its existing Secrets Manager ARN and, if customer-encrypted, the key ARN. Supply only metadata."
  type = object({
    secret_arn  = string
    kms_key_arn = optional(string)
  })
  default = null

  validation {
    condition = var.rds_proxy_application == null ? true : (
      var.enable_rds_postgres &&
      can(regex("^arn:aws:secretsmanager:${local.account_region}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}$", var.rds_proxy_application.secret_arn)) &&
      (var.rds_proxy_application.kms_key_arn == null || can(regex(local.kms_key_arn_pattern, var.rds_proxy_application.kms_key_arn)))
    )
    error_message = "Enable managed PostgreSQL and supply the exact non-admin login secret ARN and any customer key ARN in this account and region."
  }
}

variable "rds_postgres_version" {
  description = "Managed Amazon RDS PostgreSQL 18 engine version."
  type        = string
  default     = "18.6"

  validation {
    condition     = can(regex("^18\\.[0-9]+$", var.rds_postgres_version))
    error_message = "Select a PostgreSQL 18 minor version, for example 18.6."
  }
}

variable "rds_instance_class" {
  description = "RDS DB instance class for the managed PostgreSQL instance."
  type        = string
  default     = "db.t4g.medium"

  validation {
    condition     = can(regex("^db\\.[a-z0-9-]+\\.[a-z0-9]+$", var.rds_instance_class))
    error_message = "Provide a valid RDS DB instance class, for example db.t4g.medium."
  }
}

variable "rds_allocated_storage" {
  description = "Allocated gp3 storage in GiB for the managed PostgreSQL instance."
  type        = number
  default     = 50

  validation {
    condition     = var.rds_allocated_storage >= 20 && floor(var.rds_allocated_storage) == var.rds_allocated_storage
    error_message = "Specify an integer RDS storage size of at least 20 GiB."
  }
}

variable "rds_multi_az" {
  description = "Deploy the managed PostgreSQL instance across both cluster availability zones."
  type        = bool
  default     = true
}

variable "rds_deletion_protection" {
  description = "Prevent accidental deletion of the managed PostgreSQL instance. Set to false before destroying a disposable cluster."
  type        = bool
  default     = true
}

variable "rds_skip_final_snapshot" {
  description = "Skip taking a final snapshot when destroying the managed PostgreSQL instance. Keep false for production."
  type        = bool
  default     = false
}

variable "rds_final_snapshot_identifier" {
  description = "Optional unused name for the final snapshot. Defaults to <cluster>-postgres-final."
  type        = string
  default     = null

  validation {
    condition = var.rds_final_snapshot_identifier == null ? true : (
      can(regex("^[a-z][a-z0-9-]{0,254}$", var.rds_final_snapshot_identifier)) &&
      !endswith(var.rds_final_snapshot_identifier, "-") && !strcontains(var.rds_final_snapshot_identifier, "--")
    )
    error_message = "Use a valid lowercase RDS snapshot identifier."
  }
}

variable "enable_external_secrets" {
  description = "Provision KMS-encrypted AWS Secrets Manager secret containers, an External Secrets Operator IRSA role, and a private secretsmanager VPC endpoint."
  type        = bool
  default     = false
  nullable    = false
}

variable "secrets_kms_key_arn" {
  description = "Optional existing regional KMS key for the OCE secret containers. Retain it with the secrets. Otherwise Secrets Manager uses its AWS managed key."
  type        = string
  default     = null

  validation {
    condition     = var.secrets_kms_key_arn == null || can(regex(local.kms_key_arn_pattern, var.secrets_kms_key_arn))
    error_message = "Use a KMS key ARN in the target account and region."
  }
}
