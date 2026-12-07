# Use managed database and secret services on EKS

The [EKS target](../README.md) can provision PostgreSQL and AWS Secrets
Manager independently. Both are off by default.
Budget for database instances and backups, optional proxy capacity, KMS,
secret records and the Secrets Manager interface endpoint in both zones.
These options have local mock plan coverage. Check service availability and
verify the live data paths in your account.

**If you applied an earlier preview**, stop before reusing that state.
It may own KMS keys and aliases and enable the services by default. Back up
state and explicitly keep the services you use. Transfer existing keys and
aliases to durable ownership without deleting them. Supplying their ARNs alone
does not remove the old destruction plan. Preserve the earlier Installation
record, verify its replacement and review any proxy login change. Require a
fresh plan without unintended removals or replacements before proceeding.

Use AWS managed encryption keys or supply existing regional customer key
ARNs. Keep customer keys outside this cluster's lifecycle. Check their policies,
rotation and recovery access before applying. Protect Terraform state and
plans. Supply only metadata to Terraform. Keep secret values and database
setup in your private operator workflow.

## Enable the managed example

From `targets/aws-eks`, keep the normal foundation inputs. Copy and review
the [managed example](../examples/managed.tfvars.example) **only if you want
both paid services**. Terraform loads the new file on every plan.

```bash
cp -n examples/managed.tfvars.example managed.auto.tfvars
```

The optional proxy needs the limited application login first. Add the
[proxy example](../examples/proxy.tfvars.example) in the second plan below.
For a partial setup, enable just the services you need.

## Provision PostgreSQL

Set `enable_rds_postgres = true`. Check the exact engine, instance type,
storage and zones in your region before planning. For the example defaults,
set `AWS_REGION` to the foundation region, inspect this result and stop on an empty list or missing required capabilities.

```bash
aws rds describe-orderable-db-instance-options --region "$AWS_REGION" \
  --engine postgres --engine-version 18.6 --db-instance-class db.t4g.medium \
  --query 'OrderableDBInstanceOptions[?StorageType==`gp3`].[MultiAZCapable,AvailabilityZones[].Name]'
```

The default is a private Multi-AZ PostgreSQL 18.6 instance with 50 GiB of
encrypted gp3 storage, seven days of automatic backups and deletion protection.
It uses dedicated subnets with local routes. The security group accepts TCP
5432 from the cluster security group and, if enabled, the proxy group. This
admits a network source shared by workloads. Enforce Pod policies and separate
database roles. Check the [RDS security and release notes](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-versions.html)
and select an appropriate patched 18.x minor before deploying. The example
matches the prior OCE reference. Plan minor updates explicitly and watch AWS
maintenance notices.

After applying, read `terraform output -json oce_database`. Use
`master_secret_arn` only from an approved administration path with private
connectivity. RDS manages the administrator credential. Create separate
limited application and migration logins in `openclaw_enterprise` using the
[OCE PostgreSQL preparation procedure](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/eks-openshell-installation.md#prepare-database-access).
Never give either workload the master login. Use `direct_endpoint` for both
URLs, verify TLS with the regional RDS CA and allow the current private
destination addresses individually. Refresh those addresses after failover.

### Optional application proxy

First provision PostgreSQL and verify both roles directly. Check
[proxy engine and zone support](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-proxy.html).
Create a separate Secrets Manager JSON record with `username` and `password`
for the limited application login using SCRAM. Verify its contents privately.
Set `rds_proxy_application` to that exact ARN and its customer key ARN if used.
Copy `examples/proxy.tfvars.example` to `proxy.auto.tfvars` and replace its
example ARN before planning. Review the additional proxy cost and apply the
second plan. Rotate the login and record together.

The proxy accepts TLS from the cluster and reads only the named login record.
Use `proxy_endpoint` only after checking target health, application session
behavior and failover. Keep migrations direct. The proxy uses
[ACM certificates](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-proxy.howitworks.html).
If using both endpoints, trust both approved CA chains and verify each hostname.
Refresh network policies for both sets of addresses. Proxy IPs can change.

## Provision secret records

Set `enable_external_secrets = true`. Read `terraform output -json oce_secrets`
after applying. The target creates empty encrypted records, private regional
Secrets Manager access and an IAM role for the `external-secrets` service
account in the `external-secrets` namespace. Its read policy names the five
records exactly. Populate each outside Terraform as a JSON object using
these Kubernetes Secret keys.

| Record | Keys |
| --- | --- |
| `openshell-kek` | `key-encryption-key`, single-line standard base64 text for 32 random bytes |
| `occ-database` | `application-url`, `migration-url` |
| `occ-database-ca` | `ca.pem` |
| `occ-auth` | `secret` |
| `occ-private-gateway-key` | `occ` |

The foundation does not install External Secrets Operator. If using it,
restrict the controller to the trusted `oce-system` namespace and use a
namespaced SecretStore. Protect the controller service account, token minting,
Pod creation and all store and sync permissions. Anyone able to direct that
controller can potentially read all five records. Use regional STS. Verify
the private endpoint addresses and enforce the
[platform policies](system-network-policies.md#prepare-platform-controllers).
Give each Kubernetes Secret one writer. Keep bootstrap credentials and
versioned Installation files under separate operator control. Preserve the
OpenShell encryption key with its database. Avoid automatic rotation of
settings that require coordinated restart or data migration.

## Retain data before removal

Disabling a feature also plans deletion. Stop writers, remove consumers and
save restorable backups, matching keys and recovery credentials first.
Verify how long snapshots, secrets and customer keys must remain available.
RDS deletes its managed master secret with the instance. Plan how to establish
administrator access on restore. Secrets Manager schedules record deletion
and can reserve names during recovery.

For approved database removal, keep `enable_rds_postgres = true` while
setting `rds_deletion_protection = false`. Choose an unused
`rds_final_snapshot_identifier` if the default name is taken. Apply this change
**before** the removal plan. Keep final snapshots enabled unless the data owner
has approved disposal. Verify the snapshot and key access afterwards.
