"""Check release contents against Git without extracting the distributions."""
from email.parser import BytesParser
from pathlib import Path
import subprocess
import tarfile
import zipfile


def tracked(*roots):
    raw = subprocess.check_output(['git', 'ls-files', '-z', '--', *roots])
    return {s.decode() for s in raw.split(b'\0') if s}


def compare(names, required):
    missing = required - set(names)
    if missing:
        raise SystemExit(f'Missing files: {sorted(missing)}')
    if len(names) != len(set(names)):
        raise SystemExit('Duplicate paths in distribution')
    if any(set(path.split('/')) & {'', '.', '..', '.hx', '.git', '.venv', '__pycache__'} for path in names):
        raise SystemExit('Unexpected path in distribution')


def main():
    wheel, = Path('dist').glob('*.whl')
    source, = Path('dist').glob('*.tar.gz')
    runtime = tracked('hx')
    with zipfile.ZipFile(wheel) as z:
        names = z.namelist()
        compare(names, runtime)
        meta, = (n for n in names if n.endswith('.dist-info/METADATA'))
        prefix = meta.removesuffix('METADATA')
        if any(n not in runtime and not n.startswith(prefix) for n in names):
            raise SystemExit('Unexpected file in wheel')
        for name in runtime:
            if z.read(name) != Path(name).read_bytes():
                raise SystemExit(f'Wheel content differs: {name}')
        package = BytesParser().parsebytes(z.read(meta))
    with tarfile.open(source) as t:
        root = source.name.removesuffix('.tar.gz')
        names = []
        for member in t:
            if member.isdir():
                continue
            if not member.isfile() or not member.name.startswith(root + '/'):
                raise SystemExit('Unexpected archive member')
            names.append(member.name[len(root) + 1:])
        compare(names, runtime | tracked('docs', 'tests', 'pyproject.toml', 'install.sh', 'README.md', 'LICENSE', 'NOTICE'))
        info = BytesParser().parsebytes(t.extractfile(root + '/PKG-INFO').read())
        for key in ('Name', 'Version', 'Requires-Python', 'License-Expression'):
            if not info[key] or info[key] != package[key]:
                raise SystemExit(f'Missing or inconsistent {key}')
    print(f"{package['Name']} {package['Version']}: verified {len(runtime)} runtime files and the source archive")


if __name__ == '__main__':
    main()
