"""Set up an isolated environment and start the launcher."""

import os
from pathlib import Path
import subprocess
import sys
import venv


ROOT = Path(__file__).resolve().parents[1]


def main():
    if sys.version_info < (3,11):
        print('Python 3.11 or newer is required.',file=sys.stderr)
        return 1
    environment = ROOT/'.venv'
    python = environment / ('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    try:
        if not python.is_file():
            print('Creating .venv...',flush=True)
            venv.EnvBuilder(with_pip=True).create(environment)
        subprocess.run([python,'-m','pip','--disable-pip-version-check','install','--quiet','-r',ROOT/'requirements.txt'],
                       cwd=ROOT,check=True)
    except (OSError,subprocess.CalledProcessError) as error:
        print(f'Setup failed: {error}\nCheck that Python includes venv and that pip can access your package index.',file=sys.stderr)
        return 1
    return subprocess.run([python,'-X','utf8',ROOT/'launcher.py',*sys.argv[1:]],cwd=ROOT).returncode


if __name__=='__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
