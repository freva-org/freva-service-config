#!/usr/bin/env bash
# Build-time setup of freva-dev-slurm (run once, as root).
#
# The users jane and joe in the group hpc. The uids are fixed, so files in a
# mounted checkout show the same owners on every machine.
set -euo pipefail

groupadd --gid 2000 hpc
useradd --uid 1001 --gid hpc --create-home --shell /bin/bash jane
useradd --uid 1002 --gid hpc --create-home --shell /bin/bash joe

# SchedMD's RPMs don't create the user the daemons run as.
getent passwd slurm >/dev/null || useradd --system --user-group \
    --home-dir /var/lib/slurm --shell /sbin/nologin slurm

install -d -o slurm -g slurm /var/spool/slurmctld /var/log/slurm /run/slurm
install -d /var/spool/slurmd /etc/slurm /etc/dev-cluster/init.d
install -d -o munge -g munge -m 0755 /run/munge
# One key for every container of this image: fine for a dev image and
# nowhere else. Rocky 9's munge (0.5.13) has no mungekey yet; a key is
# random bytes, 1024 of them as mungekey makes.
[ -s /etc/munge/munge.key ] || dd if=/dev/urandom of=/etc/munge/munge.key bs=1024 count=1 status=none
chown munge:munge /etc/munge/munge.key
chmod 0400 /etc/munge/munge.key

# slurmdbd refuses a config that others can read.
chown slurm:slurm /etc/slurm/slurmdbd.conf
chmod 0600 /etc/slurm/slurmdbd.conf

# MariaDB for slurmdbd.
install -d -o mysql -g mysql /run/mariadb /run/mysqld /var/log/mariadb
if [ ! -d /var/lib/mysql/mysql ]; then
    install_db=$(command -v mariadb-install-db || command -v mysql_install_db)
    "$install_db" --user=mysql --skip-test-db >/dev/null
fi
