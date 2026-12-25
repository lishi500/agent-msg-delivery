#!/bin/bash
# Remove only a receipt-verified self-hosted relay installation. See ../README.md.
set -euo pipefail
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
HERE=$(cd -- "$(dirname -- "$0")" && pwd -P)
source "$HERE/ownership.sh"

purge=false
case "$#:${1:-}" in 0:) ;; 1:--purge) purge=true;; *) fail 'usage: uninstall.sh [--purge]';; esac
require_root
require_tools systemctl iptables ip6tables getent grep stat sha256sum realpath rm rmdir mkdir
lock_deployment
removal_started=false
finish_uninstall() {
    local rc=$?
    trap - EXIT
    if [ "$rc" -ne 0 ] && "$removal_started"; then
        printf '%s\n' 'agent-msg-delivery relay: uninstall did not finish; inspect the units, firewall and receipt before retrying' >&2
    fi
    unlock_deployment
    exit "$rc"
}
trap finish_uninstall EXIT
check_managed
exists "$RECEIPT" || fail 'no verified install receipt; nothing was removed'
check_units

# Purge is deliberately non-recursive. In addition to the receipt for code,
# validate the scope and ownership of the exact data/key records to be deleted.
data_files=() tls_files=()
check_purge_paths() {
    local identity name uid gid item
    data_files=() tls_files=()
    trusted_dir /var/lib
    identity=$(getent passwd agentrelay) || fail 'cannot inspect relay account'
    IFS=: read -r name _ uid gid _ _ _ <<<"$identity"
    [ "$name" = agentrelay ] && [[ "$uid" =~ ^[1-9][0-9]*$ && "$gid" =~ ^[1-9][0-9]*$ ]] || fail 'invalid relay account'
    if exists "$DATA"; then
        [ "$(realpath -e -- "$DATA")" = "$DATA" ] && [ -d "$DATA" ] &&
            [ "$(stat -c '%u:%g:%a' -- "$DATA")" = "$uid:$gid:700" ] || fail 'refusing to purge an unexpected data directory'
        for item in "$DATA/relay.db" "$DATA/relay.db-shm" "$DATA/relay.db-wal" "$DATA/relay.db-journal"; do
            if exists "$item"; then
                [ ! -L "$item" ] && [ -f "$item" ] && [ "$(stat -c '%u:%g:%h' -- "$item")" = "$uid:$gid:1" ] || fail "refusing to purge an unexpected file: $item"
                data_files+=("$item")
            fi
        done
    fi
    if exists "$TLS"; then
        trusted_dir "$TLS"
        [ "$(stat -c '%g:%a' -- "$TLS")" = "$gid:750" ] || fail 'refusing to purge an unexpected TLS directory'
        for item in "$TLS/cert.pem" "$TLS/key.pem"; do
            trusted_file "$item"
            [ "$(stat -c '%g:%a' -- "$item")" = "$gid:640" ] || fail "refusing to purge an unexpected TLS file: $item"
            tls_files+=("$item")
        done
    fi
}
if "$purge"; then check_purge_paths; fi

# Keep filtering in force until both units are confirmed inactive. On a stop,
# disable or firewall failure, keep the installation receipt and code intact.
removal_started=true
systemctl disable --now "$RELAY_UNIT"
require_inactive "$RELAY_UNIT"
systemctl disable --now "$FIREWALL_UNIT"
require_inactive "$FIREWALL_UNIT"
require_inactive "$RELAY_UNIT"
if "$purge"; then check_purge_paths; fi
"$CODE/firewall.sh" remove
if "$purge"; then
    if [ "${#data_files[@]}" -gt 0 ]; then rm -- "${data_files[@]}"; fi
    if [ "${#tls_files[@]}" -gt 0 ]; then rm -- "${tls_files[@]}"; fi
    # Unknown files and nonempty directories are not part of this uninstall.
    if [ -d "$DATA" ]; then rmdir -- "$DATA" 2>/dev/null || :; fi
    if [ -d "$TLS" ]; then rmdir -- "$TLS" 2>/dev/null || :; fi
fi
rm -- "${managed[@]}"
systemctl daemon-reload
rm -- "$RECEIPT"
rmdir -- "$CODE" 2>/dev/null || :
if "$purge"; then
    printf 'Removed verified relay files and known database/TLS files. The agentrelay account and any other files were retained.\n'
else
    printf 'Removed verified relay files. The database, TLS files and agentrelay account were retained.\n'
fi
