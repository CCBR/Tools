#!/usr/bin/env bash
#SBATCH --cpus-per-task=1
#SBATCH --mem={MEMORY}
#SBATCH --time={WALLTIME}
#SBATCH --parsable
#SBATCH -J "{PIPELINE}"
#SBATCH --mail-type=BEGIN,END,FAIL
#SBATCH --output "log/slurm_%j.log"
#SBATCH --error "log/slurm_%j.log"

set -euo pipefail
modules=({MODULES})
if (( ${{#modules[@]}} )); then
    module load "${{modules[@]}}"
fi
{ENV_VARS}

status=0
{RUN_COMMAND} || status=$?

# Summarize Slurm jobs after the workflow exits so cancelled jobs have final states.
workflow_log={WORKFLOW_LOG}
if [[ -z "$workflow_log" ]]; then
    :
elif ! command -v jobby >/dev/null 2>&1; then
    echo "Skipping jobby: command not found" >&2
elif [[ ! -f "$workflow_log" ]]; then
    echo "Skipping jobby: workflow log not found at $workflow_log" >&2
else
    jobby "$workflow_log" --include-completed || echo "jobby exited with status $?" >&2
fi
exit "$status"
