"""Prepare the isolated 8899 preview from the current registry, without touching it.

A normal start changes neither the preview database nor any password.

- Database: tmp/uiux/registry-preview.sqlite3 is kept. --refresh replaces it with an online
  SQLite backup of runtime/registry/registry.sqlite3 (read-only open), only after a typed
  confirmation; the old copy is saved beside it and RK keeps its password.
- Runtime: tmp/uiux/runtime. Write-once stores (evidence, ocr-images, data-completion)
  are hard-linked; caches and review stores are copied; uploads/backups/logs start empty.
  Existing files are never replaced.
- Login: a password is generated only when the first copy is built. --set-password changes
  it and removes the plaintext from tmp/uiux/preview-login.json.

Usage: .venv/Scripts/python.exe scripts/workbench/prepare_preview.py [--refresh | --set-password]
"""
import argparse
import datetime
import getpass
import json
import os
import secrets
import shutil
import socket
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'runtime' / 'registry'
PREVIEW = ROOT / 'tmp' / 'uiux'
RUNTIME = PREVIEW / 'runtime'
DATABASE = PREVIEW / 'registry-preview.sqlite3'
LOGIN = PREVIEW / 'preview-login.json'
LINKED = ['evidence', 'ocr-images', 'data-completion', 'data-completion-continued']
COPIED = ['analysis-vectors', 'quotation-search', 'price-candidates', 'price-review-batch',
          'model-provider', 'machine-price-catalog', 'v9-human-review']


def link_tree(source, target):
    for path in source.rglob('*'):
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.link(path, destination)


def prepare_runtime():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    for name in LINKED:
        if (SOURCE / name).is_dir():
            link_tree(SOURCE / name, RUNTIME / name)
    for name in COPIED:
        if (SOURCE / name).is_dir() and not (RUNTIME / name).exists():
            shutil.copytree(SOURCE / name, RUNTIME / name)
    for name in ('operations', 'backups'):
        (RUNTIME / name).mkdir(exist_ok=True)


def serving():
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(('127.0.0.1', 8899)) == 0


def copy_database(source, destination):
    origin = sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)
    target = sqlite3.connect(destination)
    try:
        origin.backup(target)
    finally:
        target.close(); origin.close()


def stored_password(database):
    connection = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        row = connection.execute("select password from auth_user where username='RK'").fetchone()
    finally:
        connection.close()
    return row[0] if row else None


def confirm_refresh():
    print('重置预览库：用正式库副本覆盖 8899 预览库。')
    print('预览库里的报价、分析报告、模拟数据和人工验收记录都会被替换；旧库先备份到 tmp\\uiux，RK 密码保留。')
    try:
        return input('确认重置请输入 RESET：').strip() == 'RESET'
    except EOFError:
        return False


def refresh_database():
    """Replace the preview copy. Returns the RK hash to carry over, if there was a copy."""
    if serving():
        sys.exit('8899 正在运行，请先停止再重置。预览库未改动。')
    if not confirm_refresh():
        sys.exit('已取消，预览库未改动。')
    kept = None
    if DATABASE.exists():
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        saved = PREVIEW / f'registry-preview.before-refresh-{stamp}.sqlite3'
        copy_database(DATABASE, saved)
        kept = stored_password(DATABASE)
        print(f'旧预览库已备份：{saved}')
    copy_database(SOURCE / 'registry.sqlite3', DATABASE)
    return kept


def write_login(password=None):
    login = {'url': 'http://127.0.0.1:8899/', 'username': 'RK',
             'note': 'preview database only; the formal registry password is unchanged'}
    if password:
        login['password'] = password
    else:
        login['note'] += '; the password was set by hand and is not stored here'
    LOGIN.write_text(json.dumps(login, ensure_ascii=False, indent=2), encoding='utf-8')


def load_django():
    sys.path.insert(0, str(ROOT))
    os.environ['WORKBENCH_MODE'] = 'registry'
    os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_ui_preview'
    import django
    django.setup()


def apply_password(kept):
    """After a refresh only: carry the old hash over, or generate the first password."""
    from django.contrib.auth.models import User
    if kept:
        User.objects.filter(username='RK').update(password=kept)
        return
    password = secrets.token_urlsafe(12)
    user = User.objects.get(username='RK')
    user.set_password(password)
    user.save(update_fields=['password'])
    write_login(password)


def read_password():
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip('\r\n')
    password = getpass.getpass('RK 新密码：')
    if password != getpass.getpass('再输入一次：'):
        sys.exit('两次输入不一致，密码未改动。')
    return password


def set_password():
    from django.contrib.auth.models import User
    user = User.objects.filter(username='RK').first()
    if user is None:
        sys.exit('预览库中没有 RK 账号，密码未改动。')
    password = read_password()
    if len(password) < 8:
        sys.exit('密码至少 8 位，密码未改动。')
    user.set_password(password)
    user.save(update_fields=['password'])
    write_login()
    print('RK 密码已更新。以后启动和重启都不会改变它，已登录的 RK 会话需要重新登录。')


def report_login():
    """Read-only: says whether RK can sign in. check_password here must not rehash."""
    from django.contrib.auth.hashers import check_password
    from django.contrib.auth.models import User
    user = User.objects.filter(username='RK').first()
    if user is None:
        print('警告：预览库中没有 RK 账号。')
        return
    if not user.is_active:
        print('警告：RK 账号已停用。')
    try:
        saved = json.loads(LOGIN.read_text(encoding='utf-8')).get('password')
    except (OSError, ValueError):
        saved = None
    if saved and not check_password(saved, user.password):
        print('RK 密码未改动。preview-login.json 里的密码已过期，请用你设置的密码，或运行 start-preview.ps1 -SetPassword。')
    elif saved:
        print('RK 密码未改动，可用 tmp\\uiux\\preview-login.json 里的密码登录。')
    else:
        print('RK 密码未改动，请用你设置的密码登录。')


def main():
    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--refresh', action='store_true', help='replace the preview database, after confirmation')
    action.add_argument('--set-password', action='store_true', help='set the RK password in the preview database')
    args = parser.parse_args()
    if not args.refresh and not DATABASE.exists():
        sys.exit(f'预览库不存在：{DATABASE}\n没有自动重建。首次生成请运行 start-preview.ps1 -Refresh。')
    if args.set_password:
        load_django()
        set_password()
        return
    prepare_runtime()
    if args.refresh:
        kept = refresh_database()
        load_django()
        apply_password(kept)
    else:
        load_django()
    report_login()
    print('Preview data ready; starting the server next.')


if __name__ == '__main__':
    main()
