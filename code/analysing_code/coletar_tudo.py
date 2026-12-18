# -*- coding: utf-8 -*-
"""
coletar_tudo.py: TODOS os comentários (com respostas) de todos os vídeos do grafo de um
projeto (padrão: clusters), para depois testar técnicas de amostragem contra a coleta
completa.

O que entra (--inicial: só a rede inicial de cada dia, semente + busca/home, de
estado.json; --dia: só esses dias): os vídeos dos CSVs do projeto (caminhada_*.csv e recomendacoes_*.csv, todos
os dias) que estão no GRAFO, isto é, que têm pelo menos um comentarista no cache atual
(data_pure/comentarios). Com --incluir-sem-comentarios, todos os vídeos dos CSVs.

Para onde vai: data_pure/comentarios_completos/<vídeo>.json.gz. O cache atual
(data_pure/comentarios) NÃO é mexido: ele é "a técnica de hoje", que vamos comparar
com a coleta completa.
  {"video_id", "coletado_em", "ordem": "new", "completo": true/false,
   "num_api": nº do YouTube pela API, "num_estimado_ytdlp": o "~N" que o yt-dlp viu,
   "desativados"?: true,
   "comentarios": [{"pos", "id", "autor", "likes", "resposta_de"?, "data_texto"?,
                    "data_estimada"?, "data_precisao"?, "texto"? (só com --com-texto)}]}
  Na ordem do YouTube "mais novos primeiro" (cada comentário seguido das suas respostas);
  "pos" é essa posição. Com likes e datas dá para simular depois: os K mais novos, os K
  com mais likes (~"principais"), K ao acaso, por período, etc.
  Sem texto por padrão (a rede só precisa de autor, ordem, likes e data; o texto de
  milhões de comentários pesa muitos GB). --com-texto guarda o texto também.

Como coleta: como o coletor_rapido: um yt-dlp por vídeo, SEM login (nunca com os
cookies das contas), até --paralelo ao mesmo tempo; autor pseudonimizado (HMAC) e o JSON
bruto (com os nomes) apagado assim que é lido. Diferenças: sem prazo, sem passadas (cada
vídeo vai direto até o fim) e os MAIORES primeiro (assim os gigantes não ficam sozinhos
no final, e o tempo total é o menor).
  - Se o YouTube barrar (robô / 429): todos param, esperam (15 min, depois 30, 60, até
    2 h) e o vídeo volta para a fila.
  - Ctrl+C: os yt-dlp em andamento gravam o que já tinham (completo: false) e o
    programa sai. Rodando de novo, ele continua: pula os completos e refaz os outros
    (o yt-dlp não retoma do meio: um vídeo interrompido recomeça do início).

Fonte (--fonte): "auto" (padrão) começa pelo yt-dlp; no 1º bloqueio (403 / robô) passa o
resto da fila para a API oficial (YouTube Data API v3, com a YOUTUBE_API_KEY), sem pausa;
sem a chave, ou quando a quota do dia acaba, passa para o NAVEGADOR. "api": só a API;
"ytdlp": só o yt-dlp (com as pausas); "navegador": só o navegador.
  O navegador: o mesmo das caminhadas para ler comentários, ANÔNIMO (sem login, nunca com
  as contas) e LEVE (sem vídeo nem imagens), até --navegadores ao mesmo tempo. Abre o
  vídeo, põe os comentários em "mais novos primeiro" (comentarios.ordenar_mais_novos),
  rola até o fim abrindo TODAS as respostas e lê a página no fim (autor pseudonimizado na
  leitura). Se não conseguir pôr em "mais novos", coleta em "principais" e grava
  "ordem": "top" (essa ordem pode deixar comentários de fora nas listas longas).
  É lento (algumas dezenas de comentários/s) e a página pesa com dezenas de milhares de
  comentários: vídeos acima de --nav-max (padrão 20.000) ficam para a API ou o yt-dlp
  (o programa avisa quais).
  Navegador barrado (a página pede "confirme que não é um robô", ou 3 vídeos seguidos sem
  nenhum comentário carregar): é bloqueio, não defeito do vídeo. O vídeo volta para a
  fila, o motivo vai para comentarios_completos/_diagnostico_navegador.jsonl (endereço,
  título e o começo do texto da página, sem comentários; e um print nos 3 primeiros), e:
  com a YOUTUBE_API_KEY, todos ESPERAM a quota da API voltar (meia-noite do Pacífico) e
  seguem pela API; sem ela, as pausas de bloqueio (15 min, 30, 60, 2 h).
  Quota da API acabou com o navegador barrado (ou com --fonte api): espera ela voltar e
  continua (dá para deixar rodando dias). --sem-esperar-quota: para em vez de esperar.
  A API: ordem "time" (mais novos primeiro, como o yt-dlp "new"), cada comentário seguido
  das suas respostas (da mais velha para a mais nova, como no YouTube); data EXATA
  ("data", e data_estimada com precisão "exata"); o mesmo pseudônimo (HMAC do @handle).
  Custa 1 unidade de quota por página de 100 (a quota grátis é 10.000/dia, ~1 milhão de
  comentários).
  A API é RETOMÁVEL: cada página vai na hora para comentarios_completos/_parcial/
  (<vid>.jsonl, já pseudonimizado, sem nomes e sem texto; e <vid>.estado.json, com o ponto
  onde parou). Quota acabou, Ctrl+C, queda de rede: o que veio fica, e o vídeo continua
  dali (na mesma execução, depois de esperar a quota, ou na próxima). Se o YouTube recusar
  o ponto salvo (ele pode vencer de um dia para o outro), recomeça do início e pula o que
  já tem (gastando quota de novo nessa parte).
  Vídeos acima de --api-acima (padrão 100.000) vão DIRETO pela API (o yt-dlp recomeça do
  zero a cada 403, e um vídeo de centenas de milhares nunca terminava), e também os acima
  de --nav-max quando o navegador está na vez. A quota acabou no meio de um desses: um
  trabalhador espera a quota voltar (meia-noite do Pacífico) e continua; os outros seguem
  com os vídeos menores. --sem-esperar-quota: para, e a próxima execução continua.
  Cada arquivo diz de onde veio: "fonte": "ytdlp" ou "api". A API pode trazer um pouco
  menos que o commentCount (comentários retidos/spam não vêm).

Previsão de tempo:
  - Antes de começar: o total de comentários (API do YouTube, YOUTUBE_API_KEY; sem a
    chave, o num_comentarios dos CSVs; sem ele, o que já está no cache) e um chute do
    tempo total, simulando a fila (maiores primeiro, --paralelo de cada vez) a
    --velocidade comentários/s por yt-dlp (padrão 20/s, a velocidade que vimos antes).
  - Durante: a cada --intervalo segundos, uma linha
        hora | total vídeos | total comentários | vídeos prontos | comentários coletados |
        % feito | velocidade | falta (previsão) | termina às
    A previsão refaz a simulação da fila com a velocidade MEDIDA nos últimos 15 min
    (por yt-dlp), contando o que falta de cada vídeo em andamento. "total comentários"
    vai se ajustando: o vídeo pronto entra com o que veio de fato.
  - Tudo também em comentarios_completos/_progresso.csv.

Uso (da pasta code/):
  python3 analysing_code/coletar_tudo.py --so-prever        (só os totais e a previsão)
  python3 analysing_code/coletar_tudo.py                    (coleta; pode parar com Ctrl+C)
  python3 analysing_code/coletar_tudo.py --paralelo 6 --pular-acima 200000
  python3 analysing_code/coletar_tudo.py --inicial          (só a rede inicial: semente + busca/home)
  python3 analysing_code/coletar_tudo.py --inicial --dia 1  (só a do dia 1)
  python3 analysing_code/coletar_tudo.py --primeiros 1000 --so-prever   (os 1.000 primeiros achados)

--primeiros N: a ORDEM EM QUE A CAMINHADA ACHOU os vídeos: primeiro a rede inicial de cada
dia (semente + home, na ordem de estado.json), depois cada linha dos caminhada_*.csv e
recomendacoes_*.csv pelo horário (no mesmo horário, o assistido antes dos recomendados,
e estes na ordem da página). Ficam os N primeiros que estão no grafo (com comentaristas
no cache; com --incluir-sem-comentarios, os N primeiros de todos). A lista vai para
comentarios_completos/_primeiros_<N>.txt.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import gzip
import hashlib
import heapq
import hmac
import json
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import comentarios                                         # walk_helpers_code
from coletor_rapido import converter, SINAIS_BLOQUEIO, SINAIS_DESATIVADOS, ESPERA_CTRL_C_SECS

ap = argparse.ArgumentParser(description="Coleta TODOS os comentários dos vídeos do grafo.")
ap.add_argument("--projeto", default="clusters", help="pasta em data_pure/ (clusters, dynamic)")
ap.add_argument("--paralelo", type=int, default=4,
                help="yt-dlp ao mesmo tempo (4 = como o coletor; mais é mais rápido, mas o mesmo IP "
                     "chama mais atenção: não suba muito com caminhadas rodando)")
ap.add_argument("--intervalo", type=int, default=60, help="segundos entre as linhas de progresso")
ap.add_argument("--velocidade", type=float, default=20.0,
                help="comentários/s por yt-dlp para a previsão inicial (depois vale a medida)")
ap.add_argument("--custo-video", type=float, default=6.0, help="segundos fixos por vídeo (abrir o yt-dlp etc.)")
ap.add_argument("--so-prever", action="store_true", help="só mostra os totais e a previsão, sem coletar")
ap.add_argument("--inicial", action="store_true",
                help="só a REDE INICIAL de cada dia (semente + busca/home: estado.json, dias[d].base.videos)")
ap.add_argument("--primeiros", type=int, default=0,
                help="só os N primeiros vídeos ACHADOS pela caminhada (na ordem em que apareceram: a rede "
                     "inicial de cada dia, depois os CSVs pelo horário), entre os que estão no grafo")
ap.add_argument("--dia", action="append", default=None,
                help="só este(s) dia(s) (pode repetir: --dia 1 --dia 3); sem ele, todos")
ap.add_argument("--incluir-sem-comentarios", action="store_true",
                help="também os vídeos dos CSVs sem nenhum comentário no cache atual")
ap.add_argument("--pular-acima", type=int, default=0, help="pula vídeos com mais que N comentários (0: nenhum)")
ap.add_argument("--com-texto", action="store_true", help="guarda também o texto dos comentários")
ap.add_argument("--max-bloqueios", type=int, default=4,
                help="bloqueios seguidos (sem nenhum vídeo pronto entre eles) antes de desistir e sair")
ap.add_argument("--fonte", choices=["auto", "api", "ytdlp", "navegador"], default="auto",
                help="auto: yt-dlp; barrado, a API oficial; sem chave ou sem quota, o navegador anônimo")
ap.add_argument("--ordem", choices=["new", "top"], default="new",
                help="new: mais novos primeiro (a coleta completa); top: a ordem \"principais\" do YouTube, "
                     "em comentarios_completos/top/ (o YouTube corta essa lista nos vídeos grandes)")
ap.add_argument("--sem-esperar-quota", action="store_true",
                help="quota da API acabou: para (em vez de esperar a meia-noite do Pacífico e continuar)")
ap.add_argument("--navegadores", type=int, default=2,
                help="navegadores anônimos ao mesmo tempo (com --fonte navegador, também o nº de trabalhadores)")
ap.add_argument("--paciencia", type=float, default=2.0,
                help="multiplica todas as esperas do navegador (internet lenta: 3 ou mais)")
ap.add_argument("--api-acima", type=int, default=100000,
                help="vídeos com mais que N comentários vão direto pela API, que retoma de onde parou "
                     "(o yt-dlp recomeça do zero a cada bloqueio); 0: desliga")
ap.add_argument("--nav-max", type=int, default=20000,
                help="o navegador pula vídeos com mais que N comentários (ficam para a API / o yt-dlp)")
ap.add_argument("--nav-parado", type=float, default=90.0,
                help="segundos sem comentário novo (com mais para carregar) até o navegador desistir do vídeo")
ap.add_argument("--tentativas", type=int, default=2, help="tentativas por vídeo que falha (sem ser bloqueio)")
args = ap.parse_args()

PASTA_BASE = "comentarios_completos"
# --ordem top: a ordem "principais" do YouTube (só a ordem; o conjunto completo é o da
# coleta "new") numa subpasta, para varredura_amostras.py testar a amostra "os primeiros
# em principais"
PASTA_SAIDA = PASTA_BASE if args.ordem == "new" else os.path.join(PASTA_BASE, "top")
PROGRESSO_CSV = os.path.join(PASTA_SAIDA, "_progresso.csv")
ERROS_CSV = os.path.join(PASTA_SAIDA, "_erros.csv")
ESPERAS_BLOQUEIO = (15 * 60, 30 * 60, 60 * 60, 120 * 60)
# 403 na "API page" = o serviço de comentários do YouTube recusando este IP (ou um yt-dlp
# velho): é bloqueio, não defeito do vídeo -> pausa e tenta de novo, em vez de desistir
BLOQUEIOS = tuple(SINAIS_BLOQUEIO) + ("HTTP Error 403",)
JANELA_SECS = 15 * 60
RE_PROG = re.compile(r"\((\d+)/~(\d+)\)")
RE_EST = re.compile(r"Downloading ~(\d+) comments")


# ---------------------------------------------------------------- vídeos e tamanhos
def rede_inicial():
    """Os vídeos da rede inicial (semente + busca/home) de cada dia, na ordem."""
    caminho_est = os.path.join(args.projeto, "estado.json")
    if not os.path.isfile(caminho_est):
        raise SystemExit(f"não achei {os.path.abspath(caminho_est)}")
    with open(caminho_est, encoding="utf-8") as f:
        dias = json.load(f).get("dias", {})
    vids = []
    for d, dia in dias.items():
        if args.dia and d not in args.dia:
            continue
        base = (dia.get("base") or {}).get("videos") or []
        print(f"  dia {d}: rede inicial com {len(base)} vídeos")
        vids += base
    return list(dict.fromkeys(vids))


def ordem_descoberta() -> List[str]:
    """Os vídeos na ordem em que a caminhada os achou (ver --primeiros)."""
    try:
        base = rede_inicial()
    except SystemExit:
        base = []
    do_dia = re.compile(r"^(caminhada|recomendacoes)_.+?_(" + "|".join(map(re.escape, args.dia)) + r")_") \
        if args.dia else None
    vistos = []
    for arq in glob.glob(os.path.join(args.projeto, "*.csv")):
        nome = os.path.basename(arq)
        tipo = re.match(r"^(caminhada|recomendacoes)_", nome)
        if not tipo or (do_dia and not do_dia.match(nome)):
            continue
        rank = 0 if tipo.group(1) == "caminhada" else 1
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v = (r.get("video_id") or "").strip()
                if not v:
                    continue
                pos = r.get("posicao") or ""
                vistos.append(((r.get("timestamp") or "9999"), rank,
                               int(pos) if pos.strip().isdigit() else 0, v))
    vistos.sort()
    return list(dict.fromkeys(base + [v for *_, v in vistos]))


def videos_do_projeto():
    vids, tam_csv = [], {}
    do_dia = re.compile(r"^(caminhada|recomendacoes)_.+?_(" + "|".join(map(re.escape, args.dia)) + r")_")         if args.dia and not args.inicial else None             # --inicial: os CSVs só dão as contagens
    for arq in sorted(glob.glob(os.path.join(args.projeto, "*.csv"))):
        if not re.match(r"^(caminhada|recomendacoes)_", os.path.basename(arq)):
            continue
        if do_dia and not do_dia.match(os.path.basename(arq)):
            continue
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v = (r.get("video_id") or "").strip()
                if not v:
                    continue
                vids.append(v)
                n = (r.get("num_comentarios") or "").strip()
                if n.isdigit():
                    tam_csv[v] = max(tam_csv.get(v, 0), int(n))
    return list(dict.fromkeys(vids)), tam_csv


def contagens_api(ids: List[str]) -> Dict[str, int]:
    """commentCount pela API (1 unidade de quota a cada 50 vídeos). Sem chave: {}."""
    chave = os.environ.get("YOUTUBE_API_KEY")
    if not chave or not ids:
        if not chave:
            print("(sem YOUTUBE_API_KEY: o total sai do num_comentarios dos CSVs / do cache)")
        return {}
    try:
        from googleapiclient.discovery import build
        api = build("youtube", "v3", developerKey=chave, cache_discovery=False)
        out = {}
        for i in range(0, len(ids), 50):
            resp = api.videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
            for it in resp.get("items", []):
                n = (it.get("statistics") or {}).get("commentCount")
                if n is not None and str(n).isdigit():
                    out[it["id"]] = int(n)
        return out
    except Exception as e:
        print(f"(a API não respondeu: {type(e).__name__}; o total sai dos CSVs / do cache)")
        return {}


def caminho(vid):
    return os.path.join(PASTA_SAIDA, f"{vid}.json.gz")


def ja_completo(vid) -> Optional[int]:
    if not os.path.isfile(caminho(vid)):
        return None
    try:
        with gzip.open(caminho(vid), "rt", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    return len(d.get("comentarios", [])) if d.get("completo") else None


def gravar(vid, dados):
    tmp = caminho(vid) + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, caminho(vid))


# ---------------------------------------------------------------- API oficial
class QuotaAcabou(Exception):
    pass


class ComentariosDesativados(Exception):
    pass


_local = threading.local()


def _cliente_api():
    """Um cliente por thread (o httplib2 por baixo não é seguro entre threads)."""
    if not hasattr(_local, "api"):
        from googleapiclient.discovery import build
        _local.api = build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"],
                           cache_discovery=False)
    return _local.api


def _executar(pedido, unidades: list):
    """Executa um pedido da API (até 5 tentativas em erro passageiro). Quota acabou e
    comentários desativados viram exceções próprias."""
    from googleapiclient.errors import HttpError
    for tentativa in range(5):
        ultima = tentativa == 4
        try:
            unidades[0] += 1
            return pedido.execute()
        except HttpError as e:
            motivo = ""
            try:
                motivo = json.loads(e.content)["error"]["errors"][0]["reason"]
            except (ValueError, KeyError, IndexError, TypeError):
                pass
            if motivo in ("quotaExceeded", "dailyLimitExceeded"):
                raise QuotaAcabou(motivo)
            if motivo == "commentsDisabled":
                raise ComentariosDesativados()
            passageiro = e.resp.status in (500, 502, 503, 504) or motivo == "rateLimitExceeded"
            if ultima or not passageiro:
                raise
        except OSError:                                # rede caiu no meio
            if ultima:
                raise
        time.sleep(2 ** tentativa)


def _bruto(item: Dict, pai: str) -> Dict:
    """Um comentário da API no formato do yt-dlp (para o mesmo converter)."""
    sn = item["snippet"]
    return {"id": item["id"], "text": sn.get("textOriginal") or "",
            "author": sn.get("authorDisplayName") or (sn.get("authorChannelId") or {}).get("value"),
            "like_count": sn.get("likeCount"), "parent": pai, "_data": sn.get("publishedAt")}


def paginas_api(vid: str, unidades: list, token: Optional[str] = None):
    """Os comentários de `vid` pela API, uma página de conversas (até 100) por vez, mais
    novos primeiro (cada comentário seguido das suas respostas). Gera (brutos da página,
    token da próxima ou None). `token`: continua de uma página salva. Os brutos (com os
    nomes) ficam só na memória: quem chama converte e pseudonimiza antes de gravar."""
    api = _cliente_api()
    while True:
        resp = _executar(api.commentThreads().list(
            part="snippet,replies", videoId=vid, order="time" if args.ordem == "new" else "relevance",
            maxResults=100, textFormat="plainText", pageToken=token), unidades)
        brutos = []
        for th in resp.get("items", []):
            topo = th["snippet"]["topLevelComment"]
            brutos.append(_bruto(topo, "root"))
            n_resp = th["snippet"].get("totalReplyCount", 0)
            respostas = (th.get("replies") or {}).get("comments", [])
            if n_resp > len(respostas):                # o thread só traz até 5: busca todas
                respostas, tok = [], None
                while True:
                    rr = _executar(api.comments().list(part="snippet", parentId=topo["id"],
                                                       maxResults=100, textFormat="plainText",
                                                       pageToken=tok), unidades)
                    respostas += rr.get("items", [])
                    tok = rr.get("nextPageToken")
                    if not tok:
                        break
            for c in sorted(respostas, key=lambda c: c["snippet"].get("publishedAt", "")):
                brutos.append(_bruto(c, topo["id"]))
        token = resp.get("nextPageToken")
        yield brutos, token
        if not token:
            return


def converter_api(brutos: List[Dict]) -> List[Dict]:
    """Brutos da API -> formato do cache (pseudônimo HMAC igual ao do yt-dlp, data exata);
    sem o texto, a não ser com --com-texto. Uma página por vez: as respostas vêm na mesma
    página do comentário-pai, então o resposta_de sai certo."""
    datas = [b.pop("_data", None) for b in brutos]
    com_data = {b["id"]: d for b, d in zip(brutos, datas)}
    lista = converter(brutos, datetime.now())
    # o converter pula comentários sem texto/autor: a data vai pelo id original
    ids_orig = [b["id"] for b in brutos if (b.get("text") or "").strip() and b.get("author")]
    for c, orig in zip(lista, ids_orig):
        # código ÚNICO do comentário no YouTube (HMAC do id, com a mesma chave dos autores:
        # irreversível sem ela): só para não repetir comentários quando a coleta recomeça.
        # O "id" (autor + texto) não serve: o mesmo autor pode repetir o mesmo texto.
        c["_yid"] = hmac.new(comentarios._obter_chave(), ("yt:" + orig).encode("utf-8"),
                             hashlib.sha256).hexdigest()[:20]
        d = com_data.get(orig)
        if d:
            c["data"] = d
            c["data_estimada"], c["data_precisao"] = d[:10], "exata"
        if not args.com_texto:
            c.pop("texto", None)
        c.pop("lido_em", None)
    return lista


# ---------------------------------------------------------------- coleta parcial (retomável)
# A coleta de um vídeo pela API vai sendo salva página a página em _parcial/:
#   <vid>.jsonl        os comentários JÁ PSEUDONIMIZADOS (sem nomes; sem texto, a não ser
#                      com --com-texto), um por linha, na ordem
#   <vid>.estado.json  o token da próxima página, quantas linhas/bytes valem, a quota gasta
# Quota acabou, Ctrl+C, rede caiu: na próxima execução o vídeo continua da página salva.
# Pronto: vira o <vid>.json.gz de sempre e o parcial é apagado.
PASTA_PARCIAL = os.path.join(PASTA_SAIDA, "_parcial")


def _arq_parcial(vid):
    return os.path.join(PASTA_PARCIAL, f"{vid}.jsonl"), os.path.join(PASTA_PARCIAL, f"{vid}.estado.json")


def ler_estado_parcial(vid) -> Optional[Dict]:
    _, arq_est = _arq_parcial(vid)
    try:
        with open(arq_est, encoding="utf-8") as f:
            est = json.load(f)
    except (OSError, ValueError):
        return None
    return est if est.get("ordem") == args.ordem else None


def ler_itens_parciais(vid, est: Dict) -> List[Dict]:
    """Os comentários já salvos (só os que o estado confirma: uma página gravada pela metade
    quando o programa caiu é descartada, e o estado manda buscá-la de novo)."""
    arq, _ = _arq_parcial(vid)
    if not os.path.isfile(arq):
        return []
    with open(arq, "r+b") as f:
        if os.path.getsize(arq) > est.get("bytes", 0):
            f.truncate(est.get("bytes", 0))
        f.seek(0)
        return [json.loads(l) for l in f.read().decode("utf-8").splitlines() if l.strip()]


def salvar_pagina(vid, novos: List[Dict], est: Dict) -> None:
    """Acrescenta a página ao .jsonl e só DEPOIS grava o estado novo (troca atômica)."""
    os.makedirs(PASTA_PARCIAL, exist_ok=True)
    arq, arq_est = _arq_parcial(vid)
    with open(arq, "ab") as f:
        for c in novos:
            f.write((json.dumps(c, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
        est["bytes"] = f.tell()
    est["atualizado_em"] = datetime.now().isoformat(timespec="seconds")
    tmp = arq_est + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(est, f)
    os.replace(tmp, arq_est)


def apagar_parcial(vid) -> None:
    for a in _arq_parcial(vid):
        try:
            os.remove(a)
        except OSError:
            pass


# ---------------------------------------------------------------- navegador
# TODAS as respostas: clica os "N respostas" / "mais respostas" ainda fechados, em qualquer
# lugar da página (o comentarios.abrir_respostas só clica os que estão na tela, e rolando
# até o fim os do meio ficavam fechados)
_ABRIR_TODAS_JS = r"""
var bs = Array.from(document.querySelectorAll(
    'ytd-comment-replies-renderer #more-replies button, '
    + 'ytd-comment-replies-renderer #more-replies-sub-thread button, '
    + 'ytd-comment-replies-renderer ytd-continuation-item-renderer button'))
  .filter(function (b) { return b.offsetParent !== null && !b.dataset.clicado; });
bs.slice(0, arguments[0]).forEach(function (b) { b.dataset.clicado = '1'; b.click(); });
return bs.length;
"""
_CONTAR_JS = r"""
return document.querySelectorAll('ytd-comment-thread-renderer').length
     + document.querySelectorAll('ytd-comment-replies-renderer ytd-comment-view-model, '
                                 + 'ytd-comment-replies-renderer ytd-comment-renderer').length;
"""
_SEM_COMENTARIOS_JS = r"""
var m = document.querySelector('ytd-comments #message, ytd-item-section-renderer#sections #message');
return !!(m && m.offsetParent !== null && (m.innerText || '').trim());
"""
_DIAG_JS = r"""
var q = function (s) { return document.querySelectorAll(s).length; };
var corpo = (document.body && document.body.innerText) || '';
return {url: location.href, titulo: document.title,
        secao_comentarios: q('ytd-comments#comments'), cabecalho: q('ytd-comments-header-renderer'),
        menu_ordem: q('ytd-comments #sort-menu'), fichas: q('ytd-comments chip-shape, ytd-comments yt-chip-cloud-chip-renderer'),
        conversas: q('ytd-comment-thread-renderer'), continuacao: q('ytd-comments ytd-continuation-item-renderer'),
        player: q('#movie_player'), texto: corpo.slice(0, 400)};
"""
# a página do vídeo terminou de montar (título e player): só então rolar; rolar antes
# deixa o YouTube num estado "carregando" que não sai
_PRONTA_JS = r"""
return document.readyState === 'complete' && !!document.querySelector('#movie_player')
  && !!document.querySelector('ytd-watch-metadata #title h1, #above-the-fold #title h1, h1.ytd-watch-metadata');
"""
_COMENTARIOS_NA_TELA_JS = r"""
var c = document.querySelector('ytd-comments#comments');
if (!c) return false;
var r = c.getBoundingClientRect();
return r.top < window.innerHeight * 0.8;
"""
_CABECALHO_JS = r"""
return !!document.querySelector('ytd-comments #sort-menu, ytd-comments chip-shape, '
  + 'ytd-comments yt-chip-cloud-chip-renderer, ytd-comments ytd-comment-thread-renderer');
"""
_nav_local = threading.local()


def esperar_js(d, js, timeout, intervalo=0.5, *a) -> bool:
    """Espera `js` dar verdadeiro (até timeout segundos)."""
    fim = time.time() + timeout
    while time.time() < fim:
        try:
            if d.execute_script(js, *a):
                return True
        except Exception:
            pass
        time.sleep(intervalo)
    return False


def segundos_ate_quota() -> float:
    """Segundos até a quota da API voltar (meia-noite no horário do Pacífico), + 5 min."""
    from zoneinfo import ZoneInfo
    agora = datetime.now(ZoneInfo("America/Los_Angeles"))
    meia_noite = (agora + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return max(60.0, (meia_noite - agora).total_seconds())


def _navegador():
    """O navegador anônimo e leve desta thread (abre na 1ª vez)."""
    d = getattr(_nav_local, "d", None)
    if d is None:
        from fetch_reference_transcripts import _start_browser
        from prefetch_eleicoes import deixar_leve
        d = _start_browser()
        deixar_leve(d, "coletar_tudo")
        _nav_local.d = d
    return d


def _fechar_navegador():
    d = getattr(_nav_local, "d", None)
    if d is not None:
        from browser_session import shutdown_session
        try:
            shutdown_session(d)
        except Exception:
            pass
        _nav_local.d = None


# ---------------------------------------------------------------- previsão
def simular_fila(restos: List[float], em_andamento: List[float], paralelo: int, vel: float,
                 custo: float) -> float:
    """Segundos até acabar: os vídeos em andamento ocupam seus trabalhadores; os que faltam
    entram do maior para o menor no primeiro trabalhador livre."""
    if vel <= 0:
        return float("inf")
    livres = [r / vel for r in em_andamento][:paralelo]
    livres += [0.0] * (paralelo - len(livres))
    heapq.heapify(livres)
    for r in sorted(restos, reverse=True):
        t = heapq.heappop(livres)
        heapq.heappush(livres, t + custo + r / vel)
    return max(livres) if livres else 0.0


def duracao(s: float) -> str:
    if s == float("inf"):
        return "?"
    s = int(s)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    return (f"{d}d {h:02d}h{m:02d}" if d else f"{h}h{m:02d}" if h else f"{m} min")


# ---------------------------------------------------------------- coleta
class ColetaCompleta:
    def __init__(self, fila_ids: List[str], estimado: Dict[str, int], prontos: Dict[str, int]):
        self.estimado = dict(estimado)                 # vídeo -> comentários esperados
        self.prontos = dict(prontos)                   # vídeo -> comentários (completo)
        self.fila: "queue.Queue[str]" = queue.Queue()
        for v in fila_ids:                             # já vem do maior para o menor
            self.fila.put(v)
        self.pendentes = set(fila_ids)
        self.andamento: Dict[str, int] = {}            # vídeo -> comentários já baixados
        self.procs: Dict[str, subprocess.Popen] = {}
        self.tentativas: Dict[str, int] = {}
        self.falhas: Dict[str, str] = {}
        self.parar = threading.Event()
        self.bloqueio_ate = 0.0
        self.n_bloqueios = 0
        self.trava = threading.Lock()
        self.tmp = tempfile.mkdtemp(prefix="coleta_completa_")
        self.inicio = time.time()
        self.coletados_sessao = 0                      # comentários desta execução (prontos)
        self.janela = deque()                          # (t, coletados desta execução, streams ativos)
        self.usar_api = args.fonte == "api"
        self.usar_nav = args.fonte == "navegador"
        self.sem_nav = threading.BoundedSemaphore(max(1, args.navegadores))
        self.grandes_nav: Dict[str, int] = {}          # pulados pelo navegador (grandes demais)
        self.nav_barrado = False                       # o navegador também foi barrado
        self.nav_vazios = 0                            # vídeos seguidos sem nenhum comentário
        self.n_prints = 0
        self.unidades = [0]                            # quota da API gasta nesta execução
        self.quota_volta = 0.0                         # quota acabou: volta neste horário
        self.esperando_quota = set()                   # vídeos esperando a quota (avisados)
        self.adiados: Dict[str, int] = {}              # quota acabou com --sem-esperar-quota
        # coletas parciais salvas (retomáveis): vídeo -> comentários já salvos
        self.parcial_n: Dict[str, int] = {}
        for v in fila_ids:
            est = ler_estado_parcial(v)
            if est:
                arq, _ = _arq_parcial(v)
                try:
                    with open(arq, "rb") as f:
                        self.parcial_n[v] = f.read(est.get("bytes", 0)).count(b"\n")
                except OSError:
                    pass

    def _comando(self, vid):
        return [sys.executable, "-m", "yt_dlp", "--skip-download", "--write-info-json", "--write-comments",
                "--ignore-no-formats-error", "--no-write-thumbnail", "--no-progress", "--newline",
                "--extractor-args", "youtube:comment_sort=" + args.ordem + ";max_comments=all,all,all,all;"
                                    "skip=dash,hls,translated_subs",
                "-o", os.path.join(self.tmp, "%(id)s.%(ext)s"), f"https://www.youtube.com/watch?v={vid}"]

    def _um(self, vid):
        proc = subprocess.Popen(self._comando(vid), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, start_new_session=True, bufsize=1)
        with self.trava:
            self.procs[vid], self.andamento[vid] = proc, 0
        saida = deque(maxlen=40)
        est_ytdlp = None
        for linha in proc.stdout:                      # acompanha o "(baixados/~total)" do yt-dlp
            saida.append(linha.rstrip())
            m = RE_PROG.search(linha)
            if m:
                with self.trava:
                    self.andamento[vid] = int(m.group(1))
                    if int(m.group(2)) > 0:
                        est_ytdlp = int(m.group(2))
            m = RE_EST.search(linha)
            if m:
                est_ytdlp = int(m.group(1))
        proc.wait()
        interrompido = self.parar.is_set()
        with self.trava:
            self.procs.pop(vid, None)
            self.andamento.pop(vid, None)
            if est_ytdlp and vid not in self.api:
                self.estimado[vid] = est_ytdlp           # sem a API, o "~N" do yt-dlp é melhor
        erro = "\n".join(saida)
        arq = os.path.join(self.tmp, f"{vid}.info.json")
        brutos = None
        if os.path.isfile(arq):
            try:
                with open(arq, encoding="utf-8") as f:
                    brutos = json.load(f).get("comments")
            except (OSError, ValueError):
                brutos = None
            finally:
                os.remove(arq)                         # nomes reais: não ficam no disco
            for extra in glob.glob(os.path.join(self.tmp, f"{vid}.*")):
                os.remove(extra)
        if brutos is None and any(s in erro for s in BLOQUEIOS) and not interrompido:
            linhas = [l for l in saida if "ERROR" in l]
            self._erro_bloqueio = {vid: (linhas[-1] if linhas else "")}
            self._bloqueado(vid)
            return
        base = {"video_id": vid, "coletado_em": datetime.now().isoformat(timespec="seconds"),
                "ordem": args.ordem, "fonte": "ytdlp", "num_api": self.api.get(vid),
                "num_estimado_ytdlp": est_ytdlp}
        if brutos is None and any(s in erro for s in SINAIS_DESATIVADOS):
            gravar(vid, {**base, "completo": True, "desativados": True, "comentarios": []})
            self._pronto(vid, 0)
            return
        if brutos is None:
            if interrompido:
                return
            linhas = [l for l in saida if l.strip()]
            msg = next((l for l in reversed(linhas) if "ERROR" in l), linhas[-1] if linhas else
                       f"sem info.json (código {proc.returncode})")
            with self.trava:
                self.tentativas[vid] = self.tentativas.get(vid, 0) + 1
                de_novo = self.tentativas[vid] < args.tentativas
                if not de_novo:
                    self.falhas[vid] = msg[:300]
                    self.pendentes.discard(vid)
            if de_novo:
                self.fila.put(vid)                     # volta para o fim da fila
            else:
                print(f"  ! {vid}: falhou ({msg[:160]})", flush=True)
            return
        lista = converter(brutos, datetime.now())
        for i, c in enumerate(lista):
            c["pos"] = i
            if not args.com_texto:
                c.pop("texto", None)
            c.pop("lido_em", None)
        gravar(vid, {**base, "completo": not interrompido, "comentarios": lista})
        if not interrompido:
            self._pronto(vid, len(lista))

    def _pronto(self, vid, n):
        with self.trava:
            self.prontos[vid] = n
            self.pendentes.discard(vid)
            self.coletados_sessao += n
            self.n_bloqueios = 0                       # voltou a funcionar: a próxima espera é a curta

    def _bloqueado(self, vid):
        with self.trava:
            if args.fonte == "auto":
                if not self.usar_api and not self.usar_nav:
                    if os.environ.get("YOUTUBE_API_KEY"):
                        self.usar_api = True
                        destino = "pela API oficial"
                    else:
                        self.usar_nav = True
                        destino = f"pelo navegador anônimo ({args.navegadores} de cada vez)"
                    print(f"  ! YouTube barrou o yt-dlp ({vid}: {self.ultimo_erro(vid)}). "
                          f"O resto vai {destino}, sem pausa.", flush=True)
                self.fila.put(vid)
                return
            if time.time() >= self.bloqueio_ate:       # o 1º a ver o bloqueio marca a espera
                if self.n_bloqueios >= args.max_bloqueios:
                    print(f"  ! YouTube continua barrando depois de {self.n_bloqueios} pausas seguidas: "
                          f"parando. Atualize o yt-dlp (python3 -m pip install -U yt-dlp) e/ou rode mais "
                          f"tarde; o que já está pronto fica.", flush=True)
                    self.parar.set()
                else:
                    espera = ESPERAS_BLOQUEIO[min(self.n_bloqueios, len(ESPERAS_BLOQUEIO) - 1)]
                    self.n_bloqueios += 1
                    self.bloqueio_ate = time.time() + espera
                    print(f"  ! YouTube barrou o yt-dlp ({vid}: {self.ultimo_erro(vid)}). Todos param "
                          f"{espera // 60} min (bloqueio nº {self.n_bloqueios} de até {args.max_bloqueios}).",
                          flush=True)
        self.fila.put(vid)

    def _precisa_api(self, vid) -> bool:
        """Vídeos que só a API (retomável) coleta: os que já têm coleta parcial salva e os
        maiores que --api-acima (o yt-dlp recomeça do zero a cada 403) ou que --nav-max
        quando o navegador está na vez (a página não aguenta). Sem a chave: nenhum."""
        if not os.environ.get("YOUTUBE_API_KEY") or args.fonte == "ytdlp":
            return False
        n = self.estimado.get(vid, 0)
        return (vid in self.parcial_n or (args.api_acima and n > args.api_acima)
                or (self.usar_nav and args.nav_max and n > args.nav_max))

    def _esperar_quota_video(self, vid) -> bool:
        """Só ESTE trabalhador espera a quota voltar (os outros seguem com os vídeos menores
        pelo navegador / yt-dlp). False se o programa parou no meio."""
        with self.trava:
            aviso = vid not in self.esperando_quota
            self.esperando_quota.add(vid)
        if aviso:
            volta = datetime.fromtimestamp(self.quota_volta)
            print(f"  ! {vid}: esperando a quota da API voltar ({duracao(self.quota_volta - time.time())}, "
                  f"~{volta:%d/%m %H:%M}) para continuar de onde parou "
                  f"({self.parcial_n.get(vid, 0):,} comentários salvos). Pode deixar rodando "
                  f"(ou Ctrl+C: o parcial fica salvo).", flush=True)
        while time.time() < self.quota_volta:
            if self.parar.wait(min(30.0, max(0.1, self.quota_volta - time.time()))):
                return False
        with self.trava:
            self.esperando_quota.discard(vid)
        return True

    def _um_api(self, vid):
        """Um vídeo pela API oficial, RETOMÁVEL: cada página vai para _parcial/ na hora; quota
        acabou / Ctrl+C / erro: o que veio fica, e o vídeo continua dali depois. Pronto:
        mesmo formato de saída de sempre ("fonte": "api")."""
        from googleapiclient.errors import HttpError
        if time.time() < self.quota_volta and not self._esperar_quota_video(vid):
            return
        est = ler_estado_parcial(vid)
        itens = ler_itens_parciais(vid, est) if est else []
        if est and not itens and est.get("token") is None:
            est = None                                 # estado sem nada: começa do zero
        if not est:
            apagar_parcial(vid)
            est = {"video_id": vid, "ordem": args.ordem, "token": None, "paginas": 0, "unidades": 0,
                   "bytes": 0, "iniciado_em": datetime.now().isoformat(timespec="seconds"), "recomecos": 0}
        elif itens:
            print(f"  - {vid}: continuando a coleta pela API de {len(itens):,} comentários salvos "
                  f"({est['paginas']:,} páginas).", flush=True)
        ids = {c.get("_yid") for c in itens}
        with self.trava:
            self.andamento[vid] = len(itens)
            self.parcial_n[vid] = len(itens)
        base = {"video_id": vid, "coletado_em": datetime.now().isoformat(timespec="seconds"),
                "ordem": args.ordem, "fonte": "api", "num_api": self.api.get(vid)}
        token = est.get("token")
        u0 = self.unidades[0]
        nesta = 0                                      # páginas que deram certo nesta chamada
        try:
            while True:
                try:
                    for brutos, prox in paginas_api(vid, self.unidades, token):
                        nesta += 1
                        novos = converter_api(brutos)
                        if est.get("recomecos"):       # recomeçou do 1º: pula o que já tem
                            novos = [c for c in novos if c["_yid"] not in ids]
                        ids.update(c["_yid"] for c in novos)
                        itens += novos
                        est["token"], est["paginas"] = prox, est["paginas"] + 1
                        est["unidades"] += self.unidades[0] - u0
                        u0 = self.unidades[0]
                        salvar_pagina(vid, novos, est)
                        with self.trava:
                            self.andamento[vid] = len(itens)
                            self.parcial_n[vid] = len(itens)
                        token = prox
                        if self.parar.is_set() and prox:
                            raise InterruptedError()
                    break
                except HttpError as e:
                    # o token salvo pode vencer de um dia para o outro: a API recusa (400) logo
                    # o 1º pedido; aí recomeça do 1º e pula o que já tem
                    if token and nesta == 0 and e.resp.status == 400:
                        print(f"  ! {vid}: a API recusou o ponto salvo ({e.resp.status}); recomeça do "
                              f"início pulando os {len(itens):,} comentários que já tem (gasta quota de "
                              f"novo nessa parte).", flush=True)
                        token = est["token"] = None
                        est["recomecos"] = est.get("recomecos", 0) + 1
                        salvar_pagina(vid, [], est)
                        continue
                    raise
        except InterruptedError:
            with self.trava:
                self.andamento.pop(vid, None)
            return                                     # Ctrl+C: o parcial fica
        except ComentariosDesativados:
            with self.trava:
                self.andamento.pop(vid, None)
            gravar(vid, {**base, "completo": True, "desativados": True, "comentarios": []})
            apagar_parcial(vid)
            self._pronto(vid, 0)
            return
        except QuotaAcabou as e:
            with self.trava:
                self.andamento.pop(vid, None)
                if self.quota_volta <= time.time():
                    self.quota_volta = time.time() + segundos_ate_quota()
                    print(f"  ! a quota da API acabou ({self.unidades[0]:,} unidades nesta execução); "
                          f"{vid} fica salvo com {len(itens):,} comentários e continua dali.", flush=True)
                grande = self._precisa_api(vid) or bool(itens)
                if args.fonte == "auto" and self.usar_api and not self.usar_nav and not self.nav_barrado:
                    self.usar_nav = True               # os menores (que iam pela API) vão pelo navegador
                    print(f"  ! os vídeos menores seguem pelo navegador anônimo.", flush=True)
                if args.fonte == "auto" and not self.nav_barrado and not grande:
                    self.fila.put(vid)
                    return
                if not args.sem_esperar_quota:
                    if not grande:                     # navegador barrado: todos esperam (como antes)
                        self._esperar_quota(f"a quota da API acabou ({self.unidades[0]:,} unidades nesta execução)")
                    self.fila.put(vid)                 # grande: só um trabalhador espera e continua
                    return
                self.adiados[vid] = len(itens)
                self.pendentes.discard(vid)
                if not self.pendentes and not self.andamento:
                    print(f"  ! a quota acabou ({e}). Parando; ela volta à meia-noite do Pacífico: "
                          f"rode de novo depois (os parciais continuam de onde pararam).", flush=True)
            return
        except Exception:
            with self.trava:
                self.andamento.pop(vid, None)
            raise
        for i, c in enumerate(itens):
            c["pos"] = i
            c.pop("_yid", None)                        # só servia para a retomada
        with self.trava:
            self.andamento.pop(vid, None)
        gravar(vid, {**base, "completo": True, "paginas_api": est["paginas"], "unidades_api": est["unidades"],
                     "recomecos_api": est.get("recomecos", 0), "comentarios": itens})
        apagar_parcial(vid)
        with self.trava:
            self.parcial_n.pop(vid, None)
        self._pronto(vid, len(itens))

    def _esperar_quota(self, motivo):
        """(com a trava) todos esperam a quota voltar e seguem pela API."""
        if time.time() < self.bloqueio_ate:
            return                                     # outro já marcou a espera
        espera = segundos_ate_quota()
        self.bloqueio_ate = time.time() + espera
        self.usar_api, self.usar_nav = True, False
        volta = datetime.now() + timedelta(seconds=espera)
        print(f"  ! {motivo}: todos esperam a quota voltar ({duracao(espera)}, ~{volta:%d/%m %H:%M}) e "
              f"seguem pela API. Pode deixar rodando (ou Ctrl+C e rodar de novo depois).", flush=True)

    def _diagnosticar(self, d, vid, motivo):
        """Guarda por que o navegador não leu nada (só quando NENHUM comentário carregou:
        a página não tem nomes de comentaristas)."""
        try:
            info = d.execute_script(_DIAG_JS) or {}
        except Exception as e:
            info = {"erro": f"{type(e).__name__}"}
        linha = {"quando": datetime.now().isoformat(timespec="seconds"), "video_id": vid,
                 "motivo": motivo, **info}
        with self.trava:
            with open(os.path.join(PASTA_SAIDA, "_diagnostico_navegador.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(linha, ensure_ascii=False) + "\n")
            tirar = self.n_prints < 3
            self.n_prints += tirar
        if tirar:
            try:
                d.save_screenshot(os.path.join(PASTA_SAIDA, f"_diagnostico_{vid}.png"))
            except Exception:
                pass
        return info

    def _nav_bloqueado(self, vid, motivo):
        """O navegador foi barrado: o vídeo volta para a fila e todos esperam."""
        with self.trava:
            self.andamento.pop(vid, None)
            self.nav_barrado = True
            if time.time() >= self.bloqueio_ate:
                diag = os.path.join(PASTA_SAIDA, "_diagnostico_navegador.jsonl")
                if os.environ.get("YOUTUBE_API_KEY") and args.fonte != "navegador":
                    self._esperar_quota(f"o navegador também foi barrado ({motivo}; ver {diag})")
                else:
                    espera = ESPERAS_BLOQUEIO[min(self.n_bloqueios, len(ESPERAS_BLOQUEIO) - 1)]
                    self.n_bloqueios += 1
                    if self.n_bloqueios > args.max_bloqueios:
                        print(f"  ! navegador barrado {self.n_bloqueios - 1} vezes seguidas: parando "
                              f"(ver {diag}).", flush=True)
                        self.parar.set()
                    else:
                        self.bloqueio_ate = time.time() + espera
                        print(f"  ! navegador barrado ({motivo}; ver {diag}). Todos param {espera // 60} min "
                              f"(bloqueio nº {self.n_bloqueios} de até {args.max_bloqueios}).", flush=True)
            self.nav_vazios = 0
        self.fila.put(vid)

    def _um_navegador(self, vid):
        """Um vídeo pelo navegador anônimo: "mais novos primeiro", rola até o fim abrindo
        todas as respostas, e lê a página (autor já pseudonimizado na leitura)."""
        from browser_session import safe_get
        if args.nav_max and self.estimado.get(vid, 0) > args.nav_max:
            with self.trava:
                self.grandes_nav[vid] = self.estimado.get(vid, 0)
                self.falhas[vid] = f"acima de --nav-max ({self.estimado.get(vid, 0):,} comentários)"
                self.pendentes.discard(vid)
            print(f"  - {vid}: {self.estimado.get(vid, 0):,} comentários, acima de --nav-max "
                  f"{args.nav_max:,}: fica para a API / o yt-dlp.", flush=True)
            return
        with self.sem_nav:
            d = _navegador()
            with self.trava:
                self.andamento[vid] = 0
            try:
                safe_get(d, f"https://www.youtube.com/watch?v={vid}")
                # 1. a página monta inteira ANTES de qualquer rolagem
                P = args.paciencia
                esperar_js(d, _PRONTA_JS, 30 * P)
                time.sleep(2.5 * P)
                from fetch_reference_transcripts import _bot_check
                if _bot_check(d):
                    self._diagnosticar(d, vid, "robo")
                    self._nav_bloqueado(vid, "a página pede para confirmar que não é um robô")
                    return
                ordenado, desativados = False, False
                # 2. desce aos poucos até a seção de comentários aparecer na tela...
                for _ in range(40):
                    if d.execute_script(_COMENTARIOS_NA_TELA_JS):
                        break
                    d.execute_script("window.scrollBy(0, 450);")
                    time.sleep(0.7 * P)
                # ...e PARA, esperando o cabeçalho (ordenar) ou os primeiros comentários
                apareceu = esperar_js(d, _CABECALHO_JS, 25 * P)
                if not apareceu and not d.execute_script(_SEM_COMENTARIOS_JS):
                    d.execute_script("window.scrollBy(0, 300);")        # um empurrão e mais um pouco
                    apareceu = esperar_js(d, _CABECALHO_JS, 15 * P)
                if apareceu:
                    # 3. ordena e espera a lista nova chegar ("principais" já é a ordem padrão)
                    time.sleep(1.5 * P)                # o cabeçalho terminar de montar
                    ordenado = args.ordem == "top" or comentarios.ordenar_mais_novos(d, espera=2.5 * P)
                    esperar_js(d, "return !!document.querySelector('ytd-comments ytd-comment-thread-renderer')", 20 * P)
                    time.sleep(1.5 * P)
                elif d.execute_script(_SEM_COMENTARIOS_JS):
                    desativados = True
                base = {"video_id": vid, "coletado_em": datetime.now().isoformat(timespec="seconds"),
                        "ordem": args.ordem if ordenado else "top", "fonte": "navegador",
                        "num_api": self.api.get(vid)}
                if desativados:
                    gravar(vid, {**base, "completo": True, "desativados": True, "comentarios": []})
                    with self.trava:
                        self.andamento.pop(vid, None)
                    self._pronto(vid, 0)
                    return
                if not ordenado:
                    print(f"  ! {vid}: não consegui pôr em \"mais novos\"; coletando em \"principais\".",
                          flush=True)
                ultimo, desde, completo = -1, time.time(), False
                while not self.parar.is_set():
                    fechados = int(d.execute_script(_ABRIR_TODAS_JS, 20) or 0)
                    n = int(d.execute_script(_CONTAR_JS) or 0)
                    with self.trava:
                        self.andamento[vid] = n
                    if n > ultimo:
                        ultimo, desde = n, time.time()
                    elif n > 0 and time.time() - desde > 4 * P and not comentarios.tem_mais(d) and not fechados:
                        completo = True                # nada novo, nada para carregar nem abrir
                        break
                    elif n == 0 and time.time() - desde > 25 * P:
                        break                          # nada carregou: diagnóstico logo abaixo
                    elif time.time() - desde > args.nav_parado:
                        print(f"  ! {vid}: {args.nav_parado:.0f} s sem comentário novo; fica com {n:,} "
                              f"(incompleto).", flush=True)
                        break
                    if time.time() - desde > 5 * P:    # parado: sobe um pouco e desce (o YouTube só
                        d.execute_script("window.scrollBy(0, -600);")   # carrega quando o fim aparece)
                        time.sleep(0.5)
                    d.execute_script("window.scrollTo(0, document.documentElement.scrollHeight);")
                    # 4. só rola de novo depois que o lote carregou (ou 10 s x paciência): no ritmo da página
                    esperar_js(d, "return (" + _CONTAR_JS.strip()[len("return "):].rstrip(";") + ") > arguments[0];",
                               10 * P, 0.5, n)
                    time.sleep(0.5 * P)                # o lote terminar de desenhar
                if not completo and ultimo <= 0 and not self.parar.is_set():
                    info = self._diagnosticar(d, vid, "nenhum_comentario")
                    with self.trava:
                        self.nav_vazios += 1
                        barrado = self.nav_vazios >= 3
                    if barrado:
                        self._nav_bloqueado(vid, "3 vídeos seguidos sem nenhum comentário carregar")
                        return
                    with self.trava:
                        self.andamento.pop(vid, None)
                        self.tentativas[vid] = self.tentativas.get(vid, 0) + 1
                        de_novo = self.tentativas[vid] < args.tentativas
                        if not de_novo:
                            self.falhas[vid] = "navegador: nenhum comentário carregou"
                            self.pendentes.discard(vid)
                    if de_novo:
                        self.fila.put(vid)             # tenta de novo mais tarde, sem gravar nada
                    print(f"  ! {vid}: nenhum comentário carregou (seção de comentários na página: "
                          f"{info.get('secao_comentarios', '?')}); "
                          f"{'volta para a fila' if de_novo else 'desisto dele nesta execução'}.", flush=True)
                    return
                with self.trava:
                    self.nav_vazios = 0
                lidos = comentarios.ler_visiveis(d, respostas=True)
            except Exception:
                with self.trava:
                    self.andamento.pop(vid, None)
                raise
            for i, c in enumerate(lidos):
                c["pos"] = i
                if not args.com_texto:
                    c.pop("texto", None)
                c.pop("lido_em", None)
            interrompido = self.parar.is_set()
            gravar(vid, {**base, "completo": completo and not interrompido, "comentarios": lidos})
            with self.trava:
                self.andamento.pop(vid, None)
            if completo and not interrompido:
                self._pronto(vid, len(lidos))
            elif not interrompido:
                with self.trava:
                    self.falhas[vid] = f"navegador: parou com {len(lidos)} comentários (incompleto)"
                    self.pendentes.discard(vid)

    def ultimo_erro(self, vid):
        return getattr(self, "_erro_bloqueio", {}).get(vid, "")[:120]

    def _trabalhador(self):
        try:
            self._trabalhar()
        finally:
            _fechar_navegador()

    def _trabalhar(self):
        while not self.parar.is_set():
            espera = self.bloqueio_ate - time.time()
            if espera > 0:
                self.parar.wait(min(espera, 5))
                continue
            try:
                vid = self.fila.get(timeout=2)
            except queue.Empty:
                with self.trava:
                    if not self.pendentes:
                        return
                continue
            try:
                if self._precisa_api(vid):
                    self._um_api(vid)
                elif self.usar_nav:
                    self._um_navegador(vid)
                elif self.usar_api:
                    self._um_api(vid)
                else:
                    self._um(vid)
            except Exception as e:
                print(f"  ! {vid}: {type(e).__name__}: {e}", flush=True)
                with self.trava:
                    self.falhas[vid] = f"{type(e).__name__}: {e}"[:300]
                    self.pendentes.discard(vid)

    # -- progresso
    def foto(self):
        with self.trava:
            prontos = dict(self.prontos)
            andamento = dict(self.andamento)
            pend = set(self.pendentes)
            falhas = set(self.falhas) - set(prontos)
        # os que falharam continuam no total (não estão feitos), mas fora da previsão
        total_videos = len(prontos) + len(pend) + len(falhas)
        parciais = {v: n for v, n in self.parcial_n.items() if v in pend and v not in andamento}
        coletados = sum(prontos.values()) + sum(andamento.values()) + sum(parciais.values())
        total_coment = (sum(prontos.values()) + sum(self.estimado.get(v, 0) for v in falhas)
                        + sum(max(self.estimado.get(v, 0), andamento.get(v, 0), parciais.get(v, 0)) for v in pend))
        agora = time.time()
        em_sessao = self.coletados_sessao + sum(andamento.values())
        pausa = max(0.0, self.bloqueio_ate - agora)
        if pausa:                                      # parado por bloqueio: a pausa não entra na velocidade
            self.janela.clear()
            vel_total = None
        else:
            self.janela.append((agora, em_sessao, max(1, len(andamento))))
            while len(self.janela) > 2 and self.janela[0][0] < agora - JANELA_SECS:
                self.janela.popleft()
            t0, c0, _ = self.janela[0]
            vel_total = (em_sessao - c0) / (agora - t0) if agora - t0 >= 30 else None
            if vel_total:
                streams = sum(s for _, _, s in self.janela) / len(self.janela)
                self.vel_stream = vel_total / streams
        vel = getattr(self, "vel_stream", None) or args.velocidade
        restos = [max(0, self.estimado.get(v, 0) - parciais.get(v, 0)) for v in pend if v not in andamento]
        rodando = [max(0, self.estimado.get(v, 0) - n) for v, n in andamento.items()]
        falta = pausa + simular_fila(restos, rodando, args.paralelo, vel, args.custo_video)
        return {"hora": datetime.now().strftime("%d/%m %H:%M"), "total_videos": total_videos,
                "total_comentarios": total_coment, "videos_prontos": len(prontos),
                "comentarios_coletados": coletados,
                "pct": 100.0 * coletados / total_coment if total_coment else 100.0,
                "vel": vel_total, "falta_s": falta,
                "termina": (datetime.now() + timedelta(seconds=falta)).strftime("%d/%m %H:%M")
                if falta != float("inf") else "?",
                "baixando": len(andamento), "pausa_s": round(pausa), "falharam": len(falhas)}

    def imprimir(self, cabecalho=False):
        f = self.foto()
        if cabecalho:
            print(f"\n{'hora':11s} {'total vídeos':>12s} {'total coment.':>14s} {'vídeos prontos':>15s} "
                  f"{'coment. coletados':>18s} {'% feito':>8s} {'coment./s':>10s} {'falta':>12s} "
                  f"{'termina':>11s} {'falharam':>9s}", flush=True)
        vel = ("pausa" if f["pausa_s"] else f"{f['vel']:.0f}" if f["vel"] is not None else "medindo")
        print(f"{f['hora']:11s} {f['total_videos']:>12,} {f['total_comentarios']:>14,} {f['videos_prontos']:>15,} "
              f"{f['comentarios_coletados']:>18,} {f['pct']:>7.1f}% {vel:>10s} {duracao(f['falta_s']):>12s} "
              f"{f['termina']:>11s} {f['falharam']:>9,}", flush=True)
        novo = not os.path.isfile(PROGRESSO_CSV)
        with open(PROGRESSO_CSV, "a", newline="", encoding="utf-8") as arq:
            w = csv.DictWriter(arq, fieldnames=list(f))
            if novo:
                w.writeheader()
            w.writerow({**f, "pct": round(f["pct"], 2), "falta_s": round(f["falta_s"])
                        if f["falta_s"] != float("inf") else ""})

    def rodar(self):
        n_trab = args.navegadores if args.fonte == "navegador" else args.paralelo
        threads = [threading.Thread(target=self._trabalhador, daemon=True) for _ in range(n_trab)]
        for t in threads:
            t.start()
        n = 0
        self.imprimir(cabecalho=True)
        try:
            proxima = time.time() + args.intervalo
            while any(t.is_alive() for t in threads):
                time.sleep(1)
                if time.time() >= proxima:
                    n += 1
                    self.imprimir(cabecalho=(n % 20 == 0))
                    proxima = time.time() + args.intervalo
        except KeyboardInterrupt:
            print("\nCtrl+C: parando; os yt-dlp em andamento gravam o que têm (até "
                  f"{ESPERA_CTRL_C_SECS} s)...", flush=True)
            self.parar.set()
            with self.trava:
                procs = list(self.procs.values())
            for p in procs:
                try:
                    os.killpg(p.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
            limite = time.time() + ESPERA_CTRL_C_SECS + 10
            for t in threads:
                t.join(timeout=max(0.1, limite - time.time()))
            for p in procs:
                if p.poll() is None:
                    p.kill()
        self.imprimir()
        if self.unidades[0]:
            print(f"quota da API gasta nesta execução: {self.unidades[0]:,} unidades (de 10.000/dia)")
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self.falhas:
            with open(ERROS_CSV, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["video_id", "erro"])
                w.writerows(sorted(self.falhas.items()))
            print(f"{len(self.falhas)} vídeo(s) falharam: {ERROS_CSV} (rodando de novo, eles são tentados outra vez)")
        if self.grandes_nav:
            print(f"{len(self.grandes_nav)} vídeo(s) acima de --nav-max ficaram sem coletar pelo navegador "
                  f"({sum(self.grandes_nav.values()):,} comentários): rode de novo com --fonte api (ou "
                  f"--nav-max maior) para eles.")
        if self.adiados:
            print(f"{len(self.adiados)} vídeo(s) pela metade, esperando a quota (salvos em {PASTA_PARCIAL}, "
                  f"{sum(self.adiados.values()):,} comentários): rode de novo depois da meia-noite do "
                  f"Pacífico e eles continuam de onde pararam.")
        faltam = len(self.pendentes)
        print("fim." if not faltam else f"parou com {faltam:,} vídeo(s) por fazer; rode de novo para continuar.")


# ---------------------------------------------------------------- principal
def main():
    os.makedirs(PASTA_SAIDA, exist_ok=True)
    vids, tam_csv = videos_do_projeto()
    if args.inicial and args.primeiros:
        raise SystemExit("use --inicial OU --primeiros")
    if args.inicial:
        vids = rede_inicial()
    ordem = ordem_descoberta() if args.primeiros else None
    if ordem:
        vids = ordem
    if not vids:
        raise SystemExit(f"nenhum vídeo {'na rede inicial' if args.inicial else 'nos CSVs'} de "
                         f"{os.path.abspath(args.projeto)}" + (f" (dias {args.dia})" if args.dia else ""))
    no_cache = {}
    for v in vids:
        d = comentarios.carregar(v)
        lista = (d or {}).get("comentarios", [])
        no_cache[v] = len(lista) if any(c.get("autor") for c in lista) else 0
    alvo = vids if args.incluir_sem_comentarios else [v for v in vids if no_cache[v] > 0]
    if args.primeiros:
        alvo = alvo[:args.primeiros]                   # já na ordem em que foram achados
        with open(os.path.join(PASTA_BASE, f"_primeiros_{args.primeiros}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(alvo) + "\n")
        print(f"--primeiros {args.primeiros}: {len(alvo):,} vídeos (do 1º achado ao "
              f"{vids.index(alvo[-1]) + 1:,}º da ordem de descoberta)" if alvo else "nenhum vídeo")
    print(f"{args.projeto}{' (rede inicial)' if args.inicial else ''}: {len(vids):,} vídeos"
          f"{'' if args.inicial else ' nos CSVs'}; {sum(1 for v in vids if no_cache[v] > 0):,} no grafo "
          f"(com comentaristas no cache); alvo: {len(alvo):,}")

    api = contagens_api(alvo)
    estimado = {}
    for v in alvo:
        estimado[v] = api.get(v) if v in api else tam_csv.get(v) or no_cache[v]
        estimado[v] = max(estimado[v], no_cache[v])    # nunca menos do que já vimos
    fonte = f"API {len(api):,}, CSV {sum(1 for v in alvo if v not in api and v in tam_csv):,}, " \
            f"cache {sum(1 for v in alvo if v not in api and v not in tam_csv):,}"
    pulados = [v for v in alvo if args.pular_acima and estimado[v] > args.pular_acima]
    if pulados:
        print(f"pulando {len(pulados):,} vídeo(s) com mais de {args.pular_acima:,} comentários "
              f"({sum(estimado[v] for v in pulados):,} comentários)")
        alvo = [v for v in alvo if v not in set(pulados)]

    prontos = {}
    for v in alvo:
        n = ja_completo(v)
        if n is not None:
            prontos[v] = n
    fila = sorted((v for v in alvo if v not in prontos), key=lambda v: -estimado[v])
    total = sum(prontos.values()) + sum(estimado[v] for v in fila)

    # resumo e previsão inicial
    tams = sorted((estimado[v] for v in alvo), reverse=True)
    print(f"\ntotal estimado: {total:,} comentários em {len(alvo):,} vídeos (contagens: {fonte})")
    if tams:
        for frac in (0.01, 0.05, 0.10):
            k = max(1, int(len(tams) * frac))
            print(f"  os {frac:.0%} maiores ({k:,} vídeos) têm {sum(tams[:k]) / max(1, sum(tams)):.0%} dos comentários "
                  f"(o maior: {tams[0]:,})")
    if prontos:
        print(f"já completos de antes: {len(prontos):,} vídeos ({sum(prontos.values()):,} comentários)")
    s = simular_fila([estimado[v] for v in fila], [], args.paralelo, args.velocidade, args.custo_video)
    print(f"\nprevisão inicial ({args.paralelo} yt-dlp a ~{args.velocidade:g} coment./s cada, maiores primeiro): "
          f"{duracao(s)} (termina ~{(datetime.now() + timedelta(seconds=s)):%d/%m %H:%M}); "
          f"o maior vídeo sozinho leva {duracao(args.custo_video + (estimado[fila[0]] if fila else 0) / args.velocidade)}")
    for p in sorted({2, 4, 6, 8, args.paralelo}):
        print(f"  com --paralelo {p}: {duracao(simular_fila([estimado[v] for v in fila], [], p, args.velocidade, args.custo_video))}")
    gb = total * (230 if args.com_texto else 110) / 1e9 / 6       # ~bytes por comentário em JSON, gzip ~6x
    print(f"  disco: ~{gb:.1f} GB em {os.path.abspath(PASTA_SAIDA)} ({'com' if args.com_texto else 'sem'} texto)")
    if args.so_prever or not fila:
        print("nada a coletar." if not fila else "(--so-prever: nada foi coletado)")
        return

    if args.fonte == "api" and not os.environ.get("YOUTUBE_API_KEY"):
        raise SystemExit("--fonte api precisa da YOUTUBE_API_KEY")
    if args.fonte != "ytdlp":
        print(f"  pela API: ~{sum(estimado[v] for v in fila) // 100 + len(fila):,} unidades de quota "
              f"(+1 por comentário com mais de 5 respostas), de 10.000/dia")
    coleta = ColetaCompleta(fila, estimado, prontos)
    coleta.api = api
    coleta.rodar()


if __name__ == "__main__":
    main()