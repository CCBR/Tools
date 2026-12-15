import os
import pathlib
import subprocess

import pytest

from ccbr_tools.pipeline.hpc import get_hpc
from ccbr_tools.templates import read_template, use_quarto_ext, use_template


def test_read_template():
    """Test read template."""
    template_str = read_template("submit_slurm.sh")
    assert template_str.startswith("#!/usr/bin/env bash")
    assert "{RUN_COMMAND} || status=$?" in template_str


def test_use_template(tmp_path):
    """Test use template."""
    out_filepath = tmp_path / "test.sh"
    use_template(
        "submit_slurm.sh",
        output_filepath=out_filepath,
        WALLTIME="4-00:00:00",
        MEMORY="1G",
        PIPELINE="CCBR_nxf",
        MODULES="ccbrpipeliner nextflow",
        ENV_VARS="export HELLO=WORLD",
        RUN_COMMAND="nextflow run main.nf -stub",
        WORKFLOW_LOG=".nextflow.log",
    )
    template_str = out_filepath.read_text()
    assert '#SBATCH -J "CCBR_nxf"' in template_str
    assert "#SBATCH --time=4-00:00:00" in template_str
    assert "modules=(ccbrpipeliner nextflow)" in template_str
    assert 'module load "${modules[@]}"' in template_str
    assert "export HELLO=WORLD" in template_str
    assert "nextflow run main.nf -stub" in template_str


def render_submit_slurm(tmp_path, run_command, workflow_log):
    """Render submit_slurm.sh for running in tmp_path."""
    script = tmp_path / "submit_slurm.sh"
    use_template(
        "submit_slurm.sh",
        output_filepath=script,
        WALLTIME="1:00:00",
        MEMORY="1G",
        PIPELINE="CCBR_pipeline",
        MODULES="",
        ENV_VARS="",
        RUN_COMMAND=run_command,
        WORKFLOW_LOG=workflow_log,
    )
    return script


@pytest.mark.parametrize(
    ("workflow_status", "jobby_status"), [(0, 0), (3, 0), (0, 5), (3, 5)]
)
def test_submit_slurm_runs_jobby_after_workflow(
    tmp_path, workflow_status, jobby_status
):
    """Test that jobby summarizes the run without changing its exit status."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {
        "workflow": "echo workflow >> calls.txt\nmkdir -p .snakemake/log\n"
        "touch .snakemake/log/run.snakemake.log\n"
        f"exit {workflow_status}",
        "jobby": f'echo "jobby $*" >> calls.txt\nexit {jobby_status}',
    }.items():
        exe = bin_dir / name
        exe.write_text(f"#!/usr/bin/env bash\n{body}\n")
        exe.chmod(0o755)
    script = render_submit_slurm(
        tmp_path, "workflow", '"$(ls -t .snakemake/log/*.snakemake.log | head -n 1)"'
    )
    result = subprocess.run(
        ["bash", script],
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == workflow_status
    assert (tmp_path / "calls.txt").read_text().splitlines() == [
        "workflow",
        "jobby .snakemake/log/run.snakemake.log --include-completed",
    ]
    assert ("jobby exited with status 5" in result.stderr) == bool(jobby_status)


@pytest.mark.parametrize(
    ("workflow_log", "message"),
    [("", ""), ("missing.log", "Skipping jobby: command not found")],
)
def test_submit_slurm_skips_jobby(tmp_path, workflow_log, message):
    """Test that jobby is skipped without failing the batch job."""
    script = render_submit_slurm(tmp_path, "true", workflow_log)
    result = subprocess.run(
        ["bash", script],
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert result.stderr.strip() == message


@pytest.mark.parametrize("workflow_status", [0, 3])
def test_submit_slurm_skips_jobby_when_workflow_log_is_missing(
    tmp_path, workflow_status
):
    """Test that a missing log skips jobby and preserves the workflow status."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    workflow = bin_dir / "workflow"
    workflow.write_text(f"#!/usr/bin/env bash\nexit {workflow_status}\n")
    workflow.chmod(0o755)
    jobby = bin_dir / "jobby"
    jobby.write_text("#!/usr/bin/env bash\necho invoked >> jobby-calls.txt\n")
    jobby.chmod(0o755)
    script = render_submit_slurm(tmp_path, "workflow", "missing.log")

    result = subprocess.run(
        ["bash", script],
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )

    assert result.returncode == workflow_status
    assert result.stderr.strip() == (
        "Skipping jobby: workflow log not found at missing.log"
    )
    assert not (tmp_path / "jobby-calls.txt").exists()


def generate_slurm_template():
    """Generate a sample SLURM template for testing."""
    hpc = get_hpc(debug="biowulf")
    use_template(
        "submit_slurm.sh",
        output_filepath="tests/data/templates/submit_slurm.sh",
        WALLTIME="1-00:00:00",
        MEMORY="1G",
        PIPELINE="CCBR_nxf",
        MODULES=hpc.modules["nxf"],
        ENV_VARS=hpc.env_vars,
        RUN_COMMAND="nextflow run main.nf -stub",
        WORKFLOW_LOG=".nextflow.log",
    )


def test_use_template_blanks(tmp_path):
    """Test use template blanks."""
    out_filepath = tmp_path / "test.sh"
    with pytest.raises(KeyError) as exc_info:
        use_template(
            "submit_slurm.sh",
            output_filepath=out_filepath,
        )
    assert str(exc_info.value) == "'MEMORY'"


def test_use_quarto_ext(tmp_path):
    """Test use quarto ext."""
    current_wd = pathlib.Path.cwd()
    try:
        os.chdir(tmp_path)
        use_quarto_ext("fnl")
        ext_dir = pathlib.Path("_extensions") / "fnl"
        assert ext_dir.is_dir()
        assert len(os.listdir(ext_dir)) > 1
        assert (ext_dir / "_extension.yml").is_file()
    finally:
        os.chdir(current_wd)


def test_use_quarto_ext_error():
    """Test use quarto ext error."""
    with pytest.raises(FileNotFoundError) as exc_info:
        use_quarto_ext("not_a_real_extension")
    assert str(exc_info.value).startswith("not_a_real_extension does not exist")
