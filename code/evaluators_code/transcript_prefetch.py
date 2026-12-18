# -*- coding: utf-8 -*-
"""
transcript_prefetch.py

Busca transcrições em SEGUNDO PLANO, num Chrome anônimo SEM login, enquanto
a caminhada assiste o vídeo atual no navegador logado. Usado pelo walk moral
para escolher o próximo vídeo pela transcrição dos candidatos.

- Sem login: abrir os candidatos aqui não entra no histórico da conta e não
  mexe nas recomendações da caminhada.
- Tudo vai para o cache transcripts/ (o mesmo do resto do projeto); o que já
  está no cache não é buscado de novo.
- Se o YouTube pedir verificação de robô, ou o navegador cair e não voltar,
  o prefetcher se DESLIGA pelo resto da execução: os candidatos passam a ser
  avaliados por título + descrição (o walk registra isso no log).

Uso (dentro do walk):
    pf = TranscriptPrefetcher()
    pf.request(["id1", "id2", ...])     # começa a buscar em segundo plano
    ...                                 # assiste o vídeo atual
    pf.wait(["id1", "id2", ...], 120)   # espera terminar (ou o tempo acabar)
    pf.close()                          # no fim da execução
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import random
import threading
import time
from typing import List, Optional

from browser_session import safe_get, save_screenshot, shutdown_session
from fetch_reference_transcripts import _start_browser, _bot_check
from transcripts import get_transcript_from_page, load_cached

# Espera depois de abrir o vídeo, antes de procurar o painel
PAGE_SETTLE_SECS = (3.0, 5.0)
# Pausa entre vídeos
PAUSE_BETWEEN_VIDEOS = (2.0, 5.0)
# Reinicia o navegador anônimo a cada N ± 10 vídeos
RESTART_EVERY = 40


def _ja_buscado(video_id: str) -> bool:
    """Já tem registro no cache (com ou sem transcrição): não precisa abrir."""
    return load_cached(video_id) is not None


class TranscriptPrefetcher:
    def __init__(self):
        self._driver = None
        self._lock = threading.Condition()
        self._fila: List[str] = []
        self._em_andamento: Optional[str] = None
        self._parar = False
        self.disabled_reason: Optional[str] = None
        self._desde_reinicio = 0
        self._proximo_reinicio = RESTART_EVERY + random.randint(-10, 10)
        self._thread = threading.Thread(target=self._loop, name="prefetch", daemon=True)
        self._thread.start()

    # -- API ---------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self.disabled_reason is None

    def request(self, video_ids: List[str]) -> None:
        """Troca a fila pelos vídeos pedidos (na ordem dada) que ainda não estão no cache."""
        with self._lock:
            if not self.enabled:
                return
            self._fila = [v for v in video_ids if not _ja_buscado(v)]
            self._lock.notify_all()

    def wait(self, video_ids: List[str], timeout: float) -> bool:
        """
        Espera até todos os vídeos pedidos terem sido buscados (ou o
        prefetcher desligar, ou o tempo acabar). True se terminou a tempo.
        """
        fim = time.time() + timeout
        with self._lock:
            while True:
                pendentes = [v for v in video_ids
                             if v in self._fila or v == self._em_andamento]
                if not pendentes or not self.enabled:
                    return not pendentes
                resta = fim - time.time()
                if resta <= 0:
                    print(f"[prefetch] Tempo esgotado esperando {len(pendentes)} transcrição(ões); "
                          f"seguindo com o que há.")
                    return False
                self._lock.wait(timeout=min(resta, 1.0))

    def close(self) -> None:
        with self._lock:
            self._parar = True
            self._lock.notify_all()
        self._thread.join(timeout=60)
        self._fechar_navegador()

    # -- Trabalho em segundo plano --------------------------------------------

    def _fechar_navegador(self) -> None:
        if self._driver is not None:
            try:
                shutdown_session(self._driver)
            except Exception:
                pass
            self._driver = None

    def _desligar(self, motivo: str) -> None:
        print(f"[prefetch] Desligado ({motivo}); os candidatos passam a ser avaliados por "
              f"título + descrição.")
        with self._lock:
            self.disabled_reason = motivo
            self._fila = []
            self._em_andamento = None
            self._lock.notify_all()
        self._fechar_navegador()

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._parar and (not self._fila or not self.enabled):
                    self._lock.wait()
                if self._parar:
                    return
                vid = self._fila.pop(0)
                self._em_andamento = vid
            try:
                if not _ja_buscado(vid):
                    self._buscar(vid)
            except Exception as e:
                print(f"[prefetch] {vid}: falha ({type(e).__name__}); reiniciando o navegador.")
                self._fechar_navegador()
                try:
                    self._driver = _start_browser()
                except Exception as e2:
                    self._desligar(f"navegador anônimo não abriu: {type(e2).__name__}")
            finally:
                with self._lock:
                    self._em_andamento = None
                    self._lock.notify_all()

    def _buscar(self, vid: str) -> None:
        if self._driver is None:
            self._driver = _start_browser()
        elif self._desde_reinicio >= self._proximo_reinicio:
            self._fechar_navegador()
            self._driver = _start_browser()
            self._desde_reinicio = 0
            self._proximo_reinicio = RESTART_EVERY + random.randint(-10, 10)

        safe_get(self._driver, f"https://www.youtube.com/watch?v={vid}")
        time.sleep(random.uniform(*PAGE_SETTLE_SECS))
        self._desde_reinicio += 1

        if _bot_check(self._driver):
            save_screenshot(self._driver, "prefetch_verificacao_robo", vid)
            self._desligar("o YouTube pediu verificação de robô")
            return
        try:
            self._driver.execute_script(
                "var v = document.querySelector('#movie_player video');"
                "if (v) { v.muted = true; v.pause(); }")
        except Exception:
            pass
        get_transcript_from_page(self._driver, vid, retry_unavailable=False)
        time.sleep(random.uniform(*PAUSE_BETWEEN_VIDEOS))