# SQL Server image corrupted while the disk was full

## Summary

While adding SQL Server as a second dbt target, the development machine's disk filled up (118 MiB free of 460 GiB). Docker failed to create the SQL Server container with `read-only file system`. After space was freed and Docker restarted, the SQL Server image that had been pulled during that window failed on every start with `The file archive [/opt/mssql/lib/sqlservr.sfp] is invalid`, even though the pull had reported success. Removing the image and pulling it again fixed it. The warehouse Postgres recovered on its own.

## Impact

- Work on the SQL Server target stopped until space was freed. Nothing was lost apart from that time.
- Postgres was stopped uncleanly. It ran its normal crash recovery on restart, and its data was intact: 43,900 raw rows and 25,393 fact rows, matching the counts before, and a full `dbt build` passed.
- Local development only. Nothing on `main` or in CI was affected.

## Timeline (UTC, 2026-12-17)

Times marked ~ are approximate. They're reconstructed from command output in the development session, because the container logs were removed. The exact times of the first pull and failure weren't recorded.

| Time | Event |
|---|---|
| 06:24 | Last successful dbt build before the incident. |
| after 06:24 | `make sqlserver-up` pulls `mcr.microsoft.com/mssql/server:2022-CU28-GDR1-ubuntu-22.04` (about 1.7 GB). The command runs for about 3 minutes, then container creation fails: `mkdir /var/lib/docker/overlay2/...: read-only file system`. `df -h` shows 118 MiB free on the data volume. Work stops until space is freed. |
| before 06:41 | Space is freed (14 GiB free) and Docker Desktop is restarted. |
| 06:41:14 | Postgres logs `database system was not properly shut down; automatic recovery in progress`, and recovers. |
| 06:41:45 | Full dbt build on Postgres passes. |
| ~06:42 | The SQL Server container exits on start: `/opt/mssql/bin/sqlservr: The file archive [/opt/mssql/lib/sqlservr.sfp] is invalid.` |
| ~06:44 | The image is removed, pulled again, and SQL Server starts and initialises normally. |

## Root cause

The disk ran out of space while Docker was pulling and extracting a large image. Inferred: one or more layers were written incompletely during extraction, and the pull didn't detect it, so the image looked present and valid until SQL Server checked its own archive at startup. Docker's own storage was remounted read-only once the disk filled, which is why container creation failed outright.

The disk filling up was the underlying cause. This project's Docker usage (about 20 GB of images at the time, including two SQL Server images of about 1.7 GB each) is a large share of what's needed, but most of the 460 GiB in use was outside Docker.

## Fix

- Space freed on the machine, Docker Desktop restarted.
- The corrupted image removed with `docker rmi` and pulled again.
- No change to the project was needed. Postgres recovered on its own, and its data was checked afterwards.

## Prevention

- Check free space (`df -h /`, `docker system df`) before pulling large images, and before Version 2's large prescribing dataset, which will need much more room.
- After a disk-full event, remove and re-pull any image pulled during it, even if the pull reported success. SQL Server's archive check caught it here, but another image might fail less clearly.
- `docker image prune` and `docker builder prune` reclaim unused space safely.
- Not built: a free-space check in `make sqlserver-up` before the pull. It's possible but outside this write-up's scope.
