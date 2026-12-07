locals {
  oce_secret_prefix = "oce/${var.cluster_name}"
  oce_secret_descriptions = {
    "openshell-kek"            = "OpenShell key encryption key (populated outside Terraform state)"
    "occ-database"             = "OCE PostgreSQL application and migrator credentials (populated outside Terraform state)"
    "occ-auth"                 = "OCE authentication and session secrets (populated outside Terraform state)"
    "occ-private-gateway-key"  = "OCE private gateway signing key (populated outside Terraform state)"
    "occ-installation-startup" = "OCE installation.yaml startup configuration (populated outside Terraform state)"
  }
}

resource "aws_kms_key" "secrets" {
  count = var.enable_external_secrets ? 1 : 0

  description             = "KMS key for ${var.cluster_name} OCE Secrets Manager containers"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "secrets" {
  count = var.enable_external_secrets ? 1 : 0

  name          = "alias/${var.cluster_name}-oce-secrets"
  target_key_id = aws_kms_key.secrets[0].key_id
}

# Create only empty KMS-encrypted secret containers; populate values outside
# Terraform so credentials never enter terraform.tfstate.
resource "aws_secretsmanager_secret" "oce" {
  for_each = var.enable_external_secrets ? local.oce_secret_descriptions : {}

  name        = "${local.oce_secret_prefix}/${each.key}"
  description = each.value
  kms_key_id  = aws_kms_key.secrets[0].arn
}

resource "aws_iam_role" "external_secrets" {
  count = var.enable_external_secrets ? 1 : 0

  name = "${var.cluster_name}-ext-secrets"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.cluster.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.oidc_issuer}:aud" = "sts.amazonaws.com"
          "${local.oidc_issuer}:sub" = "system:serviceaccount:external-secrets:external-secrets"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "external_secrets" {
  count = var.enable_external_secrets ? 1 : 0

  name = "${var.cluster_name}-external-secrets-read"
  role = aws_iam_role.external_secrets[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadOceSecrets"
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue",
          "secretsmanager:DescribeSecret",
        ]
        Resource = [
          "arn:${data.aws_partition.current.partition}:secretsmanager:${var.aws_region}:${data.aws_caller_identity.current.account_id}:secret:${local.oce_secret_prefix}/*",
        ]
      },
      {
        Sid      = "DecryptOceSecrets"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = [aws_kms_key.secrets[0].arn]
        Condition = {
          StringEquals = {
            "kms:ViaService" = "secretsmanager.${var.aws_region}.amazonaws.com"
          }
        }
      },
    ]
  })
}
