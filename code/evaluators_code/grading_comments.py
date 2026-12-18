# -*- coding: utf-8 -*-
"""
grading_comments.py: notas de TODOS os comentários dos vídeos das caminhadas do
projeto clusters (só a pasta de agora, sem os backups), em todas as categorias,
do mais para o menos odioso, num CSV:
    clusters/notas_comentarios.csv
    hate_rate, comment, video_title, numb_likes_in_comment, numb_replies_to_comment,
    moral_* (5), emotions_* (7), hate_* (6), offensive_* (7), personal_* (4)

Vídeos (como no temp.py do ódio): os da rede inicial de cada dia, todos os
candidatos que alguma caminhada considerou e todos os assistidos. Comentários: os
do cache (comentarios/), com as respostas; só os POR_VIDEO (100) primeiros de cada
vídeo, na ordem do arquivo (a coleta vai dos mais novos para os mais velhos, então
são, mais ou menos, os 100 mais recentes; respostas contam como comentários).
numb_replies_to_comment conta as respostas no cache inteiro, não só nos 100.
  hate_rate   probabilidade de "hate" do modelo de ódio (modelos.ODIO, Dynabench)
  moral       MFormer: care, fairness, loyalty, authority, sanctity (classe "presente")
  emotions    anger, disgust, fear, joy, neutral, sadness, surprise (somam 1)
  hate        Cardiff multiclasse: sexism, racism, disability, sexual_orientation,
              religion, origin
  offensive   Detoxify: toxicity, severe_toxicity, obscene, identity_attack, insult,
              threat, sexual_explicit (cada um de 0 a 1)
  personal    fração das palavras que são I / you / we / they
Os mesmos modelos de caracteristicas.py (grading.py), mas o comentário inteiro de
uma vez (sem dividir em frases: comentários são curtos), cortado em MAX_TOKENS.
Modelos em inglês: comentários em outras línguas saem com notas pouco confiáveis.

Rápido o quanto dá na CPU: muitos comentários por chamada de cada modelo, ordenados
pelo tamanho (menos enchimento), cortados em MAX_TOKENS tokens e com todos os
núcleos. Ordem: o 1º comentário de cada vídeo, depois o 2º de cada vídeo...; as
notas são guardadas a cada lote em clusters/notas_comentarios.jsonl: parando no
meio (Ctrl+C ou o terminal fechado), o CSV sai com o que já foi avaliado e rodar de
novo continua.

Uso (de qualquer pasta):
    python3 grading_comments.py
    python3 grading_comments.py --teste 2000     # só os 2000 primeiros (para ver a velocidade)
    python3 grading_comments.py --lote 128       # comentários por lote (padrão 256)
    python3 grading_comments.py --max-tokens 256 # cortar mais longe (mais lento)
    python3 grading_comments.py --por-video 0    # todos os comentários de cada vídeo
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import csv
import glob
import json
import os
import re
import signal
import sys
import time
from collections import Counter
from typing import Dict, List

import caracteristicas
import comentarios
import modelos

PASTA = "clusters"
SAIDA = os.path.join(PASTA, "notas_comentarios.csv")
NOTAS = os.path.join(PASTA, "notas_comentarios.jsonl")
LOTE = 256
MAX_TOKENS = 128
POR_VIDEO = 100                                # só os primeiros comentários de cada vídeo (0 = todos)
SUBLOTE = 32                                   # textos por passada de cada modelo
TEMAS = ["moral", "emotions", "hate", "offensive", "personal"]


def _arg(nome, padrao, tipo=int):
    return tipo(sys.argv[sys.argv.index(nome) + 1]) if nome in sys.argv else padrao


# ---------------------------------------------------------------- os vídeos e os comentários
def curtidas(txt):
    """'1234', '1.2K', '3,4 mil', '2M' -> int; vazio/desconhecido -> None."""
    t = str(txt or "").strip().lower().replace(" ", "")
    if not t:
        return None
    if t.isdigit():
        return int(t)
    m = re.fullmatch(r"([\d.,]+)(k|mil|m|mi)?", t)
    if not m:
        return None
    num = float(m.group(1).replace(",", "."))
    return int(round(num * {"k": 1e3, "mil": 1e3, "m": 1e6, "mi": 1e6}.get(m.group(2) or "", 1)))


def comentarios_das_caminhadas():
    """[(chave, texto, título, curtidas, respostas)] intercalados: o 1º de cada vídeo, o 2º..."""
    with open(os.path.join(PASTA, "estado.json"), encoding="utf-8") as f:
        est = json.load(f)
    videos, titulo = [], {}
    for dia in est.get("dias", {}).values():
        videos += (dia.get("base") or {}).get("videos", [])
        titulo.update((dia.get("base") or {}).get("titulos") or {})
    for arq in sorted(glob.glob(os.path.join(PASTA, "*.csv"))):
        nome = os.path.basename(arq)
        if nome == os.path.basename(SAIDA) or nome.startswith(("odio_comentarios", "notas_")):
            continue
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v = r.get("video_id")
                if not v:
                    continue
                if r.get("titulo"):
                    titulo.setdefault(v, r["titulo"])
                if nome.startswith("caminhada_") or (nome.startswith("recomendacoes_")
                                                     and (r.get("considerado") or "").lower() == "true"):
                    videos.append(v)
    por_video = []
    for v in dict.fromkeys(videos):
        cs = (comentarios.carregar(v) or {}).get("comentarios", [])
        respostas = Counter(c.get("resposta_de") for c in cs if c.get("resposta_de"))
        dele = [(f"{v}|{c.get('id')}", c["texto"], titulo.get(v, v), curtidas(c.get("likes")),
                 respostas.get(c.get("id"), 0)) for c in cs if c.get("texto")]
        if POR_VIDEO:
            dele = dele[:POR_VIDEO]                # os primeiros do arquivo (as respostas contam no total)
        if dele:
            por_video.append(dele)
    linhas = [vs[i] for i in range(max((len(vs) for vs in por_video), default=0))
              for vs in por_video if i < len(vs)]
    return len(por_video), linhas


# ---------------------------------------------------------------- os modelos, em lote
def _lote(repo: str, textos: List[str], sigmoide: bool = False) -> List[Dict[str, float]]:
    """
    Probabilidades de cada classe de `repo` para muitos textos: ordenados pelo tamanho
    (cada passada com textos parecidos, quase sem enchimento), SUBLOTE por passada,
    cortados em MAX_TOKENS. Devolve na ordem original.
    """
    import torch
    (tok, m), trava = modelos._obter(repo, lambda: modelos._classificador(repo))
    nomes = modelos._rotulos(repo, m)
    ordem = sorted(range(len(textos)), key=lambda i: len(textos[i]))
    saida: List[Dict[str, float]] = [None] * len(textos)
    with trava, modelos._INFERENCIA, torch.inference_mode():
        for i in range(0, len(ordem), SUBLOTE):
            idx = ordem[i:i + SUBLOTE]
            enc = tok([textos[j] for j in idx], truncation=True, max_length=MAX_TOKENS,
                      padding=True, return_tensors="pt")
            logits = m(**enc).logits
            probs = torch.sigmoid(logits) if sigmoide else torch.softmax(logits, dim=-1)
            for j, linha in zip(idx, probs.tolist()):
                saida[j] = dict(zip(nomes, linha))
    return saida


def notas_lote(textos: List[str]) -> List[Dict]:
    """Para cada texto: {"hate_rate": x, "moral": [5], "emotions": [7], "hate": [6], "offensive": [7], "personal": [4]}."""
    nomes = caracteristicas.NOMES
    out = [{} for _ in textos]
    for p, o in zip(_lote(modelos.ODIO, textos), out):
        o["hate_rate"] = p.get("hate", p.get("label_1", 0.0))
    morais = []
    for f in nomes["moral"]:                               # um modelo por fundamento
        morais.append([(list(p.values())[1] if len(p) > 1 else list(p.values())[0])
                       for p in _lote(modelos.MFORMER.format(f), textos)])
    for k, o in enumerate(out):
        o["moral"] = [col[k] for col in morais]
    for p, o in zip(_lote(modelos.EMOCAO, textos), out):
        o["emotions"] = [p.get(n, 0.0) for n in nomes["emotions"]]
    for p, o in zip(_lote(modelos.PRECONCEITO, textos), out):
        o["hate"] = [p.get(n, 0.0) for n in nomes["hate"]]
    for p, o in zip(_lote(modelos.TOXICO, textos, sigmoide=True), out):
        o["offensive"] = [p.get(n, 0.0) for n in nomes["offensive"]]
    for t, o in zip(textos, out):
        o["personal"] = caracteristicas.pronomes([t])
    return [{k: (round(v, 5) if isinstance(v, float) else [round(x, 5) for x in v]) for k, v in o.items()}
            for o in out]


# ---------------------------------------------------------------- tudo
class Parar(Exception):
    pass


def _parar(sinal, quadro):
    raise Parar()


def main():
    global LOTE, MAX_TOKENS, POR_VIDEO
    LOTE, MAX_TOKENS = _arg("--lote", LOTE), _arg("--max-tokens", MAX_TOKENS)
    POR_VIDEO = _arg("--por-video", POR_VIDEO)
    limite = _arg("--teste", None)
    try:                                       # sozinho na máquina: todos os núcleos
        import torch
        torch.set_num_threads(os.cpu_count() or modelos.N_THREADS)
    except Exception:
        pass
    n_videos, linhas = comentarios_das_caminhadas()
    if limite:
        linhas = linhas[:limite]
    print(f"{n_videos} vídeos, {len(linhas):,} comentários "
          f"({f'os {POR_VIDEO} primeiros de cada vídeo' if POR_VIDEO else 'todos'})")
    notas: Dict[str, Dict] = {}
    if os.path.isfile(NOTAS):
        with open(NOTAS, encoding="utf-8") as f:
            for l in f:
                try:
                    k, n = json.loads(l)
                    notas[k] = n
                except ValueError:
                    pass
    faltam = [(k, t) for k, t, *_ in linhas if k not in notas]
    if faltam:
        print(f"{len(notas):,} já avaliados; avaliando {len(faltam):,} (9 modelos por comentário; "
              f"Ctrl+C para parar: o que já foi avaliado fica guardado)", flush=True)
        modelos.preparar(["odio", "emocao", "preconceito", "toxico"]
                         + [f"mformer-{f}" for f in caracteristicas.NOMES["moral"]])
    for sinal in (signal.SIGTERM, getattr(signal, "SIGHUP", None)):
        if sinal is not None:
            signal.signal(sinal, _parar)
    t0, parou = time.time(), False
    try:
        with open(NOTAS, "a", encoding="utf-8") as f:
            for i in range(0, len(faltam), LOTE):
                lote = faltam[i:i + LOTE]
                for (k, _), n in zip(lote, notas_lote([t for _, t in lote])):
                    notas[k] = n
                    f.write(json.dumps([k, n]) + "\n")
                f.flush()
                os.fsync(f.fileno())
                feitos = i + len(lote)
                ritmo = feitos / max(1e-9, time.time() - t0)
                print(f"  {feitos:,}/{len(faltam):,} ({ritmo:.1f}/s; faltam ~"
                      f"{(len(faltam) - feitos) / ritmo / 3600:.1f} h)", flush=True)
    except (KeyboardInterrupt, Parar):
        parou = True
        print(f"\nParado: {len(notas):,} comentários avaliados e guardados. Gravando o CSV...", flush=True)
    except BaseException:
        print(f"\nERRO: parou no meio; {len(notas):,} comentários avaliados e guardados. Gravando o CSV...",
              flush=True)
        escrever_csv(linhas, notas, True)
        raise                                    # o erro aparece depois do CSV gravado
    escrever_csv(linhas, notas, parou)


def escrever_csv(linhas, notas, parou: bool) -> None:
    """O CSV com os comentários já avaliados, do mais para o menos odioso."""
    total = len(linhas)
    linhas = sorted((x for x in linhas if x[0] in notas), key=lambda x: -notas[x[0]]["hate_rate"])
    colunas = [f"{t}_{n}" for t in TEMAS for n in caracteristicas.NOMES[t]]
    with open(SAIDA, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["hate_rate", "comment", "video_title", "numb_likes_in_comment", "numb_replies_to_comment"]
                   + colunas)
        for k, texto, tit, lk, resp in linhas:
            n = notas[k]
            w.writerow([n["hate_rate"], texto, tit, "" if lk is None else lk, resp]
                       + [x for t in TEMAS for x in n[t]])
    print(f"{'Parcial' if len(linhas) < total else 'Pronto'}: {SAIDA} ({len(linhas):,} de {total:,} "
          f"comentários avaliados)" + ("; rode de novo para continuar." if parou else ""))


if __name__ == "__main__":
    main()
