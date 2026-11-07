"""Permanently delete the retired old program folder D:\\程序\\database — DRY RUN unless told otherwise.

Refuses unless, at that moment:
  * no process runs from it or has it on its command line, and no scheduled task that is enabled points into it;
  * every file whose content the current program does not hold is covered by a backup on E (coverage summary);
  * no file in it has another name outside it (hard links), so nothing outside loses data;
  * junctions and symbolic links inside it are removed as links only — never followed (some point to C:\\...).
Read-only files are deleted without changing attributes (FILE_DISPOSITION_FLAG_IGNORE_READONLY_ATTRIBUTE).

Usage:
  python scripts/sources/delete_old_program.py <old_program_remainder.json from classify_old_program_remainder.py>                          (dry run)
  python scripts/sources/delete_old_program.py <summary> --execute --confirm DELETE-OLD-PROGRAM   (really delete)
"""
import json, os, stat, subprocess, sys, time
from pathlib import Path

OLD = Path(r'D:\程序\database')
CURRENT = Path(__file__).resolve().parents[2]
CONFIRM = 'DELETE-OLD-PROGRAM'
sys.path.insert(0, str(Path(__file__).parent))
from remove_rehearsal_links import remove_name  # noqa: E402


def powershell(command):
    return subprocess.run(['powershell', '-NoProfile', '-Command', command], capture_output=True, text=True, encoding='utf-8', errors='replace').stdout


def scan():
    files, links, dirs, multi = [], [], [], []
    stack = [str(OLD)]
    while stack:
        current = stack.pop()
        dirs.append(current)
        for e in os.scandir(current):
            st = os.stat(e.path, follow_symlinks=False)
            if e.is_symlink() or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                links.append(e.path)
            elif e.is_dir(follow_symlinks=False):
                stack.append(e.path)
            else:
                files.append((e.path, st.st_size))
                if st.st_nlink > 1:
                    multi.append(e.path)
    return files, links, dirs, multi


def main(summary_path, execute):
    assert CURRENT != OLD and not CURRENT.is_relative_to(OLD)
    coverage = json.loads(Path(summary_path).read_text(encoding='utf-8'))
    # $PID excludes this PowerShell query itself, whose own command line contains the folder name.
    procs = powershell("Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.CommandLine -like '*程序\\database*' -or $_.ExecutablePath -like 'D:\\程序\\database*') } | "
                       "ForEach-Object { $_.ProcessId }").split()
    procs = [p for p in procs if p.strip() and p.strip() != str(os.getpid())]
    tasks = powershell("Get-ScheduledTask | Where-Object { $_.State -ne 'Disabled' } | ForEach-Object { $t=$_; foreach($a in $t.Actions){ "
                       "if(\"$($a.Execute) $($a.Arguments) $($a.WorkingDirectory)\" -like '*程序\\database*'){ $t.TaskName } } }").split()
    files, links, dirs, multi = scan()
    problems = []
    if procs:
        problems.append(f'processes use it: {procs}')
    if tasks:
        problems.append(f'enabled scheduled tasks point into it: {tasks}')
    if coverage.get('needs_backup_files', 1):
        problems.append(f"{coverage.get('needs_backup_files', 'unknown')} old-only files still need a backup (old_program_remainder.json)")
    if multi:
        problems.append(f'{len(multi)} files have other names (hard links): {multi[:3]}')
    out = {'mode': 'EXECUTE' if execute else 'DRY RUN', 'files': len(files), 'bytes': sum(s for _, s in files), 'folders': len(dirs),
           'junctions_or_symlinks_removed_as_links_only': links, 'problems': problems}
    if execute:
        if problems:
            raise SystemExit('Refusing to delete: ' + '; '.join(problems))
        for link in links:              # a junction is removed with rmdir, a file symlink with unlink; neither follows the target
            (os.rmdir if os.path.isdir(link) else os.unlink)(link)
        # The extended form \\?\ reaches files with reserved names (an empty file called NUL) and long paths.
        extended = '\\\\?\\'
        for path, _ in files:
            remove_name(extended + path)
        for d in sorted(dirs, key=lambda d: len(Path(d).parts), reverse=True):
            os.rmdir(extended + d)
        out.update(deleted=True, still_exists=OLD.exists(), time=time.strftime('%Y-%m-%dT%H:%M:%S'))
        log = CURRENT / 'runtime/registry/source-consolidation' / f'old-program-deleted-{time.strftime("%Y%m%d-%H%M%S")}.json'
        log.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    args = sys.argv[1:]
    execute = '--execute' in args
    if execute and not ('--confirm' in args and args[args.index('--confirm') + 1:args.index('--confirm') + 2] == [CONFIRM]):
        raise SystemExit(f'--execute needs --confirm {CONFIRM}')
    main(args[0], execute)
