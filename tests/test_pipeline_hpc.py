import io
import os
import subprocess
import sys

import pytest

from ccbr_tools.pipeline.hpc import get_hpc, get_hpcname
from ccbr_tools.shell import shell_run


def test_hpc_biowulf():
    """Test hpc biowulf."""
    hpc = get_hpc(debug="biowulf")
    assert hpc
    assert hpc.name == "biowulf"
    assert hpc.singularity_sif_dir == "/data/CCBR_Pipeliner/SIFs"
    assert hpc.__repr__().startswith(
        "<class 'ccbr_tools.pipeline.hpc.Biowulf'>({'name': 'biowulf'"
    )
    assert "mamba activate /" in hpc.CONDA_ACTIVATE


def test_hpc_frce():
    """Test hpc frce."""
    hpc = get_hpc(debug="frce")
    assert hpc
    assert hpc.name == "frce"
    assert hpc.singularity_sif_dir == "/mnt/projects/CCBR-Pipelines/SIFs"
    assert "mamba activate " in hpc.CONDA_ACTIVATE


def test_hpc_none():
    """Test hpc none."""
    hpc = get_hpc(debug=" ")
    assert not any([hpc, hpc.name, hpc.singularity_sif_dir])


@pytest.mark.parametrize("cluster", [" ", "biowulf", "frce"])
def test_env_vars_leave_engine_cache_unset(cluster):
    """Cluster setup is valid shell and leaves the engine's cache to the module."""
    hpc = get_hpc(debug=cluster)
    env = {k: v for k, v in os.environ.items() if not k.endswith("_CACHEDIR")}
    result = subprocess.run(
        [
            "bash",
            "-eu",
            "-c",
            (
                f"{hpc.env_vars()}\n"
                'printf "%s|%s" "${SINGULARITY_CACHEDIR-unset}" "${APPTAINER_CACHEDIR-unset}"'
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.stdout == "unset|unset"


def _write_spooker(directory):
    directory.mkdir(parents=True)
    spooker = directory / "spooker"
    spooker.write_text("#!/usr/bin/env bash\n")
    spooker.chmod(0o755)
    return spooker


def _env_path(command, path):
    return subprocess.run(
        ["bash", "-eu", "-c", f'{command}\nprintf "%s" "$PATH"'],
        check=True,
        capture_output=True,
        text=True,
        env={"PATH": path},
    ).stdout


@pytest.mark.parametrize("cluster", ["biowulf", "frce"])
def test_env_vars_find_spooker_for_direct_launch(tmp_path, monkeypatch, cluster):
    """A launcher run without the module finds spooker from its own install."""
    launcher_dir = tmp_path / "pipeline install;$HOME" / "bin"
    scripts_dir = tmp_path / "python env" / "bin"
    monkeypatch.setattr(sys, "argv", [str(launcher_dir / "pipeline")])
    monkeypatch.setattr(
        "ccbr_tools.pipeline.hpc.sysconfig.get_path", lambda name: str(scripts_dir)
    )
    hpc = get_hpc(debug=cluster)
    assert hpc.env_vars() == ""

    _write_spooker(scripts_dir)
    assert _env_path(hpc.env_vars(), "/usr/bin:/bin") == f"/usr/bin:/bin:{scripts_dir}"

    _write_spooker(launcher_dir)
    command = hpc.env_vars()
    assert _env_path(command, "/usr/bin:/bin") == f"/usr/bin:/bin:{launcher_dir}"
    module_bin = tmp_path / "module bin"
    _write_spooker(module_bin)
    assert _env_path(command, f"{module_bin}:/bin") == f"{module_bin}:/bin"


def test_hpcname_type():
    """Test hpcname type."""
    hpcname = get_hpcname()
    assert isinstance(hpcname, str), "Expected hpcname to be a string"


def test_hpcname_expected_values():
    """Test hpcname expected values."""
    hpcname = get_hpcname().strip().lower()
    if hpcname:
        assert hpcname in ["biowulf", "frce", "helix"], f"Unexpected hpcname: {hpcname}"


def test_hpcname_print_output():
    """Test hpcname print output."""
    captured = io.StringIO()
    sys.stdout = captured
    print(get_hpcname())
    sys.stdout = sys.__stdout__

    printed = captured.getvalue().strip()
    expected = get_hpcname().strip()
    assert printed == expected, (
        f"Printed output '{printed}' != return value '{expected}'"
    )


@pytest.mark.skipif(
    bool(get_hpcname()), reason="get_hpcname prints a name when it detects a cluster"
)
def test_hpcname_cli():
    """Test hpcname cli."""
    out = shell_run("get_hpcname", shell=True, capture_output=True, text=True).strip()
    assert not out


if __name__ == "__main__":
    print(get_hpc(debug="biowulf").__repr__())
