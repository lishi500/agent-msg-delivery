# Shared ownership checks for setup.sh and uninstall.sh (source from the release directory).
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH LC_ALL=C
umask 077
CODE=/opt/agent-msg-relay
DATA=/var/lib/agent-msg-relay
TLS=$CODE/tls
UNIT_DIR=/etc/systemd/system
RELAY_UNIT=agent-msg-relay.service
FIREWALL_UNIT=agent-msg-relay-firewall.service
ADMIN=/usr/sbin/agent-msg-relay
RECEIPT=$CODE/.managed-v2.sha256
DEPLOY_LOCK=/run/agent-msg-relay-deploy.lock
managed=("$CODE/relay.py" "$CODE/firewall.sh" "$UNIT_DIR/$RELAY_UNIT" "$UNIT_DIR/$FIREWALL_UNIT" "$ADMIN")

fail() { echo "agent-msg-delivery relay: $*" >&2; exit 1; }
require_tools() {
    local tool
    for tool; do command -v "$tool" >/dev/null 2>&1 || fail "$tool is required"; done
}
require_root() {
    [ "$(uname -s)" = Linux ] && [ "$(id -u)" = 0 ] || fail 'requires Linux and root'
}
exists() { [ -e "$1" ] || [ -L "$1" ]; }
trusted_dir() {
    [ "$(realpath -e -- "$1")" = "$1" ] && [ -d "$1" ] &&
        [ "$(stat -c '%u' -- "$1")" = 0 ] && (( (8#$(stat -c '%a' -- "$1") & 0022) == 0 )) ||
        fail "expected a root-owned, non-writable directory with no symlink components: $1"
}
trusted_file() {
    [ ! -L "$1" ] && [ -f "$1" ] && [ "$(stat -c '%u:%h' -- "$1")" = 0:1 ] &&
        (( (8#$(stat -c '%a' -- "$1") & 0022) == 0 )) || fail "unsafe or missing managed file: $1"
}
lock_deployment() {
    trusted_dir /run
    mkdir -m 0700 -- "$DEPLOY_LOCK" || fail "another deployment is running, or review the stale lock: $DEPLOY_LOCK"
}

unlock_deployment() {
    if [ "$(realpath -e -- "$DEPLOY_LOCK")" = "$DEPLOY_LOCK" ] &&
        [ "$(stat -c '%u:%g:%a' -- "$DEPLOY_LOCK")" = 0:0:700 ]; then
        rmdir -- "$DEPLOY_LOCK"
    else
        fail "deployment lock changed unexpectedly: $DEPLOY_LOCK"
    fi
}

require_inactive() {
    local unit=$1 details
    details=$(systemctl show -p ActiveState -p MainPID "$unit") || fail "cannot confirm $unit stopped"
    grep -Eq '^ActiveState=(inactive|failed)$' <<<"$details" && grep -Fxq 'MainPID=0' <<<"$details" ||
        fail "$unit has not stopped; refusing to change files or firewall rules"
}

managed_sums() { sha256sum -- "${managed[@]}"; }
check_managed() {
    local path expected recorded
    for path in /opt /etc /etc/systemd "$UNIT_DIR" /usr /usr/sbin; do
        trusted_dir "$path"
    done
    if exists "$CODE"; then trusted_dir "$CODE"; fi
    if ! exists "$RECEIPT"; then
        for path in "${managed[@]}"; do
            if exists "$path"; then fail "unmanaged or legacy install: $path (review and migrate it explicitly)"; fi
        done
        return 0
    fi
    trusted_file "$RECEIPT"
    for path in "${managed[@]}"; do trusted_file "$path"; done
    expected=$(managed_sums) || fail 'cannot hash managed files'
    recorded=$(<"$RECEIPT")
    [ "$expected" = "$recorded" ] || fail 'managed files were modified; refusing to overwrite or remove them'
}
check_units() {
    local unit details
    for unit in "$RELAY_UNIT" "$FIREWALL_UNIT"; do
        details=$(systemctl show -p FragmentPath -p DropInPaths "$unit") || fail "cannot inspect $unit"
        grep -Fxq "FragmentPath=$UNIT_DIR/$unit" <<<"$details" && grep -Fxq 'DropInPaths=' <<<"$details" ||
            fail "$unit has unexpected fragments or overrides; inspect systemd configuration"
    done
}
