#!/bin/bash
# Install the self-hosted relay on Linux/systemd. See ../README.md.
set -euo pipefail
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
HERE=$(cd -- "$(dirname -- "$0")" && pwd -P)
source "$HERE/ownership.sh"

HOST= PORT=8790
while [ "$#" -gt 0 ]; do
    case "$1" in --host|--port) [ "$#" -ge 2 ] || fail "missing value for $1";; *) fail "unknown option: $1";; esac
    case "$1" in --host) HOST=$2;; --port) PORT=$2;; esac
    shift 2
done
label='[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
[[ "$HOST" =~ ^$label(\.$label)*$ && ${#HOST} -le 253 && ! "$HOST" =~ ^[0-9.]+$ ]] || fail '--host requires a DNS name'
[[ "$PORT" =~ ^[0-9]{1,5}$ ]] && (( 10#$PORT >= 1024 && 10#$PORT <= 65535 )) || fail '--port requires 1024–65535'
PORT=$((10#$PORT))
require_root
require_tools systemctl iptables ip6tables openssl python3 getent useradd runuser install mktemp sha256sum stat realpath mv grep cut chown chmod mkdir rm rmdir
PY=$(realpath -e -- "$(command -v python3)")
[[ "$PY" =~ ^/[A-Za-z0-9_./+-]+$ ]] || fail 'Python executable has an unsupported path'
"$PY" -Ic 'import sys; sys.exit(sys.version_info < (3, 7))' || fail 'Python 3.7+ is required'
version=$(systemctl --version) || fail 'cannot get systemd version'
[[ "$version" =~ ^systemd[[:space:]]+([0-9]{3,5}) ]] && (( 10#${BASH_REMATCH[1]:-0} >= 219 )) || fail 'systemd 219+ is required'
SYSTEMD_VERSION=$((10#${BASH_REMATCH[1]}))
lock_deployment
trap unlock_deployment EXIT
check_managed
trusted_dir /var/lib
existing=false
if exists "$RECEIPT"; then
    existing=true
    check_units
else
    for unit in "$RELAY_UNIT" "$FIREWALL_UNIT"; do
        details=$(systemctl show -p FragmentPath -p DropInPaths "$unit") || fail "cannot inspect $unit"
        grep -Fxq 'FragmentPath=' <<<"$details" && grep -Fxq 'DropInPaths=' <<<"$details" || fail "existing systemd configuration for $unit is not managed"
    done
fi
[ -f "$HERE/relay.py" ] && [ -f "$HERE/firewall.sh" ] || fail 'stage relay.py and the deployment scripts together'
/bin/sh "$HERE/firewall.sh" probe
listeners=$("$PY" -Ic '
import sys
want = "%04X" % int(sys.argv[1])
found = []
for path in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        lines = open(path, encoding="ascii").read().splitlines()[1:]
    except FileNotFoundError:
        continue
    for line in lines:
        parts = line.split()
        if len(parts) > 3 and parts[3] == "0A" and parts[1].rsplit(":", 1)[-1].upper() == want:
            found.append(parts[1])
print("\n".join(found))
' "$PORT") || fail 'cannot inspect listening ports'
if [ -n "$listeners" ] && { ! "$existing" || ! systemctl is-active --quiet "$RELAY_UNIT"; }; then
    fail "port $PORT is already in use"
fi

if ! getent passwd agentrelay >/dev/null; then
    nologin=$(command -v nologin) || fail 'nologin is required'
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell "$nologin" agentrelay
fi
account=$(getent passwd agentrelay) || fail 'cannot inspect relay account'
IFS=: read -r name _ uid gid _ home shell <<<"$account"
[ "$name" = agentrelay ] && [[ "$uid" =~ ^[1-9][0-9]*$ && "$gid" =~ ^[1-9][0-9]*$ ]] &&
    [ "$gid" = "$(getent group agentrelay | cut -d: -f3)" ] && [ "$home" = /nonexistent ] && [[ "$shell" = /*/nologin ]] ||
    fail 'existing agentrelay account does not match the dedicated non-login user and group'
if exists "$DATA"; then
    # Never write, chmod or chown entries beneath the service-owned data directory.
    [ "$(realpath -e -- "$DATA")" = "$DATA" ] && [ -d "$DATA" ] &&
        [ "$(stat -c '%u:%g:%a' -- "$DATA")" = "$uid:$gid:700" ] || fail 'existing data directory must be a plain 0700 agentrelay directory'
else
    install -d -o agentrelay -g agentrelay -m 0700 -- "$DATA"
fi
if ! exists "$CODE"; then install -d -o root -g root -m 0755 -- "$CODE"; fi
trusted_dir "$CODE"
stage=$(mktemp -d -- "$CODE/.setup.XXXXXXXX")
cleanup() {
    # Only known files below this process's private staging directory.
    rm -f -- "$stage/relay.py" "$stage/firewall.sh" "$stage/$RELAY_UNIT" "$stage/$FIREWALL_UNIT" "$stage/admin" "$stage/receipt" \
        "$stage/openssl.cnf" "$stage/tls/cert.pem" "$stage/tls/key.pem"
    if [ -d "$stage/tls" ]; then rmdir -- "$stage/tls"; fi
    rmdir -- "$stage"
}
start_attempted=false
cleanup_setup() {
    local rc=$?
    trap - EXIT
    if [ "$rc" -ne 0 ] && "$start_attempted"; then
        if ! systemctl stop "$RELAY_UNIT"; then
            printf '%s\n' 'agent-msg-delivery relay: could not stop the relay after failed setup; inspect it immediately (firewall retained)' >&2
        fi
    fi
    cleanup || { printf '%s\n' "agent-msg-delivery relay: could not remove private staging directory $stage" >&2; rc=1; }
    unlock_deployment
    exit "$rc"
}
trap cleanup_setup EXIT
install -m 0644 -- "$HERE/relay.py" "$stage/relay.py"
install -m 0755 -- "$HERE/firewall.sh" "$stage/firewall.sh"

if ! exists "$TLS"; then
    # A legacy key under DATA is not adopted by a privileged process.
    # The operator can put an audited pair in the protected location explicitly.
    if exists "$DATA/cert.pem" || exists "$DATA/key.pem"; then
        fail "legacy TLS files exist; review and migrate the pair to $TLS explicitly"
    fi
    install -d -o root -g agentrelay -m 0750 -- "$stage/tls"
    printf '[req]\ndistinguished_name=dn\n[dn]\n[san]\nsubjectAltName=DNS:%s\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n' "$HOST" > "$stage/openssl.cnf"
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$HOST" \
        -keyout "$stage/tls/key.pem" -out "$stage/tls/cert.pem" -extensions san -config "$stage/openssl.cnf"
    chown root:agentrelay -- "$stage/tls/key.pem" "$stage/tls/cert.pem"
    chmod 0640 -- "$stage/tls/key.pem" "$stage/tls/cert.pem"
fi
pair=$TLS
if [ -d "$stage/tls" ]; then pair=$stage/tls; fi
trusted_dir "$pair"
[ "$(stat -c '%g:%a' -- "$pair")" = "$gid:750" ] || fail 'TLS directory must be root:agentrelay mode 0750'
for item in cert.pem key.pem; do
    trusted_file "$pair/$item"
    [ "$(stat -c '%g:%a' -- "$pair/$item")" = "$gid:640" ] || fail 'TLS files must be root:agentrelay mode 0640'
done
cert_pub=$(openssl x509 -in "$pair/cert.pem" -pubkey -noout) || fail 'cannot read TLS certificate'
key_pub=$(openssl pkey -in "$pair/key.pem" -passin pass: -pubout) || fail 'cannot read unencrypted TLS key'
[ -n "$cert_pub" ] && [ "$cert_pub" = "$key_pub" ] || fail 'TLS certificate and key do not match'
openssl verify -partial_chain -CAfile "$pair/cert.pem" -verify_hostname "$HOST" "$pair/cert.pem" >/dev/null || fail 'TLS certificate is invalid, expired or does not cover --host'
fingerprint=$("$PY" -Ic 'import ssl,hashlib,sys; print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(open(sys.argv[1]).read())).hexdigest())' "$pair/cert.pem")
if [ "$pair" != "$TLS" ]; then mv -Tn -- "$pair" "$TLS"; [ ! -d "$pair" ] || fail 'TLS directory appeared during setup'; fi

cat > "$stage/$FIREWALL_UNIT" <<UNIT
[Unit]
Description=Agent Msg Delivery relay OUTPUT guard (IPv4 and IPv6)
Before=$RELAY_UNIT

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$CODE/firewall.sh add
ExecStartPost=$CODE/firewall.sh check
UNIT

if (( SYSTEMD_VERSION >= 231 )); then
    pre_check="ExecStartPre=+$CODE/firewall.sh check"
    inaccessible_key="InaccessiblePaths"
    rw_key="ReadWritePaths"
else
    pre_check="# systemd < 231 lacks ExecStartPre=+; $FIREWALL_UNIT enforces add + check as root before start"
    inaccessible_key="InaccessibleDirectories"
    rw_key="ReadWriteDirectories"
fi

cat > "$stage/$RELAY_UNIT" <<UNIT
[Unit]
Description=Agent Msg Delivery relay
After=network.target $FIREWALL_UNIT
Requires=$FIREWALL_UNIT
BindsTo=$FIREWALL_UNIT

[Service]
User=agentrelay
Group=agentrelay
$pre_check
ExecStart=$PY -I $CODE/relay.py serve --db $DATA/relay.db --host 0.0.0.0 --port $PORT --tls-cert $TLS/cert.pem --tls-key $TLS/key.pem
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=full
ProtectHome=yes
$inaccessible_key=-/var/lib/mysql -/etc/openvpn
$rw_key=$DATA
RestrictAddressFamilies=AF_INET AF_INET6
MemoryLimit=300M
CPUQuota=50%
LimitNOFILE=256

[Install]
WantedBy=multi-user.target
UNIT

cat > "$stage/admin" <<CMD
#!/bin/sh
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
cmd=\${1:-}; [ \$# -gt 0 ] && shift
case "\$cmd" in
  invite) set -- --url https://$HOST:$PORT --cert $TLS/cert.pem "\$@" ;;
  devices|revoke) ;;
  *) echo "usage: agent-msg-relay invite [--hours H] [--uses N] | devices | revoke <device>" >&2; exit 2 ;;
esac
exec runuser -u agentrelay -- $PY -I $CODE/relay.py "\$cmd" --db $DATA/relay.db "\$@"
CMD

# Stage and validate everything before downtime. Stop the relay before any
# policy changes. The guard deliberately has no ExecStop rule removal.
if "$existing"; then
    systemctl stop "$RELAY_UNIT"
    require_inactive "$RELAY_UNIT"
fi
install -m 0644 -- "$stage/relay.py" "$CODE/relay.py"
install -m 0755 -- "$stage/firewall.sh" "$CODE/firewall.sh"
install -m 0644 -- "$stage/$RELAY_UNIT" "$UNIT_DIR/$RELAY_UNIT"
install -m 0644 -- "$stage/$FIREWALL_UNIT" "$UNIT_DIR/$FIREWALL_UNIT"
install -m 0755 -- "$stage/admin" "$ADMIN"
managed_sums > "$stage/receipt"
mv -Tf -- "$stage/receipt" "$RECEIPT"
systemctl daemon-reload
check_units
systemctl restart "$FIREWALL_UNIT"
"$CODE/firewall.sh" check
start_attempted=true
systemctl start "$RELAY_UNIT"
if ! systemctl is-active --quiet "$RELAY_UNIT" || ! systemctl is-active --quiet "$FIREWALL_UNIT" || ! "$CODE/firewall.sh" check; then
    fail 'relay or its firewall did not pass final checks; stopping the relay'
fi
systemctl enable "$RELAY_UNIT"
printf 'Relay started on https://%s:%s\nCertificate SHA-256: %s\nMake an invite: sudo agent-msg-relay invite\nNote: on cloud hosts, also allow inbound TCP %s in the cloud security group/firewall and verify /v1/health from another machine.\n' "$HOST" "$PORT" "$fingerprint" "$PORT"
