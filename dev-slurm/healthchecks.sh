#!/usr/bin/env bash
# The image's check (local-build.sh --check runs `healthchecks`; the
# entrypoint has brought the node up by then): jane submits a job, it must
# finish with exit code 0 and leave its output, and accounting must know it.
set -euo pipefail

cd /tmp
# shellcheck disable=SC2016 # expands in the job, not here
id=$(runuser -u jane -- sbatch --parsable --output=/tmp/healthcheck-%j.out \
    --wrap 'echo "hello from $(hostname)"')
id=${id%%;*}
echo "healthchecks: submitted job $id"

for _ in $(seq 120); do
    state=$(sacct --noheader --parsable2 --allocations --jobs="$id" \
        --format=State,ExitCode 2>/dev/null | head -n1)
    case $state in
        COMPLETED\|0:0)
            grep -q "hello from" "/tmp/healthcheck-$id.out"
            echo "healthchecks: job $id completed: $(cat "/tmp/healthcheck-$id.out")"
            exit 0;;
        FAILED*|CANCELLED*|TIMEOUT*|NODE_FAIL*|OUT_OF_MEMORY*|COMPLETED*)
            echo "healthchecks: job $id ended as $state" >&2
            exit 1;;
    esac
    sleep 1
done
echo "healthchecks: job $id did not finish in 120 s" >&2
squeue --jobs="$id" >&2 || true
exit 1
