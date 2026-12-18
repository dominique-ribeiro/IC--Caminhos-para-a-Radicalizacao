# -*- coding: utf-8 -*-
"""
proxies.py: um proxy (IP fixo, residencial/ISP) por conta, para cada conta navegar de um
país. Só o navegador LOGADO da conta usa o proxy; os navegadores anônimos, o yt-dlp e a
API continuam na sua conexão normal.

Configuração (FORA do git, junto com perfis.json): code/account_cookies/proxies.json
    {
      "<id do perfil>": {
        "proxy": "host:porta:usuario:senha",     # como o IPRoyal entrega (ou host:porta)
        "pais": "US",                            # o país esperado (ISO-2); vazio: não confere
        "fuso": "America/New_York",              # opcional; vazio: o fuso do IP (ipinfo)
        "idioma": "en-US"                        # opcional; a língua do navegador
      }
    }
Perfil sem entrada: navega direto, como antes.

Como funciona:
  - O Chrome não aceita usuário/senha no --proxy-server. Cada conta ganha um
    ENCAMINHADOR local (127.0.0.1:<porta>, sem senha) que repassa tudo ao proxy de verdade
    com o Proxy-Authorization. Se o proxy cair, o navegador fica sem conexão (não sai pelo
    IP de casa).
  - WebRTC só pelo proxy (--force-webrtc-ip-handling-policy=disable_non_proxied_udp), para o
    IP de casa não vazar por ele.
  - Trava (kill switch): ao abrir a sessão, ANTES de carregar os cookies, o navegador abre
    ipinfo.io e confere: o IP de saída não pode ser o de casa e o país tem de ser o esperado.
    Senão a sessão não abre (ProxyFalhou) e a conta não é usada.
  - Fuso horário do navegador = o do IP (ou o configurado); língua = "idioma".

Teste à mão: python3 proxies.py <perfil>   (mostra por onde a conta sai, sem abrir o YouTube)
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import base64
import json
import os
import select
import socket
import sys
import threading
import urllib.request
from typing import Dict, Optional

PROXIES_PATH = os.path.join(caminhos.CONTAS, "proxies.json")
TEMPO_CONEXAO_SECS = 20


def configuracao(perfil: Optional[str]) -> Optional[Dict]:
    """A entrada do perfil em proxies.json (None: sem proxy)."""
    if not perfil or not os.path.isfile(PROXIES_PATH):
        return None
    with open(PROXIES_PATH, encoding="utf-8") as f:
        tudo = json.load(f)
    cfg = tudo.get(perfil)
    if not cfg or not cfg.get("proxy"):
        return None
    partes = cfg["proxy"].strip().split(":")
    if len(partes) not in (2, 4):
        raise ValueError(f"proxies.json, perfil {perfil}: 'proxy' deve ser host:porta ou host:porta:usuario:senha")
    out = dict(cfg)
    out["host"], out["porta"] = partes[0], int(partes[1])
    out["usuario"], out["senha"] = (partes[2], partes[3]) if len(partes) == 4 else (None, None)
    return out


# ---------------------------------------------------------------- encaminhador local
class Encaminhador:
    """Escuta em 127.0.0.1:<porta livre> e repassa cada conexão ao proxy de cima, com a
    autenticação. Entende CONNECT (HTTPS, quase tudo) e pedidos HTTP comuns."""

    def __init__(self, host: str, porta: int, usuario: Optional[str], senha: Optional[str]):
        self.cima = (host, porta)
        self.auth = (b"Proxy-Authorization: Basic " + base64.b64encode(f"{usuario}:{senha}".encode())
                     + b"\r\n") if usuario else b""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.porta = self.sock.getsockname()[1]
        threading.Thread(target=self._aceitar, daemon=True, name=f"proxy-{self.porta}").start()

    def _aceitar(self):
        while True:
            try:
                cli, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._atender, args=(cli,), daemon=True).start()

    @staticmethod
    def _ler_cabecalho(s: socket.socket) -> bytes:
        dados = b""
        while b"\r\n\r\n" not in dados:
            parte = s.recv(65536)
            if not parte:
                break
            dados += parte
            if len(dados) > 1 << 20:
                break
        return dados

    def _atender(self, cli: socket.socket):
        cima = None
        try:
            cli.settimeout(TEMPO_CONEXAO_SECS)
            pedido = self._ler_cabecalho(cli)
            if not pedido:
                return
            cab, _, resto = pedido.partition(b"\r\n\r\n")
            linhas = cab.split(b"\r\n")
            # tira qualquer Proxy-Authorization que viesse e põe a nossa
            linhas = [linhas[0]] + [l for l in linhas[1:] if not l.lower().startswith(b"proxy-authorization:")]
            novo = b"\r\n".join(linhas) + b"\r\n" + self.auth + b"\r\n" + resto
            cima = socket.create_connection(self.cima, timeout=TEMPO_CONEXAO_SECS)
            cima.sendall(novo)
            cli.settimeout(None)
            cima.settimeout(None)
            self._encanar(cli, cima)
        except OSError:
            if cima is None:
                try:                                   # proxy fora do ar: o navegador vê o erro
                    cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                except OSError:
                    pass
        finally:
            for s in (cli, cima):
                try:
                    if s is not None:
                        s.close()
                except OSError:
                    pass

    @staticmethod
    def _encanar(a: socket.socket, b: socket.socket):
        pares = {a: b, b: a}
        while True:
            prontos, _, erro = select.select(list(pares), [], list(pares), 300)
            if erro or not prontos:
                return
            for s in prontos:
                dados = s.recv(65536)
                if not dados:
                    return
                pares[s].sendall(dados)


_encaminhadores: Dict[str, Encaminhador] = {}
_trava = threading.Lock()


def endereco_local(perfil: str) -> Optional[str]:
    """'127.0.0.1:<porta>' do encaminhador do perfil (criado na 1ª vez); None sem proxy."""
    cfg = configuracao(perfil)
    if cfg is None:
        return None
    with _trava:
        enc = _encaminhadores.get(perfil)
        if enc is None or enc.cima != (cfg["host"], cfg["porta"]):
            enc = Encaminhador(cfg["host"], cfg["porta"], cfg["usuario"], cfg["senha"])
            _encaminhadores[perfil] = enc
    return f"127.0.0.1:{enc.porta}"


def argumentos_chrome(perfil: Optional[str]) -> list:
    """Os argumentos do Chrome para o perfil (vazio sem proxy)."""
    cfg = configuracao(perfil)
    if cfg is None:
        return []
    args = [f"--proxy-server=http://{endereco_local(perfil)}",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
    if cfg.get("idioma"):
        args.append(f"--lang={cfg['idioma']}")
    return args


# ---------------------------------------------------------------- trava (kill switch)
class ProxyFalhou(RuntimeError):
    """O navegador da conta não está saindo pelo proxy esperado: a sessão não abre."""


_ip_de_casa: Optional[str] = None


def ip_de_casa() -> Optional[str]:
    """O IP público desta máquina SEM proxy (uma vez por execução)."""
    global _ip_de_casa
    if _ip_de_casa is None:
        try:
            with urllib.request.urlopen("https://api.ipify.org", timeout=15) as r:
                _ip_de_casa = r.read().decode().strip()
        except Exception:
            _ip_de_casa = ""
    return _ip_de_casa or None


def conferir(driver, perfil: str) -> Optional[Dict]:
    """Com o perfil num proxy: confere a saída do navegador (antes de qualquer cookie) e
    acerta o fuso. Devolve o que o ipinfo viu; levanta ProxyFalhou se algo não bate."""
    cfg = configuracao(perfil)
    if cfg is None:
        return None
    try:
        driver.get("https://ipinfo.io/json")
        texto = driver.execute_script("return document.body ? document.body.innerText : ''") or ""
        info = json.loads(texto[texto.find("{"):texto.rfind("}") + 1])
    except Exception as e:
        raise ProxyFalhou(f"{perfil}: não consegui ver por onde o navegador sai ({type(e).__name__}): "
                          f"o proxy pode estar fora do ar.")
    casa = ip_de_casa()
    if casa and info.get("ip") == casa:
        raise ProxyFalhou(f"{perfil}: o navegador está saindo pelo IP DE CASA ({casa}), não pelo proxy.")
    esperado = (cfg.get("pais") or "").upper()
    if esperado and (info.get("country") or "").upper() != esperado:
        raise ProxyFalhou(f"{perfil}: o navegador sai por {info.get('country')} ({info.get('ip')}), "
                          f"mas o esperado é {esperado}.")
    fuso = cfg.get("fuso") or info.get("timezone")
    if fuso:
        try:
            driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {"timezoneId": fuso})
        except Exception:
            pass
    print(f"[proxy] {perfil}: saindo por {info.get('ip')} — {info.get('city')}, {info.get('region')}, "
          f"{info.get('country')} ({info.get('org')}); fuso {fuso}.")
    return info


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("uso: python3 proxies.py PERFIL   (ex.: python3 proxies.py conta4)")
    perfil = sys.argv[1]
    if not os.path.isfile(PROXIES_PATH):
        raise SystemExit(f"Não achei {os.path.abspath(PROXIES_PATH)}. Crie o arquivo (junto com perfis.json).")
    try:
        with open(PROXIES_PATH, encoding="utf-8") as f:
            chaves = list(json.load(f))
    except ValueError as e:
        raise SystemExit(f"{PROXIES_PATH} não é um JSON válido: {e}")
    if configuracao(perfil) is None:
        raise SystemExit(f"{PROXIES_PATH} não tem proxy para '{perfil}' (perfis no arquivo: {chaves}). "
                         f"A chave tem de ser igual ao id de 'python3 account_cookies.py list' e "
                         f"\"proxy\" não pode estar vazio.")
    print(f"Proxy de {perfil}: {configuracao(perfil)['host']}:{configuracao(perfil)['porta']} "
          f"(com usuário/senha: {'sim' if configuracao(perfil)['usuario'] else 'não'})")
    from account_cookies import _new_driver
    drv = _new_driver(incognito=True, devolver_foco=False, conta=perfil)
    try:
        print("IP de casa:", ip_de_casa())
        conferir(drv, perfil)
        input("Confira a janela (ipinfo.io). Enter fecha... ")
    finally:
        drv.quit()