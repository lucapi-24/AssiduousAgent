#!/usr/bin/env bash
# Prepares a fresh Debian or Ubuntu VM for the automatic deploys. Run it once on the VM:
#
#   sudo bash bootstrap.sh              asks for the host name and the Gemini key
#   sudo bash bootstrap.sh --new-key    also replaces the key GitHub Actions connects with
#
# Safe to run again (e.g. after the IP address changes): it keeps an existing .env. At the end it prints what to paste into GitHub.
set -Eeuo pipefail

ROOT=/opt/assiduous
DEPLOY_USER=deploy
NEW_KEY="${1:-}"

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run it with sudo"
[[ "$(uname -m)" == x86_64 ]] || die "the images are built for x86-64 machines"
# shellcheck disable=SC1091
. /etc/os-release
[[ "$ID" == debian || "$ID" == ubuntu ]] || die "this script supports Debian and Ubuntu, not $ID"

say "Installing the tools this script needs"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
# Minimal images lack some of them; nano is for editing .env later.
apt-get install -yq ca-certificates curl iproute2 nano openssh-client openssl

if [[ ! -f "$ROOT/current" && -n "$(ss -Hltn '( sport = :80 or sport = :443 )')" ]]; then
  ss -ltnp '( sport = :80 or sport = :443 )'
  die "something already uses port 80 or 443: stop it first (Caddy needs both)"
fi

if ! docker compose version >/dev/null 2>&1; then
  say "Installing Docker from its official repository"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc]" \
    "https://download.docker.com/linux/$ID $VERSION_CODENAME stable" \
    >/etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -yq docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
systemctl enable --now docker >/dev/null 2>&1

memory_mb=$(($(awk '/MemTotal/ {print $2}' /proc/meminfo) / 1024))
if ((memory_mb < 3500)) && [[ -z "$(swapon --noheadings --show)" && ! -e /swapfile ]]; then
  say "Only ${memory_mb} MB of memory: adding 2 GB of swap"
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

say "Creating the user '$DEPLOY_USER' and $ROOT"
id "$DEPLOY_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$DEPLOY_USER"
usermod -aG docker -p '*' "$DEPLOY_USER" # '*': no password can match, but keys can log in
install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" -m 0750 "$ROOT" "$ROOT/releases" "$ROOT/backups" \
  "$ROOT/sites"

public_ip="$(curl -sf -m 3 -H 'Metadata-Flavor: Google' \
  'http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip' || true)"
[[ -n "$public_ip" ]] || read -rp "Public IP address of this machine: " public_ip
[[ "$public_ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || die "'$public_ip' is not an IPv4 address"

if [[ ! -f "$ROOT/.env" ]]; then
  default_site="${public_ip//./-}.sslip.io"
  read -rp "Host name of the site [$default_site]: " site
  site="${site:-$default_site}"
  [[ "$site" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || die "write only the host name, e.g. plan.example.com"
  read -rsp "Gemini API key (not shown): " gemini_key
  echo
  [[ "$gemini_key" =~ ^[A-Za-z0-9._-]+$ ]] || die "that does not look like an API key"
  # A document being read (OCR) is what takes memory: one at a time on small machines.
  if ((memory_mb < 1500)); then
    sizing=$'WORKER_MEMORY=640m\nWORKER_MAX_JOBS=2\nWORKER_MAX_DOCUMENTS=1\nAPI_HEAVY_CONCURRENCY=1\nDB_POOL_SIZE=3\nDB_MAX_OVERFLOW=2'
  elif ((memory_mb < 3500)); then
    sizing=$'WORKER_MEMORY=1g\nWORKER_MAX_JOBS=4\nWORKER_MAX_DOCUMENTS=1\nAPI_HEAVY_CONCURRENCY=2'
  else
    sizing='WORKER_MEMORY=2g' # the application's own defaults for the rest
  fi
  (
    umask 077
    cat >"$ROOT/.env" <<ENV
# Meaning of each setting: deploy/.env.example in the repository.
SITE_ADDRESS=$site
POSTGRES_PASSWORD=$(openssl rand -hex 24)
JWT_SECRET=$(openssl rand -hex 48)
SESSION_MINUTES=120
LLM_PROVIDER=gemini
GEMINI_API_KEY=$gemini_key
GEMINI_RPM=8
SIGNUP_ENABLED=false
$sizing
ENV
  )
  chown "$DEPLOY_USER:$DEPLOY_USER" "$ROOT/.env"
fi
site="$(sed -n 's/^SITE_ADDRESS=//p' "$ROOT/.env")"

ssh_dir="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)/.ssh"
install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" -m 0700 "$ssh_dir"
private_key=""
if [[ ! -s "$ssh_dir/authorized_keys" || "$NEW_KEY" == --new-key ]]; then
  key_dir="$(mktemp -d)"
  trap 'rm -rf "$key_dir"' EXIT
  ssh-keygen -q -t ed25519 -N '' -C github-actions -f "$key_dir/key"
  # "restrict": commands only, no terminal and no tunnels.
  echo "restrict $(cat "$key_dir/key.pub")" >"$ssh_dir/authorized_keys"
  chown "$DEPLOY_USER:$DEPLOY_USER" "$ssh_dir/authorized_keys"
  chmod 600 "$ssh_dir/authorized_keys"
  private_key="$(cat "$key_dir/key")"
fi

cat <<TEXT

=====================================================================
Ready. In GitHub: Settings > Secrets and variables > Actions

"Variables" tab (New repository variable):

  DEPLOY_HOST         $public_ip
  DEPLOY_KNOWN_HOSTS  $public_ip $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)
  SITE_URL            https://$site

TEXT
if [[ -n "$private_key" ]]; then
  cat <<TEXT
"Secrets" tab (New repository secret):

  DEPLOY_SSH_KEY      everything below, BEGIN and END lines included.
                      It is not stored on this machine: copy it now.

$private_key

TEXT
else
  echo "DEPLOY_SSH_KEY was created earlier. Lost it? sudo bash bootstrap.sh --new-key"
fi
echo "====================================================================="
