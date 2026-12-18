# -*- coding: utf-8 -*-
"""
account_cookies.py

Perfis (contas) das caminhadas e login via cookies (inspirado no SI de
Hosseinmardi et al., "Cookie injection for login facilitation"). Os cookies
servem APENAS para autenticação: o histórico que alimenta as recomendações
fica no servidor do YouTube, atrelado à conta.

Todos os perfis ficam num único JSON, P = account_cookies/perfis.json:

    [
      {
        "id": "conta1",
        "ativo": false,                          # true = em caminhada agora
        "ultima_sessao": "2026-10-11T21:40:12",  # fim da última sessão; null = nunca
        "login": {"email": "..."},                # NUNCA guarde a senha aqui
        "cookies": [...],
        "pid": null,                              # processo que está usando (se ativo)
        "cookies_working": true,                  # resultado do último teste de login
        "cookies_falharam_em": null,              # quando o login falhou
        "cookies_atualizados_em": "...",          # última vez que os cookies foram gravados
        "caminhada_atual": null                   # usado pelo caminhada_eleicoes.py
      },
      ...
    ]

Escolha automática de perfil (choose_profile): entre os perfis NÃO ativos,
o de sessão mais antiga (quem nunca caminhou vem primeiro):

    perfil = None
    timestamp = tempo_atual
    for p in P:
        if not p["ativo"] and p["ultima_sessao"] < timestamp:
            perfil, timestamp = p, p["ultima_sessao"]

Opcionalmente exige um descanso mínimo desde a última sessão e pula perfis
cujo login falhou e cujos cookies não foram recapturados desde então.

reserve_profile marca o perfil como ativo antes da caminhada e
release_profile o libera no fim (com a hora da última caminhada). Um perfil
"ativo" cujo processo já morreu (ex.: notebook desligou) volta a contar
como livre, para nunca ficar preso.

Uso pelo terminal:
    python3 account_cookies.py capture conta1 --email x@gmail.com   # login manual, salva cookies
    python3 account_cookies.py test conta1      # abre incógnito e confere login
    python3 account_cookies.py list             # mostra os perfis
    python3 account_cookies.py release conta1   # força ativo = false
    python3 account_cookies.py migrate          # importa os JSONs antigos (um por conta)

ATENÇÃO: perfis.json equivale às senhas de TODAS as contas. Coloque
account_cookies/ no .gitignore.

(a lista conta -> e-mail fica fora do código, em code/account_cookies/, que não vai para o git)

"""


import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, List, Optional

import psutil

import memoria
import proxies
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By


# Versão principal do Chrome instalado. None = detecta sozinho a cada execução
# (o Chrome se atualiza sozinho e o chromedriver precisa ser da mesma versão).
# Coloque um número (ex.: 155) só se a detecção falhar.
CHROME_VERSION_MAIN = None
# Desliga o som de todos os navegadores (--mute-audio). Para o YouTube o vídeo continua com
# som (não fica "mudo" na página): só não sai nada pelo alto-falante.
SEM_SOM = True
COOKIES_DIR = caminhos.CONTAS                  # code/account_cookies/
PROFILES_PATH = os.path.join(COOKIES_DIR, "perfis.json")
# Navegadores abertos por este programa (pid + hora de início), para fechar os que
# sobrarem (o Ctrl+C não os mata: ver _fora_do_ctrl_c)
NAVEGADORES_PATH = os.path.join(COOKIES_DIR, "navegadores_abertos.json")
LOCK_PATH = os.path.join(COOKIES_DIR, "perfis.lock")

# Guardamos cookies dos dois domínios: os de youtube.com mantêm o login no
# YouTube; os de google.com evitam que o YouTube mande a sessão de volta
# para uma verificação de conta no Google.
DOMAIN_URLS = {
    "youtube.com": "https://www.youtube.com",
    "google.com": "https://www.google.com",
}

VALID_SAMESITE = {"Strict", "Lax", "None"}

# Sinais no DOM do YouTube: avatar = logado; link de login = deslogado.
AVATAR_SELECTORS = ["button#avatar-btn", "#avatar-btn"]
SIGNIN_SELECTORS = [
    'a[href*="ServiceLogin"]',
    'a[aria-label="Sign in"]',
    'a[aria-label="Fazer login"]',
]


# ---------------------------------------------------------------------------
# Utilitários internos
# ---------------------------------------------------------------------------

def _base_domain(cookie_domain: str) -> Optional[str]:
    """Mapeia '.youtube.com', 'www.youtube.com' etc. para 'youtube.com'."""
    d = (cookie_domain or "").lstrip(".")
    for base in DOMAIN_URLS:
        if d == base or d.endswith("." + base):
            return base
    return None


def _clean_cookie(cookie: Dict) -> Dict:
    """
    Converte um cookie salvo para o formato que driver.add_cookie aceita,
    respeitando as regras dos prefixos de segurança:
    - __Secure-  exige secure=True (sem isso o navegador rejeita o cookie,
                 e são justamente os cookies de autenticação do Google)
    - __Host-    exige secure=True, path="/" e NÃO pode ter domain
    """
    name = cookie["name"]
    limpo = {
        "name": name,
        "value": cookie["value"],
        "path": cookie.get("path", "/"),
        "secure": bool(cookie.get("secure", False)),
        "httpOnly": bool(cookie.get("httpOnly", False)),
    }

    if name.startswith("__Host-"):
        limpo["path"] = "/"
        limpo["secure"] = True
    else:
        limpo["domain"] = cookie["domain"]

    if name.startswith("__Secure-"):
        limpo["secure"] = True

    if "expiry" in cookie:
        limpo["expiry"] = int(cookie["expiry"])

    same_site = cookie.get("sameSite")
    # SameSite=None sem secure seria rejeitado; nesse caso só omitimos.
    if same_site in VALID_SAMESITE and not (same_site == "None" and not limpo["secure"]):
        limpo["sameSite"] = same_site

    return limpo


COLETA_PAGINA_SECS = 45     # por página: os cookies não precisam da página inteira carregada
# Conferir o login por um proxy lento: o YouTube pode levar mais de um minuto para montar a
# página (o avatar é desenhado pelo JavaScript, DEPOIS do HTML). Espera a página até
# LOGIN_PAGINA_SECS sem interromper o carregamento (abaixo dos 120 s em que o Selenium desiste),
# e então procura o avatar por até LOGIN_PACIENCIA_SECS
LOGIN_PAGINA_SECS = 90
LOGIN_PACIENCIA_SECS = 45

# Aviso de cookies ("Before you continue to YouTube"): em alguns países (UE, Reino Unido)
# o YouTube abre consent.youtube.com ou uma caixa sobre a página. aceitar_consentimento
# clica em "Aceitar tudo" (no idioma que vier). Nunca clica em recusar.
_JS_CONSENTIMENTO = r"""
const aceitar = /^(accept all|accept the use|aceitar tudo|aceptar todo|alle akzeptieren|tout accepter|accetta tutto|összes elfogadása|mindet elfogadom|alles accepteren|alle accepteren|zaakceptuj wszystko|acceptă tot|i agree|accept|aceitar|aceptar|akzeptieren|accepter|accetta|elfogad)/i;
const recusar = /(reject|recusar|rejeitar|rechazar|ablehnen|refuser|rifiuta|elutasít|weiger|odrzu|respinge|more options|mais opções|más opciones|customi[sz]e|personali)/i;
const caixa = document.querySelector('ytd-consent-bump-v2-lightbox, ytd-consent-bump-v2-renderer');
const pagina = location.hostname.startsWith('consent.');
if (!pagina && !caixa) return null;
const raiz = pagina ? document : caixa;
const botoes = raiz.querySelectorAll('button, tp-yt-paper-button, ytd-button-renderer a, [role=button], input[type=submit]');
for (const b of botoes) {
  for (const t of [b.getAttribute('aria-label') || '', (b.innerText || b.value || '')]) {
    const x = t.trim();
    if (x && aceitar.test(x) && !recusar.test(x)) { b.click(); return x.slice(0, 40); }
  }
}
return '';
"""


def aceitar_consentimento(driver, espera: float = 3.0) -> bool:
    """Se a página é o aviso de cookies do YouTube/Google, clica em aceitar e espera voltar.
    True se clicou. Não faz nada (e é barato) quando não há aviso."""
    try:
        r = driver.execute_script(_JS_CONSENTIMENTO)
    except Exception:
        return False
    if r is None:
        return False
    if r == "":
        print("[consentimento] !!! aviso de cookies na tela, mas não achei o botão de aceitar "
              f"({(driver.current_url or '')[:60]}).")
        return False
    print(f"[consentimento] aviso de cookies aceito ('{r}').")
    time.sleep(espera)                            # a página volta para o endereço pedido
    return True


def _abrir_paciente(driver, url: str, segundos: Optional[float] = None,
                    interromper: bool = True) -> None:
    """driver.get que não trava: por um proxy lento (o YouTube inteiro vindo de outro
    continente), espera no máximo COLETA_PAGINA_SECS, para o carregamento e segue (os
    cookies já chegaram). Sem isto, o Selenium desiste depois de 120 s com ReadTimeoutError."""
    from selenium.common.exceptions import TimeoutException, WebDriverException
    segundos = segundos or COLETA_PAGINA_SECS
    try:
        driver.set_page_load_timeout(segundos)
    except WebDriverException:
        pass
    try:
        driver.get(url)
    except TimeoutException:
        print(f"  ({url}: a página demorou mais de {segundos:.0f} s; seguindo com o que carregou)")
        if interromper:                  # na conferência do login, NÃO: o avatar ainda vai chegar
            try:
                driver.execute_script("window.stop();")
            except WebDriverException:
                pass
    try:
        aceitar_consentimento(driver)
    except Exception:
        pass


def _collect_cookies(driver) -> List[Dict]:
    """Visita cada domínio e junta todos os cookies, sem duplicatas. Os cookies chegam
    antes de a página terminar de carregar: por um proxy lento (o YouTube inteiro, de outro
    continente), espera no máximo COLETA_PAGINA_SECS, para o carregamento e lê assim mesmo.
    Antes de sair da página atual, já guarda os cookies dela."""
    from selenium.common.exceptions import WebDriverException
    todos = {}

    def juntar():
        for c in driver.get_cookies():
            todos[(c["name"], c.get("domain"), c.get("path", "/"))] = c

    try:
        juntar()                                  # a página aberta (o YouTube do login)
    except WebDriverException:
        pass
    for url in DOMAIN_URLS.values():
        _abrir_paciente(driver, url)
        time.sleep(1.5)
        juntar()
    return list(todos.values())


# ---------------------------------------------------------------------------
# Perfis: leitura, escolha, reserva
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def last_session(p: Dict) -> Optional[str]:
    """Fim da última sessão (aceita o nome antigo do campo, 'ultima_caminhada')."""
    return p.get("ultima_sessao") or p.get("ultima_caminhada")


def seconds_since(iso: Optional[str]) -> float:
    if not iso:
        return float("inf")
    return (datetime.now() - datetime.fromisoformat(iso)).total_seconds()


def cookies_usable(p: Dict) -> bool:
    """
    False se o último login falhou e os cookies não foram recapturados
    depois disso (não adianta abrir o navegador para falhar de novo).
    """
    if p.get("cookies_working", True):
        return True
    falhou, atualizado = p.get("cookies_falharam_em"), p.get("cookies_atualizados_em")
    return bool(atualizado and falhou and atualizado > falhou)


# Trava entre threads do mesmo processo (a trava de arquivo protege entre processos)
_THREAD_LOCK = threading.RLock()


def _read_profiles() -> List[Dict]:
    if not os.path.isfile(PROFILES_PATH):
        return []
    with open(PROFILES_PATH, encoding="utf-8") as f:
        return json.load(f)


def _write_profiles(P: List[Dict]) -> None:
    """Escrita atômica e com permissão 600 (só o seu usuário lê)."""
    os.makedirs(COOKIES_DIR, exist_ok=True)
    tmp = PROFILES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(P, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, PROFILES_PATH)


@contextmanager
def _profiles_locked():
    """
    Abre P com trava exclusiva e salva ao sair. A trava impede que duas
    caminhadas iniciadas ao mesmo tempo peguem o mesmo perfil.
    """
    os.makedirs(COOKIES_DIR, exist_ok=True)
    with _THREAD_LOCK, open(LOCK_PATH, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            P = _read_profiles()
            yield P
            _write_profiles(P)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def load_profiles() -> List[Dict]:
    """P, só para leitura."""
    with _THREAD_LOCK:
        return _read_profiles()


def get_profile(profile_id: str) -> Optional[Dict]:
    return _find(load_profiles(), profile_id)


def update_profile(profile_id: str, **campos) -> None:
    """Altera campos de um perfil (ex.: caminhada_atual=...)."""
    with _profiles_locked() as P:
        p = _find(P, profile_id)
        if p is not None:
            p.update(campos)


def mark_cookies(profile_id: str, working: bool) -> None:
    """Registra o resultado de um teste de login."""
    campos = {"cookies_working": working}
    if working:
        campos["falhas_login"] = 0
    else:
        campos["cookies_falharam_em"] = _now()
    update_profile(profile_id, **campos)


# Quantas sessões SEGUIDAS sem login até a conta ser marcada sem login. Uma conferência
# isolada que deu errado (página mal carregada, aviso na frente) não derruba a conta;
# cookies mortos de verdade falham de novo na sessão seguinte
FALHAS_PARA_MARCAR = 2


def falha_de_login(profile_id: str) -> bool:
    """Conta uma sessão sem login. True se a conta passou a ser marcada sem login
    (FALHAS_PARA_MARCAR seguidas); False se ainda é só a 1ª (tenta de novo depois)."""
    with _profiles_locked() as P:
        p = _find(P, profile_id)
        n = (p.get("falhas_login") or 0) + 1 if p else FALHAS_PARA_MARCAR
        if p is not None:
            p["falhas_login"] = n
    if n >= FALHAS_PARA_MARCAR:
        mark_cookies(profile_id, False)
        return True
    return False


def _find(P: List[Dict], profile_id: str) -> Optional[Dict]:
    return next((p for p in P if p["id"] == profile_id), None)


def is_active(p: Dict) -> bool:
    """Ativo de verdade: marcado como ativo E o processo que o reservou ainda existe."""
    return bool(p.get("ativo")) and p.get("pid") is not None and psutil.pid_exists(p["pid"])


def choose_profile(P: List[Dict], prefer=(), min_rest_secs: float = 0,
                   skip_broken: bool = False, exclude=()) -> Optional[Dict]:
    """
    Perfil livre com a sessão mais antiga (quem nunca caminhou vem
    primeiro). Os ids em `prefer` (ex.: perfis com caminhada pela metade)
    têm prioridade, se estiverem livres. min_rest_secs: descanso mínimo
    desde a última sessão. skip_broken: pula perfis com login quebrado
    (cookies_usable). exclude: ids a ignorar. None se nenhum servir.
    """
    def livre(p):
        return (not is_active(p) and p["id"] not in exclude
                and seconds_since(last_session(p)) >= min_rest_secs
                and (not skip_broken or cookies_usable(p)))

    for p in P:
        if p["id"] in prefer and livre(p):
            return p
    perfil, timestamp = None, _now()
    for p in P:
        ultima = last_session(p) or ""          # "" = nunca: vem antes de qualquer data
        if livre(p) and ultima < timestamp:
            perfil, timestamp = p, ultima
    return perfil


def reserve_profile(profile_id: Optional[str] = None, prefer=(), **criterios) -> str:
    """
    Marca um perfil como ativo e devolve o id. Com profile_id=None, escolhe
    com choose_profile (criterios = min_rest_secs, skip_broken, exclude).
    Levanta erro se o perfil pedido não existir, já estiver em caminhada, ou
    se não houver perfil livre.
    """
    with _profiles_locked() as P:
        if profile_id is None:
            p = choose_profile(P, prefer, **criterios)
            if p is None:
                raise RuntimeError("Nenhum perfil livre: todos estão em caminhada "
                                   "(veja 'python3 account_cookies.py list').")
        else:
            p = _find(P, profile_id)
            if p is None:
                raise RuntimeError(f"Perfil '{profile_id}' não existe em {PROFILES_PATH}. "
                                   f"Rode: python3 account_cookies.py capture {profile_id}")
            if is_active(p):
                raise RuntimeError(f"Perfil '{profile_id}' já está em caminhada (pid {p['pid']}).")
        p["ativo"], p["pid"] = True, os.getpid()
        print(f"[perfis] Perfil '{p['id']}' reservado (última caminhada: "
              f"{last_session(p) or 'nunca'}).")
        return p["id"]


def release_profile(profile_id: str, walked: bool = True) -> None:
    """Libera o perfil; com walked=True registra agora como a última caminhada."""
    with _profiles_locked() as P:
        p = _find(P, profile_id)
        if p is None:
            return
        p["ativo"], p["pid"] = False, None
        if walked:
            p["ultima_sessao"] = _now()
            p.pop("ultima_caminhada", None)
    print(f"[perfis] Perfil '{profile_id}' liberado.")


def _set_cookies(profile_id: str, cookies: List[Dict], login: Optional[Dict] = None) -> None:
    """Grava os cookies no perfil (cria o perfil se não existir)."""
    with _profiles_locked() as P:
        p = _find(P, profile_id)
        if p is None:
            p = {"id": profile_id, "ativo": False, "ultima_sessao": None,
                 "login": {}, "cookies": [], "pid": None, "cookies_working": True,
                 "cookies_falharam_em": None, "caminhada_atual": None}
            P.append(p)
        p["cookies"] = cookies
        p["cookies_atualizados_em"] = _now()
        if login:
            p["login"].update(login)


def migrate_old_files() -> None:
    """Importa account_cookies/<nome>.json (formato antigo, só a lista de cookies) para P."""
    for path in sorted(glob.glob(os.path.join(COOKIES_DIR, "*.json"))):
        if os.path.abspath(path) == os.path.abspath(PROFILES_PATH):
            continue
        nome = os.path.basename(path)[:-len(".json")]
        with open(path, encoding="utf-8") as f:
            cookies = json.load(f)
        if not isinstance(cookies, list):
            print(f"[migrate] '{path}' não está no formato antigo; ignorado.")
            continue
        if _find(load_profiles(), nome):
            print(f"[migrate] '{nome}' já existe em {PROFILES_PATH}; ignorado.")
            continue
        _set_cookies(nome, cookies)
        print(f"[migrate] '{nome}': {len(cookies)} cookies importados. "
              f"Pode apagar '{path}' depois de testar.")


# ---------------------------------------------------------------------------
# Verificação de login
# ---------------------------------------------------------------------------

class LoginFalhou(RuntimeError):
    """A página mostrou o botão de fazer login: os cookies não valem mais."""


class LoginIncerto(RuntimeError):
    """A página não mostrou nem o avatar nem o botão de login (lenta, travada): não se sabe."""


# Quanto tempo o botão de login tem de ficar NA TELA, sem avatar, para a conta contar como
# deslogada. O avatar é desenhado pelo JavaScript depois do HTML: numa página que ainda está
# montando, um link de login pode aparecer por um instante antes dele
CONFIRMA_DESLOGADO_SECS = 8.0


def _botao_login_visivel(driver) -> Optional[str]:
    """O seletor do botão de login VISÍVEL na página (None se não há). Escondido não conta."""
    for sel in SIGNIN_SELECTORS:
        try:
            if any(e.is_displayed() for e in driver.find_elements(By.CSS_SELECTOR, sel)):
                return sel
        except Exception:
            pass
    return None


def estado_login(driver, timeout: float = 10.0) -> Optional[bool]:
    """
    True = logado (avatar), False = deslogado, None = não deu para saber dentro de
    `timeout` (página lenta). O driver precisa estar numa página do YouTube.
    Deslogado só com um sinal CLARO: o Google mandou para a tela de login
    (accounts.google.com), ou o botão de login ficou visível, sem avatar, por
    CONFIRMA_DESLOGADO_SECS seguidos. O aviso de cookies (consent.youtube.com, que também
    tem um "Sign in") é aceito e não conta como deslogado.
    """
    fim = time.time() + max(timeout, CONFIRMA_DESLOGADO_SECS + 2)
    desde = None                                  # desde quando o botão de login está na tela
    consent_em = 0.0                              # última tentativa de aceitar o aviso de cookies
    while time.time() < fim:
        for sel in AVATAR_SELECTORS:
            try:
                if any(e.is_displayed() for e in driver.find_elements(By.CSS_SELECTOR, sel)):
                    return True
            except Exception:
                pass
        try:
            url = driver.current_url or ""
        except Exception:
            url = ""
        if "accounts.google." in url:
            print(f"[login] o Google mandou para a tela de login ({url[:70]}).")
            return False
        if "consent." in url:
            if time.time() - consent_em > 5:
                consent_em = time.time()
                aceitar_consentimento(driver)
            desde = None
        elif _botao_login_visivel(driver):
            desde = desde or time.time()
            if time.time() - desde >= CONFIRMA_DESLOGADO_SECS:
                return False
        else:
            desde = None
        time.sleep(0.5)
    print("[is_logged_in] Não foi possível confirmar o login dentro do tempo limite.")
    return None


def estado_login_conferido(driver, timeout: float = LOGIN_PACIENCIA_SECS,
                           tentativas: int = 3) -> Optional[bool]:
    """
    Como estado_login, mas sem resposta (página lenta) recarrega o YouTube e
    confere de novo, até `tentativas` vezes. Só uma resposta CLARA da página
    (avatar ou botão de login) decide; senão devolve None.
    """
    for i in range(tentativas):
        estado = estado_login(driver, timeout)
        if estado is not None:
            return estado
        if i < tentativas - 1:
            # Verificação de robô na tela: NÃO recarrega por cima dela (fecharia o captcha que
            # a pessoa está resolvendo); espera resolverem (browser_session.esperar_captcha)
            from browser_session import esperar_captcha, tem_captcha
            if tem_captcha(driver):
                if not esperar_captcha(driver, DOMAIN_URLS["youtube.com"]):
                    return None                   # não resolvido: incerto (não marca a conta)
                continue
            print(f"[login] sem resposta da página em {timeout:.0f} s; recarregando "
                  f"(tentativa {i + 2}/{tentativas}).")
            try:
                _abrir_paciente(driver, DOMAIN_URLS["youtube.com"], LOGIN_PAGINA_SECS, interromper=False)
            except Exception:
                pass
    return None


def is_logged_in(driver, timeout: float = 10.0) -> bool:
    """True só se a página mostrar a sessão logada (sem resposta conta como False)."""
    return estado_login(driver, timeout) is True


# ---------------------------------------------------------------------------
# Salvar / carregar
# ---------------------------------------------------------------------------

def save_account_cookies(driver, account_name: str, login: Optional[Dict] = None) -> bool:
    """
    Salva os cookies atuais da sessão no perfil `account_name` de P.

    Proteções:
    - Só salva se a sessão estiver LOGADA, para nunca sobrescrever cookies
      bons com os de uma sessão que caiu.
    - Escrita atômica (arquivo temporário + os.replace): se o script morrer
      no meio da escrita, o arquivo antigo continua intacto.
    - Permissão 600: só o seu usuário lê o arquivo.
    """
    _abrir_paciente(driver, DOMAIN_URLS["youtube.com"])
    if not is_logged_in(driver):
        print(f"[save_account_cookies] Sessão não está logada; cookies de "
              f"'{account_name}' NÃO foram sobrescritos.")
        return False

    cookies = _collect_cookies(driver)
    if not cookies:
        print("[save_account_cookies] Nenhum cookie coletado; nada salvo.")
        return False

    _set_cookies(account_name, cookies, login)
    print(f"[save_account_cookies] {len(cookies)} cookies salvos no perfil '{account_name}'.")
    return True


def snapshot_cookies(driver, account_name: str) -> bool:
    """
    Grava os cookies ATUAIS da sessão sem sair da página (via DevTools), para
    o perfil sempre ter a versão mais recente dos cookies que o Google troca
    durante a sessão. Só grava se a página atual mostra a sessão logada.
    """
    if not any(driver.find_elements(By.CSS_SELECTOR, sel) for sel in AVATAR_SELECTORS):
        return False
    try:
        brutos = driver.execute_cdp_cmd("Network.getAllCookies", {})["cookies"]
    except Exception as e:
        print(f"[snapshot_cookies] Não consegui ler os cookies ({type(e).__name__}).")
        return False
    cookies = []
    for c in brutos:
        if not _base_domain(c.get("domain", "")):
            continue
        novo = {k: c[k] for k in ("name", "value", "domain", "path", "secure", "httpOnly")
                if k in c}
        if c.get("sameSite"):
            novo["sameSite"] = c["sameSite"]
        if c.get("expires", -1) and c.get("expires", -1) > 0:   # -1 = cookie de sessão
            novo["expiry"] = int(c["expires"])
        cookies.append(novo)
    if not cookies:
        return False
    _set_cookies(account_name, cookies)
    return True


def load_account_cookies(driver, account_name: str) -> Optional[bool]:
    """
    Carrega os cookies da conta no driver e confere se o login pegou.
    O Selenium só aceita um cookie estando no domínio dele, então
    visitamos cada domínio antes de adicionar os seus cookies.
    Retorna True (logado), False (a página pediu login) ou None (página
    lenta: não deu para saber, mesmo recarregando).
    """
    p = _find(load_profiles(), account_name)
    if p is None or not p.get("cookies"):
        print(f"[load_account_cookies] Perfil '{account_name}' sem cookies em {PROFILES_PATH}. "
              f"Rode primeiro: python3 account_cookies.py capture {account_name}")
        return False
    cookies = p["cookies"]

    por_dominio: Dict[str, List[Dict]] = {base: [] for base in DOMAIN_URLS}
    for c in cookies:
        base = _base_domain(c.get("domain", ""))
        if base:
            por_dominio[base].append(c)

    adicionados, falhas = 0, 0
    for base, lista in por_dominio.items():
        if not lista:
            continue
        _abrir_paciente(driver, DOMAIN_URLS[base])
        time.sleep(1.0)
        for c in lista:
            try:
                driver.add_cookie(_clean_cookie(c))
                adicionados += 1
            except Exception as e:
                falhas += 1
                print(f"[load_account_cookies] Cookie '{c['name']}' recusado: {e}")

    print(f"[load_account_cookies] {adicionados} cookies carregados, {falhas} recusados.")

    _abrir_paciente(driver, DOMAIN_URLS["youtube.com"], LOGIN_PAGINA_SECS, interromper=False)
    logado = estado_login_conferido(driver)
    if logado:
        print(f"[load_account_cookies] Login confirmado para '{account_name}'.")
    elif logado is None:
        print(f"[load_account_cookies] Não deu para confirmar o login de '{account_name}' "
              f"(página lenta); os cookies continuam valendo, tenta de novo depois.")
    else:
        # Antes de dar a conta como deslogada: guarda o que a página mostrou e recarrega uma
        # vez (um carregamento ruim pelo proxy não deve derrubar a conta)
        try:
            from browser_session import save_screenshot
            save_screenshot(driver, f"login_nao_confirmado_{account_name}")
        except Exception:
            pass
        try:
            print(f"[load_account_cookies] {account_name}: a página parece deslogada "
                  f"({(driver.current_url or '')[:70]}); recarregando para conferir.")
            _abrir_paciente(driver, DOMAIN_URLS["youtube.com"], LOGIN_PAGINA_SECS, interromper=False)
            logado = estado_login_conferido(driver)
        except Exception:
            logado = None
        if logado:
            print(f"[load_account_cookies] Login confirmado para '{account_name}' (na 2ª conferência).")
            return True
    if logado is False:
        print(f"[load_account_cookies] Login NÃO confirmado para '{account_name}'. "
              f"Os cookies podem ter expirado: recapture com "
              f"'python3 account_cookies.py capture {account_name}'.")
    return logado


# ---------------------------------------------------------------------------
# Construção do driver
# ---------------------------------------------------------------------------

# O undetected_chromedriver modifica o executável do chromedriver ao abrir;
# duas aberturas ao mesmo tempo (threads) podem se atrapalhar.
_DRIVER_LOCK = threading.Lock()


def _new_driver(incognito: bool, devolver_foco: bool = True, conta: Optional[str] = None,
                headless: bool = False, registrar: bool = True) -> uc.Chrome:
    """
    registrar=False: a janela é SUA (capturar o login, conferir uma conta): fica fora do
    registro, e o vigia de uma caminhada rodando ao mesmo tempo não a minimiza.
    devolver_foco: depois de abrir, devolve o foco à janela em que você estava
    (o Chrome novo abre na frente). False quando você precisa usar a janela.
    conta: o navegador de uma conta usa o proxy dela (proxies.py), se ela tiver um;
    sem conta (navegadores anônimos): conexão normal.
    """
    with _DRIVER_LOCK:
        return _new_driver_unlocked(incognito, devolver_foco, conta, headless, registrar)


def _xdotool(*args: str) -> str:
    """Roda o xdotool (sudo apt install xdotool); "" se não der (sem xdotool, Wayland...)."""
    if not shutil.which("xdotool"):
        return ""
    try:
        return subprocess.run(["xdotool", *args], capture_output=True, text=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _janela_ativa() -> str:
    """Id da janela em que você está agora; "" fora do X11 (no Wayland o xdotool não vê)."""
    if os.environ.get("XDG_SESSION_TYPE", "x11") != "x11":
        return ""
    return _xdotool("getactivewindow")


# ---------------------------------------------------------------------------
# Vigia de janelas: minimiza, a cada VIGIA_SECS, as janelas dos navegadores DESTE programa
# que aparecerem (trocar de aba, abrir aba, o Chrome restaurando sozinho). Só mexe nos
# processos registrados (registrar_navegador): o seu Chrome fica em paz.
# ---------------------------------------------------------------------------

VIGIA_SECS = 3
# Navegador novo: abre NORMAL e só é minimizado quando o programa diz que está pronto
# (minimizar_janela: login conferido, página aberta). Minimizado cedo demais, o YouTube não
# termina de montar a página e o login "trava". Se ninguém liberar, o vigia assume depois disto
JANELA_GRACA_SECS = 10 * 60
_NAO_MINIMIZAR: Dict[int, float] = {}   # pid -> até quando o vigia deixa a janela aberta
_trava_vigia = threading.Lock()


def _segurar(pids, ate: float) -> None:
    with _trava_vigia:
        for pid in pids:
            _NAO_MINIMIZAR[pid] = max(ate, _NAO_MINIMIZAR.get(pid, 0))


def _soltar(pids) -> None:
    with _trava_vigia:
        for pid in pids:
            _NAO_MINIMIZAR.pop(pid, None)


def minimizar_janela(driver) -> None:
    """O navegador está pronto: minimiza e, daí em diante, o vigia mantém minimizado."""
    _soltar(getattr(driver, "_walk_pids", None) or [])
    try:
        driver.minimize_window()
    except Exception:
        pass


@contextmanager
def janela_aberta(driver):
    """Enquanto dentro, o vigia não minimiza a janela deste navegador (limpar o histórico,
    captcha esperando você)."""
    pids = list(getattr(driver, "_walk_pids", None) or [])
    _segurar(pids, float("inf"))
    try:
        yield
    finally:
        _soltar(pids)


def _janelas_do_pid(pid: int) -> List[str]:
    saida = _xdotool("search", "--onlyvisible", "--pid", str(pid))
    return [j for j in saida.split() if j.isdigit()]


def iniciar_vigia_janelas(parar: threading.Event, avisar=None) -> Optional[threading.Thread]:
    """
    Começa o vigia em segundo plano (para quando `parar` é setado). Se uma janela nossa
    pegou o foco, devolve o foco à última janela sua. Sem xdotool ou fora do X11, não faz nada
    (e avisa uma vez).
    """
    if not shutil.which("xdotool") or os.environ.get("XDG_SESSION_TYPE", "x11") != "x11":
        if avisar:
            avisar("[janelas] sem xdotool (sudo apt install xdotool) ou fora do X11: o vigia "
                   "que minimiza as janelas que aparecem fica desligado.")
        return None

    def vigiar():
        sua = None                                     # última janela ativa que não é nossa
        limpo_em = 0.0
        while not parar.wait(VIGIA_SECS):
            try:
                if time.time() - limpo_em > 60:          # navegadores mortos saem do registro
                    limpo_em = time.time()
                    n = limpar_registro_navegadores()
                    if n and avisar:
                        avisar(f"[janelas] {n} navegador(es) que já tinham fechado saíram do registro.")
                agora = time.time()
                with _trava_vigia:
                    livres = [n["pid"] for n in _ler_navegadores()
                              if _NAO_MINIMIZAR.get(n["pid"], 0) <= agora]
                nossas = {j for pid in livres for j in _janelas_do_pid(pid)}
                ativa = _janela_ativa()
                if ativa and ativa not in nossas:
                    sua = ativa
                for j in nossas:
                    _xdotool("windowminimize", j)
                if nossas and ativa in nossas and sua:
                    _xdotool("windowactivate", sua)    # o foco volta para onde você estava
            except Exception:
                pass                                   # o vigia nunca derruba a caminhada

    t = threading.Thread(target=vigiar, name="vigia-janelas", daemon=True)
    t.start()
    return t


# Executável do Chrome. None = o primeiro que existir, nesta ordem:
# google-chrome-stable, google-chrome, chromium, chromium-browser.
# (O undetected_chromedriver, sozinho, escolhe ao ACASO quando há mais de um
# instalado — por isso a versão "mudava" entre execuções.) Para fixar outro,
# coloque o caminho aqui (ex.: "/snap/bin/chromium").
CHROME_BINARY = None
CHROME_PREFERENCIA = ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser")

_chrome: Optional[tuple] = None          # (executável, versão principal)


def chrome_info() -> tuple:
    """
    (executável, versão principal) do Chrome que vai ser aberto. A versão é
    lida DO PRÓPRIO executável que o undetected_chromedriver usa, para o
    chromedriver baixado ser sempre da mesma versão (com dois Chromes
    instalados, 'google-chrome --version' podia responder pelo outro).
    """
    global _chrome
    if _chrome is None:
        binario = CHROME_BINARY or next(
            (shutil.which(n) for n in CHROME_PREFERENCIA if shutil.which(n)), None)
        versao = CHROME_VERSION_MAIN
        if binario and not versao:
            try:
                saida = subprocess.run([binario, "--version"], capture_output=True,
                                       text=True, timeout=15).stdout
                m = re.search(r"(\d+)\.\d+", saida)
                versao = int(m.group(1)) if m else None
                print(f"[chrome] {binario}: {saida.strip()} -> chromedriver {versao}.")
            except Exception as e:
                print(f"[chrome] Não consegui ler a versão de {binario} ({type(e).__name__}).")
        if not binario or not versao:
            print("[chrome] Defina CHROME_BINARY e/ou CHROME_VERSION_MAIN em account_cookies.py.")
        _chrome = (binario, versao)
    return _chrome


def chrome_major() -> Optional[int]:
    return chrome_info()[1]


_driver_path: Optional[str] = None


def chromedriver_path() -> str:
    """
    Um chromedriver JÁ MODIFICADO pelo undetected_chromedriver, separado por
    versão (~/.local/share/undetected_chromedriver/chromedriver_<versão>_patched),
    preparado uma vez e usado por TODOS os navegadores.

    Sem isso, cada navegador novo apaga e baixa de novo o mesmo arquivo do
    chromedriver; com vários navegadores abertos no mesmo programa (caminhada
    + busca da semente + prefetcher), um derrubava o outro.
    """
    global _driver_path
    if _driver_path is None:
        from undetected_chromedriver.patcher import Patcher
        versao = chrome_info()[1]
        destino = os.path.join(Patcher.data_path, f"chromedriver_{versao}_patched")
        with open(destino, "rb") if os.path.isfile(destino) else open(os.devnull, "rb") as fh:
            pronto = b"undetected chromedriver" in fh.read()
        if not pronto:
            print(f"[chrome] Preparando o chromedriver {versao} (uma vez só)...")
            patcher = Patcher(version_main=versao)
            patcher.auto()
            shutil.copy2(patcher.executable_path, destino)
            os.chmod(destino, 0o755)
        _driver_path = destino
    return _driver_path


class _PopenSessaoPropria(subprocess.Popen):
    """Popen que põe o processo numa sessão própria (fora do grupo do terminal)."""
    def __init__(self, *args, **kwargs):
        if os.name == "posix":
            kwargs.setdefault("start_new_session", True)
        super().__init__(*args, **kwargs)


@contextmanager
def _fora_do_ctrl_c():
    """
    Enquanto o Chrome e o chromedriver são abertos, os processos nascem numa
    sessão própria: o Ctrl+C do terminal não os mata na hora. Assim, ao
    interromper, a caminhada ainda grava os cookies ATUAIS da sessão e fecha
    o navegador direito (Chrome morto de repente deixa no perfil cookies
    velhos, que o Google pode recusar). O undetected_chromedriver e o Selenium
    usam subprocess.Popen; a troca vale só durante a abertura (_DRIVER_LOCK).
    """
    original = subprocess.Popen
    subprocess.Popen = _PopenSessaoPropria
    try:
        yield
    finally:
        subprocess.Popen = original


def _opcoes(incognito: bool, conta: Optional[str] = None, headless: bool = False) -> uc.ChromeOptions:
    options = uc.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--start-maximized")
    options.add_argument("--window-size=1366,768")
    if incognito:
        options.add_argument("--incognito")
    # janela minimizada ou atrás de outra: o Chrome continua desenhando a página e rodando
    # os timers (o vídeo toca normal e os screenshots pelo DevTools saem com a imagem)
    for arg in ("--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling",
                # o vídeo começa sozinho e com som (sem isso o YouTube abre mudo ou parado), e o
                # Chrome não suspende/pausa o vídeo de uma página minimizada
                "--autoplay-policy=no-user-gesture-required",
                "--disable-background-media-suspend"):
        options.add_argument(arg)
    if SEM_SOM:   # som desligado no Chrome inteiro (a página não sabe: para ela o vídeo tem som)
        options.add_argument("--mute-audio")
    for arg in proxies.argumentos_chrome(conta):      # proxy da conta (proxies.json), se houver
        options.add_argument(arg)
    if headless:   # sem janela o Chrome se anuncia "HeadlessChrome": usa o user agent do Chrome normal
        options.add_argument(f"--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                             f"(KHTML, like Gecko) Chrome/{chrome_info()[1]}.0.0.0 Safari/537.36")
    return options


_VERSAO_ERRADA = re.compile(r"only supports Chrome version \d+.*?Current browser version is (\d+)",
                            re.S)


def _abrir_chrome(incognito: bool, conta: Optional[str] = None, headless: bool = False) -> uc.Chrome:
    """
    Abre o Chrome. Se o Chrome se atualizou com o programa rodando, o
    chromedriver preparado no início fica velho ("This version of ChromeDriver
    only supports Chrome version X"): fecha o Chrome que sobrou, prepara o
    chromedriver da versão nova e tenta de novo.
    """
    global _chrome, _driver_path
    for tentativa in range(2):
        try:
            with _fora_do_ctrl_c():
                # headless: sem janela nenhuma, mas a página fica "visível" (carrega como numa
                # janela aberta); o user agent é o do Chrome normal (_opcoes)
                return uc.Chrome(options=_opcoes(incognito, conta, headless), version_main=chrome_info()[1],
                                 headless=headless,
                                 browser_executable_path=chrome_info()[0],
                                 driver_executable_path=chromedriver_path(), use_subprocess=True)
        except Exception as e:
            m = _VERSAO_ERRADA.search(str(e))
            if not m or tentativa:
                raise
            _fechar_chrome_sem_sessao(str(e))
            nova = int(m.group(1))
            print(f"[chrome] O Chrome foi atualizado (agora {nova}); preparando o "
                  f"chromedriver {nova}...")
            _chrome = (chrome_info()[0], nova)
            _driver_path = None


def _fechar_chrome_sem_sessao(erro: str) -> None:
    """Fecha o Chrome aberto pela tentativa que falhou (ninguém mais o controla)."""
    m = re.search(r"127\.0\.0\.1:(\d+)", erro)
    if not m:
        return
    for p in psutil.Process().children(recursive=True):
        try:
            if f"--remote-debugging-port={m.group(1)}" in " ".join(p.cmdline()):
                alvos = p.children(recursive=True) + [p]
                for q in alvos:
                    q.kill()
                psutil.wait_procs(alvos, timeout=5)
        except psutil.Error:
            pass


def _new_driver_unlocked(incognito: bool, devolver_foco: bool = True, conta: Optional[str] = None,
                         headless: bool = False, registrar: bool = True) -> uc.Chrome:
    # Não abre mais um navegador com a memória no limite (memoria.py)
    with memoria.reservar("navegador"):
        janela = _janela_ativa() if devolver_foco else None
        driver = _abrir_chrome(incognito, conta, headless)
    driver._headless = headless            # captcha num navegador sem janela: não dá para resolver
    if janela and not headless:                         # o Chrome novo abre na frente: devolve o foco
        time.sleep(0.5)
        _xdotool("windowactivate", janela)
    # Se a memória acabar, o Linux mata um Chrome (a caminhada reinicia o navegador)
    # em vez do programa
    pids = []
    for getter in (lambda: driver.browser_pid, lambda: driver.service.process.pid):
        try:
            pids.append(getter())
        except Exception:
            pass
    pids = [p for p in pids if p]
    memoria.preferir_matar(pids)
    driver._walk_pids = pids
    if registrar:
        registrar_navegador(pids)
    if registrar and not headless:                   # abre normal; minimiza quando estiver pronto
        _segurar(pids, time.time() + JANELA_GRACA_SECS)
    return driver


_trava_navegadores = threading.Lock()


def _ler_navegadores() -> List[Dict]:
    try:
        with open(NAVEGADORES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _gravar_navegadores(lista: List[Dict]) -> None:
    os.makedirs(COOKIES_DIR, exist_ok=True)
    tmp = NAVEGADORES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lista, f)
    os.replace(tmp, NAVEGADORES_PATH)


def registrar_navegador(pids) -> None:
    with _trava_navegadores:
        lista = _ler_navegadores()
        for pid in pids:
            try:
                lista.append({"pid": pid, "inicio": psutil.Process(pid).create_time()})
            except psutil.Error:
                pass
        _gravar_navegadores(lista)


def limpar_registro_navegadores() -> int:
    """Tira do registro os navegadores que já não existem (ou cujo pid foi reaproveitado por
    outro processo). Devolve quantos tirou."""
    with _trava_navegadores:
        lista = _ler_navegadores()
        vivos = []
        for n in lista:
            try:
                if abs(psutil.Process(n["pid"]).create_time() - n["inicio"]) <= 1:
                    vivos.append(n)
            except (psutil.Error, KeyError, TypeError):
                pass
        if len(vivos) != len(lista):
            _gravar_navegadores(vivos)
        return len(lista) - len(vivos)


def desregistrar_navegador(pids) -> None:
    with _trava_navegadores:
        _gravar_navegadores([n for n in _ler_navegadores() if n["pid"] not in set(pids)])


def fechar_navegadores_orfaos() -> int:
    """
    Fecha os navegadores registrados que ainda estão abertos (de uma execução
    que não fechou direito: terminal fechado, programa morto). Confere a hora
    de início para não matar outro processo que reaproveitou o mesmo pid.
    Devolve quantos processos fechou.
    """
    fechados = 0
    with _trava_navegadores:
        for n in _ler_navegadores():
            try:
                p = psutil.Process(n["pid"])
                if abs(p.create_time() - n["inicio"]) > 1:
                    continue
                alvos = p.children(recursive=True) + [p]
                for q in alvos:
                    try:
                        q.kill()
                        fechados += 1
                    except psutil.Error:
                        pass
                psutil.wait_procs(alvos, timeout=5)
            except psutil.Error:
                continue
        _gravar_navegadores([])
    return fechados


def _fechar_navegador(driver) -> None:
    """Fecha um navegador aberto por _new_driver por inteiro: quit, mata os processos que
    sobraram (abas, renderizadores) e o tira do registro. Usar no lugar de driver.quit()
    quando não há shutdown_session (que faz o mesmo): só o quit deixava o navegador no
    registro, e o vigia das janelas passava a procurar janelas dele para sempre."""
    pids = list(getattr(driver, "_walk_pids", None) or [])
    procs = []
    for pid in pids:
        try:
            p = psutil.Process(pid)
            procs += [p] + p.children(recursive=True)
        except psutil.Error:
            pass
    try:
        driver.quit()
    except Exception:
        pass
    _, vivos = psutil.wait_procs(procs, timeout=5)
    for p in vivos:
        try:
            p.kill()
        except psutil.Error:
            pass
    desregistrar_navegador(pids)


def build_driver_with_account(account_name: str, incognito: bool = True,
                              devolver_foco: bool = True, registrar: bool = True) -> uc.Chrome:
    """
    Abre o Chrome (incógnito por padrão) já logado na conta.
    Se o login não for confirmado, fecha o navegador e levanta erro, para a
    caminhada nunca rodar deslogada sem você perceber (isso contaminaria
    os dados com recomendações não personalizadas): LoginFalhou se a página
    pediu login (cookies mortos), LoginIncerto se a página não respondeu
    (os cookies continuam valendo).
    """
    driver = _new_driver(incognito, devolver_foco, conta=account_name, registrar=registrar)
    try:                                   # conta com proxy: confere a saída ANTES dos cookies
        proxies.conferir(driver, account_name)
    except proxies.ProxyFalhou as e:
        _fechar_navegador(driver)
        print(f"!!! [proxy] {e} A sessão não abre (a conta não é usada sem o proxy dela).")
        raise LoginIncerto(f"proxy de '{account_name}' indisponível: {e}")
    estado = load_account_cookies(driver, account_name)
    if not estado:
        _fechar_navegador(driver)
        if estado is None:
            raise LoginIncerto(f"Não deu para confirmar o login de '{account_name}' (página lenta).")
        raise LoginFalhou(f"Não foi possível logar na conta '{account_name}'.")
    return driver


# ---------------------------------------------------------------------------
# Captura manual (roda uma vez por conta)
# ---------------------------------------------------------------------------

def capture_account_cookies(account_name: str, email: Optional[str] = None) -> bool:
    """Abre o Chrome, espera o login manual e salva os cookies (cria o perfil se preciso)."""
    driver = _new_driver(incognito=False, devolver_foco=False, conta=account_name,
                         registrar=False)                       # você faz o login nela
    try:
        proxies.conferir(driver, account_name)  # conta com proxy: o login já é feito pelo país dela
        _abrir_paciente(driver, DOMAIN_URLS["youtube.com"])
        print(f"\n=== Capturando cookies da conta '{account_name}' ===")
        print("1. Faça login manualmente na janela do Chrome.")
        print("2. Confirme que o avatar da conta aparece no canto do YouTube.")
        input("3. Volte aqui e aperte Enter... ")
        return save_account_cookies(driver, account_name, {"email": email} if email else None)
    finally:
        _fechar_navegador(driver)


def _print_profiles() -> None:
    P = load_profiles()
    if not P:
        print(f"Nenhum perfil em {PROFILES_PATH}.")
        return
    print(f"{'id':12s} {'ativo':6s} {'login ok':8s} {'última sessão':20s} {'cookies':>7s}  "
          f"caminhada atual")
    for p in P:
        ativo = "sim" if is_active(p) else ("preso" if p.get("ativo") else "não")
        ok = "sim" if p.get("cookies_working", True) else (
            "recapt." if cookies_usable(p) else "NÃO")
        w = p.get("caminhada_atual")
        cam = (f"dia {w['dia']}, critério {w['criterio']}, {w['rounds_feitos']} rounds"
               if w else "-")
        print(f"{p['id']:12s} {ativo:6s} {ok:8s} {last_session(p) or 'nunca':20s} "
              f"{len(p.get('cookies', [])):7d}  {cam}")
    livre = choose_profile(P, skip_broken=True)
    print(f"\nPróximo perfil a ser escolhido: {livre['id'] if livre else 'nenhum (todos ativos)'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("modo", choices=["capture", "test", "list", "release", "migrate"])
    parser.add_argument("perfil", nargs="?")
    parser.add_argument("--email", help="e-mail da conta (só informativo; nunca a senha)")
    args = parser.parse_args()

    if args.modo in {"capture", "test", "release"} and not args.perfil:
        parser.error(f"'{args.modo}' precisa do id do perfil")

    if args.modo == "capture":
        capture_account_cookies(args.perfil, args.email)
    elif args.modo == "test":
        # Também "ressuscita" um perfil marcado sem login por engano: se o login
        # funciona, grava os cookies atuais e volta a marcá-lo como funcionando
        reserve_profile(args.perfil)          # não deixa testar um perfil em caminhada
        try:
            try:
                drv = build_driver_with_account(args.perfil, devolver_foco=False, registrar=False)
            except LoginIncerto as e:
                print(f"{e} Rode o teste de novo.")
            except LoginFalhou as e:
                mark_cookies(args.perfil, False)
                print(f"{e} Recapture: python3 account_cookies.py capture {args.perfil}")
            else:
                save_account_cookies(drv, args.perfil)
                mark_cookies(args.perfil, True)
                print(f"Perfil '{args.perfil}' marcado como funcionando (cookies atualizados).")
                input("Login OK. Confira a janela e aperte Enter para fechar... ")
                drv.quit()
        finally:
            release_profile(args.perfil, walked=False)
    elif args.modo == "release":
        release_profile(args.perfil, walked=False)
    elif args.modo == "migrate":
        migrate_old_files()
        _print_profiles()
    else:
        _print_profiles()