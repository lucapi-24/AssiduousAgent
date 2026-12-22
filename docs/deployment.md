# Deployment

One Linux VM runs the whole stack with Docker Compose. Every push to `main` that passes the
checks is deployed by GitHub Actions. The reasons are in
[ADR 4](adr/0004-single-vm-continuous-deployment.md).

```
push to main ─► CI: lint, types, tests, scans
                 └► build images ─► deploy them to the runner and smoke-test ─► push to GHCR
                                     └► SSH to the VM: pull ─► back up ─► migrate ─► switch
                                          healthy? ─ yes ─► check the public site
                                                   └ no ──► back to the previous version

Internet ─► Caddy :443 (HTTPS) ─► web ─► api ─► db, redis ◄─ worker
```

## First-time set-up

1. **VM.** Compute Engine, x86-64, Debian 12+ or Ubuntu 24.04+ (Minimal works). Memory: 2 GB
   (`e2-small`) is enough for a demo, see [Sizing](#sizing). Disk: 20 GB or more. Tick
   *Allow HTTP traffic* and *Allow HTTPS traffic*. Port 22 must stay reachable (the default
   network allows it), because GitHub's runners have no fixed address.
2. **Fixed IP.** VPC network → IP addresses → promote the VM's external address to static.
   Otherwise it changes when the VM stops.
3. **DNS.** An `A` record for the site's host name pointing to that IP. Without a domain,
   `<ip-with-dashes>.sslip.io` works too, but certificate limits are shared with everyone who
   uses that service.
4. **Prepare the VM.** Open SSH from the Cloud console, upload `deploy/bootstrap.sh` and run:

   ```bash
   sudo bash bootstrap.sh
   ```

   It installs Docker, adds swap on small machines, creates the `deploy` user and
   `/opt/assiduous/.env` with random secrets, asks for the host name and the Gemini key, and
   prints the values for the next step.
5. **GitHub.** Settings → Secrets and variables → Actions:

   | Name | Kind | Value |
   | --- | --- | --- |
   | `DEPLOY_SSH_KEY` | secret | the private key printed by the script |
   | `DEPLOY_HOST` | variable | the VM's IP |
   | `DEPLOY_KNOWN_HOSTS` | variable | the VM's host key, so the runner knows it is the right machine |
   | `SITE_URL` | variable | `https://<host name>` |

   Until `DEPLOY_HOST` exists, CI builds and publishes the images but deploys nothing.
6. **Deploy.** Push to `main`, or Actions → *CI* → *Re-run all jobs* on the last run.
7. **First user**, on the VM (sign-up is off by default):

   ```bash
   sudo docker exec -it assiduous-api-1 assiduous-admin create-user \
     --org "Demo" --email someone@example.com --name "Someone"
   ```

## Day to day

| Task | How |
| --- | --- |
| Go back to an earlier version | Actions → *Deploy* → *Run workflow* with its full commit sha |
| Change a setting | `sudo nano /opt/assiduous/.env`, then *Run workflow* with no version |
| Turn on sign-up | Set `SIGNUP_ENABLED=true` and the `SMTP_*` settings in `.env` ([template](../deploy/.env.example)) |
| Read the logs | `sudo docker logs -f assiduous-worker-1` (or `-api-1`, `-web-1`, `-caddy-1`) |
| Move to a bigger VM size | Stop it, change the machine type, start it, raise the sizing values in `.env` |
| Move to another VM | Run `bootstrap.sh` there and update the DNS record and the GitHub values. Data does not move by itself: copy a backup and the `assiduous_storage` volume |
| Replace the deploy key | `sudo bash bootstrap.sh --new-key` and update `DEPLOY_SSH_KEY` |

**Backups.** Each deploy first saves the database to `/opt/assiduous/backups` (the last 5 are
kept). They are on the same disk and do not include uploaded files: schedule disk snapshots in
Google Cloud to survive losing the VM. To restore one:

```bash
sudo docker stop assiduous-api-1 assiduous-worker-1
sudo sh -c 'docker exec -i assiduous-db-1 pg_restore -U assiduous -d assiduous --clean --if-exists \
  < /opt/assiduous/backups/<file>.dump'
sudo docker start assiduous-api-1 assiduous-worker-1
```

**Migrations and going back.** Going back changes the code, not the database, so a migration
must keep working with the previous version (add first, remove in a later release).

**Interrupted work.** On a deploy the worker takes no new jobs and has 5 minutes to finish the
ones in hand; anything left goes back to the queue for the new worker. The site is down for a few seconds while the containers are replaced.

## Another project on the same VM

Caddy owns ports 80 and 443 and reads `/opt/assiduous/sites/*.caddy`. Give each project its own
subdomain, connect its container to the `assiduous_edge` network and add a file:

```
other.example.com {
	reverse_proxy other-web:3000
}
```

Then `sudo docker exec assiduous-caddy-1 caddy reload --config /etc/caddy/Caddyfile`.

## Sizing

Measured with the production compose file: about 350 MB for all containers at rest (API and
worker 115 MB each). Reading a 93-page, 16 MB PDF with 36 scanned pages took the worker to
555 MB using four OCR processes; there is one per core, so a two-core VM needs less.

| Machine | Verdict |
| --- | --- |
| 1 GB (`e2-micro`) | Starts, but the system, Docker and OCR do not fit together: it swaps while it reads documents |
| 2 GB (`e2-small`) | Fits, one document at a time |
| 4 GB (`e2-medium`) | Comfortable, several documents at once |

`bootstrap.sh` writes the limits for the machine it finds (`WORKER_MEMORY`, `WORKER_MAX_JOBS`...).

## Security

- Only Caddy is published. The database and the queue are on a network with no internet access.
- The app's containers run as non-root, without Linux capabilities.
- Secrets live in `.env` on the VM (readable by `deploy` and root). GitHub only holds the deploy
  key, and the registry token sent to the VM expires with the job.
- The `deploy` user can run Docker, which amounts to root on the VM: treat `DEPLOY_SSH_KEY` as
  a root key.
