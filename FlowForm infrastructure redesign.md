I think we should treat this as an **infrastructure redesign**, with the post-migration cleanup becoming part of that redesign.

The fundamental change is that FlowForm now has one deployment architecture. We can remove a considerable amount of complexity simply by accepting that decision throughout the repository.

I've inspected the existing infrastructure layout, deployment workflows, Terraform, Packer and Hybrid configuration. I haven't modified anything.

# 1. Target architecture

I would establish the following as the intended architecture.

```text
                         Internet
                            │
           ┌────────────────┴────────────────┐
           │                                 │
       CloudFront                       Cloudflare
           │                              Tunnel
    ┌──────┴──────┐                          │
    │             │                          │
 Public Site    Studio                 Proxmox Cluster
    S3            S3                         │
                                  ┌──────────┴──────────┐
                                  │      Proxy VM       │
                                  │ Caddy / Cloudflared │
                                  │      Squid          │
                                  └──────────┬──────────┘
                                             │
                                  ┌──────────┴──────────┐
                                  │       App VM        │
                                  │    Backend API      │
                                  │    Cleanup jobs     │
                                  └──────────┬──────────┘
                                             │
                                  ┌──────────┴──────────┐
                                  │    Database VM      │
                                  │     PostgreSQL      │
                                  └─────────────────────┘

       Supporting services
       ├── AWS KMS
       ├── AWS Secrets Manager
       ├── AWS IAM / Roles Anywhere
       ├── AWS ECR
       ├── AWS SES
       ├── Auth0
       └── Grafana Cloud
```

The existing three-VM architecture is reasonable. I would retain it unless the subsequent review identifies a compelling reason to change it.

The major redesign should concern **how we define, provision, update and maintain that architecture**.

# 2. Separate the infrastructure into five concerns

This is probably the most important design decision.

| Concern | Responsibility | Frequency | Execution |
|---|---|---|---|
| Infrastructure | Networks, VMs, AWS resources, identities, DNS | Rare | Manual Terraform |
| Machine images | Operating system, Docker, system services, security baseline | Occasional | Manual Packer |
| Runtime configuration | Containers, networking, configuration, secrets | Occasional | Controlled deployment |
| Application releases | Backend and frontend versions | Frequent | GitHub Actions |
| Observability | Dashboards, alerts, metrics, logging | Occasional | Declarative configuration |

Currently, several of these responsibilities are intertwined.

A backend release should never require rebuilding a VM, applying Terraform, regenerating infrastructure or redeploying the proxy.

Likewise, changing an alert threshold should have no relationship with deploying the application.

# 3. Infrastructure as code — Terraform

**I agree with retiring CDK.**

There is considerably less justification for maintaining two infrastructure languages now that AWS is no longer the runtime platform.

The repository currently has:

- [AWS CDK](infra/deployment/aws/cdk/)
- [Hybrid Terraform](infra/deployment/hybrid/terraform/)
- [Rehearsal Terraform](infra/deployment/proxmox/terraform/)
- [Hybrid host setup scripts](infra/deployment/hybrid/scripts/)
- [DNS synchronization tooling](infra/deployment/dns/)
- [Grafana deployment tooling](infra/deployment/grafana/)

I would consolidate infrastructure ownership under Terraform, separated by operational responsibility.

## 3.1. Terraform boundaries

| Terraform area | Owns |
|---|---|
| `network/` | UniFi networks, VLANs, firewall policies and relevant network configuration |
| `proxmox/` | VMs, interfaces, resources, guest firewall configuration |
| `aws/` | KMS, IAM, Roles Anywhere, ECR, SES, secrets infrastructure |
| `edge/` | CloudFront, S3 hosting, certificates, DNS, Cloudflare Tunnel |
| `observability/` | Grafana resources, alerts, dashboards and notification policies |

These should have independent Terraform states where their operational boundaries warrant it.

For example, changing CloudFront configuration shouldn't produce a Terraform plan involving your home network or database VM.

### What I would avoid

- A single enormous Terraform root.
- Separate Terraform modules for every individual resource.
- Terraform managing application releases.
- Terraform executing large chains of shell scripts through provisioners.
- Multiple environment abstractions for environments we don't operate.

### Existing resources

We should import retained AWS resources into Terraform wherever practical.

We should establish a reviewed, no-change Terraform plan for those resources before relinquishing CloudFormation ownership. This is particularly important for KMS keys, secrets, certificates and other persistent resources.

We cannot simply delete the CDK stacks and recreate everything.

# 4. UniFi and physical network configuration

This is an area where I think there is substantial value in improving repository ownership.

There is already some useful documentation:

- [NETWORK.md](infra/deployment/hybrid/NETWORK.md)
- [unifi-policy.md](infra/deployment/hybrid/unifi-policy.md)
- [firewall.tf](infra/deployment/hybrid/terraform/firewall.tf)

However, the network is still partly dependent on manually maintained configuration.

## What should be declarative

| Resource | Proposed ownership |
|---|---|
| FlowForm VLANs | Terraform |
| Network subnets | Terraform |
| Firewall zones | Terraform where supported |
| Inter-zone firewall policies | Terraform where supported |
| DHCP reservations | Terraform where supported |
| Relevant switch port profiles | Terraform where supported |
| Proxmox VM firewall rules | Terraform |
| Proxmox network interfaces | Terraform or declarative host configuration |
| Physical port assignments | Repository documentation |
| Emergency management access | Manual recovery procedure |
| Gateway recovery and backups | Operational runbook |

There is a community-maintained [UniFi Terraform provider](https://registry.terraform.io/providers/ubiquiti-community/unifi/latest/docs/resources/firewall_policy) that supports modern zone-based firewall policies.

I would investigate its compatibility with your actual controller version before committing to it.

**I would be particularly conservative about network management.** A mistake here can disconnect the infrastructure from the workstation responsible for repairing it.

Initially, I would scope Terraform to FlowForm-owned network resources. Shared household and management infrastructure should remain outside that scope until deliberately included.

Where Terraform support is incomplete, retain a declarative policy document and a manual reconciliation procedure.

# 5. Machine images — Retain Packer, simplify considerably

The current machine-image system includes:

- AWS Packer sources.
- Proxmox Packer sources.
- Amazon Linux source preparation.
- Application and proxy image definitions.
- LocalStack fixture images.
- Database fixture images.
- Manifest handling and release integration.

A significant portion of this exists because of the previous deployment architecture.

## 5.1. Operating system

My initial recommendation would be **Debian 13 minimal cloud images**.

| Option | Assessment |
|---|---|
| Debian 13 minimal | **Preferred.** Small, conventional, suitable for Docker hosts |
| Ubuntu Server LTS minimal | Good alternative with broad operational familiarity |
| Fedora CoreOS | Interesting immutable-host model, but introduces additional operational conventions |
| Alpine Linux | Lightweight, but introduces compatibility considerations |
| Amazon Linux 2023 | Retire alongside the AWS runtime architecture |

Debian provides a packaged [QEMU guest agent](https://packages.debian.org/stable/qemu-guest-agent).

The current [Hybrid Terraform definition](infra/deployment/hybrid/terraform/main.tf#L60) explicitly omits the guest agent because of the existing Amazon Linux image.

We should install and enable the agent in the template and enable its integration in Proxmox.

That would improve guest information reporting, shutdown coordination and backup integration.

## 5.2. One common VM template

I would initially aim for one Packer-built template.

```text
Official Debian cloud image
            │
            ▼
         Packer
            │
            ├── Security baseline
            ├── Docker Engine / Compose
            ├── QEMU guest agent
            ├── Cloud-init
            ├── Time synchronisation
            ├── Logging prerequisites
            └── Host maintenance configuration
            │
            ▼
    FlowForm VM template
            │
       Terraform clones
      ┌─────┼─────┐
      ▼     ▼     ▼
    Proxy  App   Database
```

Role-specific configuration can be applied during provisioning.

We should investigate whether the isolated database VM needs a distinct template, particularly if it requires preloaded container images or has restricted network access.

I would avoid maintaining three separate OS builds without a demonstrated requirement.

## 5.3. Machine-image versioning

Keep a small record of:

- Upstream image version.
- Upstream checksum.
- Packer build version.
- Repository commit.
- Resulting Proxmox template ID.

That should be sufficient for most of our purposes.

We can retire AWS AMI distribution, cross-platform image handling and rehearsal fixture machinery.

# 6. Runtime configuration

This is another area I would substantially simplify.

Currently, Hybrid depends on configuration distributed between Terraform, shell scripts, AWS Parameter Store, Secrets Manager, machine images and Compose.

I would establish explicit ownership.

| Configuration | Owner |
|---|---|
| VM addresses and network interfaces | Terraform |
| Container definitions | Docker Compose |
| Non-sensitive application configuration | Version-controlled configuration |
| Sensitive application configuration | Secrets Manager or equivalent secret store |
| AWS access | Roles Anywhere and IAM |
| Application version | Release process |
| VM operating system | Packer |
| Service startup and scheduling | systemd |
| Application settings validation | Backend |

The intention should be that an operator can open the repository and understand exactly what runs on each host.

### Runtime example

```text
runtime/
├── proxy/
│   ├── compose.yaml
│   ├── Caddyfile
│   ├── squid.conf
│   └── alloy.config
├── app/
│   ├── compose.yaml
│   ├── backend.env
│   ├── alloy.config
│   └── systemd/
└── database/
    ├── compose.yaml
    ├── postgresql.conf
    ├── pg_hba.conf
    └── alloy.config
```

Sensitive values remain external.

I would also reassess whether Parameter Store is necessary for non-sensitive configuration once the repository becomes the authoritative definition.

There is little benefit in storing the same configuration in Terraform, AWS, shell scripts and environment templates simultaneously.

# 7. Application deployments and updates

This should become a completely independent concern.

I would distinguish three operations:

| Operation | What changes |
|---|---|
| Infrastructure deployment | Networks, VMs, identities and external resources |
| Runtime deployment | Compose configuration, proxy settings and host services |
| Application deployment | Backend container or frontend assets |

The third operation should be extremely routine.

## 7.1. Backend deployment

My proposed flow:

```text
GitHub push
     │
     ▼
GitHub-hosted CI
     ├── Lint
     ├── Tests
     ├── Contract verification
     └── Rust build and verification
     │
     ▼
Build backend container
     │
     ▼
Publish immutable image to ECR
     │
     ▼
Approved deployment
     │
     ▼
Local deployment runner
     ├── Pull specified image
     ├── Update backend container
     ├── Check readiness
     ├── Verify application
     └── Roll back on failure
```

I would retain ECR initially. It already exists and provides a useful boundary between building software and deploying it locally.

We can consider a local registry later if there is sufficient benefit.

## 7.2. Simplify digest handling

I would **retain immutable container digests**, but remove unnecessary machinery surrounding them.

A container release could be represented by something as simple as:

```yaml
backend:
  image: registry/flowform-backend
  digest: sha256:...
  revision: abc1234
```

The deployment process needs to know:

- What is currently running.
- What should be deployed.
- What was running previously.
- Whether the new release passed verification.

We should avoid maintaining several layers of release manifests and parameter promotion unless they provide a specific capability we require.

Infrastructure containers such as PostgreSQL, Caddy, Alloy and Squid should have separately pinned versions. They should change deliberately and independently of backend releases.

## 7.3. Local GitHub Actions runner

I think a local runner makes sense for **deployment**.

I would initially retain GitHub-hosted runners for ordinary CI.

| Job | Runner |
|---|---|
| Backend tests | GitHub-hosted |
| Frontend tests | GitHub-hosted |
| Security checks | GitHub-hosted |
| Rust builds | GitHub-hosted initially |
| Container publishing | GitHub-hosted |
| Frontend publishing | GitHub-hosted |
| Proxmox application deployment | Local runner |
| Internal post-deployment verification | Local runner |
| Terraform apply | Manual operator workstation |

The local runner should be a dedicated, isolated VM with narrowly scoped deployment permissions.

It should have:

- No general Proxmox administrative credentials.
- No UniFi administrative credentials.
- No unrestricted access to the database.
- No execution of arbitrary pull request code.
- Access only to approved deployment workflows and required targets.

GitHub explicitly documents the persistent compromise risks associated with self-hosted runners processing untrusted workflows. [GitHub Actions security guidance](https://docs.github.com/en/actions/reference/security/secure-use)

I would also consider whether the local runner can simply trigger a restricted deployment command on the application VM, keeping most privileged operations outside the runner itself.

# 8. Frontend hosting — Retire Amplify

I agree with this direction.

We already have relevant frontend infrastructure in:

- [frontend_stack.py](infra/deployment/aws/cdk/flowform_infra/stacks/frontend_stack.py)
- [frontend_cert_stack.py](infra/deployment/aws/cdk/flowform_infra/stacks/frontend_cert_stack.py)
- [deploy.yml](.github/workflows/deploy.yml)
- [amplify.yml](amplify.yml)

Interestingly, the existing `amplify.yml` already describes Amplify as temporary infrastructure serving the apex domain until a CloudFront cutover.

## Proposed hosting

| Domain | Hosting | Purpose |
|---|---|---|
| `flow-form.com.au` | CloudFront + S3 | Main public website |
| `www.flow-form.com.au` | Redirect to apex | Canonical domain |
| `studio.staging.flow-form.com.au` | CloudFront + S3 | Studio |
| `api.staging.flow-form.com.au` | Cloudflare Tunnel → Proxmox | Backend API |

I would retain staging for Studio initially, since you specifically mentioned removing staging from the main website.

The public website can link directly to staging Studio and use the staging API where required.

We should also review whether the respondent experience is appropriately exposed on the main website while its data services remain staging.

### Infrastructure requirements

Terraform should own:

- Private S3 buckets.
- CloudFront distributions.
- Origin Access Control.
- ACM certificates.
- DNS records.
- Security response headers.
- Cache behaviours.
- SPA fallback behaviour where required.
- Deployment IAM permissions.

AWS documents [CloudFront Origin Access Control for private S3 origins](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html).

GitHub Actions should own:

- Building frontend assets.
- Uploading versioned assets.
- Updating entry-point documents.
- Invalidating appropriate cached content.
- Performing deployment verification.

Once the apex cutover is verified, retire Amplify and remove its configuration.

# 9. Observability and alerting

This is an area I would elevate in priority.

We currently have:

- [Grafana deployment tooling](infra/deployment/grafana/)
- [Edge routing dashboard](infra/deployment/grafana/dashboards/edge-routing.json)
- [Application Alloy configuration](infra/containers/images/alloy/config/app.alloy)
- [Proxy Alloy configuration](infra/containers/images/alloy/config/proxy.alloy)

However, as you've pointed out, there is additional operational state inside Grafana and Proxmox that the repository doesn't represent.

## 9.1. Grafana

I would aim to bring most persistent Grafana configuration into version control.

| Resource | Management |
|---|---|
| Dashboard definitions | Version-controlled JSON |
| Dashboard folders | Terraform |
| Alert rules | Terraform |
| Contact points | Terraform with externally supplied secrets |
| Notification policies | Terraform |
| Alert templates | Version-controlled configuration |
| Recording rules | Declarative configuration |
| Data source configuration | Terraform where appropriate |
| Temporary silences | Operational action |
| Ad hoc queries | Leave in Grafana |

Grafana supports [exporting existing alerting resources for provisioning](https://grafana.com/docs/grafana/latest/alerting/set-up/provision-alerting-resources/export-alerting-resources/).

The first step should be to inventory and export existing resources, preserving their identifiers and behaviour before changing ownership.

## 9.2. Proxmox

We should also inventory:

- Backup schedules.
- Backup destinations and retention.
- Notification targets.
- Notification matchers.
- Host resource alerts.
- VM resource alerts.
- Storage monitoring.
- Firewall configuration.
- Scheduled maintenance.
- Certificate renewal.
- Guest-agent availability.
- Host and guest startup ordering.

Some of these may be manageable through Terraform. Others may be better represented as declarative configuration applied through a controlled runbook.

Everything operationally important should be discoverable from the repository, even where automation is impractical.

## 9.3. Monitoring ownership

I would define a monitoring responsibility matrix.

| Concern | Primary owner |
|---|---|
| Physical host failure | Proxmox / external monitoring |
| VM failure | Proxmox |
| Backup failure | Proxmox |
| Disk capacity | Proxmox / Grafana |
| Container failure | Grafana |
| API availability | External synthetic monitoring |
| Database readiness | Grafana |
| Application latency | Grafana |
| HTTP errors | Grafana |
| Tunnel availability | Cloudflare / external monitoring |
| TLS expiry | External monitoring |

One particularly important requirement is that an outage of the Proxmox host itself must be detectable externally. A monitoring component running exclusively inside the failed host cannot reliably report its own disappearance.

# 10. Infrastructure deployment procedure

I would replace most automated infrastructure deployment workflows with a controlled operator procedure.

We can retain lightweight automated checks without requiring infrastructure deployment credentials in CI.

## Proposed infrastructure workflow

```text
1. Modify infrastructure definitions
2. Review changes
3. Validate configuration
4. Generate Terraform plan
5. Review affected resources
6. Confirm backups and recovery access
7. Apply the reviewed plan manually
8. Verify infrastructure
9. Record deployment outcome
```

Potential Just commands:

```bash
just infra-check
just infra-plan network
just infra-plan proxmox
just infra-plan aws
just infra-plan edge

just infra-apply proxmox

just image-build
just runtime-deploy app
just infra-verify
```

These should be thin command entry points.

I would avoid building another large orchestration framework around Terraform and Packer.

## Infrastructure CI

Retain inexpensive checks such as:

- Terraform formatting.
- Terraform validation.
- Packer validation.
- Compose configuration validation.
- ShellCheck.
- Important configuration contract tests.

Retire obsolete CDK synthesis, cloud previews, rehearsal checks and AWS runtime publishing workflows once their remaining consumers have been migrated.

There should be no automatic infrastructure apply following a normal repository push.

# 11. Proposed repository structure

This is approximately where I would aim to end up.

```text
infra/
├── README.md
│
├── terraform/
│   ├── network/
│   ├── proxmox/
│   ├── aws/
│   ├── edge/
│   └── observability/
│
├── packer/
│   ├── base.pkr.hcl
│   ├── variables.pkr.hcl
│   └── provisioners/
│
├── images/
│   ├── backend/
│   ├── caddy/
│   ├── squid/
│   └── alloy/
│
├── runtime/
│   ├── proxy/
│   ├── app/
│   ├── database/
│   └── development/
│
├── database/
│   └── init/
│
├── observability/
│   ├── dashboards/
│   ├── alerts/
│   └── notifications/
│
├── releases/
│   ├── backend/
│   └── frontend/
│
├── auth0/
├── scripts/
└── tests/
```

Documentation would remain within the existing Docsys system.

```text
docs/project-knowledge/infrastructure/
├── architecture.md
├── network.md
├── resource-ownership.md
├── provisioning.md
├── machine-images.md
├── application-releases.md
├── secrets-and-identity.md
├── monitoring-and-alerting.md
├── backup-and-recovery.md
└── disaster-recovery.md
```

The exact folder structure can be refined later. I would first establish responsibilities and remove obsolete architectural assumptions.

# 12. What I would retire, retain and introduce

| Component | Decision |
|---|---|
| AWS-hosted backend runtime | Retire |
| AWS-hosted databases | Retire |
| Proxmox rehearsal | Retire |
| LocalStack rehearsal fixtures | Retire |
| AWS CDK | Replace with Terraform |
| AWS AMI builds | Retire |
| Amazon Linux VM template | Replace |
| Amplify | Replace with CloudFront |
| Complex release promotion machinery | Simplify |
| Packer | Retain |
| Terraform | Expand |
| Docker Compose | Retain |
| Proxmox | Retain |
| Cloudflare Tunnel | Retain |
| ECR | Retain initially |
| AWS KMS | Retain |
| AWS SES | Retain |
| Secrets Manager | Retain initially |
| Roles Anywhere | Retain initially |
| Parameter Store | Reassess |
| Grafana Cloud | Retain |
| Alloy | Retain and simplify |
| UniFi infrastructure as code | Introduce |
| QEMU guest agent | Introduce |
| Dedicated local deployment runner | Introduce |
| Declarative monitoring | Introduce |
| Controlled infrastructure runbooks | Introduce |

# 13. Suggested redesign sequence

I would replace the existing infrastructure cleanup sequence with the following programme.

| Phase | Work |
|---|---|
| **1** | Inventory everything currently deployed, including manually configured resources. |
| **2** | Define the target architecture, resource ownership and repository boundaries. |
| **3** | Establish Terraform state management, backups and the manual deployment procedure. |
| **4** | Capture existing UniFi, Proxmox and Grafana configuration. |
| **5** | Consolidate retained AWS resources into Terraform. |
| **6** | Replace Amplify and establish CloudFront frontend hosting. |
| **7** | Introduce the simplified Packer template and QEMU guest agent. |
| **8** | Consolidate runtime configuration, secrets and Hybrid provisioning. |
| **9** | Establish application release automation and Rust artifact verification. |
| **10** | Verify monitoring, alerting, backups and disaster recovery. |
| **11** | Retire CDK, AWS runtime infrastructure, rehearsal and superseded tooling. |
| **12** | Final simplification, documentation reconciliation and recovery testing. |

We should avoid deleting old infrastructure definitions prematurely. Some contain the only available record of configuration that Hybrid still depends on.

---

# My overall recommendation

I would establish three overarching principles for the redesign.

1. **Infrastructure is declarative and deliberately applied.**
2. **Application releases are automated and independently reversible.**
3. **Every operationally important resource has a documented owner and recovery procedure.**

The first piece of work should be a comprehensive inventory of what actually exists across Proxmox, UniFi, AWS, Cloudflare, Grafana, Auth0 and GitHub.

That inventory should include the items that have never been committed to the repository. Those are potentially the most important part of this entire exercise.

I would then write a dedicated infrastructure architecture and redesign plan that supersedes the infrastructure sections of the existing migration review, while leaving its completed and deferred backend and frontend decisions intact.

No files or infrastructure have been changed.
