# -*- coding: utf-8 -*-
"""
coletor_rapido.py: os K_COMENTARIOS comentários MAIS NOVOS (com as respostas, cada conversa
seguida das suas) de muitos vídeos ao mesmo tempo, com um prazo total. K = 1500: a
estratégia escolhida em estrategias_coleta.py (K fixo, mais novos primeiro).

Três fontes, nesta ordem; quando uma falha, o vídeo vai para a próxima:
  1. API oficial (YouTube Data API v3, YOUTUBE_API_KEY no ambiente): rápida; ~1 unidade de
     quota a cada 100 conversas (+1 por conversa com mais de 5 respostas). Quota acabou:
     a API fica de lado até a meia-noite do Pacífico (para todas as coletas do programa).
  2. yt-dlp (até MAX_PARALELO ao mesmo tempo), SEM login (nunca com os cookies das contas).
     Se o YouTube barrar (verificação de robô, 429), ninguém mais usa o yt-dlp nesta coleta.
  3. navegadores anônimos LEVES (MAX_NAVEGADORES), em "mais novos primeiro"
     (comentarios.ordenar_mais_novos; se não conseguir ordenar, fica marcado "ordem_k": "top").
No prazo, quem não acabou guarda o que já tinha.

Tudo vai para o cache de comentários (comentarios/<vídeo>.json), com o autor já
pseudonimizado (HMAC). Os nomes reais só passam pela memória (API) ou por uma pasta
temporária apagada assim que é lida (yt-dlp). Vídeo que já tem K comentários no cache (ou
todos, se tiver menos) não é coletado de novo.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from collections import Counter

import comentarios

# yt-dlp ao mesmo tempo. Era 8; 4 = metade dos acessos simultâneos do mesmo IP (o Google
# desconfia de tráfego demais e derruba as sessões logadas das caminhadas)
MAX_PARALELO = 4
# Ordem dos comentários pedida ao YouTube. "new" (mais novos primeiro) lista TODOS;
# "top" (principais) deixa parte de fora e corta as listas longas (num vídeo com
# 204 mil, parou em ~8,5 mil). O cache guarda a ordem da coleta completa
# ("completo_ordem"): coleta completa em outra ordem é refeita.
ORDEM_COMENTARIOS = "new"
# Comentários por vídeo (com as respostas), os mais novos: calibrado em estrategias_coleta.py
# e calibrar_clusterizacao.py. O grafo só usa estes (caminhada_eleicoes._comentaristas).
K_COMENTARIOS = 1500
MAX_NAVEGADORES = 3                    # navegadores leves, se o yt-dlp for barrado
ESPERA_CTRL_C_SECS = 30                # depois do Ctrl+C, tempo para o yt-dlp gravar o que tem
SINAIS_DESATIVADOS = ("Comments are turned off", "comments are disabled")   # 0 comentários, completo
SINAIS_BLOQUEIO = ("confirm you're not a bot", "confirm you’re not a bot", "HTTP Error 429",
                   "Too Many Requests", "Sign in to confirm")


def converter(brutos: List[Dict], lido_em: datetime) -> List[Dict]:
    """Comentários do yt-dlp -> formato do cache (autor pseudonimizado, resposta_de, data)."""
    nosso_id, saida = {}, []
    for c in brutos:
        texto = (c.get("text") or "").strip()
        autor_bruto = c.get("author") or c.get("author_id") or ""
        if not texto or not autor_bruto:
            continue
        autor = comentarios.pseudonimo(autor_bruto)
        cid = comentarios.id_comentario(autor, texto)
        nosso_id[c.get("id")] = cid
        item = {"id": cid, "autor": autor, "texto": texto,
                "likes": str(c["like_count"]) if c.get("like_count") is not None else ""}
        if c.get("_time_text"):
            item["data_texto"] = c["_time_text"]
            item["lido_em"] = lido_em.isoformat(timespec="seconds")
            estimada = comentarios.data_estimada(c["_time_text"], lido_em)
            if estimada:
                item["data_estimada"], item["data_precisao"] = estimada
        pai = c.get("parent")
        if pai and pai != "root":
            item["_pai"] = pai
        saida.append(item)
    for item in saida:                      # o pai vem antes das respostas no yt-dlp
        pai = item.pop("_pai", None)
        if pai is not None:
            item["resposta_de"] = nosso_id.get(pai, pai)
    return saida


# ---------------------------------------------------------------- API oficial
class QuotaAcabou(Exception):
    pass


class Desativados(Exception):
    pass


class ErroApi(Exception):
    """Erro da API JÁ SEM a URL (a URL do pedido tem a chave da API: nunca vai para o log)."""


_local = threading.local()
_trava_api = threading.Lock()
_api_pausada_ate = 0.0                  # quota acabou: a API volta depois disto (timestamp)


def _meia_noite_pacifico() -> float:
    """Quando a quota diária volta (meia-noite do Pacífico, com 5 min de folga)."""
    try:
        from zoneinfo import ZoneInfo
        agora = datetime.now(ZoneInfo("America/Los_Angeles"))
    except Exception:                    # sem a base de fusos: UTC-8
        agora = datetime.utcnow() - timedelta(hours=8)
        return time.time() + ((agora + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
                              - agora).total_seconds()
    volta = (agora + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return volta.timestamp()


def api_disponivel() -> bool:
    return bool(os.environ.get("YOUTUBE_API_KEY")) and time.time() >= _api_pausada_ate


# Quota diária da API (10.000 unidades; volta à meia-noite do Pacífico). Um contador por
# dia do Pacífico, num arquivo em data_pure compartilhado entre os programas (caminhada,
# coletar_tudo): os comentários param de usar a API quando o gasto do dia chega a
# QUOTA_DIA - RESERVA_METADADOS, para sobrar quota para os metadados das caminhadas
# (título, canal, língua, duração: sem eles a caminhada não anda; 1 unidade a cada 50
# vídeos, então 1.500 unidades dão ~75.000 vídeos). O que outro programa gastou sem
# passar por aqui não entra na conta: aí o limite de verdade (quotaExceeded) ainda vale.
QUOTA_DIA = 10_000
RESERVA_METADADOS = 1_500
GASTO_PATH = "_quota_api.json"


def _dia_pacifico() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")
    except Exception:
        return (datetime.utcnow() - timedelta(hours=8)).strftime("%Y-%m-%d")


def _gasto(somar: int = 0) -> int:
    """O gasto de hoje (dia do Pacífico); somar > 0: soma antes (com trava entre programas)."""
    import fcntl
    try:
        with open(GASTO_PATH + ".lock", "w") as trava:
            fcntl.flock(trava, fcntl.LOCK_EX)
            try:
                with open(GASTO_PATH, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                d = {}
            hoje = _dia_pacifico()
            if somar:
                d = {hoje: int(d.get(hoje, 0)) + somar}       # só o dia de hoje fica no arquivo
                tmp = GASTO_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(d, f)
                os.replace(tmp, GASTO_PATH)
            return int(d.get(hoje, 0))
    except OSError:
        return 0


def registrar_gasto(unidades: int = 1) -> int:
    return _gasto(unidades)


def gasto_hoje() -> int:
    return _gasto(0)


_avisou_reserva = [""]


def api_para_comentarios() -> bool:
    """A API pode ser usada para comentários: disponível e sem tocar na reserva dos metadados."""
    return api_disponivel() and gasto_hoje() < QUOTA_DIA - RESERVA_METADADOS


def ate_a_quota_voltar() -> float:
    """Segundos até a meia-noite do Pacífico (+5 min)."""
    return max(0.0, _meia_noite_pacifico() - time.time())


def _pausar_api() -> bool:
    """Quota acabou: a API fica de lado até a meia-noite do Pacífico. True na 1ª vez."""
    global _api_pausada_ate
    with _trava_api:
        if time.time() < _api_pausada_ate:
            return False
        _api_pausada_ate = _meia_noite_pacifico()
        return True


def _cliente_api():
    if getattr(_local, "api", None) is None:   # um por thread (o httplib2 não é thread-safe)
        from googleapiclient.discovery import build
        _local.api = build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"],
                           cache_discovery=False)
    return _local.api


def _executar(pedido, conta: List[int]):
    from googleapiclient.errors import HttpError
    for tentativa in range(4):
        ultima = tentativa == 3
        try:
            conta[0] += 1
            registrar_gasto(1)
            return pedido.execute()
        except HttpError as e:
            motivo = ""
            try:
                motivo = json.loads(e.content)["error"]["errors"][0]["reason"]
            except (ValueError, KeyError, IndexError, TypeError):
                pass
            if motivo in ("quotaExceeded", "dailyLimitExceeded"):
                raise QuotaAcabou(motivo) from None
            if motivo == "commentsDisabled":
                raise Desativados() from None
            passageiro = e.resp.status in (500, 502, 503, 504) or motivo == "rateLimitExceeded"
            if ultima or not passageiro:      # só o código e o motivo: str(e) tem a URL com a chave
                raise ErroApi(f"HTTP {e.resp.status} {motivo or ''}".strip()) from None
        except OSError as e:                 # rede caiu no meio
            if ultima:
                raise ErroApi(f"rede ({type(e).__name__})") from None
        time.sleep(2 ** tentativa)


def _bruto_api(item: Dict, pai: str) -> Dict:
    """Um comentário da API no formato do yt-dlp (para o mesmo converter)."""
    sn = item["snippet"]
    return {"id": item["id"], "text": sn.get("textOriginal") or "",
            "author": sn.get("authorDisplayName") or (sn.get("authorChannelId") or {}).get("value"),
            "like_count": sn.get("likeCount"), "parent": pai, "_data": sn.get("publishedAt")}


def comentarios_api(vid: str, k: int, fim: float, conta: List[int]):
    """Os k comentários mais novos de `vid` pela API (cada conversa seguida de TODAS as suas
    respostas, das mais antigas para as mais novas: a ordem da coleta completa, como na
    calibração). (brutos, chegou_ao_fim). Os brutos (com os nomes) ficam só na memória."""
    api = _cliente_api()
    brutos, token = [], None
    while len(brutos) < k and time.time() < fim:
        resp = _executar(api.commentThreads().list(
            part="snippet,replies", videoId=vid, order="time", maxResults=100,
            textFormat="plainText", pageToken=token), conta)
        for th in resp.get("items", []):
            topo = th["snippet"]["topLevelComment"]
            brutos.append(_bruto_api(topo, "root"))
            respostas = (th.get("replies") or {}).get("comments", [])
            if th["snippet"].get("totalReplyCount", 0) > len(respostas):   # o thread traz até 5
                respostas, tok = [], None
                while True:
                    rr = _executar(api.comments().list(part="snippet", parentId=topo["id"], maxResults=100,
                                                       textFormat="plainText", pageToken=tok), conta)
                    respostas += rr.get("items", [])
                    tok = rr.get("nextPageToken")
                    if not tok:
                        break
            for c in sorted(respostas, key=lambda c: c["snippet"].get("publishedAt", "")):
                brutos.append(_bruto_api(c, topo["id"]))
            if len(brutos) >= k:
                break
        token = resp.get("nextPageToken")
        if not token:
            return brutos[:k], len(brutos) <= k
    return brutos[:k], False


def converter_api(brutos: List[Dict]) -> List[Dict]:
    """Brutos da API -> formato do cache (como o yt-dlp), com a data exata."""
    datas = [(b.get("_data"), b) for b in brutos]
    lista = converter([{x: y for x, y in b.items() if x != "_data"} for b in brutos], datetime.now())
    ok = [d for d, b in datas if (b.get("text") or "").strip() and (b.get("author") or b.get("author_id"))]
    for c, d in zip(lista, ok):             # o converter pula os sem texto/autor: mesma ordem
        if d:
            c["data"] = d
            c["data_estimada"], c["data_precisao"] = d[:10], "exata"
    return lista


# --detalhado (caminhada_eleicoes.py): no fim de cada coleta, uma linha por vídeo
DETALHADO = False
# A caminhada liga (MINIMIZAR_JANELAS): o navegador anônimo dos comentários abre minimizado
MINIMIZAR = False
# O navegador anônimo dos comentários roda SEM janela (headless): minimizado, o YouTube
# não carrega a seção de comentários (a página fica "oculta"), e aberto ele apareceria na
# tela. Um captcha nele não tem como ser resolvido: o vídeo fica para depois.
NAVEGADOR_SEM_JANELA = True


def ja_tem(dados: Optional[Dict], k: int = K_COMENTARIOS) -> bool:
    """O cache já tem os k (ou todos, se o vídeo tem menos)."""
    return bool(dados) and (bool(dados.get("completo")) or len(dados.get("comentarios", [])) >= k)


class Coletor:
    """Coleta os comentários de uma lista de vídeos até o prazo (segundos)."""

    def __init__(self, ids: List[str], prazo_secs: float, nome: str = "coletor",
                 aviso=print, max_paralelo: int = MAX_PARALELO,
                 tamanhos: Optional[Dict[str, Optional[int]]] = None):
        # tamanhos (nº de comentários no YouTube, da API): os MENORES começam primeiro.
        # Assim o prazo cobre o maior nº de vídeos; os gigantes (que levam horas a ~20/s)
        # ficam com o tempo que sobra, e o que já tiverem baixado no prazo fica guardado.
        # (Os maiores primeiro deixavam os 8 trabalhadores presos em 8 gigantes e o
        # resto da fila nem começava.)
        self.ids = list(dict.fromkeys(ids))
        if tamanhos:
            def tamanho(v):
                try:
                    return int(tamanhos.get(v) or 0)       # a API devolve texto ("2975")
                except (TypeError, ValueError):
                    return 0
            self.ids.sort(key=tamanho)
        self.fim = time.time() + prazo_secs
        self.nome, self.aviso, self.max_paralelo = nome, aviso, max_paralelo
        self.resultado: Dict[str, Optional[int]] = {}       # vídeo -> comentários (None: falhou)
        self.completos: Dict[str, bool] = {}
        self.bloqueado = False
        self.erros: Dict[str, str] = {}                     # vídeo -> erro do yt-dlp
        self.tamanhos = dict(tamanhos or {})
        self.em_andamento: Dict[str, float] = {}            # vídeo -> quando começou
        self.passada = ""
        self.fonte: Dict[str, str] = {}                     # vídeo -> api / ytdlp / navegador
        self.unidades = [0]                                 # pedidos à API nesta coleta
        self._para_navegador: List[str] = []
        self._trava = threading.Lock()
        self._tmp = tempfile.mkdtemp(prefix="comentarios_")

    # -- API -----------------------------------------------------------------

    def _um_api(self, vid: str) -> bool:
        """True se a API trouxe o vídeo (mesmo que parcial, no prazo)."""
        with self._trava:
            self.em_andamento.setdefault(vid, time.time())
        try:
            brutos, no_fim = comentarios_api(vid, K_COMENTARIOS, self.fim, self.unidades)
        except Desativados:
            comentarios.salvar(vid, [], completo=True, extra={"desativados": True, "ordem_k": "new"})
            with self._trava:
                self.resultado[vid], self.completos[vid], self.fonte[vid] = 0, True, "api"
            return True
        finally:
            with self._trava:
                self.em_andamento.pop(vid, None)
        total = comentarios.salvar(vid, converter_api(brutos), completo=no_fim,
                                   extra={"ordem_k": "new", "k": K_COMENTARIOS})
        with self._trava:
            self.resultado[vid] = total
            self.completos[vid] = no_fim or len(brutos) >= K_COMENTARIOS
            self.fonte[vid] = "api"
        return True

    def _um(self, vid: str) -> None:
        """Um vídeo: API -> yt-dlp -> (fila dos navegadores)."""
        if api_disponivel() and not api_para_comentarios():
            with self._trava:
                avisar = _avisou_reserva[0] != _dia_pacifico()
                _avisou_reserva[0] = _dia_pacifico()
            if avisar:
                self.aviso(f"[{self.nome}] a API já gastou {gasto_hoje():,} unidades hoje: o resto "
                           f"({RESERVA_METADADOS:,}) fica para os metadados; comentários pelo yt-dlp / "
                           f"navegador até a meia-noite do Pacífico.")
        if api_para_comentarios():
            try:
                if self._um_api(vid):
                    return
            except QuotaAcabou:
                if _pausar_api():
                    self.aviso(f"[{self.nome}] a quota da API acabou ({self.unidades[0]} pedidos nesta "
                               f"coleta); até a meia-noite do Pacífico vai pelo yt-dlp / navegador.")
            except ErroApi as e:
                with self._trava:
                    self.erros[vid] = f"API: {e}"
        if not self.bloqueado and time.time() < self.fim:
            self._um_ytdlp(vid, ORDEM_COMENTARIOS, K_COMENTARIOS)
            if self.resultado.get(vid) is not None:
                with self._trava:
                    self.fonte[vid] = "ytdlp"
                return
        with self._trava:                     # yt-dlp barrado ou falhou: navegador
            self.resultado.pop(vid, None)
            self._para_navegador.append(vid)

    # -- yt-dlp -------------------------------------------------------------

    def _comando(self, vid: str, ordem: str = ORDEM_COMENTARIOS, limite: Optional[int] = None) -> List[str]:
        return [sys.executable, "-m", "yt_dlp", "--skip-download", "--write-info-json", "--write-comments",
                "--ignore-no-formats-error", "--no-write-thumbnail", "--no-progress",
                "--extractor-args", f"youtube:comment_sort={ordem};"
                                    f"max_comments={limite or 'all'},all,all,all;"
                                    "skip=dash,hls,translated_subs",
                "-o", os.path.join(self._tmp, "%(id)s.%(ext)s"),
                f"https://www.youtube.com/watch?v={vid}"]

    def _um_ytdlp(self, vid: str, ordem: str = ORDEM_COMENTARIOS, limite: Optional[int] = None) -> None:
        if self.bloqueado or time.time() >= self.fim:
            return
        with self._trava:
            self.em_andamento.setdefault(vid, time.time())
        try:
            self._rodar_ytdlp(vid, ordem, limite)
        finally:
            with self._trava:
                self.em_andamento.pop(vid, None)

    def _rodar_ytdlp(self, vid: str, ordem: str, limite: Optional[int] = None) -> None:
        cmd = self._comando(vid, ordem, limite) if limite else self._comando(vid, ordem)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, start_new_session=True)
        interrompido = False
        try:
            _, erro = proc.communicate(timeout=max(1.0, self.fim - time.time()))
        except subprocess.TimeoutExpired:
            interrompido = True                       # prazo: Ctrl+C -> grava o que já tem
            try:
                os.killpg(proc.pid, signal.SIGINT)
                _, erro = proc.communicate(timeout=ESPERA_CTRL_C_SECS)
            except (subprocess.TimeoutExpired, ProcessLookupError):
                proc.kill()
                _, erro = proc.communicate()
        caminho = os.path.join(self._tmp, f"{vid}.info.json")
        brutos = None
        if os.path.isfile(caminho):
            try:
                with open(caminho, encoding="utf-8") as f:
                    brutos = json.load(f).get("comments")
            except (OSError, ValueError):
                brutos = None
            finally:
                os.remove(caminho)                    # nomes reais: não ficam no disco
        if brutos is None and any(s in (erro or "") for s in SINAIS_BLOQUEIO):
            with self._trava:
                if not self.bloqueado:
                    self.aviso(f"[{self.nome}] YouTube barrou o yt-dlp ({vid}); os vídeos que "
                               f"faltam vão para navegadores leves.")
                self.bloqueado = True
            return
        if brutos is None and any(s in (erro or "") for s in SINAIS_DESATIVADOS):
            comentarios.salvar(vid, [], completo=True, extra={"completo_ordem": ORDEM_COMENTARIOS,
                                                              "desativados": True})
            with self._trava:                         # comentários desativados: 0, completo
                self.resultado[vid], self.completos[vid] = 0, True
            return
        if brutos is None:                            # falhou sem ser bloqueio: guarda o erro
            linhas = [l.strip() for l in (erro or "").splitlines() if l.strip()]
            msg = next((l for l in reversed(linhas) if "ERROR" in l), linhas[-1] if linhas else
                       f"sem info.json (código {proc.returncode})")
            with self._trava:
                self.erros[vid] = msg[:300]
                primeiro = len(self.erros) <= 3
            if primeiro:                              # os 3 primeiros aparecem no terminal
                self.aviso(f"[{self.nome}] {vid}: yt-dlp não trouxe comentários ({ordem}): {msg[:200]}")
            if ordem != "top" and not interrompido:  # outra ordem: pelo menos os "principais"
                return self._um_ytdlp(vid, "top", limite)
        lista = converter(brutos or [], datetime.now())
        # chegou ao fim: não foi interrompido e veio MENOS que o limite da passada
        no_fim = not interrompido and brutos is not None and (not limite or len(brutos) < limite)
        if lista or brutos is not None:
            completa = no_fim and ordem == ORDEM_COMENTARIOS
            extra = {"ordem_k": ordem, "k": K_COMENTARIOS}
            if completa:
                extra["completo_ordem"] = ORDEM_COMENTARIOS
            total = comentarios.salvar(vid, lista, completo=no_fim, extra=extra)
        with self._trava:
            self.resultado[vid] = total if brutos is not None else None
            self.completos[vid] = (no_fim or len(brutos or []) >= (limite or 10 ** 9)) and ordem == ORDEM_COMENTARIOS
            if brutos is not None:
                self.erros.pop(vid, None)             # a 2ª tentativa deu certo

    # -- navegadores (se o yt-dlp for barrado) ---------------------------------

    def _navegador(self, fila: "queue.Queue[str]") -> None:
        from fetch_reference_transcripts import _start_browser
        from browser_session import shutdown_session, safe_get
        from prefetch_eleicoes import PARADO_RAPIDO_SECS, PAUSA_RAPIDA_SECS, deixar_leve
        d = None
        try:
            while time.time() < self.fim:
                try:
                    vid = fila.get_nowait()
                except queue.Empty:
                    return
                if d is None:
                    d = _start_browser(headless=NAVEGADOR_SEM_JANELA)
                    deixar_leve(d, self.nome)
                    if MINIMIZAR and not NAVEGADOR_SEM_JANELA:
                        import account_cookies
                        account_cookies.minimizar_janela(d)
                try:
                    safe_get(d, f"https://www.youtube.com/watch?v={vid}")
                    time.sleep(3)
                    ordenado = False
                    for _ in range(20):                  # desce até a seção de comentários
                        d.execute_script("window.scrollBy(0, 500);")
                        time.sleep(0.8)
                        if d.execute_script("return !!document.querySelector("
                                            "'ytd-comments ytd-comment-thread-renderer, ytd-comments #sort-menu')"):
                            time.sleep(1.5)
                            ordenado = comentarios.ordenar_mais_novos(d)
                            break
                    if not ordenado:
                        self.aviso(f"[{self.nome}] {vid}: navegador não conseguiu pôr em 'mais novos'; "
                                   f"fica a ordem padrão (marcado ordem_k = top).")
                    lidos, completo = comentarios.carregar_ate(
                        d, K_COMENTARIOS, timeout=max(1.0, self.fim - time.time()),
                        parado_secs=PARADO_RAPIDO_SECS, pausa=PAUSA_RAPIDA_SECS, parar_sem_novos=True)
                    comentarios.salvar(vid, lidos, completo=completo,
                                       extra={"ordem_k": "new" if ordenado else "top", "k": K_COMENTARIOS})
                    with self._trava:
                        self.resultado[vid] = len(lidos)
                        self.completos[vid] = completo or len(lidos) >= K_COMENTARIOS
                        self.fonte[vid] = "navegador"
                except Exception as e:
                    self.aviso(f"[{self.nome}] {vid}: navegador falhou ({type(e).__name__}).")
                    with self._trava:
                        self.resultado[vid] = None
                finally:
                    from browser_session import fechar_abas_extras
                    fechar_abas_extras(d, nome=self.nome)
        finally:
            if d is not None:
                try:
                    shutdown_session(d)
                except Exception:
                    pass

    # -- tudo ---------------------------------------------------------------

    def rodar(self) -> Dict[str, Optional[int]]:
        inicio = time.time()
        pendentes = []
        for v in self.ids:
            dados = comentarios.carregar(v)
            if ja_tem(dados):                            # já tem os K (ou todos): não baixa
                self.resultado[v] = min(len(dados.get("comentarios", [])), K_COMENTARIOS)
                self.completos[v] = True
                self.fonte[v] = "cache"
            else:
                pendentes.append(v)
        if not pendentes:
            self._progresso(inicio, final=True)
            self._por_video()
            return self.resultado
        self.passada = f"até {K_COMENTARIOS} por vídeo"
        fila: "queue.Queue[str]" = queue.Queue()
        for v in pendentes:                              # na ordem: os menores primeiro
            fila.put(v)

        def trabalhador():
            while time.time() < self.fim:
                try:
                    vid = fila.get_nowait()
                except queue.Empty:
                    return
                try:
                    self._um(vid)
                except Exception as e:                   # sem str(e): pode ter a URL com a chave
                    self.aviso(f"[{self.nome}] {vid}: coleta falhou ({type(e).__name__}).")
                    with self._trava:
                        self._para_navegador.append(vid)

        threads = [threading.Thread(target=trabalhador, daemon=True)
                   for _ in range(min(self.max_paralelo, len(pendentes)))]
        for t in threads:
            t.start()
        proximo_aviso = time.time() + 30                 # progresso a cada 30 s
        while any(t.is_alive() for t in threads):
            time.sleep(1)
            if time.time() >= proximo_aviso and any(t.is_alive() for t in threads):
                self._progresso(inicio)
                proximo_aviso = time.time() + 30
        faltam = list(dict.fromkeys(self._para_navegador))
        if faltam and time.time() < self.fim:
            self.aviso(f"[{self.nome}] {len(faltam)} vídeo(s) vão para o navegador "
                       f"({'yt-dlp barrado' if self.bloqueado else 'API e yt-dlp falharam'}).")
            fila_nav: "queue.Queue[str]" = queue.Queue()
            for v in faltam:
                fila_nav.put(v)
            navs = [threading.Thread(target=self._navegador, args=(fila_nav,), daemon=True)
                    for _ in range(min(MAX_NAVEGADORES, len(faltam)))]
            for t in navs:
                t.start()
            for t in navs:
                t.join()
        shutil.rmtree(self._tmp, ignore_errors=True)
        self._progresso(inicio, final=True)
        if self.erros:                                # resumo: os erros mais comuns
            contagem: Dict[str, int] = {}
            for msg in self.erros.values():
                chave = re.sub(r"\b[\w-]{11}\b", "<id>", msg)[:160]
                contagem[chave] = contagem.get(chave, 0) + 1
            self.aviso(f"[{self.nome}] {len(self.erros)} vídeo(s) com erro em alguma fonte. Erros:")
            for chave, n in sorted(contagem.items(), key=lambda x: -x[1])[:5]:
                self.aviso(f"    {n}x  {chave}")
        self._por_video()
        return self.resultado

    def _por_video(self) -> None:
        """--detalhado: uma linha por vídeo (fonte, comentários lidos, completo, total no
        YouTube, erro). Os que o prazo cortou aparecem como 'sem tempo'."""
        if not DETALHADO:
            return
        with self._trava:
            linhas = []
            for v in self.ids:
                n = self.resultado.get(v)
                tam = self.tamanhos.get(v)
                if v not in self.resultado:
                    estado = ("FALHOU (e não deu tempo de tentar o navegador)" if self.erros.get(v)
                              else "SEM TEMPO (o prazo acabou antes)")
                elif n is None:
                    estado = "FALHOU"
                else:
                    estado = (f"{self.fonte.get(v, '?'):9s} {n:>5} coment."
                              f"{' (completo)' if self.completos.get(v) else ' (INCOMPLETO)'}")
                extra = f"; no YouTube: {tam}" if tam is not None else ""
                erro = self.erros.get(v)
                if erro:
                    extra += f"; erro: {erro[:140]}"
                linhas.append(f"[{self.nome}]   {v}: {estado}{extra}")
        self.aviso(f"[{self.nome}] por vídeo ({len(self.ids)}):")
        for linha in linhas:
            self.aviso(linha)

    def _progresso(self, inicio: float, final: bool = False) -> None:
        with self._trava:
            feitos = [n for n in self.resultado.values() if n]
            total = sum(feitos)
            completos = sum(self.completos.values())
            andamento = dict(self.em_andamento)
        segundos = max(1.0, time.time() - inicio)
        linha = (f"[{self.nome}] {'fim: ' if final else self.passada + ': '}"
                 f"{len(self.resultado)}/{len(self.ids)} "
                 f"vídeos prontos ({completos} completos), {total:,} comentários em "
                 f"{segundos / 60:.1f} min ({total / segundos:.1f}/s)")
        if final:
            fontes = Counter(self.fonte.values())
            if fontes:
                linha += "; fontes: " + ", ".join(f"{f} {n}" for f, n in fontes.most_common())
            if self.unidades[0]:
                linha += f"; {self.unidades[0]} pedidos à API"
        if andamento and not final:                   # os que ainda estão baixando (e o tamanho)
            partes = [f"{v} ({self.tamanhos.get(v) or '?'} coment., há {(time.time() - t) / 60:.0f} min)"
                      for v, t in sorted(andamento.items(), key=lambda x: x[1])[:4]]
            linha += f"; baixando {len(andamento)}: " + ", ".join(partes) + (" ..." if len(andamento) > 4 else "")
        self.aviso(linha)


def coletar(ids: List[str], prazo_secs: float, nome: str = "coletor", aviso=print,
            tamanhos: Optional[Dict[str, Optional[int]]] = None) -> Dict[str, Optional[int]]:
    """
    Atalho: coleta os comentários de `ids` até o prazo. {vídeo: nº de comentários}.
    `tamanhos` ({vídeo: comentários no YouTube}): os maiores começam primeiro.
    """
    return Coletor(ids, prazo_secs, nome, aviso, tamanhos=tamanhos).rodar()


if __name__ == "__main__":                     # teste à mão: python3 coletor_rapido.py ID1 ID2 ...
    r = coletar(sys.argv[1:], prazo_secs=600)
    for v, n in r.items():
        print(v, n)