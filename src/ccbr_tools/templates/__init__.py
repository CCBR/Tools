"""
Template files for CCBR Tools.

### Templates

- `submit_slurm.sh` -- slurm submission script template. After `RUN_COMMAND`
  exits, `jobby` summarizes the Slurm jobs in `WORKFLOW_LOG`, a Bash expression
  for the Nextflow or Snakemake log path. Leave `WORKFLOW_LOG` empty to skip `jobby`.
- `mkdocs-fnl` - theme for websites built with mkdocs material.
- `pkgdown-fnl` - theme for R package websites built with pkgdown.

### Quarto extensions

#### fnl

Quarto HTML format with FNL branding guidelines

In an existing Quarto project, run `ccbr_tools quarto-add fnl` (which runs
`quarto add CCBR/quarto-fnl`), then modify your `_quarto.yml` as shown below.
This requires Quarto on your PATH and network access to GitHub.
To start a new document with example content instead, run
`quarto use template CCBR/quarto-fnl`.

```yaml
website:
...
page-footer:
    background: black
    foreground: white
    center: |
        Created by the
        [CCR Collaborative Bioinformatics Resource](https://github.com/CCBR)

format: fnl-html
```
"""

import importlib.resources
import subprocess


def read_template(template_name):
    """
    Read a template file

    Args:
        template_name (str): Name of the template file

    Returns:
        template (str): Contents of the template file

    Examples:
        >>> read_template("submit_slurm.sh")
    """

    template_files = importlib.resources.files(__package__)
    template_path = template_files / template_name
    with open(template_path, "rt") as template_file:
        template = template_file.read()
    return template


def use_template(template_name, output_filepath=None, **kwargs: str):
    """
    Uses a template, formats variables, and writes it to a file.

    Args:
        template_name (str): The name of the template to use.
        output_filepath (str, optional): The filepath to save the output file. If not provided, it will be written to `template_name` in the current working directory.
        **kwargs (str, optional): Keyword arguments to fill in the template variables.

    Raises:
        FileNotFoundError: If the template file is not found.
        IOError: If there is an error writing the output file.

    Examples:
       >>> use_template("submit_slurm.sh", output_filepath="./submit_slurm.sh", MEMORY='1G', WALLTIME="1-00:00:00", PIPELINE="CCBR_nxf", MODULES="ccbrpipeliner nextflow", ENV_VARS="", RUN_COMMAND="nextflow run main.nf -stub", WORKFLOW_LOG=".nextflow.log")
    """
    template_str = read_template(template_name)
    if not output_filepath:
        output_filepath = template_name
    with open(output_filepath, "wt") as outfile:
        outfile.write(template_str.format(**kwargs))


def get_quarto_extensions() -> list[str]:
    """
    List Quarto extensions documented by CCBR Tools.

    Returns:
        extensions (list): List of quarto extension names to use with [](`~ccbr_tools.templates.use_quarto_ext`)

    Examples:
        ```{python}
        from ccbr_tools.templates import get_quarto_extensions
        get_quarto_extensions()
        ```
    """
    return ["fnl"]


def use_quarto_ext(ext_name: str) -> None:
    """
    Use a Quarto extension from the CCBR GitHub organization.

    Runs `quarto add CCBR/quarto-{ext_name}` in the current directory.

    Args:
        ext_name (str): The name of the Quarto extension (e.g. "fnl" for CCBR/quarto-fnl).

    Raises:
        FileNotFoundError: If Quarto is not installed or is not on PATH.
        subprocess.CalledProcessError: If the quarto command fails.

    Examples:
        >>> use_quarto_ext("fnl")
    """
    subprocess.run(
        ["quarto", "add", f"CCBR/quarto-{ext_name}"],
        check=True,
    )
