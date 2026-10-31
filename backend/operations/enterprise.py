"""Fail-closed enterprise configuration, separate from current loopback settings."""
import ipaddress,json,re
from pathlib import Path
from urllib.parse import urlsplit
from django.core.exceptions import ImproperlyConfigured
from .backup import reject_link

ROOT=Path(__file__).resolve().parents[2]


def validate_config(raw,config_dir):
    def fail(reason):raise ImproperlyConfigured('Enterprise configuration: '+reason)
    mode=raw.get('mode')
    if mode not in ('rehearsal','production'):fail('explicit mode required')
    origin=raw.get('public_origin','');url=urlsplit(origin)
    if url.scheme!='https' or not url.hostname or url.username or url.password or url.query or url.fragment or url.path not in ('','/'):
        fail('one exact HTTPS public origin required')
    host=url.hostname
    try:origin_port=url.port
    except ValueError:fail('invalid public HTTPS port')
    if origin_port is not None and not 1024<=origin_port<=65535 and origin_port!=443:fail('invalid public HTTPS port')
    if '*' in host or any(v in host for v in ['REQUIRED','required','.invalid']) or host in ('example.com','example.org'):
        fail('placeholder or wildcard host forbidden')
    try:networks=[ipaddress.ip_network(n,strict=True) for n in raw['client_networks']]
    except (KeyError,TypeError,ValueError):fail('explicit client CIDRs required')
    if not networks or any(n.prefixlen==0 for n in networks):fail('unrestricted client network forbidden')
    if any(not n.is_private for n in networks):fail('enterprise private networks only')
    try:runtime=reject_link(Path(raw['runtime_root']).resolve())
    except (KeyError,ValueError,TypeError):fail('runtime root required')
    if mode=='rehearsal':
        if not runtime.is_relative_to((ROOT/'tmp/enterprise-rehearsal').resolve()):fail('rehearsal must use isolated root')
        if host!='127.0.0.1' or not (runtime/'ISOLATED_REHEARSAL_ONLY.json').is_file():fail('isolated rehearsal marker and loopback host required')
    elif runtime!=(ROOT/'runtime/registry').resolve():fail('production must use the existing Registry evidence root')
    private=reject_link(Path(config_dir).resolve())
    def secret(name):
        try:path=reject_link(private/raw[name])
        except (KeyError,TypeError,ValueError):fail(name+' required')
        if not path.resolve().is_relative_to(private) or not path.is_file():fail(name+' must be a private local file')
        value=path.read_text(encoding='utf-8').strip()
        if len(value)<48 or any(c in value for c in '\r\n'):fail(name+' invalid')
        return value
    key=secret('secret_key_file');token=secret('proxy_token_file')
    if not re.fullmatch(r'[A-Za-z0-9_-]{48,200}',token):fail('proxy token must be URL-safe ASCII')
    db=raw.get('database',{})
    if db.get('engine')!='sqlite3':fail('review launch keeps the existing SQLite database')
    try:database=reject_link(Path(db['path']).absolute())
    except (KeyError,TypeError,ValueError):fail('existing SQLite path required')
    if not database.is_file() or database.resolve()!=runtime/'registry.sqlite3':fail('database must be the selected runtime Registry')
    if mode=='production':
        try:state=json.loads((runtime/'rk-access-lifecycle.json').read_text(encoding='utf-8'))
        except (OSError,ValueError):fail('existing RK production transition record required')
        if state.get('phase')!='production' or state.get('production_RK_role') not in ('first','second'):fail('RK development privilege transition incomplete')
        import sqlite3
        with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as connection:
            row=connection.execute("SELECT is_staff,is_superuser,is_active FROM auth_user WHERE username='RK'").fetchone()
        if row!=(0,0,1):fail('RK live privileges have not been restricted')
    return {'mode':mode,'runtime':runtime,'origin':origin.rstrip('/'),'host':host,'networks':networks,
        'secret_key':key,'proxy_token':token,'database':{'ENGINE':'django.db.backends.sqlite3','NAME':database,
        'OPTIONS':{'timeout':15,'transaction_mode':'IMMEDIATE'}}}



def load_config(path):
    path=reject_link(Path(path).resolve())
    return validate_config(json.loads(path.read_text(encoding='utf-8')),path.parent)
