#!/usr/bin/env bash
# Build-time setup of freva-dev-pbs (run once, as root): PBS's own setup,
# and the users jane and joe in the group hpc, as in freva-dev-slurm.
set -euo pipefail

groupadd --gid 2000 hpc
useradd --uid 1001 --gid hpc --create-home --shell /bin/bash jane
useradd --uid 1002 --gid hpc --create-home --shell /bin/bash joe
install -d /etc/dev-cluster/init.d

# pbs_postinstall puts its init script into /etc/init.d, which a container
# image doesn't have.
install -d /etc/init.d
/opt/pbs/libexec/pbs_postinstall
# pbs_iff and pbs_rcp authenticate by privileged port: setuid root.
chmod 4755 /opt/pbs/sbin/pbs_iff /opt/pbs/sbin/pbs_rcp

# Server, scheduler, communication daemon and MoM all on this one host.
sed -i -e 's/^PBS_START_MOM=.*/PBS_START_MOM=1/' /etc/pbs.conf
