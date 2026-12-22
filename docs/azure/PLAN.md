# Azure deployment plan

This is a plan only. Nothing described here exists in Azure yet, and nothing gets created until the plan and its cost are approved. The decision record is [ADR 0015](../adr/0015-azure-deployment-and-data-factory.md).

Prices and free-tier terms were checked on 2026-12-22. Figures are GBP for UK South, excluding VAT, from Microsoft's public Retail Prices API (`https://prices.azure.com/api/retail/prices`, filtered by `currencyCode=GBP` and `armRegionName=uksouth`). Microsoft's pricing pages are linked for each service, but when I fetched them they showed placeholders instead of figures, so the API is where the numbers come from. Microsoft converts these GBP prices from USD, and the currency on a bill depends on the billing account.

## What runs where

```mermaid
flowchart LR
    CKAN["PHS CKAN API"] -->|weekly| Job["Container Apps job\nmigrate, ingest-all, dbt build"]
    Job -->|loader, transformer| PG[("Azure Database for PostgreSQL\nFlexible Server B1MS")]
    Job -->|landed files| Blob["Blob Storage\nlanding container"]
    KV["Key Vault"] -.->|secrets, through a managed identity| Job
    GHCR["GitHub Container Registry\npublic image"] -.->|image| Job
    CKAN -->|weekly, A&E sites CSV| ADF["Data Factory\none copy pipeline"]
    ADF -->|managed identity| SQL[("Azure SQL Database\nfree tier")]
```

The job runs the same three steps as `make run`. Dagster and Metabase stay local.

## Decisions taken

- Use the Azure free account, if the account owner is eligible as a new Azure customer (section 7, step 1). Without it, the steady-state cost applies from the first month.
- Keep the default public endpoints restricted to Azure services. The private network option (+£17.09 a month) isn't taken. The trade-off is in section 5.
- Don't stop Postgres between runs while the free account's 12 months apply. It costs nothing then, and stopping it properly needs extra automation, because Azure restarts a stopped server after 7 days. It's reconsidered only if Postgres starts being paid for.
- Budget of £10 a month, with alerts at 10% (£1), 50% (£5) and 100% of actual spend, and 100% of forecast spend (section 4).
- Before the free year ends, the deployment is either torn down or moved to Azure SQL Database only (section 8).

## 1. Services and why each one

| Service | Choice | Why |
|---|---|---|
| Database (system of record) | Azure Database for PostgreSQL Flexible Server, Burstable B1MS (1 vCore, 2 GiB), 32 GB storage, 7-day backups, no high availability | The loader, its upsert, the advisory lock and the watermark are written for Postgres and proven against it, so the hosted pipeline runs the code CI tests. The local database is 36 MB, so the smallest tier is plenty. |
| Database for Data Factory | Azure SQL Database free tier (General Purpose serverless, 2 vCores max), set to pause when the monthly allowance runs out | Free for the lifetime of the subscription under its allowance, and it's the database NHS boards run. |
| Weekly run | Container Apps job, cron trigger, 1 vCPU and 2 GiB, Consumption plan, in a workload profiles environment without a custom network | A weekly run of a few minutes stays far inside the free grant. A job has no ingress, so nothing listens for requests. |
| Image | GitHub Container Registry, public package, pinned by digest | The code is public already and the image holds no secrets. Avoids Azure Container Registry's daily charge. |
| Secrets | Key Vault (Standard), RBAC authorisation, soft delete with 7-day retention, purge protection off | Passwords never sit in Terraform variables, the repo or the job definition. Purge protection stays off so a tear-down can remove the vault completely. |
| Landing zone | Blob Storage (StorageV2, Hot, LRS), one private container, shared-key access disabled | Keeps every downloaded file, as the local landing zone does, so any load can be replayed. |
| Logs | Log Analytics workspace, 30-day retention | Where the job's output goes, so a failed run can be read after it ends. |
| Pipeline | Azure Data Factory, one pipeline with one copy activity, weekly schedule trigger | Copies the A&E sites lookup from opendata.nhs.scot into `raw.ae_sites` in Azure SQL Database. It reads CKAN's datastore dump (`/datastore/dump/1a4e3f48-3d9b-4769-80e9-3ef6d27852fe?format=csv`), whose address stays the same when PHS republishes, unlike the resource's download link, which has a date in the file name. It's the smallest of the four sources (about 20 KB), so the pipeline shows the pattern without moving much data. |

Comparing the two managed databases directly, since the dbt project already runs on both:

| | Azure SQL Database free tier | PostgreSQL Flexible Server B1MS |
|---|---|---|
| Monthly allowance | 100,000 vCore seconds, 32 GB data, 32 GB backup, per database, for the life of the subscription | 750 hours, 32 GB storage, 32 GB backup, for 12 months, new customers on the free account only |
| After the allowance | Pauses until next month, or bills at serverless rates if set to | £0.0145 an hour compute plus £0.1014 per GB-month storage |
| Runs the loader today | No. Needs `MERGE` in place of `ON CONFLICT` and `sp_getapplock` in place of advisory locks, then re-proving | Yes, unchanged |
| Runs dbt today | Yes (ADR 0013) | Yes |
| Behaviour when idle | Pauses after 15 minutes without connections (fixed) | Runs all the time unless stopped |

So Postgres carries the pipeline, and Azure SQL Database carries the Data Factory pipeline, where its free tier fits. Porting the loader to make Azure SQL Database the only database is a later option that would take the monthly cost close to zero (ADR 0015).

## 2. Free-tier limits and prices, as checked

All checked on 2026-12-22.

| Item | Limit or price | Source |
|---|---|---|
| Azure free account | USD 200 credit for 30 days. New customers only, one per customer. A phone number, a credit or debit card and a Microsoft or GitHub account are needed. Moving to pay-as-you-go is required after 30 days to keep the 12-month services: "If you don't, your account and services will be disabled." After 12 months, services still in use "will continue to run" and are billed at pay-as-you-go rates | [Azure free account](https://azure.microsoft.com/en-gb/pricing/purchase-options/azure-account) |
| PostgreSQL on the free account | 750 hours of B1MS, 32 GB storage, 32 GB backup storage a month, for 12 months | [Azure free account](https://azure.microsoft.com/en-gb/pricing/purchase-options/azure-account) |
| PostgreSQL B1MS compute | £0.0145 an hour | Retail Prices API; [pricing page](https://azure.microsoft.com/en-gb/pricing/details/postgresql/flexible-server/) |
| PostgreSQL storage | £0.1014 per GB-month | Retail Prices API |
| PostgreSQL backup storage | Free up to 100% of provisioned storage, then £0.0763 per GB-month | [Backup and restore](https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/concepts-backup-restore) (updated 2026-11-17); Retail Prices API |
| PostgreSQL stopped | Storage still billed. Restarts by itself after 7 days | [Stop a server](https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/how-to-stop-server) (updated 2026-09-16) |
| Azure SQL Database free tier | 100,000 vCore seconds, 32 GB data, 32 GB backup per database per month, up to 10 databases per subscription. Auto-pauses after 15 minutes idle. Most subscription types are eligible, not Azure for Students Starter | [Free tier](https://learn.microsoft.com/en-us/azure/azure-sql/database/free-offer) (updated 2026-11-18) |
| Azure SQL serverless beyond free | £0.4973 per vCore-hour, £0.1008 per GB-month storage | Retail Prices API; [pricing page](https://azure.microsoft.com/en-gb/pricing/details/azure-sql-database/single/) |
| Container Apps free grant | 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests per subscription per month. Jobs bill at the active rate and pay no request charges | [Billing](https://learn.microsoft.com/en-us/azure/container-apps/billing) (updated 2026-03-25) |
| Container Apps beyond the grant | Not available: the Retail Prices API lists only the free tier for these meters, and the pricing page showed placeholders | [Pricing page](https://azure.microsoft.com/en-gb/pricing/details/container-apps/) |
| Container Apps in a custom network | Adds one standard static public IP (£0.0038 an hour) and one standard load balancer (£0.0191 an hour) | [Custom virtual networks](https://learn.microsoft.com/en-us/azure/container-apps/custom-virtual-networks) (updated 2026-05-19); Retail Prices API |
| Key Vault | £0.0229 per 10,000 operations | Retail Prices API; [pricing page](https://azure.microsoft.com/en-gb/pricing/details/key-vault/) |
| Blob Storage, Hot LRS | £0.0146 per GB-month, £0.045 per 10,000 writes, £0.0036 per 10,000 reads | Retail Prices API; [pricing page](https://azure.microsoft.com/en-gb/pricing/details/storage/blobs/) |
| Log Analytics | First 5 GB ingested a month at £0, then £2.196 per GB. Retention £0.0991 per GB-month | Retail Prices API; [pricing page](https://azure.microsoft.com/en-gb/pricing/details/monitor/) |
| Data Factory | First 5 low-frequency activities a month free (low frequency means at most once a day). Then £0.7625 per 1,000 activity runs. Copy £0.1906 per DIU-hour, charged by the minute, rounded up. Inactive pipelines (no trigger, no runs in a month) £0.61 a month | [Pricing page](https://azure.microsoft.com/en-gb/pricing/details/data-factory/data-pipeline/); Retail Prices API |
| Private DNS zone | £0.3813 per zone per month | Retail Prices API; [pricing page](https://azure.microsoft.com/en-gb/pricing/details/dns/) |
| Azure Container Registry Basic | £0.127 a day | Retail Prices API |
| Cost Management budgets | Alerts only: "Resources aren't affected, and your consumption isn't stopped." Cost data arrives within 8 to 24 hours and budgets are evaluated every 24 hours. A new subscription can take up to 48 hours before budgets are available. The page lists no charge for budgets, so I've counted them as free, which is an inference | [Budgets tutorial](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets) (updated 2026-11-18) |

## 3. Estimated monthly cost

Assumptions:

- A month is 730 hours. The job runs weekly, so 4 or 5 times a month; I use 5.
- Each job run takes at most 30 minutes on 1 vCPU and 2 GiB. Unchanged sources skip in seconds, so this is generous. 5 runs use 9,000 vCPU-seconds and 18,000 GiB-seconds, 5% of the free grant. The grant is per subscription, so this assumes nothing else in the subscription uses it.
- The data copy in Data Factory runs on up to 4 DIUs for under a minute, billed as one minute, so 5 runs cost 5 × 4 / 60 × £0.1906. The DIU setting is fixed at 4 in the pipeline, so this assumption holds.
- The pipeline is one copy activity, so 4 or 5 activity runs a month, inside the 5 free.
- Each Azure SQL Database run wakes the database for a minute or two, then 15 idle minutes before it pauses. At 2 vCores that's at most about 2,000 vCore seconds a run, 10,000 a month, 10% of the allowance. It pauses rather than bills if the allowance ever runs out.
- The landing zone and Terraform state stay under 2 GB in the first year, with fewer than 10,000 operations a month.
- Logs stay well under 5 GB a month.
- Key Vault is read a few thousand times a month at most, including the 30-minute refresh of secret references.

| Service | Steady state | While the free account's 12 months apply |
|---|---|---|
| PostgreSQL B1MS compute (730 h × £0.0145) | £10.59 | £0 |
| PostgreSQL storage (32 GB × £0.1014) | £3.24 | £0 |
| PostgreSQL backups (36 MB of data, within 32 GB free) | £0 | £0 |
| Azure SQL Database free tier | £0 | £0 |
| Container Apps job (5% of the free grant) | £0 | £0 |
| Log Analytics (within 5 GB) | £0 | £0 |
| Key Vault | under £0.01 | under £0.01 |
| Blob Storage (landing zone and Terraform state) | about £0.08 | about £0.08 |
| Data Factory (copy time; activities free) | about £0.06 | about £0.06 |
| Budget alert, managed identities (no charge listed) | £0 | £0 |
| Image on GitHub Container Registry | £0 | £0 |
| **Total** | **about £13.98** | **about £0.15** |

Options, each on top of the steady state:

| Option | Monthly change |
|---|---|
| Stop Postgres between runs (about 12 hours running a month) | −£10.42, so about £3.56 in total |
| Private network: job in a custom network, Postgres on private access (load balancer £13.94, public IP £2.77, private DNS zone £0.38) | +£17.09, so about £31.07 in total |
| Azure Container Registry Basic instead of GitHub Container Registry | +£3.86 |
| Azure SQL Database as the only database, after porting the loader | about −£13.83, so close to £0 |

The estimate leaves out outbound data transfer, which is small for a pipeline that downloads from PHS and writes inside one region, and the first-month cost of a mistake, which the budget alert is there for.

## 4. Terraform

Layout:

```
infra/azure/
  bootstrap/            # run once, local state: the resource group and storage account for remote state
  envs/prod/
    main.tf             # calls the modules
    backend.tf          # azurerm backend, use_azuread_auth = true
    variables.tf
    terraform.tfvars.example
  modules/
    core/               # resource group, tags, Log Analytics workspace, budget
    keyvault/           # vault, generated passwords as secrets, role assignments
    storage/            # landing storage account and container
    postgres/           # flexible server, firewall rule, database
    container_job/      # environment, user-assigned identity, the job and its schedule
    sql_free/           # logical server (Entra-only), free-tier database through azapi
    data_factory/       # factory, linked services, dataset, pipeline, trigger
```

Providers are `azurerm`, `azapi` (Microsoft's own example sets the free-tier properties through it), and `random` for passwords, all pinned to exact versions.

**State** lives in a separate resource group and storage account created by `bootstrap/`, in a private container with versioning on. Shared-key access is off, and Terraform reaches it with Entra authentication. State holds the generated passwords, which is why it gets this treatment. `.gitignore` gains `*.tfstate*`, `.terraform/` and `*.tfvars` (but not `terraform.tfvars.example`).

**Variables**: `subscription_id`, `location` (default `uksouth`), `name_prefix`, `image` (the GitHub Container Registry reference, pinned by digest), `job_cron` (default `0 6 * * 3`, Wednesdays 06:00 UTC), `budget_amount_gbp`, `budget_contact_emails`, `deployer_ip` (for the Key Vault firewall while applying) and `sql_entra_admin_object_id`. Email addresses and IDs go in an untracked `terraform.tfvars`. Nothing secret is a variable: passwords come from `random_password`.

**Budget alert**: a Cost Management budget on the resource group at £10 a month (`budget_amount_gbp = 10`), with email alerts when actual spend reaches 10% (£1), 50% (£5) and 100% (£10), and when forecast spend reaches 100%. While the free account's 12 months apply, expected spend is about £0.15, so any alert at all, starting with the £1 one, means something unexpected is running. After the free year, the steady state of about £13.98 would trip every alert, which is intended: by then the deployment should already be torn down or moved (section 8). A budget alerts but doesn't stop spending, and it can lag usage by a day or more, since cost data arrives within 8 to 24 hours and budgets are evaluated every 24 hours. Azure SQL Database also gets a free metric alert when its free allowance falls below 10,000 vCore seconds, as Microsoft's free-tier page suggests.

**Secrets, from Key Vault to the job:**

1. Terraform generates the Postgres admin, `loader`, `transformer` and `reporter` passwords with `random_password`, and writes them to Key Vault.
2. The job runs as a user-assigned managed identity, which has the Key Vault Secrets User role on that vault and nothing else.
3. The job's secrets are Key Vault references (`keyVaultUrl` plus the identity), not values. Container Apps fetches them and refreshes them within 30 minutes of a change.
4. The container gets them as the environment variables the code already reads: `POSTGRES_PASSWORD`, `LOADER_PASSWORD`, `TRANSFORMER_PASSWORD` and `REPORTER_PASSWORD`.

Microsoft's secrets page warns that anyone who can start a job can override its container and read its secrets, so start rights on the job are kept to the account owner.

## 5. Network and access

**Database roles.** The same three roles as locally, created by a one-off run of the job as the server's admin:

| Role | Can do | Used by |
|---|---|---|
| `loader` | Write `raw` and `audit` | The job's migrate and ingest steps |
| `transformer` | Read `raw`, write `staging` and `marts` | The job's dbt step |
| `reporter` | Read `marts` only | Nothing in Azure yet. Created so the grants match local and CI, ready for Power BI or another reader later |

The Postgres admin login is used only for that one-off setup. On Azure SQL Database, authentication is Microsoft Entra only, with no SQL logins: Data Factory's managed identity is a database user with write access to `raw` and nothing else, and the account owner is the Entra admin.

**What's reachable, and from where:**

| Resource | Reachable from | Why |
|---|---|---|
| Container Apps job | Nowhere. Jobs have no ingress | It only makes outbound calls |
| PostgreSQL | Azure services only (the "allow Azure services" firewall rule), TLS required | The job's outbound IP can change without a custom network, so a narrower rule isn't possible on the default network |
| Azure SQL Database | Azure services only, Entra-only sign-in | Data Factory's Azure integration runtime connects over the public endpoint |
| Key Vault | The deployer's IP while applying, and the job through its identity | Terraform writes secrets through the data plane. Whether Key Vault's firewall can be closed further while Container Apps still resolves references isn't documented, so it gets tested at deploy time before anything is loosened |
| Storage (landing, state) | Entra identities with a role on the account; no shared keys | The job uploads through its identity, Terraform through the deployer's |
| Data Factory | No inbound endpoint | Runs on Microsoft's integration runtime |

The trade-off, stated plainly: "allow Azure services" means any address inside Azure, in any tenant, can reach the database ports. Getting in still needs a strong random password over TLS on Postgres, or an Entra token from this tenant on Azure SQL Database. Closing the ports completely needs the private network option, at about £17 a month extra (section 3), which isn't taken for now. If it's chosen later, the job's environment goes in a custom network with a `/27` subnet delegated to `Microsoft.App/environments`, Postgres moves to private access in its own subnet with a private DNS zone, and its public endpoint goes away.

## 6. Tear-down

Every resource carries the tag `project=scotland-ae-data-platform`, so whatever's left can be found by tag.

1. Disable the Data Factory trigger and the job's schedule, so nothing starts during the tear-down.
2. From `infra/azure/envs/prod`, run `terraform plan -destroy` and read it, then `terraform destroy`.
3. Purge the soft-deleted Key Vault: `az keyvault list-deleted`, then `az keyvault purge --name <vault>`. Purge protection is off for this reason.
4. Delete the Container Apps environment's infrastructure resource group if one remains (named with an `ME_` prefix, only created in a custom network).
5. Check nothing tagged remains: `az resource list --tag project=scotland-ae-data-platform -o table` should print nothing. Also check `az group list -o table` for the project's resource groups.
6. Check for things that outlive their resources: `az keyvault list-deleted` should be empty, and the Log Analytics workspace and any deleted Postgres server (Microsoft documents that deleted servers can be restored) shouldn't appear as billable in Cost Management.
7. Last, destroy the bootstrap: `terraform destroy` in `infra/azure/bootstrap`, which removes the state storage account.
8. Confirm in Cost Management, a day or two later, that daily cost for the subscription has dropped to £0. Charges can appear up to a day or two after the usage, so a clean resource list on the day isn't proof on its own.
9. Optionally delete the budget, or leave it as a guard for the subscription.

## 7. Manual steps for the account owner

These can't be done from the repository, and none of them happen until the plan is approved:

1. Confirm eligibility for the free account before anything else. Microsoft offers it to new Azure customers only, one per customer, and the page doesn't say how earlier accounts, subscriptions or trials count. A personal account that already used Azure probably doesn't qualify; work done in someone else's subscription shouldn't affect it. If the account isn't eligible, the steady-state cost of about £13.98 a month applies from the first month, and the plan goes back for a decision before anything is built.
2. Create the Azure account. The free account needs a phone number, a credit or non-prepaid debit card, and a Microsoft or GitHub account. Move to pay-as-you-go before the 30 days end: otherwise the account and its services are disabled, and the 12 months of free Postgres go with them. After the move, the card is billed for anything above the free amounts.
3. Pick or create the subscription, and enable multi-factor authentication on the account. A new subscription can take up to 48 hours before budgets can be created, so this goes first.
4. Install the Azure CLI and Terraform, and sign in with `az login`.
5. Register the resource providers once: `Microsoft.App`, `Microsoft.DBforPostgreSQL`, `Microsoft.Sql`, `Microsoft.DataFactory`, `Microsoft.KeyVault`, `Microsoft.OperationalInsights`, `Microsoft.Storage` and `Microsoft.ManagedIdentity`.
6. Make the GitHub Container Registry package public after the first image is pushed (a setting on the package).
7. Fill in `terraform.tfvars` with the subscription ID, budget email and their own Entra object ID, and read each `terraform plan` before applying it.
8. Confirm the budget alert email arrives, and keep an eye on Cost Management for the first week.
9. Put the date the free year ends in a calendar, with a reminder at month 11 (section 8).

## 8. End of the free year

The free account's 12 months of Postgres end on a fixed date, 12 months after sign-up. Microsoft's page says services still in use after that "will continue to run" at pay-as-you-go rates, and doesn't say it sends a notice. On that date the estimate goes from about £0.15 to about £13.98 a month (section 3), with nothing in the deployment changing. The Azure SQL Database free tier, Container Apps grant, Log Analytics allowance and Data Factory's free activities aren't part of the 12-month offer, so they carry on as before.

By month 11, one of two things happens:

1. Tear the deployment down using section 6, and confirm in Cost Management that daily cost has dropped to £0 before the date.
2. Move to Azure SQL Database only, which runs inside its lifetime free allowance. That needs the loader ported first: `MERGE` in place of `ON CONFLICT`, and `sp_getapplock` in place of Postgres advisory locks, with the change check and audit writes re-proven against SQL Server. The port gets its own ADR and PR. Postgres is removed only once the hosted job has run on Azure SQL Database and its results match.

Doing nothing isn't an option the plan relies on: the £10 budget's alerts would fire within days, but the bill would already be running.

## Build order after approval

1. `bootstrap/` and the `core` module: resource group, Log Analytics, budget. Check the budget alert email arrives.
2. Code changes, each with tests: upload landed files to Blob Storage; create the roles on a managed server, where the admin isn't a superuser; publish the image to GitHub Container Registry from CI.
3. Key Vault, storage, Postgres and the job. Run it twice and check `audit.pipeline_runs` shows `succeeded`, then `skipped`, as locally.
4. Azure SQL Database and the Data Factory pipeline. Check the row count against the source.
5. README, BUILD_SPEC and a learning log entry with what it cost in practice, compared with this estimate.
