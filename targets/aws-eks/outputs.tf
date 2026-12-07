output "oce_cluster" {
  description = "Cluster identity and public CA for scripts/prepare-kubeconfig. Contains no credentials."
  value = {
    region                     = var.aws_region
    name                       = aws_eks_cluster.this.name
    arn                        = aws_eks_cluster.this.arn
    endpoint                   = aws_eks_cluster.this.endpoint
    certificate_authority_data = aws_eks_cluster.this.certificate_authority[0].data
  }
}

locals {
  oce_control_selector = { "oce-role" = aws_eks_node_group.this["control"].labels["oce-role"] }
  oce_agent_selector   = { "oce-role" = aws_eks_node_group.this["agents"].labels["oce-role"] }
}

output "oce_placement" {
  description = "Placement and Gateway storage fields for the OCE installation profile."
  value = {
    controlPlane = {
      nodeSelector = local.oce_control_selector
    }
    runtime = {
      gatewayNodeSelector     = local.oce_control_selector
      nodeSelector            = local.oce_agent_selector
      gatewayStorageClassName = yamldecode(file("${path.module}/examples/encrypted-gp3.yaml")).metadata.name
    }
  }
}

output "agent_seccomp_profile" {
  description = "Baked Agent-pool localhost seccomp profile metadata when agent_seccomp_profile_json is configured; null otherwise."
  value = var.agent_seccomp_profile_json == null ? null : {
    localhost_profile = local.agent_seccomp_profile_path
    node_path         = "/var/lib/kubelet/seccomp/${local.agent_seccomp_profile_path}"
    sha256            = sha256(var.agent_seccomp_profile_json)
  }
}

output "oce_database" {
  description = "Managed PostgreSQL endpoint, network placement, and master secret ARN metadata. Contains no credentials."
  value = {
    enabled              = var.enable_rds_postgres
    proxy_endpoint       = local.proxy_enabled ? aws_db_proxy.postgres[0].endpoint : null
    direct_endpoint      = var.enable_rds_postgres ? aws_db_instance.postgres[0].address : null
    port                 = var.enable_rds_postgres ? aws_db_instance.postgres[0].port : null
    database_name        = var.enable_rds_postgres ? aws_db_instance.postgres[0].db_name : null
    subnet_ids           = [for zone in sort(keys(aws_subnet.database)) : aws_subnet.database[zone].id]
    subnet_cidrs         = [for zone in sort(keys(aws_subnet.database)) : aws_subnet.database[zone].cidr_block]
    security_group_id    = var.enable_rds_postgres ? aws_security_group.database[0].id : null
    master_secret_arn    = var.enable_rds_postgres ? aws_db_instance.postgres[0].master_user_secret[0].secret_arn : null
    proxy_enabled        = local.proxy_enabled
    rds_ca_bundle_region = var.aws_region
  }
}

output "oce_secrets" {
  description = "AWS Secrets Manager secret container names, External Secrets Operator IRSA role ARN, and private endpoint IPs. Contains no secret values."
  value = {
    enabled                      = var.enable_external_secrets
    region                       = var.aws_region
    prefix                       = local.oce_secret_prefix
    external_secrets_role_arn    = var.enable_external_secrets ? aws_iam_role.external_secrets[0].arn : null
    secret_names                 = { for key, secret in aws_secretsmanager_secret.oce : key => secret.name }
    secretsmanager_endpoint_ipv4 = var.enable_external_secrets ? sort([for subnet in aws_vpc_endpoint.service["secretsmanager"].subnet_configuration : subnet.ipv4]) : []
  }
}
