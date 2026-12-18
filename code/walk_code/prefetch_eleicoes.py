# -*- coding: utf-8 -*-
"""
prefetch_eleicoes.py

Prepara os candidatos do próximo round em segundo plano, separando as duas
partes do trabalho:

1. BUSCA (uma thread por caminhada, num Chrome anônimo sem login): para cada
   candidato, abre uma ABA nova, lê a transcrição e os primeiros
   comentários (até somar PALAVRAS_COMENTARIOS palavras), e FECHA a aba. Sem login: não entra no histórico da conta.
   O que já está no cache (transcripts/, comentarios/) nem é aberto. Sem
   transcrição na página, baixa o áudio (yt-dlp, sem login) para o Whisper,
   que roda na AVALIAÇÃO e transcreve só os 3 minutos usados nas notas.

   (Uma aba só: o candidato é aberto nela e, lidos os dados, a aba volta
   para uma página em branco — o equivalente a fechá-la, sem abrir/fechar
   abas que pulam na tela.)

2. AVALIAÇÃO (UMA thread para o programa inteiro, o Avaliador): tradução,
   filtro de eleição e nota do critério, com as abas já fechadas. Só uma
   inferência roda por vez (os modelos não disputam o processador), e o
   Avaliador ALTERNA entre as caminhadas: um candidato de uma, um da outra,
   para nenhuma andar muito à frente da outra.

3. RECOMENDADOS SEM LOGIN (na mesma thread de busca, com prioridade): o vídeo
   que a caminhada está assistindo é aberto no navegador anônimo e os seus
   recomendados da barra são lidos, para comparar com os da conta.

Se o YouTube pedir verificação de robô, a busca PARA e manda uma notificação:
a janela anônima vem para a frente com a verificação, para alguém resolver.
  1. resolvida em até 3 min: a busca continua de onde parou;
  2. não resolvida: fecha o navegador anônimo, abre um NOVO e tenta o mesmo
     vídeo. Se passar, segue normalmente; se pedir verificação de novo,
     notifica e espera mais 3 min;
  3. ainda não resolvida: a busca se desliga (disabled_reason) e a caminhada
     encerra a sessão (caminhada_eleicoes: BuscaBloqueada; o round em
     andamento não conta e a caminhada retoma nesse vídeo depois). Outra
     caminhada começa, com um navegador anônimo novo.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import random
import threading
import time
from collections import deque
from typing import Callable, Dict, List, Optional, Tuple

import comentarios
import memoria
from browser_session import fechar_abas_extras, safe_get, save_screenshot, shutdown_session
from fetch_reference_transcripts import _start_browser, _bot_check
from transcripts import (audio_baixado, baixar_audio, falta_transcrever,
                         get_transcript_from_page, load_cached)

PAGE_SETTLE_SECS = (3.0, 5.0)
PAUSE_BETWEEN_VIDEOS = (1.0, 3.0)
RESTART_EVERY = 40
MINIMIZAR = False             # False: a janela dos candidatos fica aberta, em branco entre um e outro
PALAVRAS_COMENTARIOS = 250    # lê comentários até somar estas palavras (a caminhada ajusta)
TEMPO_COMENTARIOS_MAX_SECS = 5 * 60   # modo "até N comentários" (max_comentarios): limite de tempo
# Comentários rápidos (comentarios_rapidos): rola a cada PAUSA_RAPIDA_SECS e para depois
# de PARADO_RAPIDO_SECS sem nenhum comentário novo (mesmo que a página tenha mais)
PAUSA_RAPIDA_SECS = 0.5
# Navegador anônimo LEVE: bloqueia o que a leitura de comentários, transcrição e
# barra não usa (o vídeo, que o player baixa mesmo pausado, e as imagens:
# miniaturas e um avatar por comentário). Se transcrições, comentários ou a
# barra pararem de vir, ponha False. Só este navegador: o da conta não muda.
MODO_LEVE = True
BLOQUEADOS_LEVE = ["*googlevideo.com/videoplayback*", "*i.ytimg.com/*", "*i9.ytimg.com/*",
                   "*yt3.ggpht.com/*", "*yt3.googleusercontent.com/*"]
PARADO_RAPIDO_SECS = 2.0
ESPERA_CAPTCHA_SECS = 3 * 60  # tempo para alguém resolver a verificação de robô (por tentativa)
CHECAR_CAPTCHA_SECS = 10      # de quanto em quanto tempo confere se já foi resolvida
RECARREGAR_SECS = 60          # bloqueio no player (não é captcha): recarrega para conferir
BAIXAR_AUDIO = True           # sem transcrição na página: baixa o áudio para o Whisper

Item = Tuple[str, object]          # (video_id, metadados)


def _sem_comentarios(meta) -> bool:
    """A API diz que o vídeo não tem comentários (não precisa abrir a página por eles)."""
    try:
        return int((meta or [None] * 5)[4]) == 0
    except (TypeError, ValueError):
        return False


def _faltam_comentarios(com, palavras: int, meta=None, maximo: Optional[int] = None) -> bool:
    """
    Faltam comentários no cache? Até `palavras` palavras dos comentários
    principais; com `maximo`, até `maximo` comentários contando as respostas.
    "completo": numa visita anterior a página não tinha mais comentários.
    """
    if _sem_comentarios(meta) or (com or {}).get("completo"):
        return False
    if maximo:
        return len((com or {}).get("comentarios", [])) < maximo
    return comentarios.palavras(comentarios.principais(com)) < palavras


def _precisa_abrir(vid: str, palavras: int = PALAVRAS_COMENTARIOS, meta=None,
                   maximo: Optional[int] = None) -> bool:
    return (load_cached(vid) is None
            or _faltam_comentarios(comentarios.carregar(vid), palavras, meta, maximo))


def _erro(e: Exception) -> Dict:
    return {"erro": f"{type(e).__name__}: {str(e)[:100]}", "passou": False,
            "tem_transcricao": None, "prob_eleicao": None, "nota": None}


# ---------------------------------------------------------------------------
# Avaliador: uma inferência por vez, alternando entre as caminhadas
# ---------------------------------------------------------------------------

class Avaliador:
    def __init__(self):
        self._lock = threading.Condition()
        self._filas: Dict[str, deque] = {}       # dono -> fila de tarefas
        self._ordem: List[str] = []              # rodízio entre os donos
        self._vez = 0
        self._thread = threading.Thread(target=self._loop, name="avaliador", daemon=True)
        self._thread.start()

    def enviar(self, dono: str, tarefa: Callable[[], None]) -> None:
        with self._lock:
            if dono not in self._filas:
                self._filas[dono] = deque()
                self._ordem.append(dono)
            self._filas[dono].append(tarefa)
            self._lock.notify_all()

    def descartar(self, dono: str) -> None:
        """Esquece as tarefas pendentes de uma caminhada (ex.: a sessão dela acabou)."""
        with self._lock:
            if dono in self._filas:
                self._filas[dono].clear()

    def _proxima(self) -> Optional[Callable[[], None]]:
        for _ in range(len(self._ordem)):
            dono = self._ordem[self._vez % len(self._ordem)]
            self._vez += 1
            if self._filas[dono]:
                return self._filas[dono].popleft()
        return None

    def _loop(self) -> None:
        while True:
            with self._lock:
                tarefa = self._proxima()
                while tarefa is None:
                    self._lock.wait()
                    tarefa = self._proxima()
            try:
                tarefa()
            except Exception as e:                  # a tarefa já registra o próprio erro
                print(f"[avaliador] tarefa falhou: {type(e).__name__}: {e}")


_avaliador: Optional[Avaliador] = None
_avaliador_lock = threading.Lock()


def avaliador() -> Avaliador:
    global _avaliador
    with _avaliador_lock:
        if _avaliador is None:
            _avaliador = Avaliador()
    return _avaliador


# ---------------------------------------------------------------------------
# Busca dos candidatos de UMA caminhada
# ---------------------------------------------------------------------------

def deixar_leve(driver, nome: str = "prefetch") -> bool:
    """Bloqueia vídeo e imagens neste navegador (MODO_LEVE). False se não deu."""
    try:
        driver.execute_cdp_cmd("Network.enable", {})
        driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": BLOQUEADOS_LEVE})
        return True
    except Exception as e:                       # segue normal, só não fica leve
        print(f"[{nome}] modo leve não ativou ({type(e).__name__}: {str(e)[:80]}).")
        return False


class CandidatePrefetcher:
    def __init__(self, nome: str = "prefetch"):
        self.nome = nome
        self.avaliar: Optional[Callable[[str, object], Optional[Dict]]] = None
        # metadados -> [[início, fim], ...] dos minutos usados nas notas (a caminhada
        # define): o download do áudio baixa só esses pedaços
        self.trechos_audio: Optional[Callable[[object], List]] = None
        self.resultados: Dict[str, Optional[Dict]] = {}
        self.tempos: Dict[str, Dict[str, float]] = {}      # vídeo -> {etapa: segundos}
        self._driver = None
        self._aba_base = None
        self._lock = threading.Condition()
        self._fila: List[Item] = []
        self._fila_anon: List[Tuple[str, int]] = []    # (vídeo da caminhada, quantos recomendados)
        self.anonimos: Dict[str, Optional[List[str]]] = {}
        self._pedidos: set = set()
        self._parar = False
        self.disabled_reason: Optional[str] = None
        self.palavras_comentarios = PALAVRAS_COMENTARIOS   # palavras de comentários por candidato
        # Se definido: lê até este número de comentários (com respostas) em vez de palavras
        self.max_comentarios: Optional[int] = None
        # Comentários rápidos (projeto feminismo): rola a cada PAUSA_RAPIDA s e para
        # depois de PARADO_RAPIDO s sem comentário novo
        self.comentarios_rapidos = False
        # aviso(msg, urgente): a caminhada troca por notificar (urgente) / tela
        self.aviso: Callable[[str, bool], None] = lambda msg, urgente: print(msg)
        self._reabrir = False
        self._desde_reinicio = 0
        self._geracao = 0                    # muda a cada sessão: descarta resultados antigos
        self._thread = threading.Thread(target=self._loop, name=nome, daemon=True)
        self._thread.start()

    # -- API ---------------------------------------------------------------

    @property
    def vivo(self) -> bool:
        return self._thread.is_alive()

    def set_avaliar(self, funcao) -> None:
        """Nova sessão (talvez outro critério): troca a função de nota e zera tudo."""
        avaliador().descartar(self.nome)
        with self._lock:
            self.avaliar = funcao
            self.resultados = {}
            self.tempos = {}
            self._fila = []
            self._pedidos = set()
            self._geracao += 1
            # Sessão nova: se a busca tinha sido barrada, tenta de novo com um
            # navegador anônimo novo (aberto pela thread da busca, não por esta)
            if self.disabled_reason:
                self.disabled_reason = None
                self._reabrir = True

    def request(self, itens: List[Item]) -> None:
        """Pede a avaliação dos candidatos (na ordem dada), sem repetir os já pedidos."""
        with self._lock:
            for vid, meta in itens:
                if vid not in self._pedidos:
                    self._pedidos.add(vid)
                    self._fila.append((vid, meta))
            self._lock.notify_all()

    def request_anonimo(self, vid: str, n: int) -> None:
        """Pede os n recomendados de `vid` SEM login (passa na frente dos candidatos)."""
        with self._lock:
            self.anonimos.pop(vid, None)               # sempre uma leitura nova, deste round
            self._fila_anon.append((vid, n))
            self._lock.notify_all()

    def wait_anonimo(self, vid: str, timeout: float) -> Optional[List[str]]:
        """Os recomendados sem login de `vid` (None se não ficaram prontos ou falharam)."""
        fim = time.time() + timeout
        with self._lock:
            while vid not in self.anonimos and time.time() < fim and not self._parar:
                self._lock.wait(timeout=min(fim - time.time(), 1.0))
            return self.anonimos.get(vid)

    def wait(self, vids: List[str], timeout: float) -> bool:
        fim = time.time() + timeout
        with self._lock:
            while any(v not in self.resultados for v in vids):
                resta = fim - time.time()
                if resta <= 0:
                    return False
                self._lock.wait(timeout=min(resta, 1.0))
            return True

    def close(self) -> None:
        with self._lock:
            self._parar = True
            self._lock.notify_all()
        self._thread.join(timeout=60)
        self._fechar_navegador()

    # -- Trabalho em segundo plano --------------------------------------------

    def _guardar(self, geracao: int, vid: str, resultado: Optional[Dict]) -> None:
        with self._lock:
            if geracao == self._geracao:
                self.resultados[vid] = resultado
                self._lock.notify_all()

    def _mandar_avaliar(self, geracao: int, vid: str, meta) -> None:
        avaliar = self.avaliar

        def tarefa():
            if geracao != self._geracao:
                return                                  # sessão antiga
            t0 = time.time()
            try:
                resultado = avaliar(vid, meta) if avaliar else None
            except Exception as e:
                print(f"[{self.nome}] {vid}: falha na avaliação ({type(e).__name__}: {e}).")
                resultado = _erro(e)
            tempos = (resultado or {}).get("tempos", {})
            print(f"[{self.nome}] {vid}: avaliado em {time.time() - t0:.0f}s "
                  + " ".join(f"{k}={v:.0f}s" for k, v in tempos.items())
                  + f" -> eleição {(resultado or {}).get('prob_eleicao')}, "
                    f"nota {(resultado or {}).get('nota')}")
            self._guardar(geracao, vid, resultado)

        avaliador().enviar(self.nome, tarefa)

    def _fechar_navegador(self) -> None:
        if self._driver is not None:
            try:
                shutdown_session(self._driver)
            except Exception:
                pass
            self._driver = None
            self._aba_base = None

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._parar and not self._fila and not self._fila_anon:
                    self._lock.wait()
                if self._parar:
                    return
                anon = self._fila_anon.pop(0) if self._fila_anon else None
                if anon is None:
                    vid, meta = self._fila.pop(0)
                geracao = self._geracao
                n_pal = self.palavras_comentarios
                maximo = self.max_comentarios
            if anon is not None:
                self._ler_anonimo(*anon)
                continue
            try:
                if self.disabled_reason is None and _precisa_abrir(vid, n_pal, meta, maximo):
                    t0 = time.time()
                    print(f"[{self.nome}] {vid}: abrindo a página para transcrição/comentários...")
                    self._buscar(vid, n_pal, meta, maximo)
                    print(f"[{self.nome}] {vid}: página lida e fechada em {time.time() - t0:.0f}s "
                          + " ".join(f"{k}={v:.0f}s" for k, v in self.tempos.get(vid, {}).items()))
                else:
                    print(f"[{self.nome}] {vid}: transcrição e comentários já no cache.")
                if (BAIXAR_AUDIO and self.disabled_reason is None and falta_transcrever(vid)
                        and not audio_baixado(vid)):
                    t0 = time.time()
                    print(f"[{self.nome}] {vid}: sem transcrição; baixando o áudio para o Whisper...")
                    with memoria.reservar("baixar_audio"):
                        baixar_audio(vid, self.trechos_audio(meta) if self.trechos_audio else None)
                    self.tempos.setdefault(vid, {})["baixar_audio"] = time.time() - t0
                self._mandar_avaliar(geracao, vid, meta)
            except Exception as e:
                print(f"[{self.nome}] {vid}: falha na busca ({type(e).__name__}: {str(e)[:100]}); "
                      f"reiniciando o navegador anônimo.")
                self._fechar_navegador()
                self._mandar_avaliar(geracao, vid, meta)    # avalia com o que houver no cache

    def _abrir_navegador(self) -> None:
        self._fechar_navegador()
        self._driver = _start_browser()
        if MODO_LEVE:
            deixar_leve(self._driver, self.nome)
        self._aba_base = self._driver.current_window_handle
        self._desde_reinicio = 0
        if MINIMIZAR:
            import account_cookies
            account_cookies.minimizar_janela(self._driver)

    def _esperar_verificacao(self, d, vid: str, ultima: bool) -> str:
        """
        Mostra a janela anônima com a verificação, notifica e espera até
        ESPERA_CAPTCHA_SECS alguém resolver. Devolve "resolvida", "nao_resolvida"
        ou "parou" (a sessão acabou enquanto esperava).
        """
        geracao = self._geracao
        print(f"[{self.nome}] !!! O YouTube pediu verificação de robô em {vid}; esperando resolverem.")
        try:
            d.maximize_window()                    # tira do minimizado e traz para a frente
        except Exception:
            pass
        depois = ("esta caminhada encerra a sessão e outra começa" if ultima
                  else "abro um navegador anônimo novo e tento de novo")
        self.aviso(f"o YouTube pediu verificação de robô na janela ANÔNIMA (busca de "
                   f"candidatos). Resolva em até {ESPERA_CAPTCHA_SECS // 60} min, senão "
                   f"{depois}.", True)
        fim = ultima_carga = time.time()
        fim += ESPERA_CAPTCHA_SECS
        while time.time() < fim:
            time.sleep(CHECAR_CAPTCHA_SECS)
            if self._parar or geracao != self._geracao:
                return "parou"
            try:
                na_sorry = "/sorry/" in d.current_url
                # Bloqueio no player (aviso "confirme que não é robô", sem captcha):
                # recarrega de vez em quando para ver se passou. A página /sorry/
                # (captcha) não é recarregada: perderia o que a pessoa está fazendo
                if not na_sorry and time.time() - ultima_carga > RECARREGAR_SECS:
                    safe_get(d, f"https://www.youtube.com/watch?v={vid}")
                    time.sleep(random.uniform(*PAGE_SETTLE_SECS))
                    ultima_carga = time.time()
                if not na_sorry and "watch" not in d.current_url:
                    safe_get(d, f"https://www.youtube.com/watch?v={vid}")   # resolvido, mas fora do vídeo
                    time.sleep(random.uniform(*PAGE_SETTLE_SECS))
                if not _bot_check(d):
                    print(f"[{self.nome}] verificação resolvida; busca continua.")
                    self.aviso("verificação resolvida, a busca de candidatos continuou.", False)
                    if MINIMIZAR:
                        import account_cookies
                        account_cookies.minimizar_janela(d)
                    return "resolvida"
            except Exception as e:
                print(f"[{self.nome}] erro conferindo a verificação ({type(e).__name__}).")
        print(f"[{self.nome}] !!! verificação não resolvida em {ESPERA_CAPTCHA_SECS // 60} min.")
        return "nao_resolvida"

    def _passar_verificacao(self, vid: str) -> bool:
        """
        A página atual pediu verificação. Espera resolverem; se não, abre um
        navegador anônimo NOVO e tenta de novo (e espera de novo, se pedir de
        novo). True se dá para continuar a busca neste vídeo.
        """
        save_screenshot(self._driver, "prefetch_verificacao_robo", vid)
        r = self._esperar_verificacao(self._driver, vid, ultima=False)
        if r != "nao_resolvida":
            return r == "resolvida"
        self.aviso("verificação não resolvida; abrindo um navegador anônimo novo e tentando "
                   "de novo.", False)
        self._abrir_navegador()
        safe_get(self._driver, f"https://www.youtube.com/watch?v={vid}")
        time.sleep(random.uniform(*PAGE_SETTLE_SECS))
        self._desde_reinicio += 1
        if not _bot_check(self._driver):
            self.aviso("o navegador anônimo novo passou; a busca de candidatos continuou.", False)
            return True
        save_screenshot(self._driver, "prefetch_verificacao_robo", vid)
        if self._esperar_verificacao(self._driver, vid, ultima=True) == "resolvida":
            return True
        if not self._parar:
            self.disabled_reason = "verificação de robô não resolvida"
        return False

    def _ler_anonimo(self, vid: str, n: int) -> None:
        """Abre o vídeo da caminhada sem login e guarda os n primeiros recomendados da barra."""
        from walk import _extract_video_id, clean_recommended, get_recommended_urls
        ids = None
        try:
            if self.disabled_reason is None:
                if self._driver is None or self._desde_reinicio >= RESTART_EVERY or self._reabrir:
                    self._reabrir = False
                    self._abrir_navegador()
                safe_get(self._driver, f"https://www.youtube.com/watch?v={vid}")
                time.sleep(random.uniform(*PAGE_SETTLE_SECS))
                self._desde_reinicio += 1
                if not _bot_check(self._driver) or self._passar_verificacao(vid):
                    d = self._driver
                    try:
                        d.execute_script("var v = document.querySelector('#movie_player video');"
                                         "if (v) { v.muted = true; v.pause(); }")
                    except Exception:
                        pass
                    # Mesma leitura da barra da conta (caminhada_eleicoes._round)
                    urls = clean_recommended(get_recommended_urls(d, n=n))
                    ids = [c for c in dict.fromkeys(_extract_video_id(u) for u in urls) if c != vid][:n]
                    print(f"[{self.nome}] {vid}: {len(ids)} recomendados sem login lidos.")
        except Exception as e:
            print(f"[{self.nome}] {vid}: falha nos recomendados sem login "
                  f"({type(e).__name__}: {str(e)[:100]}).")
            self._fechar_navegador()
        finally:
            try:
                if self._driver is not None:
                    fechar_abas_extras(self._driver, [self._aba_base], self.nome)
                    self._driver.get("about:blank")
            except Exception:
                self._fechar_navegador()
        with self._lock:
            self.anonimos[vid] = ids
            self._lock.notify_all()

    def _buscar(self, vid: str, n_pal: int = PALAVRAS_COMENTARIOS, meta=None,
                maximo: Optional[int] = None) -> None:
        tempos = self.tempos.setdefault(vid, {})
        t0 = time.time()
        if self._driver is None or self._desde_reinicio >= RESTART_EVERY or self._reabrir:
            self._reabrir = False
            self._abrir_navegador()
            tempos["abrir_navegador_anonimo"] = time.time() - t0
            t0 = time.time()

        try:
            safe_get(self._driver, f"https://www.youtube.com/watch?v={vid}")
            time.sleep(random.uniform(*PAGE_SETTLE_SECS))
            self._desde_reinicio += 1
            tempos["abrir_pagina"] = time.time() - t0

            if _bot_check(self._driver) and not self._passar_verificacao(vid):
                return
            d = self._driver                       # pode ter sido trocado por um navegador novo
            try:
                d.execute_script("var v = document.querySelector('#movie_player video');"
                                 "if (v) { v.muted = true; v.pause(); }")
            except Exception:
                pass
            t0 = time.time()
            get_transcript_from_page(d, vid, retry_unavailable=False)
            tempos["transcricao"] = time.time() - t0
            t0 = time.time()
            if _faltam_comentarios(comentarios.carregar(vid), n_pal, meta, maximo):
                if maximo and self.comentarios_rapidos:
                    lidos, completo = comentarios.carregar_ate(
                        d, maximo, timeout=TEMPO_COMENTARIOS_MAX_SECS, parado_secs=PARADO_RAPIDO_SECS,
                        pausa=PAUSA_RAPIDA_SECS, parar_sem_novos=True)
                elif maximo:
                    lidos, completo = comentarios.carregar_ate(d, maximo,
                                                               timeout=TEMPO_COMENTARIOS_MAX_SECS)
                else:
                    lidos, completo = comentarios.carregar_primeiros(d, n_pal, timeout=40.0)
                comentarios.salvar(vid, lidos, completo=completo)
            tempos["comentarios"] = time.time() - t0
        finally:
            # "Fecha" o candidato assim que os dados foram lidos: a aba volta para
            # uma página em branco (sem vídeo nem scripts do YouTube rodando)
            try:
                if self._driver is not None:
                    fechar_abas_extras(self._driver, [self._aba_base], self.nome)
                    self._driver.get("about:blank")
            except Exception:
                self._fechar_navegador()
        if self.disabled_reason:
            self._fechar_navegador()
        time.sleep(random.uniform(*PAUSE_BETWEEN_VIDEOS))