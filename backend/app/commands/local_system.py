import subprocess

def count_tmux_processes():
    result = subprocess.run(
        ["pgrep", "-fl", "tmux"],
        capture_output=True,
        text=True,
        check=False,
    )

    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return {
        "count": len(lines),
        "processes": lines,
    }