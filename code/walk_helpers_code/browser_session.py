# -*- coding: utf-8 -*-
"""
browser_session.py

Ciclo de vida do navegador durante a caminhada, inspirado no SI de
Hosseinmardi et al. ("Monitoring experiment sessions"):

- Reinício periódico: fecha e reabre o Chrome a cada N vídeos, com
  N = base ± variação aleatória (um intervalo exato também é um padrão).
- Pausa entre fechar e reabrir: base ± variação aleatória.
- Fechamento sem zumbis: anota os PIDs do Chrome e do chromedriver ao
  abrir, e ao fechar confere que todos morreram, matando os que sobrarem.
- Detecção de vídeo travado: se o vídeo não começar a tocar dentro do
  tempo limite, salva um screenshot (o paper usou prints para confirmar
  manualmente que era detecção de bot).
- Navegação com limite de tempo (safe_get): uma página que não termina
  de carregar não trava mais o script por 120 s.
- Cookies renovados a cada reinício, para o login continuar válido em
  caminhadas longas.

O que NÃO se perde num reinício: o histórico da conta (fica no servidor
do YouTube) e as variáveis da caminhada (o processo Python continua vivo).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import base64
import os
import random
import time
from datetime import datetime, timedelta

import psutil
from selenium.common.exceptions import TimeoutException, WebDriverException

from account_cookies import (aceitar_consentimento, build_driver_with_account, desregistrar_navegador,
                             save_account_cookies)

# A caminhada liga (MINIMIZAR_JANELAS): depois de um captcha resolvido, a janela volta a minimizar
MINIMIZAR = False


# Reiniciar a cada 5 ± 1 vídeos (ou seja, entre 4 e 6).
# O walk.py sobrescreve a base com RESTART_AFTER_N_VIDEOS.
RESTART_EVERY_BASE = 5
RESTART_EVERY_JITTER = 1

# Pausa entre fechar e reabrir: 10 min ± até 10 min (entre 0 e 20 min)
RESTART_PAUSE_BASE_SECS = 10 * 60
RESTART_PAUSE_JITTER_SECS = 10 * 60

# Tempo máximo para o vídeo começar a tocar antes de considerar travado
PLAYBACK_TIMEOUT_SECS = 30

# Tempo máximo para uma página terminar de carregar em safe_get. Sem isso,
# o único limite é o timeout interno de 120 s da conexão com o chromedriver.
PAGE_LOAD_TIMEOUT_SECS = 60     # pelos proxies, o YouTube de outro continente demora

SCREENSHOTS_DIR = "screenshots"

# Tempo de espera para os processos saírem sozinhos após driver.quit()
PROCESS_EXIT_TIMEOUT_SECS = 5


# ---------------------------------------------------------------------------
# Sorteios
# ---------------------------------------------------------------------------

def next_restart_threshold() -> int:
    """Quantos vídeos até o próximo reinício: BASE ± JITTER (mínimo 1)."""
    return max(1, RESTART_EVERY_BASE + random.randint(-RESTART_EVERY_JITTER, RESTART_EVERY_JITTER))


def restart_pause_secs() -> float:
    """Duração da pausa entre fechar e reabrir: BASE ± JITTER (mínimo 0)."""
    jitter = random.uniform(-RESTART_PAUSE_JITTER_SECS, RESTART_PAUSE_JITTER_SECS)
    return max(0.0, RESTART_PAUSE_BASE_SECS + jitter)


# ---------------------------------------------------------------------------
# Abrir e fechar sessões
# ---------------------------------------------------------------------------

def start_session(account_name: str):
    """
    Abre o Chrome incógnito já logado na conta e anota os PIDs do Chrome
    e do chromedriver no próprio objeto do driver, para o fechamento
    conseguir rastreá-los mesmo se o Selenium perder a conexão.
    """
    driver = build_driver_with_account(account_name)
    driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT_SECS)

    pids = []
    for getter in (lambda: driver.browser_pid, lambda: driver.service.process.pid):
        try:
            pid = getter()
            if pid:
                pids.append(pid)
        except Exception:
            pass

    driver._walk_pids = pids
    print(f"[start_session] Sessão aberta para '{account_name}' (PIDs: {pids}).")
    return driver


def _collect_processes(pids):
    """Processos anotados + todos os filhos deles (abas, renderizadores...)."""
    procs = {}
    for pid in pids:
        try:
            p = psutil.Process(pid)
            procs[p.pid] = p
            for child in p.children(recursive=True):
                procs[child.pid] = child
        except psutil.NoSuchProcess:
            pass
    return list(procs.values())


def shutdown_session(driver) -> None:
    """
    Fecha o navegador e garante que nenhum processo fique para trás.
    Funciona mesmo se o Selenium já tiver perdido a conexão com o Chrome,
    porque usa os PIDs anotados em start_session.
    """
    procs = _collect_processes(getattr(driver, "_walk_pids", []))
    desregistrar_navegador(getattr(driver, "_walk_pids", []))

    try:
        driver.quit()
    except Exception as e:
        print(f"[shutdown_session] driver.quit() falhou ({type(e).__name__}); "
              f"encerrando os processos diretamente.")

    # wait_procs também "recolhe" processos filhos que já morreram mas
    # continuam na tabela do sistema (os zumbis propriamente ditos).
    _, alive = psutil.wait_procs(procs, timeout=PROCESS_EXIT_TIMEOUT_SECS)

    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass

    if alive:
        psutil.wait_procs(alive, timeout=PROCESS_EXIT_TIMEOUT_SECS)
        print(f"[shutdown_session] {len(alive)} processo(s) não saíram sozinhos "
              f"e foram encerrados à força.")
    else:
        print(f"[shutdown_session] Navegador fechado ({len(procs)} processo(s) encerrados).")


def restart_session(driver, account_name: str, save_cookies: bool = True):
    """
    Renova os cookies, fecha o navegador, pausa e abre uma sessão nova.

    save_cookies=False é para quando o navegador caiu: não há sessão viva
    de onde ler cookies, então reaproveitamos os já salvos no JSON.
    """
    if save_cookies:
        try:
            save_account_cookies(driver, account_name)
        except Exception as e:
            print(f"[restart_session] Não foi possível renovar os cookies "
                  f"({type(e).__name__}); os salvos anteriormente serão usados.")

    shutdown_session(driver)

    pausa = restart_pause_secs()
    retorno = datetime.now() + timedelta(seconds=pausa)
    print(f"[restart_session] Pausa de {pausa / 60:.1f} min; "
          f"retomando por volta de {retorno:%H:%M}.")
    time.sleep(pausa)

    return start_session(account_name)


# ---------------------------------------------------------------------------
# Detecção de vídeo travado
# ---------------------------------------------------------------------------

# Olha o <video> do player principal (a página pode ter outros, como
# prévias ao passar o mouse). Mesmos critérios de is_actually_playing.
_PLAYING_JS = """
var v = document.querySelector('#movie_player video') || document.querySelector('video');
return !!v && !v.paused && !v.ended && v.readyState > 2 && v.currentTime > 0;
"""


def wait_for_playback(driver, timeout: float = PLAYBACK_TIMEOUT_SECS) -> bool:
    """
    Espera até `timeout` segundos o vídeo começar a tocar. Retorna False se
    ele não começar: é o sintoma de throttling que o paper descreve (o
    vídeo fica carregando indefinidamente).
    Um anúncio tocando conta como "tocando", já que ele usa o mesmo player.
    """
    fim = time.time() + timeout
    while time.time() < fim:
        if driver.execute_script(_PLAYING_JS):
            return True
        time.sleep(1.0)
    return False


def print_da_pagina(driver, path: str) -> bool:
    """
    Print da página direto pelo Chrome (DevTools). O driver.save_screenshot do
    chromedriver "ativa" a aba antes, o que traz a janela para a frente da sua tela.
    """
    dados = driver.execute_cdp_cmd("Page.captureScreenshot", {"format": "png"})
    with open(path, "wb") as f:
        f.write(base64.b64decode(dados["data"]))
    return True


def fechar_abas_extras(driver, manter=(), nome: str = "abas") -> int:
    """
    Fecha toda aba que não está em `manter` (e, sem `manter`, todas menos a atual): abas
    abertas sem a gente pedir (um clique que caiu num anúncio, um link com target=_blank...)
    se acumulavam até o Chrome travar. Volta para a aba em que estava (ou a 1ª de `manter`)
    e, com MINIMIZAR, minimiza de novo (trocar de aba traz a janela para a frente).
    Mostra o site de cada aba fechada, para sabermos de onde vêm. Devolve quantas fechou.
    """
    try:
        abas = list(driver.window_handles)
        atual = driver.current_window_handle
    except WebDriverException:
        return 0
    ficar = [h for h in manter if h in abas] or [atual]
    extras = [h for h in abas if h not in ficar]
    if not extras:
        return 0
    sites = []
    for h in extras:
        try:
            driver.switch_to.window(h)
            sites.append((driver.current_url or "?").split("/")[2] if "//" in (driver.current_url or "")
                         else (driver.current_url or "?")[:30])
            driver.close()
        except WebDriverException:
            pass
    try:
        driver.switch_to.window(atual if atual in ficar else ficar[0])
        if MINIMIZAR:
            driver.minimize_window()
    except WebDriverException:
        pass
    print(f"[{nome}] !!! fechei {len(extras)} aba(s) que abriram sozinhas ({', '.join(sites)}).")
    return len(extras)


def save_screenshot(driver, reason: str, video_id: str = "") -> str:
    """Salva um print em screenshots/<data_hora>_<motivo>_<video_id>.png."""
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    nome = f"{datetime.now():%Y%m%d_%H%M%S}_{reason}"
    if video_id:
        nome += f"_{video_id}"
    path = os.path.join(SCREENSHOTS_DIR, nome + ".png")

    try:
        print_da_pagina(driver, path)
        print(f"[save_screenshot] Screenshot salvo em '{path}'.")
    except Exception as e:
        print(f"[save_screenshot] Não foi possível salvar o screenshot ({type(e).__name__}).")
    return path


# ---------------------------------------------------------------------------
# Navegação com limite de tempo
# ---------------------------------------------------------------------------

# Verificação de robô (captcha): a página /sorry/ do Google (com o formulário do captcha).
# safe_get NÃO recarrega enquanto ela estiver na tela (recarregar fecharia o captcha que
# a pessoa está resolvendo): traz a janela para a frente, avisa e espera até
# ESPERA_CAPTCHA_SECS. Quem usa o módulo pode ligar o aviso (AVISO_CAPTCHA(msg)) e o
# "pare de esperar" (PARAR_ESPERA() -> True, ex.: Ctrl+C).
ESPERA_CAPTCHA_SECS = 15 * 60
CHECAR_CAPTCHA_SECS = 3
AVISO_CAPTCHA = None
PARAR_ESPERA = None
_CAPTCHA_JS = """
return !!document.querySelector('#captcha-form, form[action*="/sorry/"]');
"""


def tem_captcha(driver) -> bool:
    """A página atual é a verificação de robô (captcha)?"""
    try:
        if "/sorry/" in (driver.current_url or ""):
            return True
        return bool(driver.execute_script(_CAPTCHA_JS))
    except Exception:                          # qualquer falha ao olhar a página: não é captcha
        return False


def esperar_captcha(driver, url: str = "") -> bool:
    """
    Se a página atual é um captcha, espera a pessoa resolver SEM recarregar nada:
    traz a janela para a frente, avisa e confere a cada CHECAR_CAPTCHA_SECS, até
    ESPERA_CAPTCHA_SECS. Resolvido e fora de `url`: abre `url` de novo. True se não
    havia captcha ou ele foi resolvido; False se o tempo acabou (ou pediram para parar).
    """
    if not tem_captcha(driver):
        return True
    if getattr(driver, "_headless", False):     # sem janela: ninguém consegue resolver
        print("[captcha] !!! captcha num navegador sem janela (comentários anônimos): "
              "desisto deste vídeo.")
        save_screenshot(driver, "captcha_headless")
        return False
    msg = (f"o YouTube pediu verificação de robô (captcha). Resolva na janela que veio para a "
           f"frente; a página não será recarregada enquanto isso (até {ESPERA_CAPTCHA_SECS // 60} min).")
    print(f"[captcha] !!! {msg}")
    save_screenshot(driver, "captcha")
    try:
        driver.maximize_window()
    except WebDriverException:
        pass
    if AVISO_CAPTCHA:
        try:
            AVISO_CAPTCHA(msg)
        except Exception:
            pass
    try:
        from account_cookies import janela_aberta          # o vigia deixa a janela aberta
        with janela_aberta(driver):
            return _esperar_resolver(driver, url)
    except ImportError:
        return _esperar_resolver(driver, url)


def _esperar_resolver(driver, url: str) -> bool:
    fim = time.time() + ESPERA_CAPTCHA_SECS
    while time.time() < fim:
        time.sleep(CHECAR_CAPTCHA_SECS)
        if PARAR_ESPERA and PARAR_ESPERA():
            return False
        if not tem_captcha(driver):
            print("[captcha] verificação resolvida; continuando.")
            if MINIMIZAR:
                try:
                    driver.minimize_window()
                except WebDriverException:
                    pass
            if url and url.split("#")[0] not in (driver.current_url or ""):
                try:
                    driver.get(url)
                except TimeoutException:
                    pass
            return True
    print(f"[captcha] !!! não resolvida em {ESPERA_CAPTCHA_SECS // 60} min.")
    return False


def safe_get(driver, url: str) -> None:
    """
    driver.get com limite de PAGE_LOAD_TIMEOUT_SECS. Se a página não
    terminar de carregar a tempo, salva um screenshot, interrompe o
    carregamento e segue: muitas vezes a página já está utilizável, e se o
    vídeo não tocar, wait_for_playback detecta depois.
    Se a página carregada (ou a que já estava aberta) é a verificação de robô,
    espera resolverem sem recarregar (esperar_captcha).

    Se o Chrome estiver completamente travado, o erro de rede (urllib3)
    não é tratado aqui: ele sobe até o except do run_walk, que reinicia.
    """
    if tem_captcha(driver) and not esperar_captcha(driver):
        return                                  # não resolvido: não recarrega por cima dele
    try:
        driver.get(url)
    except TimeoutException:
        print(f"[safe_get] Página não terminou de carregar em "
              f"{PAGE_LOAD_TIMEOUT_SECS}s: {url}")
        save_screenshot(driver, "carregamento_lento")
        try:
            driver.execute_script("window.stop();")
        except WebDriverException:
            pass
    aceitar_consentimento(driver)
    esperar_captcha(driver, url)