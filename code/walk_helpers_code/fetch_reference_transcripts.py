# -*- coding: utf-8 -*-
"""
fetch_reference_transcripts.py

Baixa as transcrições dos vídeos da referência (reference_corpus.json)
lendo o painel "Show transcript" de cada vídeo, num Chrome anônimo SEM
login: nada entra no histórico de nenhuma conta.

Tudo vai para o cache transcripts/<video_id>.json (o mesmo do walk moral).
Pode interromper com Ctrl+C a qualquer momento: rodar de novo continua de
onde parou. Quando terminar, rode build_reference_corpus.py de novo para o
text_full passar a incluir as transcrições.

Uso:
  python3 fetch_reference_transcripts.py                  # só os que faltam
  python3 fetch_reference_transcripts.py --retry-missing  # tenta de novo os
        que a página disse não ter transcrição (ex.: depois de ajustar seletores)
  python3 fetch_reference_transcripts.py --limit 20       # teste com poucos
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import json
import os
import random
import time

from account_cookies import _new_driver
from browser_session import (safe_get, save_screenshot, shutdown_session,
                             PAGE_LOAD_TIMEOUT_SECS)
from transcripts import get_transcript_from_page, load_cached

REFERENCE_PATH = "reference_corpus.json"

# Pausa entre vídeos (segundos), para o ritmo parecer de gente
PAUSE_BETWEEN_VIDEOS = (4.0, 10.0)
# Espera depois de abrir o vídeo, antes de procurar o painel
PAGE_SETTLE_SECS = (3.0, 5.0)
# Reinicia o navegador a cada N ± 10 vídeos
RESTART_EVERY = 40
# Falhas seguidas até parar para inspecionar (layout mudou? bloqueio?)
MAX_CONSECUTIVE_FAILURES = 8

# Trechos do motivo de bloqueio do player que indicam verificação de robô
# ("Sign in to confirm you're not a bot"). Vídeo com restrição de idade também
# pede login, mas com outro motivo, e só conta como "sem transcrição".
BOT_CHECK_MARKERS = ("not a bot", "não é um robô", "nao e um robo")

_PLAYABILITY_JS = """
var p = document.getElementById('movie_player');
var r = (p && p.getPlayerResponse) ? p.getPlayerResponse() : window.ytInitialPlayerResponse;
if (!r || !r.playabilityStatus) return null;
var s = r.playabilityStatus;
return [s.status || '', s.reason || '', JSON.stringify(s.errorScreen || {})];
"""


def _start_browser(headless: bool = False):
    """Chrome anônimo sem login, com os PIDs anotados para o shutdown_session.
    headless: sem janela (não aparece na tela; a página carrega como numa janela aberta)."""
    driver = _new_driver(incognito=True, devolver_foco=not headless, headless=headless)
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
    return driver


def _bot_check(driver) -> bool:
    """True se o YouTube bloqueou a página pedindo para provar que não é robô."""
    try:
        if "/sorry/" in driver.current_url:
            return True
        st = driver.execute_script(_PLAYABILITY_JS)
    except Exception:
        return False
    if not st or st[0] == "OK":
        return False
    texto = (st[1] + " " + st[2]).lower()
    return any(m in texto for m in BOT_CHECK_MARKERS)


def _pending(video_ids, retry_missing: bool):
    pendentes = []
    for vid in video_ids:
        c = load_cached(vid)
        if c is None:
            pendentes.append(vid)
        elif (not c.get("available") and retry_missing
              and c.get("source", "api") == "page"):
            pendentes.append(vid)
    return pendentes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--retry-missing", action="store_true",
                        help="tenta de novo os vídeos que a página disse não ter transcrição")
    parser.add_argument("--limit", type=int, default=None, help="no máximo N vídeos nesta execução")
    args = parser.parse_args()

    with open(REFERENCE_PATH, encoding="utf-8") as f:
        video_ids = [v["video_id"] for v in json.load(f)["videos"]]
    pendentes = _pending(video_ids, args.retry_missing)
    if args.limit:
        pendentes = pendentes[:args.limit]
    print(f"[fetch] {len(video_ids)} vídeos na referência; {len(pendentes)} para buscar.")
    if not pendentes:
        return

    driver = _start_browser()
    proximo_reinicio = RESTART_EVERY + random.randint(-10, 10)
    desde_reinicio = 0
    falhas_seguidas = 0
    com, sem = 0, 0
    inicio = time.time()

    try:
        for i, vid in enumerate(pendentes, 1):
            if desde_reinicio >= proximo_reinicio:
                shutdown_session(driver)
                time.sleep(random.uniform(20, 60))
                driver = _start_browser()
                desde_reinicio = 0
                proximo_reinicio = RESTART_EVERY + random.randint(-10, 10)

            safe_get(driver, f"https://www.youtube.com/watch?v={vid}")
            time.sleep(random.uniform(*PAGE_SETTLE_SECS))
            desde_reinicio += 1

            if _bot_check(driver):
                save_screenshot(driver, "verificacao_robo", vid)
                print("[fetch] O YouTube pediu verificação de robô. Parando; espere algumas "
                      "horas e rode de novo (o que já foi baixado está salvo).")
                break

            # Silencia e pausa: só precisamos da página, não do vídeo tocando
            try:
                driver.execute_script(
                    "var v = document.querySelector('#movie_player video');"
                    "if (v) { v.muted = true; v.pause(); }")
            except Exception:
                pass

            data = get_transcript_from_page(driver, vid, retry_unavailable=True)
            if data:
                com += 1
                falhas_seguidas = 0
            else:
                sem += 1
                falhas_seguidas += 1
                if falhas_seguidas >= MAX_CONSECUTIVE_FAILURES:
                    save_screenshot(driver, "transcricao_falhas_seguidas", vid)
                    print(f"[fetch] {falhas_seguidas} vídeos seguidos sem transcrição: pode ser "
                          f"mudança no layout do painel. Parando para inspecionar (veja o "
                          f"screenshot e teste com 'python3 transcripts.py {vid}').")
                    break

            if i % 10 == 0 or i == len(pendentes):
                decorrido = time.time() - inicio
                resta = decorrido / i * (len(pendentes) - i)
                print(f"[fetch] {i}/{len(pendentes)}  com transcrição: {com}  sem: {sem}  "
                      f"(faltam ~{resta / 60:.0f} min)")

            time.sleep(random.uniform(*PAUSE_BETWEEN_VIDEOS))

    except KeyboardInterrupt:
        print("\n[fetch] Interrompido; o que já foi baixado está salvo.")
    finally:
        shutdown_session(driver)

    print(f"[fetch] Fim: {com} com transcrição, {sem} sem. Agora rode "
          f"'python3 build_reference_corpus.py' para atualizar a referência.")


if __name__ == "__main__":
    main()