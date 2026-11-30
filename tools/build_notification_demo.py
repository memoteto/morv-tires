"""Package the isolated Linux demo without changing the production entry point."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.build_exe import EXCLUDES, ROOT  # noqa: E402


def main():
    import PyInstaller.__main__

    if sys.platform != 'linux':
        raise SystemExit('Linux demo must be built on Linux')
    args = [str(ROOT / 'tools/demo_notifications.py'), '--name', 'MorvTiresDemo', '--onedir',
            '--noconfirm', '--clean', '--distpath', str(ROOT / 'dist'),
            '--workpath', str(ROOT / 'build/demo'), '--specpath', str(ROOT / 'build/demo'),
            '--paths', str(ROOT)]
    for source in ('morv/infra/db/migrations', 'morv/ui/assets', 'morv/ui/fonts'):
        args += ['--add-data', f'{ROOT / source}:{source}']
    for module in EXCLUDES:
        args += ['--exclude-module', module]
    PyInstaller.__main__.run(args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
