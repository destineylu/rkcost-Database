"""Build a private Caddy configuration; never open a firewall or activate it."""
import os,sys,json,ssl,ipaddress
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from backend.operations.enterprise import load_config
def bind_address(mode,raw):
    if mode=='rehearsal':return '127.0.0.1'
    try:address=ipaddress.ip_address(raw['bind_address'])
    except (KeyError,ValueError,TypeError):raise ValueError('Production needs an explicit administrator-selected private bind_address')
    if not address.is_private or address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
        raise ValueError('Production bind_address must be one specific enterprise private interface address')
    return str(address)

def main():
    config=Path(os.environ['RONGKE_ENTERPRISE_CONFIG']).resolve();cfg=load_config(config)
    raw=json.loads(config.read_text(encoding='utf-8'));binding=bind_address(cfg['mode'],raw)
    out=config.parent/'Caddyfile';storage=(config.parent/'caddy-data').as_posix()
    if cfg['mode']=='rehearsal':tls='tls internal'
    else:
        cert=(config.parent/raw['tls_certificate_file']).resolve();key=(config.parent/raw['tls_key_file']).resolve()
        if not cert.is_relative_to(config.parent) or not key.is_relative_to(config.parent):raise ValueError('TLS files must be in private deployment directory')
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert,key)
        tls='tls '+json.dumps(cert.as_posix())+' '+json.dumps(key.as_posix())
    text='''{
    admin off
    auto_https disable_redirects
    skip_install_trust
    storage file_system {
        root STORAGE
    }
}
ORIGIN {
    bind BIND_ADDRESS
    TLS
    request_body {
        max_size 64MB
    }
    reverse_proxy 127.0.0.1:8878 {
        header_up X-Rongke-Proxy-Token "{$RONGKE_PROXY_TOKEN}"
        header_up X-Rongke-HTTPS on
        header_up X-Rongke-Client-IP {remote_host}
        header_up Host {hostport}
    }
}
'''.replace('STORAGE',json.dumps(storage)).replace('ORIGIN',cfg['origin']).replace('TLS',tls).replace('BIND_ADDRESS',binding)
    out.write_text(text,encoding='utf-8');print('Private Caddyfile rendered; activation not performed')

if __name__=='__main__':main()
