"""Запуск локального стенда из распакованной папки."""
import os
import subprocess
import sys
import venv
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    env = root / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        venv.EnvBuilder(with_pip=True).create(env)

    subprocess.run(
        [str(python), "-m", "pip", "--disable-pip-version-check", "install", "-r", "requirements.txt"],
        cwd=root, check=True,
    )
    return subprocess.call([str(python), "server.py"], cwd=root)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
