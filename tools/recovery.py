"""Back up stopped Compose services or restore a snapshot into empty volumes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

# Run inside a networkless container. Archive regular files and directories only.
ARCHIVER = """
from pathlib import Path
import os, sys, tarfile

base = Path('/volumes')
action, group = sys.argv[1:]
roots = ['data'] if group == 'data' else ['keys', 'certs', 'config', 'data/tokens']
if action == 'backup':
    if not (base/'data/db.sqlite3').is_file() or not (base/'keys/django').is_file():
        raise SystemExit('Missing database or key')
    with tarfile.open(fileobj=sys.stdout.buffer, mode='w|gz') as archive:
        for root in roots:
            folder = base/root
            for path in folder.rglob('*'):
                name = path.relative_to(base).as_posix()
                if group == 'data' and (name.startswith('data/tokens/') or
                                        name in ('data/tokens', 'data/worker.heartbeat')):
                    continue
                if path.is_symlink() or not path.is_file():
                    continue
                archive.add(path, arcname=name, recursive=False)
elif action == 'check':
    if any(path.is_symlink() or not path.is_dir() for path in base.rglob("*")):
        raise SystemExit('Restore requires empty volumes')
else:
    with tarfile.open(fileobj=sys.stdin.buffer, mode='r|gz') as archive:
        for member in archive:
            name = member.name
            if (not member.isfile() or '..' in Path(name).parts or
                    not any(name.startswith(root + '/') for root in roots) or
                    (group == 'data' and name.startswith('data/tokens/'))):
                raise SystemExit('Invalid archive member')
            dest = base/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                raise SystemExit('Duplicate file')
            archive.extract(member, base, filter='data')
            dest.chmod(0o600)
    for root in ('data', 'keys'):
        folder = base/root
        os.chown(folder, 10001, 10001)
        for path in folder.rglob('*'):
            os.chown(path, 10001, 10001)
"""


def digest(path: Path) -> str:
    """Compute a SHA-256 digest without loading a snapshot into RAM."""
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def main() -> None:
    """Use the current Compose project and refuse live or in-place restores."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    compose = ["docker", "compose"]
    if subprocess.check_output([*compose, "ps", "-q"]).strip():
        raise SystemExit("Stop the Compose stack first.")
    config = json.loads(subprocess.check_output([*compose, "config", "--format", "json"]))
    cmd = ["docker", "run", "--rm", "-i", "--network", "none", "--user", "0:0"]
    for key in ("data", "keys", "certs", "config"):
        volume = config["volumes"][key]["name"]
        subprocess.run(["docker", "volume", "inspect", volume], check=True, stdout=subprocess.DEVNULL)
        mode = "ro" if args.action == "backup" else "rw"
        cmd.extend(["-v", f"{volume}:/volumes/{key}:{mode}"])
    image = config["services"]["web"]["image"]
    cmd.extend([image, "python", "-c", ARCHIVER])
    os.umask(0o077)
    paths = {key: args.folder / (key + ".tar.gz") for key in ("data", "private")}
    manifest = args.folder / "sha256.json"
    if args.action == "backup":
        args.folder.mkdir(mode=0o700)
        for key, path in paths.items():
            with path.open("xb") as stream:
                subprocess.run([*cmd, "backup", key], stdout=stream, check=True)
        manifest.write_text(json.dumps({key: digest(path) for key, path in paths.items()}))
    else:
        if json.loads(manifest.read_text()) != {key: digest(path) for key, path in paths.items()}:
            raise SystemExit("Archive checksums failed.")
        subprocess.run([*cmd, "check", "all"], check=True)
        for key, path in paths.items():
            with path.open("rb") as stream:
                subprocess.run([*cmd, "restore", key], stdin=stream, check=True)
    print(f"{args.action.capitalize()} complete for {config['name']}")


if __name__ == "__main__":
    main()
