"""Shared download and replication path helpers for the September gate."""

import subprocess


def fetch(url, path):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".partial")
        subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "900",
                        "--output", str(temp), url], check=True)
        temp.replace(path)
    return path


def sequence_path(seq):
    digits = f"{seq:09d}"
    return "/".join([digits[:3], digits[3:6], digits[6:]])
