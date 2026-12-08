# Install OCE on a fresh EKS cluster with Argo CD

Use this evaluation example after [creating the EKS foundation](../aws-eks/README.md).
Terraform manages the platform controllers. One operator starts three
manual Argo CD Applications in order, binds the Installation to its
authenticated ID and starts the worker. Reapplying Terraform cannot repeat
bootstrap. The example uses single Redis, private routing and no channels.

**Start with a dedicated cluster and an empty application database.** Keep
the chart and images fixed. Verification refuses pending migrations. For
coordinated upgrades, choose the OCC CLI installation from the start. Do not
adopt an occupied release, namespace or shared CRD. This path has local plan
and chart checks. Its live Terraform rollout, recovery and EKS enforcement
remain unverified.

| Owner | Resources |
| --- | --- |
| [EKS foundation](../aws-eks/) | Network, nodes, CSI, optional [database and secret records](../aws-eks/docs/managed-services.md) |
| This Terraform root | StorageClass, namespaces, cert-manager 1.21.3, Envoy Gateway 1.9.4, optional External Secrets Operator (ESO) 2.15.0 and Argo CD 3.6.4 (chart 10.20.4) |
| Operator | Network policies, GatewayClass, optional namespaced ESO mappings, Argo projects and Applications, private inputs and receipts |
| Argo CD | Agent Sandbox 0.5.2, OpenShell 0.1.11 and the [pinned OCE chart](https://github.com/openclaw/openclaw-enterprise/tree/d8a68b6edd22374a5f6abde7ab4d8265d7b577bf/deploy/helm/openclaw-enterprise) |

Use the pinned Envoy Gateway **1.9.4** and its matching proxy. The older
1.6.7 controller in earlier OCE examples is affected by a
[cluster-wide Secret access vulnerability](https://github.com/envoyproxy/gateway/security/advisories/GHSA-gmx8-fhfh-mgjx).
Restrict Gateway and EnvoyProxy writes across every namespace. This example
also uses [cert-manager 1.21.3](https://cert-manager.io/docs/releases/).
Earlier runtime results do not qualify this combination. Verify the live
Service ports, proxy image, route attachment, key enforcement and tenant
isolation before giving an Agent access to credentials.

## 1. Prepare the controller namespaces

Before the first foundation kubectl read, use the credential owner's
approved client and policy described below. Run
`export KUBERC="${POLICY_FILE:?}"` in each operator shell. Leave
`KUBECTL_KUBERC` unset or `true`. Stop if these settings conflict with an
existing policy. The helper rechecks the selected executable and both the
original and staged policy files before each kubectl invocation. It cannot
cancel an in-flight request.

Complete the foundation guide through **Select the applied cluster**. Keep
its Bash session, private run directory and direct API access. Skip the
foundation's manual StorageClass creation and subsequent Helm installation.
Use a separate protected Terraform backend and key for this platform root.

Use an approved EKS operator identity. The Kubernetes and Helm providers
connect to the foundation endpoint and CA and run `aws eks get-token`
directly. They require authorization for this credential path independently
of kubectl policy. Use a clean provider environment without ambient
`KUBE_*` overrides, proxies that alter the destination or competing credentials.
This example needs direct access to the endpoint. It does not use a local
tunnel. Keep secrets and the private run directory outside both repositories.

Install AWS CLI v2, Terraform 1.12.2, Python 3.10+, jq, Git and the tools
from the [OCE EKS guide](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/eks-openshell-setup.md).
Use a trusted PATH and the
[approved kuberc policy and stock Linux amd64 client](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/prerequisite-diagnosis.md#keep-the-credential-plugin-policy-in-force).
Set `POLICY_FILE` to the absolute policy-only JSON allowlist. Preserve any
credential restrictions. If a required read or provider is prohibited, stop.

Use a private deployment repository with a protected branch. Restrict Git,
Argo CD and Kubernetes writes and syncs to trusted platform operators. These
Applications can create cluster RBAC. Use one operator and no other Application
manager. Verify the cluster identity and inspect namespaces, default storage,
controllers and CRD ownership before writing. The chart pins assume the stock
foundation labels and `cluster.local`.

```bash
set -euo pipefail
set +x
umask 077
platform="$TF_TARGET_DIR/../aws-eks-platform"
export KUBERC="${POLICY_FILE:?}" KUBECONFIG="$KUBECONFIG_FILE"
k=(kubectl --kubeconfig "$KUBECONFIG" --context "$CONTEXT")
aws sts get-caller-identity
"${k[@]}" get namespace,storageclass,crd
cd "$platform"
terraform -chdir="$TF_TARGET_DIR" output -json oce_cluster > "$RUN_DIR/cluster.json"
terraform -chdir="$TF_TARGET_DIR" output -json oce_secrets > "$RUN_DIR/secrets-meta.json"
jq -n --slurpfile cluster "$RUN_DIR/cluster.json" --slurpfile secrets "$RUN_DIR/secrets-meta.json" \
  '{cluster:$cluster[0],secrets:$secrets[0]}' > foundation.auto.tfvars.json
cp -n examples/terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars`. Use the private HTTPS repository URL without
credentials and an approved OCE controller digest. Prepare the matching
OCE runtime digest separately. The default proxy is Envoy Gateway's
[distroless-v1.39.6 image](https://github.com/envoyproxy/gateway/blob/v1.9.4/api/v1alpha1/shared_types.go).
For a private mirror, supply the same index digest or its exact Linux AMD64
manifest digest as shown in the example. Ensure pull access on both pools and
Git HTTPS access for the repository server. The [Application templates](applications/)
come from [this OCE revision](https://github.com/openclaw/openclaw-enterprise/tree/d8a68b6edd22374a5f6abde7ab4d8265d7b577bf/deploy/examples/argocd)
under its [license](applications/LICENSE). Review their pins and permissions.
The supplied dependencies use upstream registries. If mirroring, review and
test the changed templates, image digests, registry access and controller
policies together before installation.

```bash
terraform init -lockfile=readonly
terraform validate
terraform plan -out=namespaces.tfplan
# Check the destination, storage and namespace creations. No controllers yet.
terraform apply namespaces.tfplan
```

## 2. Install the policies and controllers

From `$TF_TARGET_DIR`, follow the [system and platform policy guide](../aws-eks/docs/system-network-policies.md)
through strict enforcement. Include all reviewed Git destinations. If using
ESO, verify private regional STS and Secrets Manager connectivity. Check
service-to-Pod port translation, actual admission and allowed and denied
connections. The renderer needs a separately authorized command-local
kubectl preference exception. Preserve the approved policy for other reads.

Return to `$platform` and set `install_controllers = true` in `terraform.tfvars`.
Keep it true on later plans. Setting it back removes releases. Review the CRDs
and confirm no competing controllers own them.

```bash
cd "$platform"
terraform plan -out=controllers.tfplan
terraform apply controllers.tfplan
terraform output -json bootstrap > "$RUN_DIR/platform.json"
go_oce=("$platform/scripts/bootstrap-oce" --run-dir "$RUN_DIR" --policy "$POLICY_FILE")
```

Configure read-only access to your private deployment repository in Argo CD
using a separate credential owner. Keep credentials out of Terraform, Git and
Application values. Verify the Argo release, stock policies and Git access.
Enable no automatic sync or pruning.

## 3. Sync the dependencies

If using ESO, populate the five [secret records](../aws-eks/docs/managed-services.md#provision-secret-records)
outside Terraform. Protect `oce-system` and `external-secrets` against
untrusted Pod, ServiceAccount, token and store writes. The scoped controller
can read all five records. The operator creates a namespaced SecretStore.
Mappings use `CreatedOnce` and retain targets. Coordinate rotation separately.

Otherwise create only `openshell-kek` now through your protected workflow.
Its `key-encryption-key` field must contain the single-line standard base64
text of 32 random bytes, with padding and no newline. Retain it with the
Gateway database. Never regenerate it to resolve an interrupted sync.

```bash
"${go_oce[@]}" dependencies
```

The helper checks namespace identities, creates GatewayClass `eg`, and
waits for acceptance. It compares each Application before requesting a
full sync through the Kubernetes Application API. This uses Kubernetes
permissions on the verified cluster. No second Argo CLI destination is
involved. It checks Sandbox discovery, webhook CA and ready endpoints
before creating OpenShell, leaving chart preflight enabled.

Check the Gateway volume, certificates and conversion webhook. Complete
[OCE bootstrap and activation](docs/activate.md) in the same session.
On interruption, stop and use [recovery and removal](docs/recovery.md).

## Local checks

From this directory, use the pinned OCE checkout, Helm, jq and yq v4 for
the last check. CI downloads the four controller charts and renders the
actual planned values. Omit `--controllers` to check just the OCE chart
offline after provider initialization. No cluster is needed.

```bash
terraform fmt -check -recursive
terraform init -backend=false -input=false -lockfile=readonly
terraform validate
terraform test
python3 -B -m unittest discover -s tests -v
python3 -B tests/check_chart.py "$OCE_CHECKOUT" --controllers
```
