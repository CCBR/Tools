"""
Run Nextflow workflows in local and HPC environments.

Functions:
- init(output, pipeline_name='pipeline', **kwargs)
    Initialize the launch directory by copying the system default config files.
- run(nextfile_path, mode="local", **kwargs)
    Run a Nextflow workflow.
- cache_images(nextfile_path, **kwargs)
    List or prepare a workflow's container images.
"""

import json
import os
import pathlib
import re
import shlex
import subprocess
from collections.abc import Mapping, Sequence

from ..pkg_util import msg_box
from ..templates import use_template
from .hpc import Cluster, get_hpc
from .util import copy_config

_MANIFEST_BLOCK = re.compile(r"^\s*manifest\s*\{")
_MANIFEST_FIELD = re.compile(
    r"""^\s*(?P<key>[A-Za-z_]\w*)\s*=\s*
    (?P<quote>['"])(?P<value>(?:(?!(?P=quote))[^\\\n])*)(?P=quote)\s*$
    """,
    re.VERBOSE,
)


def _config_line(
    line: str,
    in_block_comment: bool,
    multiline_quote: str | None,
) -> tuple[str, int, bool, str | None]:
    """Strip comments and count braces outside quoted strings."""
    code = []
    depth_change = 0
    quote = None
    index = 0
    while index < len(line):
        char = line[index]
        following = line[index + 1 : index + 2]
        if multiline_quote:
            if line.startswith(multiline_quote, index):
                multiline_quote = None
                index += 3
            elif char == "\\":
                index += 2
            else:
                index += 1
            continue
        if in_block_comment:
            if char == "*" and following == "/":
                in_block_comment = False
                index += 2
                continue
        elif quote:
            code.append(char)
            if char == "\\":
                index += 1
                if index < len(line):
                    code.append(line[index])
            elif char == quote:
                quote = None
        elif line.startswith(("'''", '"""'), index):
            multiline_quote = line[index : index + 3]
            index += 3
            continue
        elif char in {"'", '"'}:
            quote = char
            code.append(char)
        elif char == "/" and following == "/":
            break
        elif char == "/" and following == "*":
            in_block_comment = True
            index += 2
            continue
        else:
            code.append(char)
            depth_change += (char == "{") - (char == "}")
        index += 1
    return "".join(code), depth_change, in_block_comment, multiline_quote


def get_manifest(config_path: str | os.PathLike[str]) -> dict[str, str]:
    """Read literal fields from the first top-level ``manifest {}`` block.

    Supports top-level fields written as single-line, single- or double-quoted
    assignments without escapes or interpolation. Ordinary ``//`` and ``/* */``
    comments and nested blocks are ignored. This is not a Groovy parser and
    does not evaluate other Groovy syntax or resolve includes or profiles.

    Returns an empty dict if there is no supported manifest. Read errors
    propagate; an unclosed manifest block raises ``ValueError``.
    """
    config = pathlib.Path(config_path).read_text(encoding="utf-8")
    fields = {}
    depth = 0
    config_depth = 0
    in_manifest = False
    in_block_comment = False
    multiline_quote = None
    pending_field = None
    for line in config.splitlines():
        code, depth_change, in_block_comment, multiline_quote = _config_line(
            line, in_block_comment, multiline_quote
        )
        if not in_manifest:
            if config_depth == 0 and _MANIFEST_BLOCK.match(code):
                in_manifest = True
                depth = depth_change
                if depth == 0:
                    return fields
            else:
                config_depth += depth_change
            continue
        stripped = code.strip()
        if pending_field and stripped:
            if not stripped.startswith(
                (".", "?.", "*.", "::", "+", "-", "*", "/", "%", "&&", "||")
            ):
                fields[pending_field[0]] = pending_field[1]
            pending_field = None
        if depth == 1 and (match := _MANIFEST_FIELD.fullmatch(code)):
            value = match["value"]
            if match["quote"] == "'" or not re.search(r"\$(?:\{|[A-Za-z_])", value):
                pending_field = (match["key"], value)
        depth += depth_change
        if depth == 0:
            if pending_field:
                fields[pending_field[0]] = pending_field[1]
            return fields
    if in_manifest:
        raise ValueError(f"Unclosed manifest block in {config_path}")
    return fields


def init(output, repo_base, pipeline_name="pipeline"):
    """Initialize the launch directory by copying the system default config files"""
    output_dir = output if isinstance(output, pathlib.Path) else pathlib.Path(output)
    msg_box(f"Initializing {pipeline_name} in {output_dir}")
    (output_dir / "log/").mkdir(parents=True, exist_ok=True)
    paths = ("nextflow.config", "conf/", "assets/")
    copy_config(paths, repo_base=repo_base, outdir=output_dir)


def cache_images(
    nextfile_path: str | os.PathLike[str],
    *,
    profile: str | None = None,
    destination: str | os.PathLike[str] | None = None,
    dry_run: bool = False,
) -> list[str]:
    """Return sorted, unique container references or resolved image paths.

    Nextflow and the selected container engine must be available on PATH.
    By default, use the detected Biowulf or FRCE profile, or ``singularity``
    elsewhere. Pass ``profile`` to select a different profile explicitly.
    When ``dry_run`` is true, list image references without pulling them;
    otherwise, let Nextflow reuse or pull images and report their paths.
    ``destination`` is passed as ``--sif-cache``, which Nextflow sets as
    ``params.sifCache``: the pipeline must map this parameter to the Nextflow image cache. It does not set the engine's
    internal download cache or bypass the shared image library.

    Raises:
        OSError: Nextflow could not be started.
        RuntimeError: Inspection failed or did not return valid container data.
    """
    if profile is None:
        cluster = get_hpc()
        profile = (
            cluster.name
            if cluster and cluster.name in {"biowulf", "frce"}
            else "singularity"
        )
    command = [
        "nextflow",
        "inspect",
        os.fspath(nextfile_path),
        "-profile",
        profile,
        "-format",
        "json",
    ]
    if destination is not None:
        cache_dir = pathlib.Path(destination).expanduser().resolve()
        command.append(f"--sif-cache={cache_dir}")
    if not dry_run:
        command.append("-concretize")

    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as error:
        # Nextflow can report an error on stdout instead of stderr.
        detail = "\n".join(filter(None, (error.stderr, error.stdout))).strip()
        raise RuntimeError(f"Nextflow inspection failed: {detail or error}") from error

    try:
        processes = json.loads(result.stdout)["processes"]
        if not isinstance(processes, list):
            raise TypeError("expected a list of processes")
        images = set()
        for process in processes:
            if not isinstance(process, dict):
                raise TypeError("expected a process object")
            image = process.get("container")
            if image is not None and not isinstance(image, str):
                raise TypeError("expected a container reference string")
            if image:
                images.add(image)
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"Invalid Nextflow inspection output: {error}") from error
    if not images:
        raise RuntimeError("Nextflow inspection did not report any containers.")
    return sorted(images)


def _prepare_args(
    args: Sequence[str], mode: str, force_all: bool, hpc: Cluster | None
) -> list[str]:
    """Merge launcher-managed flags without re-parsing other argument values."""
    profiles = set()
    forwarded = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "-profile" or arg.startswith("-profile="):
            if "=" in arg:
                value = arg.split("=", 1)[1]
            else:
                index += 1
                value = args[index] if index < len(args) else ""
            if not value or value.startswith("-") or not all(value.split(",")):
                raise ValueError("-profile requires a non-empty profile list")
            profiles.update(value.split(","))
        elif force_all and (arg == "-resume" or arg.startswith("-resume=")):
            if (
                arg == "-resume"
                and index + 1 < len(args)
                and not args[index + 1].startswith("-")
            ):
                index += 1
        else:
            forwarded.append(arg)
        index += 1
    if mode == "slurm":
        profiles.add("slurm")
    if hpc:
        profiles.add(hpc.name)
    if not force_all and not any(
        arg == "-resume" or arg.startswith("-resume=") for arg in forwarded
    ):
        forwarded.append("-resume")
    if profiles:
        forwarded.extend(["-profile", ",".join(sorted(profiles))])
    return forwarded


def run(
    nextfile_path: str | os.PathLike[str],
    mode: str = "local",
    force_all: bool = False,
    pipeline_name: str | None = None,
    nextflow_args: Sequence[str] | None = None,
    debug: bool = False,
    hpc: Cluster | None = None,
    hpc_modules: str = "nextflow",
    hpc_walltime: str = "1-00:00:00",
    hpc_memory: str = "1G",
    *,
    cwd: str | os.PathLike[str] | None = None,
    preview: bool = True,
    wait: bool = False,
    hpc_partition: str | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    """
    Runs a Nextflow workflow with support for local or SLURM (HPC) execution modes.

    Args:
        nextfile_path (str): Path to the Nextflow workflow file (main.nf), or GitHub repo (CCBR/CHAMPAGNE).
        mode (str, optional): Execution mode, either "local" or "slurm". Defaults to "local".
        force_all (bool, optional): If True, disables the Nextflow '-resume' flag to force all processes to rerun. Defaults to False.
        pipeline_name (str, optional): Name of the pipeline for reporting/logging. Defaults to None.
        nextflow_args (list, optional): Additional command-line arguments for Nextflow. Defaults to None.
        debug (bool, optional): If True, prints commands without executing them. Defaults to False.
        hpc (object, optional): HPC environment object, used for SLURM execution and module loading. Defaults to result of `~ccbr_tools.pipeline.hpc.get_hpc()`.
        hpc_modules (str, optional): Name(s) of modules to load for Nextflow execution on HPC. Defaults to "nextflow".
        hpc_walltime (str, optional): Walltime for SLURM job submission. Defaults to "1-00:00:00".
        hpc_memory (str, optional): Memory allocation for SLURM job submission. Defaults to "1G".
        cwd (path-like, optional): Launch directory, without changing the caller's working directory.
        preview (bool, optional): Run an automatic preview before execution. Defaults to True.
            An explicit '-preview' always runs locally, including in SLURM mode.
        wait (bool, optional): Wait for the SLURM driver job to finish. Defaults to False.
        hpc_partition (str, optional): SLURM partition for the driver job.
        env (mapping, optional): Environment variable overrides, applied after cluster defaults
            to previews, local execution, and the SLURM driver without changing os.environ.
            For example, `{"NXF_VER": "25.10.0"}` selects the Nextflow version.

    Behavior:
        - Constructs the Nextflow command with appropriate arguments and profiles.
        - Adds or removes the '-resume' flag based on force_all.
        - For SLURM mode, submits a driver via sbatch with ANSI logging disabled
          by default. An explicit Nextflow ANSI flag overrides the default.
        - For local mode, optionally loads modules and environment variables before running Nextflow.
        - Shows a preview of the pipeline execution before running.
        - Supports generic SLURM clusters without requiring a recognized HPC environment.
        - Preserves argument boundaries, repeated options, and values beginning with '-'.
        - Raises subprocess.CalledProcessError for preview, execution, or submission failure.
        - Executes the constructed command (unless debug is True).

    See also:
        - `~ccbr_tools.pipeline.hpc.get_hpc`: Retrieves the HPC environment object.
        - `~ccbr_tools.templates.use_template`: Generates files from templates.
    """
    if mode not in {"local", "slurm"}:
        raise ValueError(f"mode {mode} not recognized")
    nextfile_path = os.fspath(nextfile_path)
    launch_dir = pathlib.Path(cwd) if cwd is not None else pathlib.Path.cwd()
    if hpc is None:
        hpc = get_hpc()
    if not pipeline_name:
        pipeline_name = "CCBR-nxf" if nextfile_path.endswith(".nf") else nextfile_path
    args = _prepare_args(nextflow_args or (), mode, force_all, hpc)
    nextflow_command = shlex.join(["nextflow", "run", nextfile_path, *args])
    module_command = (
        f"module load {shlex.join(shlex.split(hpc_modules))}"
        if hpc and hpc_modules
        else ":"
    )
    environment = hpc.env_vars() if hpc else ""
    for key, value in (env or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"Invalid environment variable name: {key!r}")
        environment += f"\nexport {key}={shlex.quote(value)}"
    setup = f"set -euo pipefail\n{module_command}\n{environment}\n"
    explicit_preview = "-preview" in args
    if preview and not explicit_preview:
        preview_command = nextflow_command + " -preview"
        msg_box("Pipeline Preview", errmsg=preview_command)
        if not debug:
            subprocess.run(
                ["bash", "-c", setup + preview_command], cwd=launch_dir, check=True
            )

    if mode == "slurm" and not explicit_preview:
        has_ansi_option = any(
            arg in {"-ansi-log", "-ansi"} or arg.startswith(("-ansi-log=", "-ansi="))
            for arg in args
        )
        if not has_ansi_option:
            nextflow_command += " -ansi-log false"
        slurm_filename = "submit_slurm.sh"
        (launch_dir / "log").mkdir(exist_ok=True)
        use_template(
            slurm_filename,
            output_filepath=launch_dir / slurm_filename,
            MEMORY=hpc_memory,
            WALLTIME=hpc_walltime,
            PIPELINE=pipeline_name,
            MODULES=shlex.join(shlex.split(hpc_modules)) if hpc else "",
            ENV_VARS=environment,
            RUN_COMMAND=nextflow_command,
            WORKFLOW_LOG='"${NXF_LOG_FILE:-.nextflow.log}"',
        )
        run_command = ["sbatch"]
        if wait:
            run_command.append("--wait")
        if hpc_partition:
            run_command.append(f"--partition={hpc_partition}")
        run_command.append(slurm_filename)
        msg_box("Slurm batch job", errmsg=shlex.join(run_command))
    else:
        run_command = ["bash", "-c", setup + nextflow_command]

    msg_box("Nextflow command", errmsg=nextflow_command)
    if not debug:
        subprocess.run(run_command, cwd=launch_dir, check=True)
