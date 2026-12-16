#!/usr/bin/env bash
# Start a one-node OpenPBS (server with its PostgreSQL, scheduler, comm,
# MoM), set it up on first start, wait until the node is free, run
# /etc/dev-cluster/init.d/*, report ready (/run/dev-cluster/ready), then run
# the command (by default: sleep).
set -euo pipefail

host=$(uname -n)
host=${host%%.*}
# PBS refuses a hostname that resolves to a loopback address: name this
# container's own (or its shared network namespace's) address. That
# namespace's /etc/hosts may be shared with other containers; add a line.
address=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -n1)
if [ -z "$address" ]; then
    echo "pbs: no non-loopback IPv4 address; PBS can't run" >&2
    exit 1
fi
if ! grep -qE "^${address}[[:space:]]+${host}\$" /etc/hosts; then
    echo "$address $host" >>/etc/hosts
fi
sed -i -e "s/^PBS_SERVER=.*/PBS_SERVER=$host/" /etc/pbs.conf

# The MoM takes orders from this server and copies output files with cp.
cat >/var/spool/pbs/mom_priv/config <<CONF
\$clienthost $host
\$usecp *:/ /
\$restrict_user_maxsysid 999
CONF

install -d /run/dev-cluster
rm -f /run/dev-cluster/ready
# PostgreSQL's socket and lock directory, as Rocky's libpq expects it. On a
# host systemd-tmpfiles makes it at boot; a container has to.
install -d -o postgres -g postgres -m 2775 /run/postgresql
first=false
[ -e /var/spool/pbs/datastore/PG_VERSION ] || first=true
if ! /opt/pbs/libexec/pbs_init.d start; then
    # The data service's own words are in its start log, not in the output.
    for log in /var/spool/pbs/spool/db_start.log /var/spool/pbs/spool/db_errfile_*; do
        [ -s "$log" ] && { echo "--- $log"; cat "$log"; }
    done >&2
    exit 1
fi

wait_until() {  # what, command...: up to 60 s
    local what=$1; shift
    for _ in $(seq 60); do
        "$@" >/dev/null 2>&1 && return 0
        sleep 1
    done
    echo "pbs: $what did not come up; see /var/spool/pbs/*_logs" >&2
    exit 1
}
wait_until "the server" /opt/pbs/bin/qstat -B

if $first; then
    # One node, one queue, history of finished jobs (so qstat -x tells how
    # they ended), and a scheduler pass every 5 seconds.
    qmgr() { /opt/pbs/bin/qmgr -c "$1"; }
    qmgr "create node $host" || true
    qmgr "create queue workq queue_type=execution,enabled=true,started=true" || true
    qmgr "set server default_queue = workq"
    qmgr "set server job_history_enable = True"
    qmgr "set server scheduler_iteration = 5"
fi

node_free() { /opt/pbs/bin/pbsnodes "$host" | grep -q "state = free"; }
wait_until "the node $host" node_free

for script in /etc/dev-cluster/init.d/*.sh; do
    [ -e "$script" ] || continue
    echo "pbs: running $script"
    bash "$script"
done
echo "pbs: node $host is free, ready for jobs"
touch /run/dev-cluster/ready

tail -n 0 -F /var/spool/pbs/server_logs/* /var/spool/pbs/mom_logs/* 2>/dev/null &
exec "$@"
