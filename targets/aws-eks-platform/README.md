# Layer-2 AWS EKS Platform Bootstrap (Argo CD GitOps)

Use this separate Layer-2 Terraform root after applying [targets/aws-eks](../aws-eks/) (Layer 1) and generating a verified private kubeconfig with `../aws-eks/scripts/prepare-kubeconfig`.

Keeping Kubernetes and Helm providers in this dedicated root avoids pre-cluster plan failures and destroy deadlocks in Layer 1, while handing sole Day-2 reconciliation ownership to Argo CD.

## What this root provisions

1. **Cluster storage and namespaces (`main.tf`)**
   - Default `encrypted-gp3` `StorageClass` (`ebs.csi.aws.com`, `gp3`, encrypted, `WaitForFirstConsumer`, `Retain`).
   - Platform namespaces: `argocd`, `cert-manager`, `envoy-gateway-system`, `external-secrets`, `agent-sandbox-system` (labeled `pod-security.kubernetes.io/enforce=restricted`), and `oce-system`.
2. **Core platform controllers via Helm (`addons.tf`)** — all pinned to the `control` node pool (`oce-role=control`):
   - `cert-manager` (`v1.18.4`, CRDs enabled)
   - `envoy-gateway` (`v1.6.7`, OCI chart `oci://docker.io/envoyproxy/gateway-helm`)
   - `external-secrets` (`2.15.0`, when `secrets.enabled = true`, wired to the Layer-1 IRSA role ARN)
   - `argo-cd` (chart `10.20.4` / Argo CD `v3.6.4`, HA mode enabled by default)
3. **Rendered CRD-dependent GitOps manifests (`gitops.tf`)** — rendered deterministically with zero secret bytes:
   - `gatewayclass-eg.yaml`: `GatewayClass/eg`
   - `external-secrets.yaml`: `ClusterSecretStore/aws-secretsmanager` and `ExternalSecret` mappings for `openshell-kek`, `occ-database`, `occ-auth`, `occ-private-gateway-key`, and `occ-installation-startup`
   - `argocd-dependencies.yaml`: `AppProject/oce`, `Application/agent-sandbox`, and `Application/openshell-gateway` (`ServerSideApply=true`, `FailOnSharedResource=true`)
   - `argocd-oce.yaml`: `AppProject/oce-control-plane` and `Application/oce` pinned to `installation.argoCD` (`phase: bootstrap -> verify`), immutable `@sha256:` controller and Envoy images, `ServerSideApply=true`, and `FailOnSharedResource=true`
4. **Idempotent Day-1 OCE bootstrap (`bootstrap.tf` + `scripts/bootstrap-oce`)**
   - **`install_oce = true` (default):** runs `scripts/bootstrap-oce` during `terraform apply`. It verifies the kubeconfig against the Layer-1 EKS identity, applies the rendered manifests, idempotently seeds missing AWS Secrets Manager values without overwriting existing `AWSCURRENT` versions, validates `openshell-kek` against OpenShell's canonical 32-byte base64 decoder, syncs `agent-sandbox` then `openshell-gateway`, runs the Day-1 `oce` bootstrap sync (`phase: bootstrap`, `worker.replicaCount: 0`), records the authenticated `installationId` to a `0600` file under `receipt_dir`, binds `Application/oce` to `phase: verify` with `worker.replicaCount: 1` and live Envoy peer CIDRs, retires any legacy `sh.helm.release.v1.oce.*` Helm Secrets, and deletes `occ-bootstrap-credentials` after verification succeeds.
   - **`install_oce = false` (manual handoff):** omits the bootstrap provisioner and prints the exact manual command in `terraform output oce_bootstrap_handoff`.
   - **Zero secrets in Terraform state:** Terraform never generates passwords or reads secret values. Re-running `terraform apply` after `Application/oce` is bound in `verify` phase is a clean no-op.

## Usage

```bash
set -euo pipefail
umask 077
cd "$(git rev-parse --show-toplevel)/targets/aws-eks-platform"
cp examples/terraform.tfvars.example terraform.tfvars
# Populate cluster, placement, secrets, database from Layer-1 outputs,
# plus pinned gitops revisions/digests, kubeconfig_path, kube_context, and receipt_dir.

terraform init -lockfile=readonly
terraform validate
terraform plan -out=platform.tfplan
terraform apply platform.tfplan
```

To preview the Day-1 bootstrap plan without modifying AWS Secrets Manager or the cluster:

```bash
KUBECTL_KUBERC=false ./scripts/bootstrap-oce --dry-run \
  --cluster-arn "$CLUSTER_ARN" \
  --cluster-endpoint "$CLUSTER_ENDPOINT" \
  --cluster-ca "$CLUSTER_CA" \
  --kubeconfig "$KUBECONFIG_FILE" \
  --context "$CONTEXT" \
  --receipt-dir "$RECEIPT_DIR" \
  --manifest-dir ./rendered
```

## Validation and tests

```bash
terraform fmt -check -recursive
terraform init -backend=false -input=false -lockfile=readonly
terraform validate
terraform test
python3 -B -m unittest discover -s tests -v
```
