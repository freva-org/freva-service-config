#!/usr/bin/env bash
# Start munge, MariaDB, slurmdbd, slurmctld and slurmd, give every user of
# the group hpc an association, run /etc/dev-cluster/init.d/*, report ready
# (/run/dev-cluster/ready), then run the command (by default: sleep).
set -euo pipefail

host=$(uname -n)
host=${host%%.*}
# The hardware as slurmd sees it: CPUs, boards, sockets, cores, threads,
# memory. Memory goes in at 90%: what slurmd reports drifts by a few MB, and
# a node reporting less than its RealMemory is drained. Without RealMemory
# Slurm assumes 1 MB, and every job asking for memory is refused.
node=$(slurmd -C | head -n1)
mem=$(tr ' ' '\n' <<<"$node" | sed -n 's/^RealMemory=//p')
hardware="$(tr ' ' '\n' <<<"$node" | grep -vE '^(NodeName|RealMemory)=' | tr '\n' ' ')"
hardware+="RealMemory=$((mem * 9 / 10))"
sed -e "s/@HOST@/$host/g" -e "s/@HARDWARE@/$hardware/g" \
    /etc/slurm/slurm.conf.in >/etc/slurm/slurm.conf

# A container sharing another's network namespace shares its /etc/hosts,
# which may not know this hostname; munge and slurmctld need it to resolve.
if ! getent hosts "$host" >/dev/null; then
    echo "127.0.0.1 $host" >>/etc/hosts
fi

# Slurm 24.05 and newer set up cgroups (through systemd and dbus) even with
# proctrack/linuxproc; turn that off. Older ones don't know "disabled" and
# don't need it.
version=$(slurmd -V | awk '{print $2}')
if [ "$(printf '%s\n' 24.05 "$version" | sort -V | head -n1)" = 24.05 ]; then
    echo "CgroupPlugin=disabled" >/etc/slurm/cgroup.conf
else
    rm -f /etc/slurm/cgroup.conf
fi

install -d -o munge -g munge -m 0755 /run/munge
install -d -o slurm -g slurm /run/slurm
install -d /run/dev-cluster
rm -f /run/dev-cluster/ready
runuser -u munge -- munged --force

wait_until() {  # what, command...: up to 60 s
    local what=$1; shift
    for _ in $(seq 60); do
        "$@" >/dev/null 2>&1 && return 0
        sleep 1
    done
    echo "slurm: $what did not come up, see the logs above" >&2
    exit 1
}

# Logs go to /var/log/slurm and, for `docker logs`, to stdout.
logs=(/var/log/slurm/slurmdbd.log /var/log/slurm/slurmctld.log /var/log/slurm/slurmd.log)
touch "${logs[@]}"
chown slurm:slurm /var/log/slurm/slurmdbd.log /var/log/slurm/slurmctld.log
tail -n +1 -F "${logs[@]}" &

# Accounting: MariaDB, which slurmdbd logs in to as slurm over the socket.
install -d -o mysql -g mysql /run/mariadb /run/mysqld /var/log/mariadb
mariadbd=$(command -v mariadbd || echo /usr/libexec/mariadbd)
runuser -u mysql -- "$mariadbd" --skip-networking >/var/log/slurm/mariadb.log 2>&1 &
wait_until MariaDB mariadb-admin ping
mariadb <<'SQL'
CREATE DATABASE IF NOT EXISTS slurm_acct_db;
CREATE USER IF NOT EXISTS slurm@localhost IDENTIFIED VIA unix_socket;
GRANT ALL ON slurm_acct_db.* TO slurm@localhost;
SQL
slurmdbd
wait_until slurmdbd sacctmgr --noheader list cluster

# The cluster, the account hpc, and the users of the group hpc. Without an
# association, AccountingStorageEnforce=associations refuses a user's jobs.
add() {  # entity, name, options...: unless it exists
    local entity=$1 name=$2; shift 2
    if [ -z "$(sacctmgr --noheader --parsable2 list "$entity" "$name" 2>/dev/null)" ]; then
        sacctmgr --immediate add "$entity" "$name" "$@" >/dev/null
    fi
}
add cluster dev
add account hpc Cluster=dev Description=dev Organization=dev
hpc=$(getent group hpc | cut -d: -f3)
for user in $(getent passwd | awk -F: -v gid="$hpc" '$4 == gid {print $1}') \
        $(getent group hpc | cut -d: -f4 | tr ',' ' '); do
    add user "$user" Account=hpc Cluster=dev
done

slurmctld
slurmd

for _ in $(seq 60); do
    state=$(sinfo --noheader --nodes="$host" --format=%t 2>/dev/null || true)
    case $state in
        idle)
            for script in /etc/dev-cluster/init.d/*.sh; do
                [ -e "$script" ] || continue
                echo "slurm: running $script"
                bash "$script"
            done
            echo "slurm: node $host is idle, ready for jobs"
            touch /run/dev-cluster/ready
            exec "$@";;
        drain*|inval*|down*)
            echo "slurm: node $host is $state:" \
                "$(sinfo --noheader --nodes="$host" --format=%E)" >&2
            exit 1;;
    esac
    sleep 1
done
echo "slurm: node $host did not come up, see the logs above" >&2
exit 1
