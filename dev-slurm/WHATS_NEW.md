# What's new

Version updates of this service, newest first. The update bot adds an entry
for every bump. Add one by hand for other changes that matter to whoever runs
the image: a heading `## YYYY-MM-DD: what changed`, ending in `(major)` if it
needs a look before it is rolled out.

## 2026-12-30: slurm 26.11.1 → 26.11.2

#### 26.11.2

* Fix a connection leak in slurmctld when a persistent connection is rejected, such as a federation sibling connecting before the cluster has joined the federation. With TLSType=tls/s2n it delayed slurmctld shutdown by 2 * MessageTimeout seconds.
* Fix slurmdbd crash when a coordinator adds associations without a list.
* Fix pam_slurm_adopt hanging on the second login into a job with namespace/tmpfs.
* Fix sinfo -i and other clients with cached node information not showing a node's pending reboot until another node changed.
* Make slurm.spec --with hpe_slingshot require libjson-c and libcurl, so the RPM build fails instead of leaving out switch/hpe_slingshot.
* Allow configure to build slurmrestd without json-c.
* Build the burst_buffer/lua plugin without json-c.
* Don't require libjson-c in slurm.spec to build slurmrestd. RPMs only include serializer/json and burst_buffer/datawarp when libjson-c is installed on the build host.
* Fail the build for debian if slurmrestd cannot be built, instead of failing when the slurm-smd-slurmrestd package is assembled.
* acct_gather_profile/hdf5 - Fix a race where a multi-node profiled job could fail to write some nodes' HDF5 files while another node was still creating ProfileHDF5Dir/<user>.
* slurmctld - Fix holding a pending job sending its accounting record to slurmdbd twice. Holding a large job array whose tasks had been released one at a time could fill the slurmdbd agent queue and cause accounting messages to be discarded.
* sstat - Fix the cpu entry of TRESUsage{In,Out}{Max,Min}Task being printed as a time instead of a task ID.
* Fix configure disabling the acct_gather_profile/hdf5 plugin on systems with HDF5 installed, a regression in 26.11.1.
* Fix select/linear leaking memory on each scheduling attempt for a job with preemption candidates while it is still trying other feature sets.
* Fix slurmctld crash when scontrol reboot runs while a node is being deleted.
* Fix slurmctld use-after-free when scontrol reboot runs while a node is being deleted.
* cgroup/v2 - Fix recording large underflowed RSS values when JobAcctGatherParams=no_file_cache is enabled.
* slurmctld - Fix a possible crash when a QOS Preempt list is changed, or a QOS added, while jobs are scheduled with PreemptType=preempt/qos.
* Fix slurmctld assertion when a non-operator runs sprio with PrivateData=jobs.
* Fix possible slurmctld deadlock when a non-operator runs sprio with PrivateData=jobs and MCSParameters=privatedata.
* Fix possible crash on malformed identity data.
* slurmdbd - Fix sacctmgr load on MySQL and Percona treating the QOS list that a new association inherits from its parents as empty.
* slurmctld,slurmd - Fix a crash while unpacking a job launch request.
* Add SlurmctldParameters=expedited_requeue_node_fail_only to not requeue a job that requested an expedited requeue when it exits with a non-zero status.
* scontrol - Label memory and temporary disk sizes in show slurmd and show config output, and in the job state reason when a memory resize fails, as MiB instead of MB.
* slurmctld - Fix a one byte write before a buffer when a user with no disabled scrontab lines lists their crontab.
* Fix scrontab marking unrelated lines #BAD when a cli_filter plugin rejects an entry that has no #SCRON lines.
* Fix scrontab leaving entries without their #BAD or #DISABLED marker when the crontab does not end in a newline.
* Fix users removed by a coordinator keeping coordinator records.
* Fix a hang reading a TLS RPC larger than the connection input buffer. The remainder of the decrypted record was left in the TLS library and never read, so the RPC waited until MessageTimeout.
* Fix any user being able to view, delete or skip a reservation with no users. CVE-2026-147765.
* Reject --mail-user values that the mail program could treat as an option, a file, or a command.
* Make smail pass the mail recipient to the mail program without shell word splitting or file name expansion. CVE-2026-142536.
* Prevent users who are not operators from renaming themselves. CVE-2026-142539.
* Fix possible crash on corrupt association or QOS usage data. CVE-2026-137133.
* Fix any user being able to get another user's job requeued or killed, and its node drained, with a task launch request. CVE-2026-137132.
* Fix slurmdbd unpacking a message from a client that has not sent persist init.
* Reject a request whose header carries a response list before unpacking it.
* Fix possible daemon crash on a forwarded RPC with a tree depth of zero.
* Fix slurmd forwarding an RPC to other nodes before checking its credential.
* Fix slurmctld, slurmdbd, slurmd and client commands unpacking a request sent without a credential.
* slurmdbd - Fix SQL injection through the WCKey name of a job submitted by a user with no default WCKey. CVE-2026-142537.
* slurmdbd - Fix SQL injection through a WCKey name when it is set as a user's default WCKey, which any user can do for their own. CVE-2026-142538.
* slurmdbd - Refuse account, user and partition names that contain quotes or backslashes when adding accounts and associations. Existing names with these characters can't be used in new associations. CVE-2026-137134.
* Fix PrivateData job visibility under mcs/account to follow the new account after a pending job account change. CVE-2026-142530.
* In runtime/oci, fix privilege escalation via TOCTOU in creating and cleaning up user directories or via running query commands as root instead of as the job user. Each OCI query, kill, and delete command run during cleanup is now killed after 10 seconds. CVE-2026-137130.
* Lua - Fix slurm.to_json(), slurm.to_yaml(), slurm.from_json() and slurm.from_yaml() writing past the end of the Lua stack for deeply nested values. CVE-2026-147769.
* Lua - Report an error instead of overrunning the Lua stack when building a job's string array or spank_job_env field.
* Fix srun failing to launch steps on nodes running an older Slurm version during a rolling upgrade.
* Fix slurmdbd not recording a job from 24.05 that slurmctld saved while its index request to slurmdbd was still pending.
* Fix jobs submitted or resized on 24.05 while slurmdbd was down becoming runaway jobs after an upgrade.

[Upstream changes](https://raw.githubusercontent.com/SchedMD/slurm/slurm-26.11/CHANGELOG/slurm-26.11.md)
