import os
import subprocess

import pytest

from ccbr_tools.shell import shell_run

is_ci = (
    os.environ.get("CI", "false") == "true"
)  # Set CI to false if not in a CI environment


def test_version_flag():
    """Test version flag."""
    version = shell_run("ccbr_tools --version")
    assert version.startswith("ccbr_tools, version ")


@pytest.mark.skipif(is_ci, reason="Skip on CI")
def test_version_cmd():
    """Test version cmd."""
    version = shell_run("ccbr_tools version --debug")
    assert version.startswith("VERSION file path")


def test_help():
    """Test help."""
    assert "Utilities for CCBR Bioinformatics Software" in shell_run("ccbr_tools -h")


def test_help_cite():
    """Test help cite."""
    assert "Print the citation in the desired format" in shell_run("ccbr_tools cite -h")


def test_help_gb2gtf():
    """Test help gb2gtf."""
    assert "Usage: gb2gtf sequence.gb > sequence.gtf" in shell_run("gb2gtf -h")


def test_help_hf():
    """Test help hf."""
    assert "Get Human2Mouse (or Mouse2Human) homolog gene or genelist" in shell_run(
        "hf -h"
    )


def test_help_jobby():
    """Test help jobby."""
    assert "jobby <jobid1> [jobid2 ...] " in shell_run("jobby -h")


def test_help_jobinfo():
    """Test help jobinfo."""
    jobinfo_help = shell_run("jobinfo -h")
    assert (
        "Get HPC usage metadata for a list of slurm jobids on biowulf" in jobinfo_help
    )


def test_help_intersect():
    """Test help intersect."""
    assert "intersect filename1 filename2 f1ColumnIndex F2ColumnIndex" in shell_run(
        "intersect -h"
    )


def test_help_peek():
    """Test help peek."""
    assert "USAGE: peek <file.tsv> [buffer]" in shell_run("peek -h")


@pytest.mark.skipif(is_ci, reason="Skip on CI")
def test_send_email():
    """Test send email."""
    assert "" == shell_run("ccbr_tools send-email -d")


def test_help_send_email():
    """Test help send email."""
    assert "Usage: ccbr_tools send-email [OPTIONS] [TO_ADDRESS] [TEXT]" in shell_run(
        "ccbr_tools send-email -h"
    )


def test_quarto_add(tmp_path, monkeypatch):
    """Run the CLI with a stand-in for the Quarto executable."""
    quarto = tmp_path / "quarto"
    quarto.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    quarto.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    assert shell_run("ccbr_tools quarto-add fnl").splitlines() == [
        "add",
        "CCBR/quarto-fnl",
    ]


def test_install():
    """Warn on stderr without changing the dry-run script on stdout."""
    result = subprocess.run(
        ["ccbr_tools", "install", "champagne", "v0.3.0", "--hpc", "biowulf"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ccbr_tools install is deprecated" in result.stderr
    assert "ccbrpipeliner module release process" in result.stderr
    output = result.stdout
    assert "deprecated" not in output
    assert "mamba activate /" in output
    assert "pip install git+https://github.com/CCBR/CHAMPAGNE.git@v0.3.0" in output
    assert "v0.3.0" in output


def test_install_help():
    """Show the replacement release process in the install help."""
    help_text = shell_run("ccbr_tools install --help")
    assert (
        "Deprecated: use the ccbrpipeliner module release process instead." in help_text
    )
