"""
Classes for working with different HPC clusters.

Use [](`~ccbr_tools.pipeline.hpc.get_hpc`) to retrieve an HPC Cluster instance,
which contains default attributes for supported clusters.
"""

import os
import pathlib
import re
import shlex
import shutil
import sys
import sysconfig

from ..shell import shell_run
from .cache import get_sif_cache_dir


class Cluster:
    """
    Base class for an HPC cluster - evaluates to None

    Attributes:
        name (str): The name of the cluster.
        modules (dict): A dictionary containing the modules installed on the cluster.
            The keys are the module names and the values are the corresponding versions.
        singularity_sif_dir (str): The directory where Singularity SIF files are stored.
        env_vars (callable): A method that returns shell commands to set up the cluster environment.
    """

    SPOOK_DIR = pathlib.Path("/tmp/spook")

    def __init__(self):
        self.name = None

    def env_vars(self) -> str:
        """Return shell commands that set up the cluster environment.

        The container engine's internal cache (``APPTAINER_CACHEDIR`` or
        ``SINGULARITY_CACHEDIR``) is intentionally left at the cluster module's
        per-user default. Pipelines configure Nextflow's shared image library
        (``libraryDir``) and writable image cache (``cacheDir``) instead.
        Use the ``env`` argument of `~ccbr_tools.pipeline.nextflow.run` to
        override environment variables for a specific run.

        Command-line tools such as ``spooker`` normally come from the
        ``ccbrpipeliner`` module. If a pipeline's launcher is called directly
        without the module, append the directory where ``spooker`` was installed
        alongside the running ``ccbr_tools``, without cluster-specific paths.

        Returns:
            str: Shell commands to run before launching a pipeline.
        """
        scripts_dir = _ccbr_tools_scripts_dir()
        if not scripts_dir:
            return ""
        return (
            "if ! command -v spooker >/dev/null 2>&1; then "
            f'export PATH="$PATH":{shlex.quote(str(scripts_dir))}; fi'
        )

    def __repr__(self):
        dict_with_props = dict(
            self.__dict__, singularity_sif_dir=self.singularity_sif_dir
        )
        return f"{self.__class__}({dict_with_props})"

    def __bool__(self):
        return bool(self.name)

    __nonzero__ = __bool__

    def spook(self, file, subdir=None):
        """Inspect the HPC execution environment."""
        dest_dir = self.SPOOK_DIR / subdir if subdir else self.SPOOK_DIR
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(file, dest_dir)
        return dest_dir / file.name

    @property
    def singularity_sif_dir(self):
        """Singularity sif dir."""
        return get_sif_cache_dir(hpc=self.name)

    @staticmethod
    def create_hpc(debug=False):
        """Create hpc."""
        hpc_options = {
            "biowulf": Biowulf,
            "frce": FRCE,
            "gha": GitHubActions,
            "unknown": Cluster,
        }
        hpc_name = get_hpcname() if not debug else debug
        return hpc_options.get(hpc_name, Cluster)()


class Biowulf(Cluster):
    """
    The Biowulf cluster -- child of [](`~ccbr_tools.pipeline.hpc.Cluster`)

    Attributes:
        name (str): The name of the cluster.
        modules (dict): A dictionary mapping module names to their corresponding commands.
        singularity_sif_dir (str): The directory path for Singularity SIF files.
        env_vars (callable): A method that returns shell commands to set up the cluster environment.
    """

    GROUP = "CCBR_Pipeliner"
    PIPELINES_HOME = pathlib.Path("/data/CCBR_Pipeliner/Pipelines")
    TOOLS_HOME = pathlib.Path("/data/CCBR_Pipeliner/Tools")
    CONDA_ACTIVATE = "MAMBA_ROOT_PREFIX='/data/CCBR_Pipeliner/db/PipeDB/miniforge3/' && mamba activate /data/CCBR_Pipeliner/db/PipeDB/miniforge3/envs/py3.11-8 2>/dev/null || true"
    SPOOK_DIR = pathlib.Path("/data/CCBR_Pipeliner/userdata_staging")

    def __init__(self):
        super().__init__()
        self.name = "biowulf"

    # def spook(self, file, subdir=None):
    #     dest_dir = self.SPOOK_DIR / subdir if subdir else self.SPOOK_DIR
    #     dest_dir.mkdir(parents=True, exist_ok=True)
    #     outfile = dest_dir / file.name
    #     try:
    #         shell_run(f"spook -f {file} -d {dest_dir} --nosubfolder", capture_output=False)
    #     except subprocess.CalledProcessError as err:
    #         outfile = super().spook(file, subdir=subdir)
    #         warnings.warn(f"Error running spook, copying file instead. Original error: {repr(err)}")
    #     return outfile


class FRCE(Cluster):
    """
    The FRCE cluster -- child of [](`~ccbr_tools.pipeline.hpc.Cluster`)

    Attributes:
        name (str): The name of the cluster.
        modules (dict): A dictionary mapping module names to their corresponding commands.
        singularity_sif_dir (str): The directory path for Singularity SIF files.
        env_vars (callable): A method that returns shell commands to set up the cluster environment.
    """

    GROUP = "nci-frederick-ccbr-pipelines"
    PIPELINES_HOME = pathlib.Path("/mnt/projects/CCBR-Pipelines/pipelines")
    TOOLS_HOME = pathlib.Path("/mnt/projects/CCBR-Pipelines/tools")
    CONDA_ACTIVATE = "MAMBA_ROOT_PREFIX='/mnt/projects/CCBR-Pipelines/resources/miniconda3/' && mamba activate py311 2>/dev/null || true"
    SPOOK_DIR = pathlib.Path(
        "/mnt/projects/CCBR-Pipelines/pipelines/userdata/ccbrpipeliner"
    )

    def __init__(self):
        super().__init__()
        self.name = "frce"


class GitHubActions(Cluster):
    SPOOK_DIR = pathlib.Path("tests/data/spooker")

    def __init__(self):
        super().__init__()
        self.name = "gha"


def _ccbr_tools_scripts_dir():
    """Find the directory containing the ``spooker`` installed with ccbr_tools.

    Checks the launcher's directory first, since ``pip install --target`` puts
    console scripts next to the pipeline's own entry point, then the running
    interpreter's scripts directory.
    """
    candidates = []
    if sys.argv and sys.argv[0]:
        candidates.append(pathlib.Path(sys.argv[0]).resolve().parent)
    candidates.append(pathlib.Path(sysconfig.get_path("scripts")))
    for directory in candidates:
        spooker = directory / "spooker"
        if spooker.is_file() and os.access(spooker, os.X_OK):
            return directory
    return None


def get_hpc(debug=False):
    """
    Returns an instance of the High-Performance Computing (HPC) cluster based on the specified HPC name.

    If the HPC is not known or supported, an instance of the base `Cluster` class is returned.

    Args:
        debug (bool, optional): If True, uses `debug` as the HPC name. Defaults to False.

    Returns:
        cluster (Cluster): An instance of the HPC cluster.

    See Also:
        `~ccbr_tools.pipeline.hpc.Cluster.create_hpc`: The base class for HPC clusters.

    Examples:
        >>> get_hpc()
        >>> get_hpc(debug=True)
    """
    return Cluster.create_hpc(debug=debug)


def get_hpcname():
    """
    Get the HPC name using scontrol

    Returns:
        hpcname (str): The HPC name  (biowulf, frce, or an empty string)
    """
    scontrol_out = scontrol_show()
    hpc = scontrol_out.get("ClusterName", "")
    if hpc == "fnlcr":
        hpc = "frce"
    if not hpc:  # check hostname
        hostname = shell_run("hostname", shell=True, capture_output=True, text=True)
        if "helix" in hostname:
            hpc = "helix"
    return hpc


def scontrol_show():
    """
    Run `scontrol show config` and parse the output as a dictionary

    Returns:
        scontrol_dict (dict): dictionary containing the output of `scontrol show config`
    """
    scontrol_dict = {}
    scontrol_out = shell_run(
        "scontrol show config", shell=True, capture_output=True, text=True, check=False
    )
    if len(scontrol_out) > 0:
        for line in scontrol_out.split("\n"):
            line_split = line.split("=")
            if len(line_split) > 1:
                scontrol_dict[line_split[0].strip()] = line_split[1].strip()
    return scontrol_dict


def list_modules():
    """
    Get the list of loaded modules using `module list`

    Returns:
        loaded_modules (str): The output of `module list`
    """
    return shell_run("bash -c 'module list'", check=False)


def parse_modules(ml_output):
    """
    Parse the output of `module list` to extract module names and versions
    Args:
        ml_output (str): The output of `module list`
    Returns:
        modules (dict): A dictionary containing module names and their versions
    Example:
        >>> ml_output = "1) module_name/version"
        >>> parse_modules(ml_output)
        {'module_name': 'version'}
        >>> parse_modules(list_modules())
        {'module_name': 'version', ...}
    """
    modules = {}
    # Pattern to match entries like:
    # 1) snakemake/7 -> snakemake/7.32.4
    # 2) ccbrpipeliner/8
    pattern = re.compile(r"\d+\)\s+([\w\-]+)/([\w\-.]+)(?:\s+->\s+[\w\-]+/([\w\-.]+))?")

    for match in pattern.finditer(ml_output):
        name = match.group(1)
        short_version = match.group(2)
        resolved_version = match.group(3)
        modules[name] = resolved_version if resolved_version else short_version

    return modules


def is_loaded(module="ccbrpipeliner"):
    """
    Check whether a module is loaded

    Args:
        module (str): The name of the module to check (default: "ccbrpipeliner")

    Returns:
        is_loaded (bool): True if the module is loaded, False otherwise
    """
    return module in list_modules()


def main():
    """Run the CLI."""
    HPC = get_hpcname()
    print(f"{HPC}")


if __name__ == "__main__":
    main()
