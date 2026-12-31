# Installation

Follow these steps once to install NenCarta. To open it after installation, use
[Opening NenCarta again](#opening-nencarta-again).

You need the conda package manager, provided by either Miniforge or Miniconda,
and Git, which downloads the NenCarta code. Conda installs Python and NenCarta's
supporting libraries into an **environment**, a separate collection of software
named `nencarta_py312`. You do not need to install Python separately.

The Windows instructions below use a PC with an Intel or AMD 64-bit processor
(also called x64 or x86_64). macOS/Linux differences are included where needed.
The repository's automated tests run on Ubuntu Linux; that workflow does not
verify Windows, macOS, or ARM installations. In particular, the optional Docker
build below targets AMD64, not native ARM.

You need an internet connection during installation and when NenCarta downloads
land cover, streamflows, and forecasts. Docker is only needed for the optional
flood damage feature.

## Before typing commands

Copy each command into the terminal, press **Enter**, and wait until the prompt
returns before running the next command. Run commands in the order shown. The
prompt is the text at the start of the line where you can type, often ending in
`>` on Windows or `$` on macOS/Linux; do not copy a prompt into your command.

Use the terminal described in step 3, rather than Python's interactive window
(which shows `>>>`). If you accidentally opened Python, type `exit()` and press
Enter to return to the terminal. If a command reports an error, resolve it before
continuing; see [Troubleshooting](#troubleshooting).

## 1. Install conda with Miniforge or Miniconda

If conda is already installed, open Command Prompt on Windows or Terminal on
macOS/Linux and run `conda --version`. If it prints a version number, keep your
existing installation and continue to step 2. You only need one conda
installation.

For a new installation, choose either Miniforge or Miniconda. Both provide the
`conda` commands used in the rest of this guide.

### Miniforge

Open the [Miniforge installation instructions](https://github.com/conda-forge/miniforge#install).
Download the installer for your operating system and processor:

* **Windows on Intel/AMD:** choose `Miniforge3-Windows-x86_64.exe`.
* **macOS:** choose the macOS installer for Apple Silicon (`arm64`) or Intel
  (`x86_64`), matching your Mac.
* **Linux:** choose the Linux installer matching your processor, such as
  `x86_64` for Intel/AMD or `aarch64` for ARM.

On Windows, run the downloaded installer, select installation for your own user
account, and keep **Create start menu shortcuts** enabled. Use an installation
folder without spaces or special characters. Leave **Add Miniforge3 to my PATH**
unchecked; Miniforge Prompt makes conda available, and step 3 explains how to
initialize it for regular Command Prompt windows if needed.

On macOS/Linux, follow Miniforge's instructions for running the downloaded
installer. Allow it to initialize conda for your shell, then close and reopen
your terminal.

### Miniconda

Alternatively, download [Miniconda](https://www.anaconda.com/download?installer=miniconda)
for your operating system and processor, then follow Anaconda's
[installation instructions](https://www.anaconda.com/docs/getting-started/installation).
On Windows, run the installer for your user account. On macOS/Linux, allow
the installer to initialize conda for your shell, then close and reopen Terminal.

Miniconda can be used from regular Windows Command Prompt windows once conda is
available and initialized there. On macOS/Linux, use your initialized terminal.
Step 3 explains how to check this and what to do if initialization is needed.

## 2. Install Git

Open the [Git installation page](https://git-scm.com/install/) and select your
operating system. On Windows, download and run the x64 installer. Allow Git to
be used from the command line and other software if the installer asks about
PATH; this lets both the terminal and Python's installer find Git.

On macOS/Linux, follow the instructions for your operating system on that page.
You do not need a GitHub account to download NenCarta's public repository.

## 3. Open a terminal and check the installations

On Windows, open the **Start** menu, search for **Command Prompt**, and open it.
You can use this regular Command Prompt when conda is available there, including
with Miniconda. Open a fresh window after installation so it picks up any
changes to the command search path (PATH).

On macOS/Linux, open **Terminal** after completing conda's shell initialization.

Run these commands one at a time:

```text
conda --version
git --version
```

Each command should print a version number, such as `conda ...` and
`git version ...`. Your version numbers may differ from someone else's.
If `conda` is not recognized in Windows Command Prompt, open **Anaconda Prompt**
for Miniconda or **Miniforge Prompt** for Miniforge from the Start menu. You can
continue in that window. To make conda available in regular Command Prompt
windows, run the following once from that working conda prompt:

```text
conda init cmd.exe
```

Close and reopen Command Prompt, then retry `conda --version`. If conda is
already working in your Command Prompt, you can skip this initialization step.
Conda's [shell initialization documentation](https://docs.conda.io/projects/conda/en/stable/commands/init.html)
explains that initialization is specific to each shell and takes effect after
restarting it. On macOS/Linux, use the installer's shell initialization for your
terminal's shell, such as Bash or Zsh, and reopen Terminal.

Use the same working terminal window for the remaining installation steps.
If either version check still fails, see [Troubleshooting](#troubleshooting).

## 4. Choose where to keep NenCarta and download it

For a concrete starting location, use your user account's home folder.
On Windows, in Command Prompt (or the working conda prompt from step 3), run:

```bat
cd /d "%USERPROFILE%"
```

On macOS/Linux, run this instead:

```bash
cd ~
```

The `cd` command changes the terminal's current folder. To use another existing
folder on Windows, use `cd /d "C:\your chosen folder"`, replacing the example
path with the folder's actual path. Keep quotation marks around paths containing
spaces. These Windows folder commands use Command Prompt (`cmd.exe`) syntax.
If you use Windows Terminal, select its **Command Prompt** profile for these
examples.

Download the repository (the folder containing NenCarta's source code):

```text
git clone https://github.com/jlgutenson/nencarta.git
```

Git creates a new folder named `nencarta` inside your current folder. Wait for
the download to finish, then enter that new folder:

```text
cd nencarta
```

If you started in your home folder, NenCarta is now in a folder such as
`C:\Users\YourName\nencarta` on Windows. Make a note of its location; you will
need it for the optional Docker build. `YourName` represents your Windows
account name and is not text to type literally.

Check the folder's contents with `dir` on Windows or `ls` on macOS/Linux. You
should see `environment.yaml`, `pyproject.toml`, and `Dockerfile.prod`, along
with other files and folders. Keep the terminal in this folder through step 7.

## 5. Create and activate the Python environment

Run this from the NenCarta repository folder:

```text
conda env create -f environment.yaml
```

Conda reads the environment file and installs Python 3.12 and the supporting
libraries. Solving the environment, downloading packages, and installing them
can take several minutes. Wait for the command to finish and the prompt to
return.

Then activate the environment:

```text
conda activate nencarta_py312
```

The prompt normally now starts with `(nencarta_py312)`, indicating which
environment is active. You can also check it with:

```text
python --version
conda env list
```

Python should report `Python 3.12.x` (with an actual number in place of `x`).
In the environment list, an asterisk (`*`) should mark `nencarta_py312` as active.
Keep this environment active for every command below.

## 6. Install ARC and Curve2Flood

NenCarta uses the Automated Rating Curve (ARC) and Curve2Flood models. Install
them with the following commands, one at a time:

```text
python -m pip install --no-deps "git+https://github.com/MikeFHS/automated-rating-curve.git"
python -m pip install --no-deps "git+https://github.com/MikeFHS/curve2flood.git"
```

`python -m pip` uses the package installer belonging to the active Python
environment. The `--no-deps` option is intentional: conda already installed the
supporting libraries, including the geospatial libraries, from
`environment.yaml`. Wait for each installation to finish without an error.

## 7. Install NenCarta and check dependencies

Still in the repository folder with `nencarta_py312` active, run:

```text
python -m pip install --no-deps .
```

Include the final period (`.`). It means "install the package from the current
folder." After installation finishes, check that the installed packages'
declared requirements are satisfied:

```text
python -m pip check
```

The expected result is `No broken requirements found.` If pip reports missing
or incompatible packages, resolve those messages before continuing. This check
verifies declared dependencies; the next step checks that NenCarta starts.

## 8. Check the command and open the GUI

Run:

```text
flood-mapping -h
```

You should see help text listing `json`, `cli`, and `gui` as commands. Then
open NenCarta's graphical user interface (GUI):

```text
flood-mapping gui
```

A configuration window should appear. Keep the terminal open while using it;
the terminal may remain occupied until you close the GUI window.

Installation provides the software. To run a simulation, you also need a
digital elevation model (DEM) and a matching stream network. See
[Usage](usage.md) for the required inputs and ways to run NenCarta, or follow
one of the walkthroughs with downloadable input data:

* [Eastern Kentucky / National Water Model](test_case_conus.md).
* [White River, Indiana / RFC Replace and Route](test_case_rfc.md).
* [Esmeraldas River, Ecuador / GEOGLOWS](test_case_oconus.md).

## Opening NenCarta again

After closing the terminal or restarting your computer, open **Command Prompt**
on Windows or **Terminal** on macOS/Linux, using a shell where conda works as
checked in step 3. Anaconda Prompt and Miniforge Prompt also work on Windows.
Run:

```text
conda activate nencarta_py312
flood-mapping gui
```

Activate the environment in each new terminal session. You do not need to
repeat the clone, environment creation, or installation commands, and you do
not need to be in the repository folder just to launch the installed GUI.
Close the GUI when finished; you can then close the terminal. If you want to
keep the terminal open for other work, `conda deactivate` leaves the environment.

## Direct and indirect economic consequences (optional)

The `estimate_direct_economic_consequences` and `estimate_indirect_economic_consequences`
feature uses Go-Consequences and the National Structure Inventory to estimate direct building
and contents damage in the coterminous United States.
Complete the NenCarta installation above, then follow these additional
steps if you want this feature.

### 1. Install and start Docker

Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), following
the instructions for [Windows](https://docs.docker.com/desktop/setup/install/windows-install/),
[macOS](https://docs.docker.com/desktop/setup/install/mac-install/), or
[Linux](https://docs.docker.com/desktop/setup/install/linux/). On Linux, an
existing Docker Engine installation can also be used.

On Windows, follow Docker's requirements for WSL 2 and hardware virtualization
when using its WSL 2 backend, and restart the computer if instructed. Use
**Linux containers**, since the Go-Consequences image is based on Debian Linux.

After installation, open Docker Desktop and wait until its engine is running.
Open a fresh terminal as described in step 3 above, then run:

```text
docker info
```

This should display information about both the Docker client and server without
a connection error. On Linux with Docker Engine, make sure the daemon is
running and your user can run Docker commands.

### 2. Build the Go-Consequences image

The supplied `Dockerfile.prod` downloads Linux AMD64 Go tooling. The build below
targets Intel/AMD 64-bit systems. A native ARM build, including Apple Silicon,
would require changes to that Dockerfile; it is not covered by this walkthrough.

Return to the NenCarta repository folder. If you followed the home-folder
example above, use this on Windows:

```bat
cd /d "%USERPROFILE%\nencarta"
```

Or this on macOS/Linux:

```bash
cd ~/nencarta
```

If you chose another location, change to that location instead. Confirm that
`Dockerfile.prod` is in this folder with `dir` (Windows) or `ls` (macOS/Linux).
The Dockerfile clones [USACE/go-consequences](https://github.com/USACE/go-consequences)
from GitHub during the build. Build the image:

```text
docker build --progress=plain --file Dockerfile.prod -t go-consequences:latest .
```

Include the final period: it tells Docker to use the current folder as its
build context. Keep `indirect_economic_consequences.go` in the NenCarta repository:
the build copies it into its builder stage and compiles it against the cloned
Go-Consequences module.
This first build
downloads software and compiles Go-Consequences and NenCarta's ECAM helper,
so it can take several minutes. Wait for it to finish without an error.

Then confirm that Docker has the image:

```text
docker image inspect go-consequences:latest
```

You should see JSON describing the image, rather than a "No such image" error.
Keep the name `go-consequences:latest`; NenCarta uses it when starting containers.
This confirms that the image exists; a simulation exercises consequence
estimation with actual inputs.

### 3. Enable direct economic consequences in NenCarta

Keep Docker running whenever you estimate consequences. Activate
`nencarta_py312` and open the GUI as described above. On the **Go Consequences**
tab, check **Estimate direct economic consequences with Go-Consequences**
(`estimate_direct_economic_consequences`). For JSON configurations,
set `"estimate_direct_economic_consequences": true` in the watershed's settings. The
[Kentucky test case](test_case_conus.md) walks through a run with building impacts.

Build the image once; opening NenCarta again does not require rebuilding it.
Rebuild after changing the Dockerfile or NenCarta's Go helper.

### 4. Enable indirect economic consequences (optional)

On **Go Consequences**, also check **Estimate indirect economic consequences
with ECAM**. Both options must be enabled. In JSON or a Python dictionary, use:

```json
{
  "estimate_direct_economic_consequences": true,
  "estimate_indirect_economic_consequences": true
}
```

For CLI runs, provide both `--estimate_direct_economic_consequences` and
`--estimate_indirect_economic_consequences`. The indirect option defaults to false.
An image built before this feature was added must be rebuilt with the command
above; the new image contains `/usr/local/bin/nencarta-ecam` alongside the original
direct-consequences executable. The direct entrypoint is unchanged.

Rebuild the image after updating NenCarta's ECAM helper. Its handling of nonzero
ECAM exit codes (skip the county and record the reason) is compiled into that binary.

Internet access is needed for county-wide NSI inventories, Census TIGERweb county
boundaries, and the ECAM service. Results appear in
`<output_dir>/<name>/Consequences`; see the
[method and output description](methods.md#indirect-economic-consequences).

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `conda` is not recognized or `conda: command not found` | Reopen Command Prompt or Terminal after installation. On Windows, if it still fails, open Anaconda Prompt for Miniconda or Miniforge Prompt for Miniforge; use that window or run `conda init cmd.exe` there and reopen regular Command Prompt. On macOS/Linux, complete shell initialization using your installer's instructions and reopen Terminal. |
| `git` is not recognized or `git: command not found` | Close and reopen the terminal after installing Git. If it still fails, revisit the [Git installation instructions](https://git-scm.com/install/) and make sure Git is available on PATH. Retry `git --version` before continuing. |
| Git says the destination path `nencarta` already exists | If this is the repository you already cloned, enter it with `cd nencarta` and check for `environment.yaml`. Otherwise choose a different parent folder for the clone. Keep any existing files. |
| Conda cannot find `environment.yaml`, or pip says the folder is not installable | You are probably in the wrong folder. Change to the cloned repository and use `dir` or `ls` to check that `environment.yaml` and `pyproject.toml` are present. |
| Conda says the `nencarta_py312` environment already exists | Reinstall the conda environment. If `nencarta_py312` is active, run `conda deactivate` first. Remove the existing environment with `conda env remove -n nencarta_py312`, then return to the NenCarta repository folder and repeat steps 5–8 above, starting with [Create and activate the Python environment](#5-create-and-activate-the-python-environment). This recreates the environment and reinstalls ARC, Curve2Flood, and NenCarta. |
| Conda activation asks you to run `conda init` | For Windows Command Prompt, run `conda init cmd.exe` from a prompt where conda works, then close and reopen Command Prompt. For macOS/Linux, initialize your terminal's shell using your installer's instructions and reopen Terminal. Retry activation; see [conda init](https://docs.conda.io/projects/conda/en/stable/commands/init.html). |
| `flood-mapping` is not recognized or not found | Run `conda activate nencarta_py312` in this terminal. If it still fails, return to the repository folder and repeat step 7, checking the installation output for errors. |
| `python -m pip check` reports missing or incompatible requirements | Confirm that `nencarta_py312` is active and that environment creation and both model installations completed successfully. Keep the full output when asking for help; it identifies the packages involved. |
| The GUI fails to open, although the help command works | Keep the terminal's error output. GUI startup also requires a working graphical desktop and Qt libraries; command-line help alone does not verify those. A remote server without a graphical desktop can use the `json` or `cli` commands described in [Usage](usage.md). |
| Docker cannot connect to the daemon, or `docker info` has no working server section | Start Docker Desktop and wait for its engine, or start Docker Engine on Linux. Retry `docker info` before building or estimating consequences. |
| Docker cannot find `Dockerfile.prod` | Change to the NenCarta repository folder and check that the file is present before rerunning the build command. |
| Docker reports `No such image: go-consequences:latest` | Complete the image build and check its output for errors. Confirm that the tag is exactly `go-consequences:latest` and that you are using the same Docker engine for the build and simulation. |

If you still need help, include your operating system and processor type, the
command you ran, and the full terminal error text in a
[GitHub issue](https://github.com/jlgutenson/nencarta/issues). Remove API keys,
passwords, and other credentials before sharing output.
