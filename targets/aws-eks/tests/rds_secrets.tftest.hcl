mock_provider "aws" {
  override_during = plan

  mock_data "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/OceOperator" }
  }

  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-2a", "us-east-2b"] }
  }

  mock_data "aws_ec2_instance_types" {
    defaults = { instance_types = ["m6i.xlarge", "m7i.xlarge", "m6i.2xlarge", "m7i.2xlarge"] }
  }

  mock_data "aws_ec2_instance_type_offerings" {
    defaults = { instance_types = ["m6i.xlarge", "m6i.2xlarge"] }
  }

  mock_data "aws_partition" {
    defaults = {
      partition  = "aws"
      dns_suffix = "amazonaws.com"
    }
  }

  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "123456789012"
    }
  }

  mock_data "aws_eks_addon_version" {
    defaults = {
      version = "v1.67.2-eksbuild.1"
    }
  }

  mock_resource "aws_eks_cluster" {
    defaults = {
      arn                   = "arn:aws:eks:us-east-2:123456789012:cluster/oce-evaluation"
      endpoint              = "https://example.eks.us-east-2.amazonaws.com"
      certificate_authority = [{ data = "c3ludGhldGljIHB1YmxpYyBDQSBkYXRh" }]
      identity = [{
        oidc = [{ issuer = "https://oidc.eks.us-east-2.amazonaws.com/id/example" }]
      }]
    }
  }

  mock_resource "aws_db_instance" {
    defaults = {
      address = "oce-evaluation-postgres.example.us-east-2.rds.amazonaws.com"
      master_user_secret = [{
        kms_key_id    = "arn:aws:kms:us-east-2:123456789012:key/00000000-0000-0000-0000-000000000001"
        secret_arn    = "arn:aws:secretsmanager:us-east-2:123456789012:secret:rds!db-00000000-0000-0000-0000-000000000001"
        secret_status = "active"
      }]
    }
  }

  mock_resource "aws_db_proxy" {
    defaults = {
      endpoint = "oce-evaluation-postgres-proxy.proxy-example.us-east-2.rds.amazonaws.com"
    }
  }
}

override_resource {
  target          = aws_subnet.database["us-east-2a"]
  override_during = plan
  values          = { id = "subnet-db000000000000001" }
}

override_resource {
  target          = aws_subnet.database["us-east-2b"]
  override_during = plan
  values          = { id = "subnet-db000000000000002" }
}

override_resource {
  target          = aws_secretsmanager_secret.oce["occ-auth"]
  override_during = plan
  values          = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:oce/oce-evaluation/occ-auth-abc123" }
}

override_resource {
  target          = aws_secretsmanager_secret.oce["occ-database"]
  override_during = plan
  values          = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:oce/oce-evaluation/occ-database-abc123" }
}

override_resource {
  target          = aws_secretsmanager_secret.oce["occ-database-ca"]
  override_during = plan
  values          = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:oce/oce-evaluation/occ-database-ca-abc123" }
}

override_resource {
  target          = aws_secretsmanager_secret.oce["occ-private-gateway-key"]
  override_during = plan
  values          = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:oce/oce-evaluation/occ-private-gateway-key-abc123" }
}

override_resource {
  target          = aws_secretsmanager_secret.oce["openshell-kek"]
  override_during = plan
  values          = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:oce/oce-evaluation/openshell-kek-abc123" }
}

override_resource {
  target          = aws_security_group.database[0]
  override_during = plan
  values          = { id = "sg-db000000000000001" }
}

override_resource {
  target          = aws_security_group.rds_proxy[0]
  override_during = plan
  values          = { id = "sg-px000000000000002" }
}

override_resource {
  target          = aws_iam_role.rds_proxy[0]
  override_during = plan
  values = {
    id  = "oce-evaluation-rds-proxy"
    arn = "arn:aws:iam::123456789012:role/oce-evaluation-rds-proxy"
  }
}

override_resource {
  target          = aws_iam_role.external_secrets[0]
  override_during = plan
  values = {
    id  = "oce-evaluation-ext-secrets"
    arn = "arn:aws:iam::123456789012:role/oce-evaluation-ext-secrets"
  }
}

override_resource {
  target          = aws_iam_openid_connect_provider.cluster
  override_during = plan
  values          = { arn = "arn:aws:iam::123456789012:oidc-provider/oidc.eks.us-east-2.amazonaws.com/id/example" }
}

variables {
  aws_region         = "us-east-2"
  cluster_name       = "oce-evaluation"
  availability_zones = ["us-east-2a", "us-east-2b"]
  operator_role_arn  = "arn:aws:iam::123456789012:role/OceOperator"
}

run "managed_rds_proxy_and_external_secrets" {
  variables {
    enable_rds_postgres     = true
    enable_external_secrets = true
    rds_kms_key_arn         = "arn:aws:kms:us-east-2:123456789012:key/00000000-0000-0000-0000-000000000001"
    secrets_kms_key_arn     = "arn:aws:kms:us-east-2:123456789012:key/00000000-0000-0000-0000-000000000002"
    rds_proxy_application = {
      secret_arn  = "arn:aws:secretsmanager:us-east-2:123456789012:secret:application-login-abc123"
      kms_key_arn = "arn:aws:kms:us-east-2:123456789012:key/00000000-0000-0000-0000-000000000003"
    }
  }

  command = plan

  # Dedicated private DB subnets sit outside public, private, and endpoint ranges.
  assert {
    condition = (
      toset(keys(aws_subnet.database)) == toset(["us-east-2a", "us-east-2b"]) &&
      aws_subnet.database["us-east-2a"].cidr_block == "10.42.64.0/20" &&
      aws_subnet.database["us-east-2b"].cidr_block == "10.42.80.0/20" &&
      alltrue([for subnet in values(aws_subnet.database) : !subnet.map_public_ip_on_launch]) &&
      length(aws_route_table.database) == 1 &&
      length(aws_route_table_association.database) == 2
    )
    error_message = "Managed RDS must use dedicated private /20 subnets that do not overlap public, private, or endpoint subnets."
  }

  # PostgreSQL 18.6 with KMS encryption, forced TLS, and AWS-managed master credentials.
  assert {
    condition = (
      length(aws_db_instance.postgres) == 1 &&
      aws_db_instance.postgres[0].engine == "postgres" &&
      aws_db_instance.postgres[0].engine_version == "18.6" &&
      aws_db_instance.postgres[0].instance_class == "db.t4g.medium" &&
      aws_db_instance.postgres[0].allocated_storage == 50 &&
      aws_db_instance.postgres[0].storage_type == "gp3" &&
      aws_db_instance.postgres[0].storage_encrypted &&
      aws_db_instance.postgres[0].kms_key_id == var.rds_kms_key_arn &&
      aws_db_instance.postgres[0].manage_master_user_password &&
      aws_db_instance.postgres[0].master_user_secret_kms_key_id == var.rds_kms_key_arn &&
      aws_db_instance.postgres[0].password == null &&
      !aws_db_instance.postgres[0].publicly_accessible &&
      aws_db_instance.postgres[0].multi_az &&
      aws_db_instance.postgres[0].db_name == "openclaw_enterprise" &&
      aws_db_instance.postgres[0].username == "oce_admin" &&
      aws_db_instance.postgres[0].port == 5432 &&
      aws_db_instance.postgres[0].backup_retention_period == 7 &&
      aws_db_instance.postgres[0].deletion_protection &&
      !aws_db_instance.postgres[0].skip_final_snapshot &&
      aws_db_instance.postgres[0].final_snapshot_identifier == "oce-evaluation-postgres-final" &&
      !aws_db_instance.postgres[0].auto_minor_version_upgrade
    )
    error_message = "Managed PostgreSQL 18.6 must be private, Multi-AZ, KMS-encrypted, protected, and use AWS-managed Secrets Manager credentials."
  }

  assert {
    condition = (
      length(aws_db_parameter_group.postgres) == 1 &&
      aws_db_parameter_group.postgres[0].family == "postgres18" &&
      one([
        for param in aws_db_parameter_group.postgres[0].parameter :
        param.value if param.name == "rds.force_ssl"
      ]) == "1"
    )
    error_message = "The PostgreSQL 18 parameter group must enforce TLS via rds.force_ssl = 1."
  }

  # Strict SG boundaries: DB allows TCP 5432 only from EKS cluster SG and RDS Proxy SG.
  assert {
    condition = (
      length(aws_vpc_security_group_ingress_rule.database_from_eks) == 1 &&
      aws_vpc_security_group_ingress_rule.database_from_eks[0].referenced_security_group_id == one(aws_eks_cluster.this.vpc_config).cluster_security_group_id &&
      aws_vpc_security_group_ingress_rule.database_from_eks[0].cidr_ipv4 == null &&
      aws_vpc_security_group_ingress_rule.database_from_eks[0].ip_protocol == "tcp" &&
      aws_vpc_security_group_ingress_rule.database_from_eks[0].from_port == 5432 &&
      aws_vpc_security_group_ingress_rule.database_from_eks[0].to_port == 5432 &&
      length(aws_vpc_security_group_ingress_rule.database_from_proxy) == 1 &&
      aws_vpc_security_group_ingress_rule.database_from_proxy[0].referenced_security_group_id == aws_security_group.rds_proxy[0].id &&
      aws_vpc_security_group_ingress_rule.database_from_proxy[0].from_port == 5432 &&
      aws_vpc_security_group_ingress_rule.database_from_proxy[0].to_port == 5432 &&
      length(aws_vpc_security_group_ingress_rule.rds_proxy_from_eks) == 1 &&
      aws_vpc_security_group_ingress_rule.rds_proxy_from_eks[0].referenced_security_group_id == one(aws_eks_cluster.this.vpc_config).cluster_security_group_id &&
      aws_vpc_security_group_ingress_rule.rds_proxy_from_eks[0].from_port == 5432 &&
      aws_vpc_security_group_ingress_rule.rds_proxy_from_eks[0].to_port == 5432 &&
      length(aws_vpc_security_group_egress_rule.rds_proxy_to_database) == 1 &&
      aws_vpc_security_group_egress_rule.rds_proxy_to_database[0].referenced_security_group_id == aws_security_group.database[0].id &&
      aws_vpc_security_group_egress_rule.rds_proxy_to_database[0].from_port == 5432 &&
      aws_vpc_security_group_egress_rule.rds_proxy_to_database[0].to_port == 5432
    )
    error_message = "Database and RDS Proxy security groups must restrict TCP 5432 traffic strictly between EKS, RDS Proxy, and RDS."
  }

  # A proxy configured only with the master credential cannot serve the
  # limited application role. Its read and decrypt grants must agree.
  assert {
    condition = (
      aws_db_proxy.postgres[0].engine_family == "POSTGRESQL" &&
      aws_db_proxy.postgres[0].require_tls &&
      one(aws_db_proxy.postgres[0].auth).secret_arn == var.rds_proxy_application.secret_arn &&
      aws_db_proxy_target.postgres[0].db_instance_identifier == aws_db_instance.postgres[0].identifier &&
      jsondecode(aws_iam_role_policy.rds_proxy[0].policy).Statement == [
        {
          Sid      = "ReadApplicationLogin"
          Effect   = "Allow"
          Action   = ["secretsmanager:GetSecretValue"]
          Resource = [var.rds_proxy_application.secret_arn]
        },
        {
          Sid      = "DecryptApplicationLogin"
          Effect   = "Allow"
          Action   = ["kms:Decrypt"]
          Resource = [var.rds_proxy_application.kms_key_arn]
          Condition = {
            StringEquals = {
              "kms:ViaService"                  = "secretsmanager.us-east-2.amazonaws.com"
              "kms:EncryptionContext:SecretARN" = var.rds_proxy_application.secret_arn
            }
          }
        }
      ]
    )
    error_message = "Proxy must require TLS and use only the application secret and its decryption context."
  }

  # Preserve the direct endpoint for migrations even when proxying application traffic.
  assert {
    condition = output.oce_database == {
      enabled              = true
      proxy_endpoint       = "oce-evaluation-postgres-proxy.proxy-example.us-east-2.rds.amazonaws.com"
      direct_endpoint      = "oce-evaluation-postgres.example.us-east-2.rds.amazonaws.com"
      port                 = 5432
      database_name        = "openclaw_enterprise"
      subnet_ids           = ["subnet-db000000000000001", "subnet-db000000000000002"]
      subnet_cidrs         = ["10.42.64.0/20", "10.42.80.0/20"]
      security_group_id    = "sg-db000000000000001"
      master_secret_arn    = "arn:aws:secretsmanager:us-east-2:123456789012:secret:rds!db-00000000-0000-0000-0000-000000000001"
      proxy_enabled        = true
      rds_ca_bundle_region = "us-east-2"
    }
    error_message = "oce_database must export the proxy endpoint, direct endpoint, metadata, and master secret ARN without credentials."
  }

  # Five KMS-encrypted empty Secrets Manager shells, ESO IRSA, and secretsmanager VPC endpoint at .7.
  assert {
    condition = (
      toset(keys(aws_secretsmanager_secret.oce)) == toset([
        "openshell-kek",
        "occ-database",
        "occ-auth",
        "occ-private-gateway-key",
        "occ-database-ca",
      ]) &&
      alltrue([
        for key, secret in aws_secretsmanager_secret.oce :
        secret.name == "oce/oce-evaluation/${key}" &&
        secret.kms_key_id == var.secrets_kms_key_arn
      ])
    )
    error_message = "Secrets Manager must provision all five KMS-encrypted OCE secret shells under oce/<cluster_name>/."
  }

  assert {
    condition = (
      length(aws_iam_role.external_secrets) == 1 &&
      jsondecode(aws_iam_role.external_secrets[0].assume_role_policy).Statement[0].Condition.StringEquals["oidc.eks.us-east-2.amazonaws.com/id/example:sub"] == "system:serviceaccount:external-secrets:external-secrets" &&
      jsondecode(aws_iam_role.external_secrets[0].assume_role_policy).Statement[0].Condition.StringEquals["oidc.eks.us-east-2.amazonaws.com/id/example:aud"] == "sts.amazonaws.com" &&
      toset(jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[0].Action) == toset(["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]) &&
      toset(jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[0].Resource) == toset([for secret in aws_secretsmanager_secret.oce : secret.arn]) &&
      length(jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement) == 2 &&
      jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[1].Condition.StringEquals["kms:ViaService"] == "secretsmanager.us-east-2.amazonaws.com" &&
      toset(jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[1].Condition.StringEquals["kms:EncryptionContext:SecretARN"]) == toset([for secret in aws_secretsmanager_secret.oce : secret.arn]) &&
      !contains(jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[0].Resource, aws_db_instance.postgres[0].master_user_secret[0].secret_arn) &&
      jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[1].Action == ["kms:Decrypt"] &&
      jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement[1].Resource == [var.secrets_kms_key_arn]
    )
    error_message = "ESO IRSA must be bound to external-secrets:external-secrets and scoped strictly to the managed secrets (never the RDS master secret)."
  }

  assert {
    condition = (
      toset(output.system_network.secretsmanager_endpoint_ipv4) == toset(["10.42.255.231", "10.42.255.247"]) &&
      output.oce_secrets.enabled &&
      output.oce_secrets.region == "us-east-2" &&
      output.oce_secrets.prefix == "oce/oce-evaluation" &&
      output.oce_secrets.external_secrets_role_arn == "arn:aws:iam::123456789012:role/oce-evaluation-ext-secrets" &&
      output.oce_secrets.secret_names == {
        "openshell-kek"           = "oce/oce-evaluation/openshell-kek"
        "occ-database"            = "oce/oce-evaluation/occ-database"
        "occ-auth"                = "oce/oce-evaluation/occ-auth"
        "occ-private-gateway-key" = "oce/oce-evaluation/occ-private-gateway-key"
        "occ-database-ca"         = "oce/oce-evaluation/occ-database-ca"
      } &&
      toset(output.oce_secrets.secretsmanager_endpoint_ipv4) == toset(["10.42.255.231", "10.42.255.247"])
    )
    error_message = "secretsmanager endpoint IPs at host offset .7 and non-sensitive oce_secrets metadata must match the cluster configuration."
  }
}

run "rds_without_proxy_uses_direct_endpoint" {
  command = plan

  variables {
    enable_rds_postgres           = true
    rds_final_snapshot_identifier = "unique-final-backup"
  }

  assert {
    condition = (
      length(aws_db_instance.postgres) == 1 &&
      length(aws_db_proxy.postgres) == 0 &&
      length(aws_db_proxy_default_target_group.postgres) == 0 &&
      length(aws_db_proxy_target.postgres) == 0 &&
      length(aws_iam_role.rds_proxy) == 0 &&
      length(aws_iam_role_policy.rds_proxy) == 0 &&
      length(aws_security_group.rds_proxy) == 0 &&
      length(aws_vpc_security_group_ingress_rule.database_from_proxy) == 0 &&
      length(aws_vpc_security_group_ingress_rule.rds_proxy_from_eks) == 0 &&
      length(aws_vpc_security_group_egress_rule.rds_proxy_to_database) == 0 &&
      !output.oce_database.proxy_enabled &&
      output.oce_database.proxy_endpoint == null &&
      output.oce_database.direct_endpoint == aws_db_instance.postgres[0].address &&
      aws_db_instance.postgres[0].final_snapshot_identifier == "unique-final-backup"
    )
    error_message = "Omitting proxy credentials must omit all proxy resources and fall back to the direct RDS address."
  }
}

run "default_keeps_existing_foundations_unchanged" {
  command = plan

  assert {
    condition = (
      length(aws_subnet.database) == 0 &&
      length(aws_route_table.database) == 0 &&
      length(aws_route_table_association.database) == 0 &&
      length(aws_db_subnet_group.postgres) == 0 &&
      length(aws_db_parameter_group.postgres) == 0 &&
      length(aws_security_group.database) == 0 &&
      length(aws_vpc_security_group_ingress_rule.database_from_eks) == 0 &&
      length(aws_vpc_security_group_ingress_rule.database_from_proxy) == 0 &&
      length(aws_db_instance.postgres) == 0 &&
      length(aws_iam_role.rds_proxy) == 0 &&
      length(aws_iam_role_policy.rds_proxy) == 0 &&
      length(aws_security_group.rds_proxy) == 0 &&
      length(aws_db_proxy.postgres) == 0 &&
      length(aws_db_proxy_default_target_group.postgres) == 0 &&
      length(aws_db_proxy_target.postgres) == 0
    )
    error_message = "Setting enable_rds_postgres = false must create zero RDS, database subnet, KMS, or proxy resources."
  }

  assert {
    condition = (
      length(aws_secretsmanager_secret.oce) == 0 &&
      length(aws_iam_role.external_secrets) == 0 &&
      length(aws_iam_role_policy.external_secrets) == 0 &&
      toset(keys(aws_vpc_endpoint.service)) == toset(["ec2", "sts"]) &&
      output.system_network.secretsmanager_endpoint_ipv4 == []
    )
    error_message = "Setting enable_external_secrets = false must create zero Secrets Manager, KMS, ESO IRSA, or secretsmanager VPC endpoint resources."
  }

  assert {
    condition = (
      output.oce_database == {
        enabled              = false
        proxy_endpoint       = null
        direct_endpoint      = null
        port                 = null
        database_name        = null
        subnet_ids           = []
        subnet_cidrs         = []
        security_group_id    = null
        master_secret_arn    = null
        proxy_enabled        = false
        rds_ca_bundle_region = "us-east-2"
      } &&
      output.oce_secrets == {
        enabled                      = false
        region                       = "us-east-2"
        prefix                       = "oce/oce-evaluation"
        external_secrets_role_arn    = null
        secret_names                 = {}
        secretsmanager_endpoint_ipv4 = []
      }
    )
    error_message = "Opt-out outputs must report disabled state cleanly with null endpoints and empty lists."
  }
}

run "refuse_non_postgres18_version" {
  command = plan

  variables {
    rds_postgres_version = "17.4"
  }

  expect_failures = [var.rds_postgres_version]
}

run "refuse_undersized_rds_storage" {
  command = plan

  variables {
    rds_allocated_storage = 19
  }

  expect_failures = [var.rds_allocated_storage]
}

run "refuse_invalid_rds_instance_class" {
  command = plan

  variables {
    rds_instance_class = "m7i.xlarge"
  }

  expect_failures = [var.rds_instance_class]
}

run "refuse_non_integer_rds_storage" {
  command = plan

  variables {
    rds_allocated_storage = 20.5
  }

  expect_failures = [var.rds_allocated_storage]
}

run "aws_managed_keys_need_no_extra_decrypt_grants" {
  command = plan
  variables {
    enable_external_secrets = true
    enable_rds_postgres     = true
    rds_proxy_application = {
      secret_arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:application-login-abc123"
    }
  }
  assert {
    condition = (
      length(jsondecode(aws_iam_role_policy.external_secrets[0].policy).Statement) == 1 &&
      length(jsondecode(aws_iam_role_policy.rds_proxy[0].policy).Statement) == 1
    )
    error_message = "Do not grant wildcard key access for AWS managed encryption."
  }
}

run "reject_proxy_without_database" {
  command = plan
  variables {
    rds_proxy_application = {
      secret_arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:application-login-abc123"
    }
  }
  expect_failures = [var.rds_proxy_application]
}

run "reject_rds_managed_admin_secret" {
  command = plan
  variables {
    enable_rds_postgres = true
    rds_proxy_application = {
      secret_arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:rds!db-00000000-0000-0000-0000-000000000001-abc123"
    }
  }
  expect_failures = [var.rds_proxy_application]
}

run "reject_wildcard_secret" {
  command = plan
  variables {
    enable_rds_postgres = true
    rds_proxy_application = {
      secret_arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:*-abc123"
    }
  }
  expect_failures = [var.rds_proxy_application]
}

run "reject_foreign_key" {
  command = plan
  variables {
    secrets_kms_key_arn = "arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000001"
  }
  expect_failures = [var.secrets_kms_key_arn]
}

run "reject_invalid_database_identifier" {
  command = plan
  variables {
    enable_rds_postgres = true
    cluster_name        = "2-invalid"
  }
  expect_failures = [var.enable_rds_postgres]
}
