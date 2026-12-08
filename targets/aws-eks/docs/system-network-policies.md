# Prepare the system add-ons for strict NetworkPolicy

Apply this reference's VPC CNI add-on in standard mode first. Prepare and test the
system policies while the cluster is dedicated to setup. In strict mode, a newly
started Pod starts with traffic denied until its policy is ready. This applies to
CoreDNS too. [AWS strict-mode setup](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy-configure.html)

This example targets the stock managed IPv4 CoreDNS and EBS CSI add-ons on Linux
nodes. CoreDNS needs the Kubernetes API and its upstream resolver. EBS CSI
needs the Kubernetes API and cluster DNS. The controller also needs regional
STS for its service account role and the EC2 API for EBS operations.
[CoreDNS configuration](https://kubernetes.io/docs/tasks/administer-cluster/dns-custom-nameservers/#coredns-configmap-options) ·
[EBS CSI controller and node requirements](https://github.com/kubernetes-sigs/aws-ebs-csi-driver/blob/v1.67.2/docs/install.md)

## Collect the destination addresses

Use the same private kubeconfig and context as the [cluster handoff](../README.md#2-select-the-applied-cluster).
Inspect the actual Pod templates and Corefile before applying the example.

```bash
kube() { kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" "$@"; }
kube -n kube-system get deployment coredns ebs-csi-controller -o yaml
kube -n kube-system get daemonset ebs-csi-node -o yaml
kube -n kube-system get configmap coredns -o jsonpath='{.data.Corefile}'
```

- Confirm the CoreDNS label `k8s-app=kube-dns`, and the CSI labels
  `app=ebs-csi-controller` and `app=ebs-csi-node`, on the Pod templates.
  Confirm all three use Pod networking. Check that `kube-dns` selects CoreDNS
  and exposes TCP and UDP port 53. The stock CSI driver can obtain node
  metadata from Kubernetes with the default IMDS hop limit. Verify CSI
  registration and a test volume before assuming it can operate with that path.
  [AWS CoreDNS selector](https://docs.aws.amazon.com/eks/latest/best-practices/network-security.html#network-policy) ·
  [CSI controller manifest](https://github.com/kubernetes-sigs/aws-ebs-csi-driver/blob/v1.67.2/deploy/kubernetes/base/controller.yaml) ·
  [CSI node manifest](https://github.com/kubernetes-sigs/aws-ebs-csi-driver/blob/v1.67.2/deploy/kubernetes/base/node.yaml)
- Confirm TCP 443 for both the API Service and its IPv4 backends. Check
  that the CoreDNS forwarding target is AmazonProvidedDNS. The policies
  include the VPC's primary IPv4 network address plus two and the
  link-local resolver at `169.254.169.253`.
  [AmazonProvidedDNS addresses](https://docs.aws.amazon.com/vpc/latest/userguide/AmazonDNS-concepts.html)
- Terraform creates an EC2 interface endpoint and a regional STS interface
  endpoint across both Availability Zones. It enables private DNS and allows
  HTTPS from the EKS cluster security group. Review both endpoints and their
  hourly and data processing charges in the plan. Verify that the CSI driver
  uses regional STS and that the regional EC2 and STS names resolve inside
  the VPC to the corresponding endpoint interfaces.
  [AWS service endpoints](https://docs.aws.amazon.com/eks/latest/userguide/private-clusters.html) ·
  [Regional STS for service accounts](https://docs.aws.amazon.com/eks/latest/userguide/configure-sts-endpoint.html)

## Render and review the policies

For current OCE releases, use the credential owner's
[approved plugin policy](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/prerequisite-diagnosis.md#keep-the-credential-plugin-policy-in-force).
Set `POLICY_FILE` to its absolute path and leave `KUBECTL_KUBERC` unset or
`true`. The Terraform policy renderer requires a separate, command-local
opt-out. Use that command only if the credential owner permits reads without
kubectl preferences. Otherwise render through your approved workflow.

From the AWS EKS target directory, use one of the following methods to collect the
API address inventory. Keep the same verified kubeconfig and context throughout.
Use the inventory command when the matching OCE checkout supports both
`--inventory-eks` and `--require-kuberc`. Otherwise use [manual discovery](#manual-discovery).
Set `OCE_CHECKOUT` to that checkout's absolute path.

```bash
KUBERC="${POLICY_FILE:?}" TMPDIR="$RUN_DIR" \
  node "$OCE_CHECKOUT/scripts/diagnose-kubernetes-prerequisites.ts" --require-kuberc \
  --inventory-eks "$EKS_CLUSTER_ARN" --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" \
  > "$RUN_DIR/eks-addresses.json"
```

After collecting the inventory, skip to [render the policies](#render-the-policies).

### Manual discovery

For a release missing either flag, bind the older procedure to the
verified target in the same shell.

```bash
export KUBECONFIG="${KUBECONFIG_FILE:?Use the verified bootstrap kubeconfig}"
cluster=$(terraform output -json oce_cluster)
test "$(jq -er '.arn' <<<"$cluster")" = "$EKS_CLUSTER_ARN"
AWS_REGION=$(jq -er '.region' <<<"$cluster")
EKS_CLUSTER=$(jq -er '.name' <<<"$cluster")
export AWS_REGION EKS_CLUSTER
unset API_CIDRS webhook_cidrs
```

Run the [address collection commands](https://github.com/openclaw/openclaw-enterprise/blob/0ac6f863218c79c2c4143d552a0207a24d20f604/docs/guides/deploy/eks-openshell-setup.md#refresh-api-network-policies-after-the-node-groups-join)
with these variables to set `API_CIDRS` and `webhook_cidrs`.
Then create the inventory for the renderer.

```bash
jq -n --arg context "$CONTEXT" --arg arn "$EKS_CLUSTER_ARN" --argjson api "$API_CIDRS" \
  --argjson webhooks "$webhook_cidrs" \
  '{context: $context, eks: {clusterArn: $arn, webhookCidrs: $webhooks}, apiCidrs: $api}' \
  > "$RUN_DIR/eks-addresses.json"
```

### Render the policies

The renderer verifies the inventory and kubeconfig against applied Terraform
state. It reads the live DNS Service address and uses the Terraform output for
the AWS endpoints and VPC resolver. If you used `--tunnel-port PORT` when
preparing the kubeconfig, pass that same argument to the renderer.

```bash
env -u KUBERC KUBECTL_KUBERC=false python3 examples/system-policies.py --inventory "$RUN_DIR/eks-addresses.json" \
  --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" \
  > "$RUN_DIR/system-network-policies.json"
```

Review the selectors and addresses. The example allows Pods to query CoreDNS on
port 53. Clients also need their own DNS egress rule where isolated. The policies
add API and DNS paths for their selected add-ons, plus HTTPS to the verified
EC2 and STS interface addresses for the CSI controller. Inspect existing
policies because allowed connections combine across matching policies.
[NetworkPolicy isolation and selectors](https://kubernetes.io/docs/concepts/services-networking/network-policies/#the-two-sorts-of-pod-isolation)

```bash
kube apply --dry-run=server -f "$RUN_DIR/system-network-policies.json"
kube apply -f "$RUN_DIR/system-network-policies.json"
```

## Prepare platform controllers

For the Helm layout below, create the dedicated namespaces first. Install
these policies **before** switching to strict mode or starting the controllers.
Other layouts need their own selectors, ports and startup rules. In particular,
the standalone Argo CD install has different labels and a Redis init container.

| Namespace | Release and scope |
| --- | --- |
| `cert-manager` | `cert-manager` v1.21.3, including its startup check. Assumes internal certificates. Add issuer-specific access for external issuers. |
| `envoy-gateway-system` | `envoy-gateway` v1.9.4 and its certificate Job. Allows xDS from OCE proxies. The OCE chart owns proxy policies. |
| `argocd` | `argo-cd` chart 10.20.4, single Redis, local cluster, no Dex or notifications. Use port forwarding for operator access. |
| `external-secrets` | Optional `external-secrets` 2.15.0. Only the controller needs regional STS and Secrets Manager over HTTPS. |
| `agent-sandbox-system` | `agent-sandbox` 0.5.2 and its conversion webhook. |
| `oce-system` | `openshell-gateway` 0.1.11 and its certificate Job, plus DNS Service access for the `oce` initialization Job. |

Use a fresh inventory with both `apiCidrs` and `eks.webhookCidrs`.
Set `GIT_CIDRS` to the approved IPv4 destinations for every HTTPS repository,
including redirects and mirrors. Use a comma-separated list. Only the Argo
repository server receives this grant. IP rules cannot distinguish sites on
a shared address. Refresh the list when hosting addresses change.

The renderer omits External Secrets when the Terraform output has no Secrets
Manager endpoint addresses. Supply `--secretsmanager-cidrs` to use reviewed
private endpoint addresses instead. Check private DNS and regional STS.
Pass the original `--tunnel-port` when using a tunnel. As above, run the renderer
only if the credential owner permits this command-local preference opt-out.

```bash
env -u KUBERC KUBECTL_KUBERC=false python3 examples/platform-policies.py \
  --inventory "$RUN_DIR/eks-addresses.json" \
  --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" \
  --git-egress-cidrs "${GIT_CIDRS:?}" > "$RUN_DIR/platform-network-policies.json"
kube apply --dry-run=server -f "$RUN_DIR/platform-network-policies.json"
# Review the policies, then apply them.
kube apply -f "$RUN_DIR/platform-network-policies.json"
```

Review all matching policies together. Disable the Argo chart's generated
NetworkPolicies (`global.networkPolicy.create=false`) for this restricted
layout. Its default server policy admits all ingress. The OCE chart allows
outbound traffic from API and worker Pods, including management traffic to
OpenShell. The example permits that ingress on TCP 8080. Keep the OCE
procedure for per-tenant supervisor and per-Agent Gateway grants. Match the
backing namespace and its current identity. OpenShell 0.1.11 supervisor Pods
carry `openshell.ai/boundary-role=supervisor`. Adding workload-only Agent
labels to that selector can exclude every supervisor. Check actual policy
endpoints and withdraw stale grants after ownership changes.

If this renderer owns `oce-initialization-dns-vip`, skip its separate creation
in the OCE procedure. Verify its selector and DNS address before bootstrap.

[AWS documents limits on VPC CNI enforcement](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy.html),
including workload types and matching Service and container ports and names.
For example, the Sandbox webhook maps 443 to 9443 and the two certificate
and secret webhooks map 443 to 10250. Inspect actual endpoints, replacement
Pods, Jobs and StatefulSets. Verify webhook admission, certificate issuance,
Git sync, xDS, storage and both allowed and denied connections before sending
credentials. The rendered policies alone cannot establish enforcement.

When a component or endpoint disappears, review and remove obsolete policies
you own. Applying a shorter list leaves omitted objects in place.

## Enable strict mode

In `terraform.tfvars`, change the existing assignment to
`strict_network_policy = true` and keep it set for future plans. From the AWS EKS
target directory, review and apply the saved transition plan.

```bash
terraform plan -out=strict.tfplan
terraform apply strict.tfplan
kube -n kube-system rollout status daemonset/aws-node --timeout=5m
kube -n kube-system rollout status deployment/coredns --timeout=5m
kube -n kube-system rollout status deployment/ebs-csi-controller --timeout=5m
kube -n kube-system rollout status daemonset/ebs-csi-node --timeout=5m
```

Exercise an allowed and denied path from an owned Job. Check cluster and external
DNS, and provision and mount a disposable claim using `encrypted-gp3` to exercise
the CSI controller and node paths. Check real admission through each prerequisite
webhook. Observe these outcomes after Pod replacement under strict mode because
a Ready rollout alone cannot verify DNS, storage, admission or enforcement.
Refresh the input addresses after endpoint changes and before upgrades. Use
the original kubeconfig and Terraform state to review and correct a failed
transition before installing OCE.
