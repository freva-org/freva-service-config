#!/usr/bin/env bash
# The image's check (local-build.sh --check runs `healthchecks`; the
# entrypoint has brought the node up by then): jane submits a job, it must
# finish with exit status 0 and leave its output.
set -euo pipefail

cd /tmp
out=/tmp/healthcheck.out
# shellcheck disable=SC2016 # expands in the job, not here
id=$(runuser -u jane -- /opt/pbs/bin/qsub -j oe -o "$out" -- \
    /bin/sh -c 'echo "hello from $(hostname)"')
echo "healthchecks: submitted job $id"

for _ in $(seq 120); do
    info=$(/opt/pbs/bin/qstat -x -f "$id" 2>/dev/null || true)
    if grep -q "job_state = F" <<<"$info"; then
        status=$(sed -n 's/^ *Exit_status = //p' <<<"$info")
        if [ "$status" != 0 ]; then
            echo "healthchecks: job $id ended with exit status ${status:-unknown}" >&2
            exit 1
        fi
        for _ in $(seq 10); do
            [ -s "$out" ] && break
            sleep 1
        done
        grep -q "hello from" "$out"
        echo "healthchecks: job $id finished: $(cat "$out")"
        exit 0
    fi
    sleep 1
done
echo "healthchecks: job $id did not finish in 120 s" >&2
/opt/pbs/bin/qstat -f "$id" >&2 || true
exit 1
