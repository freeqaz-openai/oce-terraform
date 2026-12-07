resource "aws_subnet" "database" {
  for_each = var.enable_rds_postgres ? local.zone_indices : {}

  vpc_id                  = aws_vpc.this.id
  availability_zone       = each.key
  cidr_block              = cidrsubnet(var.vpc_cidr, 4, each.value + 4)
  map_public_ip_on_launch = false

  tags = { Name = "${var.cluster_name}-database-${each.key}" }
}

resource "aws_route_table" "database" {
  count = var.enable_rds_postgres ? 1 : 0

  vpc_id = aws_vpc.this.id

  tags = { Name = "${var.cluster_name}-database" }
}

resource "aws_route_table_association" "database" {
  for_each = aws_subnet.database

  subnet_id      = each.value.id
  route_table_id = aws_route_table.database[0].id
}

resource "aws_db_subnet_group" "postgres" {
  count = var.enable_rds_postgres ? 1 : 0

  name        = "${var.cluster_name}-postgres"
  description = "Private database subnets for ${var.cluster_name} PostgreSQL"
  subnet_ids  = [for zone in sort(keys(aws_subnet.database)) : aws_subnet.database[zone].id]
}

resource "aws_db_parameter_group" "postgres" {
  count = var.enable_rds_postgres ? 1 : 0

  name        = "${var.cluster_name}-postgres18"
  family      = "postgres18"
  description = "PostgreSQL 18 parameters enforcing TLS for ${var.cluster_name}"

  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }
}

resource "aws_kms_key" "database" {
  count = var.enable_rds_postgres ? 1 : 0

  description             = "KMS key for ${var.cluster_name} managed PostgreSQL storage and master secret"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "database" {
  count = var.enable_rds_postgres ? 1 : 0

  name          = "alias/${var.cluster_name}-postgres"
  target_key_id = aws_kms_key.database[0].key_id
}

resource "aws_security_group" "database" {
  count = var.enable_rds_postgres ? 1 : 0

  name        = "${var.cluster_name}-database"
  description = "PostgreSQL access from the EKS cluster and optional RDS Proxy"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "database_from_eks" {
  count = var.enable_rds_postgres ? 1 : 0

  description                  = "PostgreSQL from EKS cluster security group"
  security_group_id            = aws_security_group.database[0].id
  referenced_security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_ingress_rule" "database_from_proxy" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  description                  = "PostgreSQL from RDS Proxy"
  security_group_id            = aws_security_group.database[0].id
  referenced_security_group_id = aws_security_group.rds_proxy[0].id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_instance" "postgres" {
  count = var.enable_rds_postgres ? 1 : 0

  identifier                    = "${var.cluster_name}-postgres"
  engine                        = "postgres"
  engine_version                = var.rds_postgres_version
  instance_class                = var.rds_instance_class
  allocated_storage             = var.rds_allocated_storage
  storage_type                  = "gp3"
  storage_encrypted             = true
  kms_key_id                    = aws_kms_key.database[0].arn
  manage_master_user_password   = true
  master_user_secret_kms_key_id = aws_kms_key.database[0].arn
  publicly_accessible           = false
  multi_az                      = var.rds_multi_az
  db_name                       = "openclaw_enterprise"
  username                      = "oce_admin"
  port                          = 5432
  db_subnet_group_name          = aws_db_subnet_group.postgres[0].name
  parameter_group_name          = aws_db_parameter_group.postgres[0].name
  vpc_security_group_ids        = [aws_security_group.database[0].id]
  backup_retention_period       = 7
  copy_tags_to_snapshot         = true
  deletion_protection           = var.rds_deletion_protection
  skip_final_snapshot           = var.rds_skip_final_snapshot
  final_snapshot_identifier     = var.rds_skip_final_snapshot ? null : "${var.cluster_name}-postgres-final"
  ca_cert_identifier            = "rds-ca-rsa2048-g1"
  auto_minor_version_upgrade    = true
}

resource "aws_iam_role" "rds_proxy" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  name = "${var.cluster_name}-rds-proxy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "rds.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "rds_proxy" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  name = "${var.cluster_name}-rds-proxy-secret"
  role = aws_iam_role.rds_proxy[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadMasterSecret"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = [aws_db_instance.postgres[0].master_user_secret[0].secret_arn]
      },
      {
        Sid      = "DecryptMasterSecret"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = [aws_kms_key.database[0].arn]
        Condition = {
          StringEquals = {
            "kms:ViaService" = "secretsmanager.${var.aws_region}.amazonaws.com"
          }
        }
      },
    ]
  })
}

resource "aws_security_group" "rds_proxy" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  name        = "${var.cluster_name}-rds-proxy"
  description = "PostgreSQL access from the EKS cluster to RDS Proxy"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "rds_proxy_from_eks" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  description                  = "PostgreSQL from EKS cluster security group"
  security_group_id            = aws_security_group.rds_proxy[0].id
  referenced_security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_egress_rule" "rds_proxy_to_database" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  description                  = "PostgreSQL from RDS Proxy to managed PostgreSQL"
  security_group_id            = aws_security_group.rds_proxy[0].id
  referenced_security_group_id = aws_security_group.database[0].id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_proxy" "postgres" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  name                   = "${var.cluster_name}-postgres-proxy"
  engine_family          = "POSTGRESQL"
  require_tls            = true
  role_arn               = aws_iam_role.rds_proxy[0].arn
  vpc_security_group_ids = [aws_security_group.rds_proxy[0].id]
  vpc_subnet_ids         = [for zone in sort(keys(aws_subnet.database)) : aws_subnet.database[zone].id]
  idle_client_timeout    = 1800
  debug_logging          = false

  auth {
    auth_scheme               = "SECRETS"
    client_password_auth_type = "POSTGRES_SCRAM_SHA_256"
    description               = "RDS-managed master secret for ${var.cluster_name} PostgreSQL"
    iam_auth                  = "DISABLED"
    secret_arn                = aws_db_instance.postgres[0].master_user_secret[0].secret_arn
  }

  depends_on = [aws_iam_role_policy.rds_proxy]
}

resource "aws_db_proxy_default_target_group" "postgres" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  db_proxy_name = aws_db_proxy.postgres[0].name

  connection_pool_config {
    connection_borrow_timeout    = 120
    max_connections_percent      = 100
    max_idle_connections_percent = 50
  }
}

resource "aws_db_proxy_target" "postgres" {
  count = var.enable_rds_postgres && var.enable_rds_proxy ? 1 : 0

  db_proxy_name          = aws_db_proxy.postgres[0].name
  target_group_name      = aws_db_proxy_default_target_group.postgres[0].name
  db_instance_identifier = aws_db_instance.postgres[0].identifier
}
