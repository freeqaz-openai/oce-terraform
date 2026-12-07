locals {
  oce_secret_prefix = "oce/${var.cluster_name}"
  oce_secret_descriptions = {
    "openshell-kek"           = "OpenShell key encryption key (populated outside Terraform state)"
    "occ-database"            = "OCE PostgreSQL application and migrator credentials (populated outside Terraform state)"
    "occ-auth"                = "OCE authentication and session secrets (populated outside Terraform state)"
    "occ-private-gateway-key" = "OCE private Gateway routing key (populated outside Terraform state)"
    "occ-database-ca"         = "OCE PostgreSQL CA bundle (populated outside Terraform state)"
  }
}

# Create only empty KMS-encrypted secret containers; populate values outside
# Terraform so credentials never enter terraform.tfstate.
resource "aws_secretsmanager_secret" "oce" {
  for_each = var.enable_external_secrets ? local.oce_secret_descriptions : {}

  name        = "${local.oce_secret_prefix}/${each.key}"
  description = each.value
  kms_key_id  = var.secrets_kms_key_arn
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
    Statement = concat([{
      Sid      = "ReadOceSecrets"
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
      Resource = [for secret in aws_secretsmanager_secret.oce : secret.arn]
      }], var.secrets_kms_key_arn == null ? [] : [{
      Sid      = "DecryptOceSecrets"
      Effect   = "Allow"
      Action   = ["kms:Decrypt"]
      Resource = [var.secrets_kms_key_arn]
      Condition = {
        StringEquals = {
          "kms:ViaService"                  = "secretsmanager.${var.aws_region}.amazonaws.com"
          "kms:EncryptionContext:SecretARN" = [for secret in aws_secretsmanager_secret.oce : secret.arn]
        }
      }
    }])
  })
}
