import json
import os
import pathlib
import shutil
import subprocess
from unittest.mock import Mock

import pytest

from ccbr_tools.pipeline.hpc import FRCE, Biowulf, Cluster, GitHubActions, get_hpcname
from ccbr_tools.pipeline.nextflow import cache_images, get_manifest, init, run
from ccbr_tools.shell import exec_in_context


def test_get_manifest_reads_top_level_literals(tmp_path):
    config = tmp_path / "nextflow.config"
    config.write_text(
        """\
/*
manifest {
    name = 'commented'
}
*/
profiles {
    test {
        manifest {
            name = 'profile override'
        }
    }
}
manifest { // pipeline metadata
    name = 'CCBR/PIPELINE' // pipeline name.
    description = "Analyze {samples} and 'reads' // locally" // comment
    homePage = "https://example.org/pipeline"
    // version = 'commented'
    version = '1.2.3' // release
    dynamic = "${params.value}"
    computed = 'prefix' + suffix
    nested {
        name = 'not a top-level field'
    }
}
""",
        encoding="utf-8",
    )
    assert get_manifest(config) == {
        "name": "CCBR/PIPELINE",
        "description": "Analyze {samples} and 'reads' // locally",
        "homePage": "https://example.org/pipeline",
        "version": "1.2.3",
    }


def test_get_manifest_skips_multiline_and_interpolated_values(tmp_path):
    config = tmp_path / "nextflow.config"
    config.write_text(
        """\
params.description = '''
    \\'\\'\\'
    manifest {
        name = 'not the real pipeline'
    }
'''
manifest {
    name = 'prefix' + 'suffix'
    name = 'pipeline' + suffix
    description = "Analyze ${params.samples}"
    homePage = 'https://example.org/pipeline'
}
""",
        encoding="utf-8",
    )
    assert get_manifest(config) == {"homePage": "https://example.org/pipeline"}


def test_get_manifest_missing_or_unclosed(tmp_path):
    config = tmp_path / "nextflow.config"
    with pytest.raises(FileNotFoundError):
        get_manifest(config)
    config.write_text("params {\n    name = 'not a manifest'\n}\n", encoding="utf-8")
    assert get_manifest(config) == {}
    config.write_text("manifest {\n    name = 'pipeline'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unclosed manifest block"):
        get_manifest(config)
    config.write_text(
        "manifest {}\nparams {\n    name = 'not a manifest'\n}\n", encoding="utf-8"
    )
    assert get_manifest(config) == {}


def test_get_manifest_skips_multiline_chained_literals(tmp_path):
    config = tmp_path / "nextflow.config"
    config.write_text(
        """\
manifest {
    name = 'pipeline'
        .toUpperCase()
    description = 'computed'
        /* explanation */ ?.trim()
    version = '1.2.3'
}
""",
        encoding="utf-8",
    )
    assert get_manifest(config) == {"version": "1.2.3"}


@pytest.mark.parametrize(
    ("cluster", "profile"),
    [
        (Biowulf, "biowulf"),
        (FRCE, "frce"),
        (GitHubActions, "singularity"),
        (Cluster, "singularity"),
    ],
)
def test_cache_images_dry_run(monkeypatch, cluster, profile):
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.get_hpc", cluster)
    inspect = Mock(
        return_value=Mock(
            stdout=json.dumps(
                {
                    "processes": [
                        {"container": "example/z:1"},
                        {},
                        {"container": "example/a:1"},
                        {"container": "example/z:1"},
                        {"container": None},
                    ]
                }
            )
        )
    )
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.subprocess.run", inspect)

    assert cache_images(pathlib.Path("main file.nf"), dry_run=True) == [
        "example/a:1",
        "example/z:1",
    ]
    inspect.assert_called_once_with(
        ["nextflow", "inspect", "main file.nf", "-profile", profile, "-format", "json"],
        check=True,
        capture_output=True,
        text=True,
    )


def test_cache_images_destination(tmp_path, monkeypatch):
    destination = tmp_path / "custom cache"
    inspect = Mock(
        return_value=Mock(stdout='{"processes":[{"container":"/images/example.sif"}]}')
    )
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.subprocess.run", inspect)
    detect = Mock()
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.get_hpc", detect)

    assert cache_images("main.nf", profile="apptainer", destination=destination) == [
        "/images/example.sif"
    ]
    detect.assert_not_called()
    inspect.assert_called_once_with(
        [
            "nextflow",
            "inspect",
            "main.nf",
            "-profile",
            "apptainer",
            "-format",
            "json",
            f"--sif_cache={destination}",
            "-concretize",
        ],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("stdout", "message"),
    [
        ("not JSON", "Invalid Nextflow inspection output"),
        ('{"processes":null}', "Invalid Nextflow inspection output"),
        ('{"processes":[null]}', "expected a process object"),
        ('{"processes":[{"container":42}]}', "expected a container reference string"),
        ('{"processes":[{"container":null}]}', "did not report any containers"),
    ],
)
def test_cache_images_invalid_inspection(monkeypatch, stdout, message):
    inspect = Mock(return_value=Mock(stdout=stdout))
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.subprocess.run", inspect)
    with pytest.raises(RuntimeError, match=message):
        cache_images("main.nf", profile="singularity")


def test_cache_images_reports_nextflow_failure(monkeypatch):
    error = subprocess.CalledProcessError(1, ["nextflow"], output="Cannot pull image")
    monkeypatch.setattr(
        "ccbr_tools.pipeline.nextflow.subprocess.run", Mock(side_effect=error)
    )
    with pytest.raises(RuntimeError, match="Cannot pull image") as failure:
        cache_images("main.nf", profile="singularity")
    assert failure.value.__cause__ is error


def test_cache_images_with_nextflow(tmp_path, monkeypatch):
    """Inspect a workflow and resolve a cached image without accessing a registry."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        profile, engine = "singularity", "singularity"
        assert shutil.which("nextflow"), "Nextflow setup is required in GitHub Actions"
    elif get_hpcname() == "biowulf":
        profile, engine = "biowulf", "apptainer"
        if not shutil.which("nextflow"):
            pytest.skip("Load the Nextflow module to run this test on Biowulf")
    else:
        pytest.skip(
            "Nextflow cache integration is tested on GitHub Actions and Biowulf"
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NXF_OFFLINE", "true")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cached_image = cache_dir / "example.org-cache-test-1.img"
    # Nextflow checks that the cached file exists; it never runs the image.
    cached_image.touch()
    workflow = tmp_path / "main.nf"
    workflow.write_text(
        """
        process CACHE_TEST {
            container 'docker://example.org/cache-test:1'
            script:
            'true'
        }
        workflow {
            CACHE_TEST()
        }
        """
    )
    (tmp_path / "nextflow.config").write_text(
        f"""
        params.sif_cache = null
        profiles {{
            {profile} {{
                {engine}.enabled = true
                {engine}.cacheDir = params.sif_cache
            }}
        }}
        """
    )

    assert cache_images(workflow, dry_run=True) == ["docker://example.org/cache-test:1"]
    assert cache_images(workflow, destination=cache_dir) == [str(cached_image)]


def test_init(tmp_path, data_dir):
    """Test init."""
    init(
        output=tmp_path,
        repo_base=lambda f: data_dir / "pipeline" / f,
        pipeline_name="test_pipeline",
    )
    assert (tmp_path / "log").exists()
    assert (tmp_path / "nextflow.config").exists()
    assert (tmp_path / "conf").exists()
    assert (tmp_path / "assets").exists()


def test_nextflow_basic():
    """Test nextflow basic."""
    output = exec_in_context(run, nextfile_path="CCBR/CHAMPAGNE", debug=True)
    assert "nextflow run CCBR/CHAMPAGNE" in output and "-resume" in output


def test_nextflow_forceall():
    """Test nextflow forceall."""
    output = exec_in_context(
        run, nextfile_path="CCBR/CHAMPAGNE", debug=True, force_all=True
    )
    assert "nextflow run CCBR/CHAMPAGNE" in output and "-resume" not in output


@pytest.mark.parametrize(
    "hpc, modules", [(Biowulf(), "nextflow/25"), (FRCE(), "nextflow")]
)
def test_nextflow_hpc(hpc, modules, monkeypatch):
    """Test nextflow hpc."""
    process = Mock()
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.subprocess.run", process)
    run("CCBR/CHAMPAGNE", hpc=hpc, hpc_modules=modules, preview=False)
    script = process.call_args.args[0][2]
    assert f"module load {modules}\n" in script
    assert hpc.env_vars() in script
    assert f"-profile {hpc.name}" in script


@pytest.mark.parametrize("mode", ["local", "slurm"])
@pytest.mark.parametrize("cluster", [Biowulf, FRCE])
def test_nextflow_hpc_env_overrides(tmp_path, monkeypatch, mode, cluster):
    """Preview and workflow get env overrides but not a launcher-set engine cache."""
    launch_dir = tmp_path / "analysis directory"
    launch_dir.mkdir()
    monkeypatch.chdir(launch_dir)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executables = {
        "module": "#!/usr/bin/env bash\nexit 0\n",
        "nextflow": (
            "#!/usr/bin/env bash\n"
            'printf "%s|%s|%s\\n" "$NXF_VER" "${SINGULARITY_CACHEDIR-unset}" '
            '"${APPTAINER_CACHEDIR-unset}" >> env.log\n'
        ),
        "sbatch": '#!/usr/bin/env bash\nexec bash "$1"\n',
    }
    for name, script in executables.items():
        executable = bin_dir / name
        executable.write_text(script)
        executable.chmod(0o755)
    monkeypatch.delenv("BASH_FUNC_module%%", raising=False)
    monkeypatch.delenv("SINGULARITY_CACHEDIR", raising=False)
    monkeypatch.delenv("APPTAINER_CACHEDIR", raising=False)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    run("main.nf", mode=mode, hpc=cluster(), env={"NXF_VER": "25.10.0"})
    assert (launch_dir / "env.log").read_text().splitlines() == [
        "25.10.0|unset|unset"
    ] * 2


def test_nextflow_slurm(tmp_path):
    """Test nextflow slurm."""
    current_wd = pathlib.Path.cwd()
    try:
        os.chdir(tmp_path)
        out = exec_in_context(
            run, nextfile_path="CCBR/CHAMPAGNE", debug=True, hpc=Biowulf(), mode="slurm"
        )
        slurm_txt = (tmp_path / "submit_slurm.sh").read_text()
    finally:
        os.chdir(current_wd)
    assert "sbatch submit_slurm.sh" in out
    assert "nextflow run CCBR/CHAMPAGNE" in slurm_txt
    assert "modules=(nextflow)" in slurm_txt
    assert '#SBATCH -J "CCBR/CHAMPAGNE"' in slurm_txt


def test_nextflow_preview_error(tmp_path, data_dir_rel, monkeypatch):
    """Test nextflow preview error."""
    executable = tmp_path / "nextflow"
    executable.write_text("#!/usr/bin/env bash\nexit 1\n")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    current_wd = pathlib.Path.cwd()
    try:
        os.chdir(tmp_path)
        with pytest.raises(subprocess.CalledProcessError) as err:
            exec_in_context(
                run,
                nextfile_path=str(data_dir_rel / "nextflow" / "main.nf"),
                debug=False,
                mode="local",
                hpc=Cluster(),
            )
    finally:
        os.chdir(current_wd)
    assert err.value.returncode == 1
    assert (
        f"nextflow run {data_dir_rel / 'nextflow' / 'main.nf'} -resume -preview"
        in err.value.cmd[2]
    )


def test_argument_boundaries_and_environment(tmp_path, monkeypatch):
    """Run a fake binary to verify argv, cwd, and environment in both launches."""
    executable = tmp_path / "nextflow"
    executable.write_text(
        "#!/usr/bin/env python\nimport json, os, sys\n"
        "with open('calls.jsonl', 'a') as out:\n"
        "    out.write(json.dumps([sys.argv[1:], os.environ['CACHE']]) + '\\n')\n"
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CACHE", "parent")
    current_wd = pathlib.Path.cwd()
    args = [
        "-c",
        "one config",
        "-c",
        "two config",
        "--value",
        "--foo bar",
        "--negative",
        "-1",
        "--literal=$(touch unwanted)",
        "--empty",
        "",
        "-profile=singularity",
        "-profile",
        "test",
        "-resume",
        "session",
    ]
    run(
        "main file.nf",
        cwd=tmp_path,
        hpc=Cluster(),
        nextflow_args=args,
        env={"CACHE": "private cache; $HOME"},
    )
    calls = [
        json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()
    ]
    expected = [
        "run",
        "main file.nf",
        *args[:-5],
        "-resume",
        "session",
        "-profile",
        "singularity,test",
    ]
    assert calls == [
        [expected + ["-preview"], "private cache; $HOME"],
        [expected, "private cache; $HOME"],
    ]
    assert not (tmp_path / "unwanted").exists()
    assert pathlib.Path.cwd() == current_wd
    assert os.environ["CACHE"] == "parent"


@pytest.mark.parametrize(
    "resume", [[], ["-resume"], ["-resume", "old"], ["-resume=old"]]
)
def test_force_all_resume_forms(resume):
    """Remove explicit resume sessions while leaving unrelated arguments intact."""
    out = exec_in_context(
        run,
        "main.nf",
        hpc=Cluster(),
        debug=True,
        force_all=True,
        nextflow_args=[*resume, "--value", "kept"],
    )
    assert "-resume" not in out
    assert "--value kept" in out


@pytest.mark.parametrize(
    "args", [["-profile"], ["-profile="], ["-profile", "-preview"], ["-profile=a,"]]
)
def test_invalid_profiles(args):
    """Reject malformed profiles rather than consuming another option."""
    with pytest.raises(ValueError, match="-profile requires"):
        run("main.nf", hpc=Cluster(), nextflow_args=args, debug=True)


def test_slurm_options_and_explicit_preview(tmp_path, monkeypatch):
    """Generic clusters support submission controls; explicit previews stay local."""
    process = Mock()
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.subprocess.run", process)
    run(
        "main.nf",
        cwd=tmp_path,
        mode="slurm",
        hpc=Cluster(),
        preview=False,
        wait=True,
        hpc_partition="student",
        hpc_walltime="12:00:00",
        hpc_memory="4G",
        pipeline_name="RENEE",
        env={"CACHE": "private cache"},
    )
    process.assert_called_once_with(
        ["sbatch", "--wait", "--partition=student", "submit_slurm.sh"],
        cwd=tmp_path,
        check=True,
    )
    script = (tmp_path / "submit_slurm.sh").read_text()
    assert "#SBATCH --time=12:00:00" in script
    assert "#SBATCH --mem=4G" in script
    assert "export CACHE='private cache'" in script
    assert "modules=()" in script
    assert "-profile slurm" in script
    assert 'workflow_log="${NXF_LOG_FILE:-.nextflow.log}"' in script
    process.reset_mock()
    run(
        "main.nf", cwd=tmp_path, mode="slurm", hpc=Cluster(), nextflow_args=["-preview"]
    )
    process.assert_called_once()
    assert process.call_args.args[0][:2] == ["bash", "-c"]
    assert "-ansi-log" not in process.call_args.args[0][2]


@pytest.mark.parametrize("preview", [True, False])
@pytest.mark.parametrize("mode", ["local", "slurm"])
def test_failures_propagate(tmp_path, monkeypatch, preview, mode):
    """Never return success after a failed preview, workflow, or submission."""
    process = Mock(side_effect=subprocess.CalledProcessError(9, "failed"))
    monkeypatch.setattr("ccbr_tools.pipeline.nextflow.subprocess.run", process)
    with pytest.raises(subprocess.CalledProcessError):
        run("main.nf", cwd=tmp_path, hpc=Cluster(), preview=preview, mode=mode)
    process.assert_called_once()


def test_invalid_mode_and_environment(tmp_path):
    """Validate inputs before writing a script or launching processes."""
    with pytest.raises(ValueError, match="mode invalid"):
        run("main.nf", mode="invalid", cwd=tmp_path)
    with pytest.raises(ValueError, match="Invalid environment variable"):
        run("main.nf", hpc=Cluster(), env={"INVALID;": "value"}, cwd=tmp_path)
    assert not (tmp_path / "submit_slurm.sh").exists()


def test_slurm_script_execution(tmp_path, monkeypatch):
    """Execute the generated driver through a fake sbatch, including job failure."""
    nextflow = tmp_path / "nextflow"
    nextflow.write_text(
        "#!/usr/bin/env python\nimport json, os, sys\n"
        "from pathlib import Path\n"
        "Path('driver.json').write_text(json.dumps([sys.argv[1:], os.environ['CACHE']]))\n"
        "sys.exit(9 if '--fail' in sys.argv else 0)\n"
    )
    sbatch = tmp_path / "sbatch"
    sbatch.write_text(
        '#!/usr/bin/env bash\nfor arg; do script="$arg"; done\nexec bash "$script"\n'
    )
    for executable in [nextflow, sbatch]:
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    run(
        "main file.nf",
        cwd=tmp_path,
        mode="slurm",
        hpc=Cluster(),
        preview=False,
        wait=True,
        nextflow_args=["--value", "--foo bar"],
        env={"CACHE": "cache with spaces; $HOME"},
    )
    assert json.loads((tmp_path / "driver.json").read_text()) == [
        [
            "run",
            "main file.nf",
            "--value",
            "--foo bar",
            "-resume",
            "-profile",
            "slurm",
            "-ansi-log",
            "false",
        ],
        "cache with spaces; $HOME",
    ]
    with pytest.raises(subprocess.CalledProcessError) as error:
        run(
            "main.nf",
            cwd=tmp_path,
            mode="slurm",
            hpc=Cluster(),
            preview=False,
            wait=True,
            nextflow_args=["--fail"],
            env={"CACHE": "test"},
        )
    assert error.value.returncode == 9


@pytest.mark.parametrize(
    "ansi_args",
    [
        ["-ansi-log", "true"],
        ["-ansi-log=true"],
        ["-ansi"],
        ["-ansi=true"],
    ],
)
def test_slurm_preserves_explicit_ansi_logging(tmp_path, ansi_args):
    run(
        "main.nf",
        cwd=tmp_path,
        mode="slurm",
        hpc=Cluster(),
        debug=True,
        nextflow_args=ansi_args,
    )
    script = (tmp_path / "submit_slurm.sh").read_text()
    assert f"nextflow run main.nf {' '.join(ansi_args)} " in script
    assert "-ansi-log false" not in script


def test_setup_failure_stops_execution(tmp_path):
    """Cluster setup errors must not be hidden by a successful workflow command."""
    hpc = Cluster()
    hpc.name = "test"
    hpc.env_vars = lambda: "false"
    with pytest.raises(subprocess.CalledProcessError) as error:
        run("main.nf", cwd=tmp_path, hpc=hpc, hpc_modules="", preview=False)
    assert error.value.returncode == 1


if __name__ == "__main__":
    test_nextflow_slurm()
