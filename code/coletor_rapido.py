# -*- coding: utf-8 -*-
"""
coletor_rapido.py: TODOS os comentários (com respostas) de muitos vídeos ao
mesmo tempo, o mais rápido possível, com um prazo total.

Sem navegador: um yt-dlp por vídeo (até MAX_PARALELO ao mesmo tempo, cada um
~50-100 MB), que pede os comentários direto ao YouTube, SEM login (nunca com os
cookies das contas). Sem página, imagens nem rolagem. No prazo, quem não acabou
recebe Ctrl+C: o yt-dlp para e guarda os comentários que já tinha (a página
"completo" fica falsa). Os vídeos que nem começaram até o prazo ficam sem.

Se o YouTube barrar o yt-dlp (verificação de robô, 429), os vídeos que faltam
vão para navegadores anônimos LEVES (MAX_NAVEGADORES, cada um numa janela
própria, rolando rápido: comentarios.carregar_ate), até o mesmo prazo.

Tudo vai para o cache de comentários (comentarios/<vídeo>.json), com o autor
já pseudonimizado (HMAC, como os outros) e a data ("data_texto", "data_estimada").
O JSON bruto do yt-dlp (com os nomes) fica numa pasta temporária e é apagado
assim que é lido.
"""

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
from datetime import datetime
from typing import Dict, List, Optional

import comentarios

# yt-dlp ao mesmo tempo. Era 8; 4 = metade dos acessos simultâneos do mesmo IP (o Google
# desconfia de tráfego demais e derruba as sessões logadas das caminhadas)
MAX_PARALELO = 4
# Ordem dos comentários pedida ao YouTube. "new" (mais novos primeiro) lista TODOS;
# "top" (principais) deixa parte de fora e corta as listas longas (num vídeo com
# 204 mil, parou em ~8,5 mil). O cache guarda a ordem da coleta completa
# ("completo_ordem"): coleta completa em outra ordem é refeita.
ORDEM_COMENTARIOS = "new"
# Passadas: primeiro até 500 comentários de CADA vídeo, depois até 1000, 2000... e por
# fim todos, para todos os vídeos terem comentários antes de um gigante tomar o tempo.
# Cada passada só refaz os vídeos que bateram no limite da anterior (o yt-dlp recomeça
# do início; dobrando, o retrabalho fica em no máximo ~2x). None = sem limite.
LIMITES_PASSADAS = (500, 1000, 2000, 4000, 8000, 16000, None)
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
        self._trava = threading.Lock()
        self._tmp = tempfile.mkdtemp(prefix="comentarios_")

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
            total = comentarios.salvar(vid, lista, completo=no_fim,
                                       extra={"completo_ordem": ORDEM_COMENTARIOS} if completa else None)
        with self._trava:
            self.resultado[vid] = total if brutos is not None else None
            self.completos[vid] = no_fim and ordem == ORDEM_COMENTARIOS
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
                    d = _start_browser()
                    deixar_leve(d, self.nome)
                try:
                    safe_get(d, f"https://www.youtube.com/watch?v={vid}")
                    time.sleep(3)
                    lidos, completo = comentarios.carregar_ate(
                        d, 10 ** 7, timeout=max(1.0, self.fim - time.time()),
                        parado_secs=PARADO_RAPIDO_SECS, pausa=PAUSA_RAPIDA_SECS, parar_sem_novos=True)
                    comentarios.salvar(vid, lidos, completo=completo)
                    with self._trava:
                        self.resultado[vid], self.completos[vid] = len(lidos), completo
                except Exception as e:
                    self.aviso(f"[{self.nome}] {vid}: navegador falhou ({type(e).__name__}).")
                    with self._trava:
                        self.resultado[vid] = None
        finally:
            if d is not None:
                try:
                    shutdown_session(d)
                except Exception:
                    pass

    # -- tudo ---------------------------------------------------------------

    def rodar(self) -> Dict[str, Optional[int]]:
        inicio = time.time()
        fila_yt: "queue.Queue[str]" = queue.Queue()
        for v in self.ids:
            dados = comentarios.carregar(v)
            if dados and dados.get("completo_ordem") == ORDEM_COMENTARIOS:   # já tem TODOS: não baixa
                self.resultado[v] = len(dados.get("comentarios", []))
                self.completos[v] = True
            else:
                fila_yt.put(v)
        if fila_yt.empty():
            self._progresso(inicio, final=True)
            return self.resultado

        def trabalhador(fila, limite):
            while not self.bloqueado and time.time() < self.fim:
                try:
                    vid = fila.get_nowait()
                except queue.Empty:
                    return
                try:
                    self._um_ytdlp(vid, ORDEM_COMENTARIOS, limite)
                except Exception as e:
                    self.aviso(f"[{self.nome}] {vid}: yt-dlp falhou ({type(e).__name__}: {e}).")

        pendentes = list(fila_yt.queue)
        proximo_aviso = time.time() + 30                 # progresso a cada 30 s (não 30 s por thread)
        for n_passada, limite in enumerate(LIMITES_PASSADAS, 1):
            if not pendentes or self.bloqueado or time.time() >= self.fim:
                break
            self.passada = f"passada {n_passada} (até {limite or 'todos'})"
            fila: "queue.Queue[str]" = queue.Queue()
            for v in pendentes:                          # na ordem: os menores primeiro
                fila.put(v)
            threads = [threading.Thread(target=trabalhador, args=(fila, limite), daemon=True)
                       for _ in range(min(self.max_paralelo, len(pendentes)))]
            for t in threads:
                t.start()
            while any(t.is_alive() for t in threads):
                time.sleep(1)
                if time.time() >= proximo_aviso and any(t.is_alive() for t in threads):
                    self._progresso(inicio)
                    proximo_aviso = time.time() + 30
            # a próxima passada: só os que bateram no limite (os que falharam não voltam)
            pendentes = [v for v in pendentes if self.resultado.get(v) is not None
                         and not self.completos.get(v)]
            if pendentes and time.time() < self.fim:
                self.aviso(f"[{self.nome}] {self.passada} pronta: {len(pendentes)} vídeo(s) "
                           f"têm mais comentários; seguem para a próxima.")
        if self.bloqueado and time.time() < self.fim:
            faltam = [v for v in self.ids if v not in self.resultado]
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
            self.aviso(f"[{self.nome}] {len(self.erros)} vídeo(s) sem comentários do yt-dlp. Erros:")
            for chave, n in sorted(contagem.items(), key=lambda x: -x[1])[:5]:
                self.aviso(f"    {n}x  {chave}")
        return self.resultado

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
