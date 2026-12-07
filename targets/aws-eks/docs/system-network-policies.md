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

The EKS inventory command and policy renderer require the credential owner to
explicitly export `KUBECTL_KUBERC=false` in the operator shell. Set it only when
the owner permits credentialed reads without kubectl preferences.

From the AWS EKS target directory, use one of the following methods to collect the
API address inventory. Keep the same verified kubeconfig and context throughout.
Use the inventory command when the matching OCE checkout supports
`--inventory-eks`. Set `OCE_CHECKOUT` to that checkout's absolute path.

```bash
node "$OCE_CHECKOUT/scripts/diagnose-kubernetes-prerequisites.ts" \
  --inventory-eks "$EKS_CLUSTER_ARN" --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" \
  > "$RUN_DIR/eks-addresses.json"
```

For a release that predates this command, bind the older procedure to the
verified target in the same shell.

```bash
export KUBECONFIG="${KUBECONFIG_FILE:?Use the verified bootstrap kubeconfig}"
cluster=$(terraform output -json oce_cluster)
test "$(jq -er '.arn' <<<"$cluster")" = "$EKS_CLUSTER_ARN"
AWS_REGION=$(jq -er '.region' <<<"$cluster")
EKS_CLUSTER=$(jq -er '.name' <<<"$cluster")
export AWS_REGION EKS_CLUSTER
unset API_CIDRS
```

Run the [address collection commands](https://github.com/openclaw/openclaw-enterprise/blob/0ac6f863218c79c2c4143d552a0207a24d20f604/docs/guides/deploy/eks-openshell-setup.md#refresh-api-network-policies-after-the-node-groups-join)
with these variables to set `API_CIDRS`.
Then create the inventory for the renderer.

```bash
jq -n --arg context "$CONTEXT" --arg arn "$EKS_CLUSTER_ARN" --argjson api "$API_CIDRS" \
  '{context: $context, eks: {clusterArn: $arn}, apiCidrs: $api}' > "$RUN_DIR/eks-addresses.json"
```

The renderer verifies the inventory and kubeconfig against applied Terraform
state. It reads the live DNS Service address and uses the Terraform output for
the AWS endpoints and VPC resolver. If you used `--tunnel-port PORT` when
preparing the kubeconfig, pass that same argument to the renderer.

```bash
python3 examples/system-policies.py --inventory "$RUN_DIR/eks-addresses.json" \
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

Prepare any other controllers' DNS, API, webhook, and peer policies.

## Render platform controller policies

`examples/platform-policies.py` renders a deterministic Kubernetes `List` of
strict-mode `NetworkPolicy` objects for the six platform namespaces using the
same verified kubeconfig, `KUBECTL_KUBERC=false` opt-out, Terraform
`system_network` output, and `--inventory-eks` file (including both `apiCidrs`
and `eks.webhookCidrs`):

- **`cert-manager`**: DNS and Kubernetes API egress for `cert-manager`,
  `cert-manager-cainjector`, and `cert-manager-webhook`, plus `webhookCidrs`
  ingress to `cert-manager-webhook` on TCP `10250`.
- **`envoy-gateway-system`**: DNS and Kubernetes API egress for
  `envoy-gateway` (`app.kubernetes.io/name=gateway-helm`), topology-injector
  webhook ingress from `webhookCidrs` on TCP `9443`, and internal xDS (`18000`)
  plus rate-limit/metrics (`8081`, `19001`) traffic between `envoy-gateway` and
  Envoy data-plane Pods.
- **`external-secrets`**: DNS, Kubernetes API, and HTTPS (`443`) egress to
  `sts_endpoint_ipv4` (and `secretsmanager_endpoint_ipv4` when present, or
  `--secretsmanager-cidrs`) for `external-secrets`, DNS and API egress for
  `external-secrets-cert-controller`, and `webhookCidrs` ingress to
  `external-secrets-webhook` on TCP `10250`.
- **`argocd`**: DNS egress for Argo CD components, Kubernetes API egress for
  `argocd-application-controller`, `argocd-server`, and
  `argocd-applicationset-controller`, intra-namespace traffic to
  `argocd-repo-server` (`8081`) and `argocd-redis` (`6379`), and TCP `443`
  egress from `argocd-repo-server` to `--git-egress-cidrs` (or public-only
  `0.0.0.0/0` excluding RFC 1918, link-local, and CGNAT ranges by default).
- **`agent-sandbox-system`**: DNS and Kubernetes API egress for
  `agent-sandbox`, plus `webhookCidrs` ingress on TCP `9443`.
- **`oce-system`**: DNS, Kubernetes API, and intra-peer TCP `8080` traffic for
  `openshell-gateway` plus OCC API/worker TCP `8080` ingress and egress, DNS
  and API egress for `openshell-certgen`, and `oce-initialization-dns-vip` for
  the exact `kube-dns` Service ClusterIP `/32`.

```bash
python3 examples/platform-policies.py --inventory "$RUN_DIR/eks-addresses.json" \
  --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" \
  > "$RUN_DIR/platform-network-policies.json"
kube apply --dry-run=server -f "$RUN_DIR/platform-network-policies.json"
kube apply -f "$RUN_DIR/platform-network-policies.json"
```

Pass `--secretsmanager-cidrs` to override or supply Secrets Manager VPC
endpoint `/32` addresses explicitly, and pass `--git-egress-cidrs` to lock
`argocd-repo-server` HTTPS egress to explicit Git host CIDRs.

> **EKS VPC CNI Service-port vs Pod-port reminder:** AWS VPC CNI NetworkPolicy
> enforcement documents matching Service and container ports
> ([AWS VPC CNI network policy](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy.html)).
> Several prerequisite webhooks expose Service port `443` mapped to a different
> container port (`cert-manager-webhook` and `external-secrets-webhook` on
> `10250`; `agent-sandbox` and the `envoy-gateway` topology injector on
> `9443`). Inspect the deployed Pod labels (including HA Redis labels when
> enabled) and verify real API-server admission and conversion through every
> webhook after Pod replacement under strict mode rather than relying on Ready
> rollout status alone.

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
