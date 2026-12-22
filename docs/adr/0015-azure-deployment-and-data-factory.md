# 0015: Azure deployment and one Data Factory pipeline

## Status

Proposed. Nothing is created in Azure until this plan and its cost are approved. The full plan, with every price and its source, is in [docs/azure/PLAN.md](../azure/PLAN.md).

## Context

Version 1 runs on a laptop and in CI, and has no record of running anywhere hosted. NHS Scotland boards mostly run Microsoft's stack, and Azure Data Factory is the orchestration tool their adverts name most often. Version 2.4 adds a hosted deployment on Azure and one Data Factory pipeline, without changing what's already proven.

Checked on 2026-12-22, before deciding:

- Prices for UK South in GBP from Microsoft's Retail Prices API (`prices.azure.com`), which is public. Microsoft's pricing pages showed placeholders instead of figures when fetched, so the API is the source, and the pages are linked for reference.
- The Azure SQL Database free tier (Microsoft Learn, updated 2026-11-18): per database, 100,000 vCore seconds, 32 GB of data and 32 GB of backup storage each month, for the lifetime of the subscription, up to 10 databases per subscription. It can be set to pause when the allowance runs out rather than bill.
- The Azure free account page: USD 200 of credit for 30 days, and for new customers 12 months of "750 hours of Flexible Server, Burstable B1MS Instance, 32 GB storage, and 32 GB backup storage" for Azure Database for PostgreSQL. A card is needed to sign up, and the account has to move to pay-as-you-go after 30 days to keep the 12-month services.
- Container Apps (Microsoft Learn, updated 2026-03-25): the first 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests per subscription per month are free, and jobs are billed at the active rate while they run.
- Container Apps in a custom virtual network (Microsoft Learn, updated 2026-05-19): the platform adds one standard static public IP and one standard load balancer, which are billed. Without a custom network, the environment's outbound IPs "might change over time" (Networking, updated 2026-08-31).

## Decision

**Region: UK South.** The data is about NHS Scotland, and a UK region keeps it in the UK.

**Database: Azure Database for PostgreSQL Flexible Server (Burstable B1MS, 32 GB) is the system of record in Azure.** The loader, its upsert, the advisory lock and the change-check watermark are written for Postgres and proven against it, so the hosted pipeline runs the same code as local and CI. The dbt project already runs on both databases, so the database choice turns on the loader, not on dbt.

**Azure SQL Database (free tier, auto-pause at the monthly limit) is the Data Factory pipeline's destination.** It costs nothing under the free allowance, and it pairs Data Factory with the database NHS boards run. The pipeline copies one PHS source, the A&E sites lookup, from CKAN's datastore dump (a CSV at an address that doesn't change when PHS republishes) into a raw table, weekly.

**Compute: a Container Apps job on a cron schedule** runs `migrate`, `ingest-all` and `dbt build`, the same steps as `make run`. Dagster stays the local orchestrator. A weekly job inside the free grant costs nothing, and a Dagster deployment would need an always-on webserver and daemon.

**Image: published to GitHub Container Registry as a public package.** The code is already public, and the image holds no secrets. Azure Container Registry's Basic tier would add about £3.86 a month.

**Secrets: Key Vault, read by the job through a user-assigned managed identity** with the Key Vault Secrets User role. Terraform generates the database passwords and writes them to Key Vault. The job's secrets are Key Vault references, exposed to the container as the same environment variables the code already reads (`POSTGRES_PASSWORD`, `LOADER_PASSWORD`, `TRANSFORMER_PASSWORD`).

**Landing zone: Blob Storage.** After each run, the job uploads the files it landed to a private container, with access through its managed identity and shared-key access disabled.

**Network: public endpoints restricted to Azure services, by default.** Postgres and Azure SQL accept connections only from Azure (the "allow Azure services" rule), over TLS, with random passwords on Postgres and Microsoft Entra-only authentication on Azure SQL, where Data Factory signs in with its managed identity. A fully private network, with the job inside a virtual network and Postgres on private access, is costed as an option: the load balancer and public IP the platform adds come to about £16.71 a month, more than the database itself.

**Account: the Azure free account, if the account owner is eligible.** It's offered to new Azure customers only, so eligibility is confirmed before anything else. It has to move to pay-as-you-go within 30 days, or the account and its services are disabled.

**Infrastructure as code: Terraform**, with state in its own storage account reached through Entra authentication, and every resource tagged so a tear-down can be checked by tag.

**Budget: £10 a month**, with email alerts at 10% (£1), 50% and 100% of actual spend and 100% of forecast spend. Expected spend in the free year is about £0.15, so the first alert means something unexpected is running.

**End of the free year: torn down or moved by month 11.** When the 12 months end, Postgres keeps running at pay-as-you-go rates with no notice. Before then, the deployment is either torn down or moved to Azure SQL Database only, after the loader is ported in its own ADR and PR.

**Estimated cost:** about £14 a month in steady state, almost all of it the Postgres server; about £0.15 a month while the free account's 12 months of Postgres apply. Without free account eligibility, the steady state applies from the first month. The breakdown and assumptions are in the plan.

## Alternatives considered

**Azure SQL Database as the only database.** Free under its allowance, and the most Microsoft-native option. But the loader writes Postgres (`ON CONFLICT`, advisory locks), so it would need porting to T-SQL (`MERGE`, `sp_getapplock`) and re-proving, which [ADR 0013](0013-sqlserver-second-dbt-target.md) declined for good reason. It stays open as a later change that would bring the monthly cost close to zero, and it's one of the two paths at the end of the free year.

**Stopping the Postgres server between weekly runs.** A stopped server bills storage but not compute, which would cut the estimate to about £3.56 a month. It needs the job's identity to have start and stop rights on the server, a start-and-wait step before each run, and Azure restarts a stopped server after 7 days by itself. Not done while the free account's 12 months apply, since the server costs nothing then. Reconsidered only if Postgres starts being paid for.

**A private network for the job and databases.** Nothing would be reachable from outside the virtual network. Rejected on cost (about £17 a month extra, more than the database), with the trade-off stated in the plan. It can be added later without changing the rest of the design.

**Dagster in Azure.** It would keep one orchestrator everywhere, but needs a webserver, a daemon and a metadata database running all the time.

**Azure Container Registry.** Keeps the image inside Azure, at about £3.86 a month for a public codebase.

## Consequences

- The hosted pipeline runs the code CI tests, with the same roles (`loader`, `transformer`, `reporter`), so a change is proven before it's deployed.
- Two code changes are needed before deploying: uploading the landing zone to Blob Storage, and creating the roles on a managed server, where the admin login isn't a superuser. Both get tests.
- The database ports are reachable from any address inside Azure, protected by TLS, strong passwords and, on Azure SQL, Entra-only sign-in. That's a weaker position than a private network, stated plainly rather than hidden.
- The Container Apps cron schedule is in UTC, so the run moves an hour against UK time when the clocks change.
- Terraform state holds the generated passwords, so the state storage account is private, uses Entra authentication only and has versioning on.
- The cheap year has an end date. Unless the deployment is torn down or moved by month 11, the cost rises to about £14 a month without notice, and the budget alerts would only report it afterwards.
- Prices change. The plan records the date they were checked, and the budget alert catches anything the estimate missed.
