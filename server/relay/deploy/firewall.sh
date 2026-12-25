#!/bin/sh
# Manage only the tagged relay OUTPUT rules. Both families are required.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH LC_ALL=C

fail() { echo "agent-msg-delivery firewall: $*" >&2; exit 1; }
[ "$#" -eq 1 ] || fail 'usage: firewall.sh probe|add|check|remove'
case "$1" in probe|add|check|remove) ;; *) fail 'usage: firewall.sh probe|add|check|remove';; esac
operation=$1
[ "$(uname -s)" = Linux ] && [ "$(id -u)" = 0 ] || fail 'requires Linux and root'
for tool in iptables ip6tables; do
    command -v "$tool" >/dev/null 2>&1 || fail "$tool is required"
    "$tool" -w 5 -t filter -S OUTPUT >/dev/null || fail "cannot inspect $tool OUTPUT"
done
[ "$operation" != probe ] || exit 0
uid=$(id -u agentrelay) || fail 'agentrelay account missing'
case "$uid" in ''|0|*[!0-9]*) fail 'invalid relay UID';; esac
TAG=agent-msg-relay-v2
PRE="-A OUTPUT -m owner --uid-owner $uid"
allow="$PRE -m conntrack --ctstate ESTABLISHED --ctdir REPLY -m comment --comment $TAG -j ACCEPT"
block="$PRE -m comment --comment $TAG -j DROP"
guard="$PRE -m comment --comment $TAG-stage -j DROP"
ipt() { "$tool" -w 5 -t filter "$@"; }
allow_rule() { ipt "$@" -m owner --uid-owner "$uid" -m conntrack --ctstate ESTABLISHED --ctdir REPLY -m comment --comment "$TAG" -j ACCEPT; }
block_rule() { ipt "$@" -m owner --uid-owner "$uid" -m comment --comment "$TAG" -j DROP; }
guard_rule() { ipt "$@" -m owner --uid-owner "$uid" -m comment --comment "$TAG-stage" -j DROP; }
inspect() { listing=$(ipt -S OUTPUT) || fail "cannot inspect $tool OUTPUT"; }
first_pair() {
    first=$(printf '%s\n' "$listing" | awk '/^-A OUTPUT / { print; if (++n == 2) exit }')
    [ "$first" = "$(printf '%s\n%s' "$allow" "$block")" ]
}
count_rule() { printf '%s\n' "$listing" | awk -v rule="$1" '$0 == rule { n++ } END { print n+0 }'; }
verify() { first_pair && [ "$(count_rule "$allow")" -eq 1 ] && [ "$(count_rule "$block")" -eq 1 ] && [ "$(count_rule "$guard")" -eq 0 ]; }
delete_matches() {
    inspect
    n=$(count_rule "$1")
    while [ "$n" -gt 0 ]; do "$2" -D OUTPUT; n=$((n-1)); done
}

for tool in iptables ip6tables; do
    inspect
    case "$operation" in
      add)
        if ! verify; then
            # Install a DROP before deleting any previous rules. Failure leaves
            # it in place, and systemd will not start the relay.
            guard_rule -I OUTPUT 1
            inspect
            [ "$(printf '%s\n' "$listing" | awk '/^-A OUTPUT / {print;exit}')" = "$guard" ] || fail "$tool temporary DROP was not installed first"
            delete_matches "$allow" allow_rule
            delete_matches "$block" block_rule
            block_rule -I OUTPUT 1
            allow_rule -I OUTPUT 1
            inspect
            first_pair || fail "$tool relay policy is not first"
            delete_matches "$guard" guard_rule
            inspect
        fi
        verify || fail "$tool relay policy is not first and unique"
        ;;
      check) verify || fail "$tool relay policy is not first and unique" ;;
      remove)
        delete_matches "$allow" allow_rule
        delete_matches "$block" block_rule
        delete_matches "$guard" guard_rule
        inspect
        [ "$(count_rule "$allow")" -eq 0 ] && [ "$(count_rule "$block")" -eq 0 ] && [ "$(count_rule "$guard")" -eq 0 ] || fail "$tool managed rules remain"
        ;;
    esac
done
