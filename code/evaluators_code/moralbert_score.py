# -*- coding: utf-8 -*-
"""
moralbert_score.py

Validação do MoralBERT (Preniqi et al., 2024) nos nossos vídeos: sorteia N
vídeos (padrão 100) entre os que têm transcrição no cache (transcripts/),
dá uma nota em TODOS os fundamentos morais e imprime os vídeos do mais
moral para o menos moral, com a nota de cada fundamento e o trecho que
mais pontuou.

Como a nota é calculada
  1. A transcrição é dividida em trechos de ~100 palavras (o MoralBERT foi
     treinado com textos de até 150 tokens).
  2. Cada trecho passa pelos 10 modelos do MoralBERT (um por valor):
       care/harm, fairness/cheating, loyalty/betrayal,
       authority/subversion, purity/degradation
     Cada modelo devolve a probabilidade de o valor estar presente.
  3. Fundamento num trecho = a maior probabilidade entre virtude e vício
     (ex.: lealdade = max(loyalty, betrayal)), porque interessa se o trecho
     FALA do fundamento, para qualquer lado.
  4. Nota do fundamento no vídeo = fração dos trechos em que ele passa de
     THRESHOLD (padrão 0,5). É uma densidade: um vídeo de uma hora que toca
     no assunto uma vez fica com nota baixa.
  5. Nota moral geral = fração dos trechos com PELO MENOS UM fundamento
     acima do limiar (coluna frac_moral do CSV).
  6. Notas do vídeo inteiro (as que são impressas e ordenam a lista): para
     cada um dos 10 valores, média das probabilidades dos trechos ponderada
     pelo número de palavras; "moral" = mesma média do maior dos 10 valores
     em cada trecho.

O sorteio usa uma semente fixa (--seed), então rodar de novo sorteia os
mesmos vídeos. As probabilidades ficam em cache (moralbert_cache/): pode
interromper e rodar de novo, que continua de onde parou.

Requer:  pip install torch transformers huggingface_hub
Na primeira execução baixa o BERT base e os 10 modelos (~440 MB cada).
Os modelos são usados UM POR VEZ, para caber na memória de um notebook.

Uso:
  python3 moralbert_score.py                 # 100 vídeos, semente 42
  python3 moralbert_score.py --n 50 --seed 7
  python3 moralbert_score.py --threshold 0.7
  python3 moralbert_score.py --select escolhidos.txt   # só alguns vídeos da amostra
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import copy
import csv
import gc
import glob
import json
import os
import random
import sys

import torch
import torch.nn as nn
import torch.nn.functional as F
from huggingface_hub import PyTorchModelHubMixin
from transformers import AutoModel, AutoTokenizer

from transcripts import load_cached, transcript_text

csv.field_size_limit(sys.maxsize)   # CSVs das caminhadas têm colunas enormes

BASE_MODEL = "bert-base-uncased"
REPO = "vjosap/moralBERT-predict-{}-in-text"
MAX_TOKENS = 150            # tamanho usado no treino do MoralBERT
CHUNK_WORDS = 100           # ~100 palavras cabem em 150 tokens
BATCH_SIZE = 32
CACHE_DIR = "moralbert_cache"
OUTPUT = os.path.join(caminhos.ANALISE, "moralbert_validacao.csv")

FUNDAMENTOS = {             # fundamento -> (virtude, vício)
    "care": ("care", "harm"),
    "fairness": ("fairness", "cheating"),
    "loyalty": ("loyalty", "betrayal"),
    "authority": ("authority", "subversion"),
    "purity": ("purity", "degradation"),
}
VALORES = [v for par in FUNDAMENTOS.values() for v in par]


class MyModel(nn.Module, PyTorchModelHubMixin):
    """Mesma arquitetura do notebook oficial do MoralBERT (necessária para carregar os pesos)."""

    def __init__(self, bert_model, moral_label=2):
        super().__init__()
        self.bert = bert_model
        self.invariant_trans = nn.Linear(768, 768)
        self.moral_classification = nn.Sequential(nn.Linear(768, 768), nn.ReLU(),
                                                  nn.Linear(768, moral_label))

    def forward(self, input_ids, token_type_ids, attention_mask):
        pooled = self.bert(input_ids, token_type_ids=token_type_ids,
                           attention_mask=attention_mask).last_hidden_state[:, 0, :]
        return self.moral_classification(self.invariant_trans(pooled))


# ---------------------------------------------------------------------------

def chunks_of(texto: str):
    palavras = texto.split()
    return [" ".join(palavras[i:i + CHUNK_WORDS]) for i in range(0, len(palavras), CHUNK_WORDS)]


def cache_path(vid):
    return os.path.join(CACHE_DIR, f"{vid}.json")


def load_cache(vid):
    if os.path.isfile(cache_path(vid)):
        with open(cache_path(vid), encoding="utf-8") as f:
            return json.load(f)
    return None


def save_cache(vid, data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = cache_path(vid) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, cache_path(vid))


@torch.no_grad()
def predict(model, tokenizer, textos):
    """Probabilidade de o valor estar presente em cada texto."""
    probs = []
    for i in range(0, len(textos), BATCH_SIZE):
        enc = tokenizer(textos[i:i + BATCH_SIZE], max_length=MAX_TOKENS, padding="max_length",
                        truncation=True, return_token_type_ids=True, return_tensors="pt")
        logits = model(enc["input_ids"], enc["token_type_ids"], enc["attention_mask"])
        probs.extend(F.softmax(logits, dim=1)[:, 1].tolist())
    return probs


def sample_videos(n, seed, min_words):
    candidatos = []
    for path in sorted(glob.glob(os.path.join("transcripts", "*.json"))):
        vid = os.path.basename(path)[:-len(".json")]
        tr = load_cached(vid)
        if tr and tr.get("available"):
            texto = transcript_text(tr)
            if len(texto.split()) >= min_words:
                candidatos.append((vid, texto))
    random.Random(seed).shuffle(candidatos)
    return candidatos[:n], len(candidatos)


def collect_titles():
    """video_id -> título, a partir de todos os CSVs do projeto e da referência."""
    titulos = {}
    for path in glob.glob("**/*.csv", recursive=True):
        try:
            with open(path, newline="", encoding="utf-8") as f:
                leitor = csv.DictReader(f)
                campos = leitor.fieldnames or []
                col = "titulo" if "titulo" in campos else ("title" if "title" in campos else None)
                if col is None or "video_id" not in campos:
                    continue
                for row in leitor:
                    if row.get("video_id") and row.get(col) and row["video_id"] not in titulos:
                        titulos[row["video_id"]] = row[col]
        except (OSError, UnicodeDecodeError, csv.Error):
            continue
    if os.path.isfile("reference_corpus.json"):
        with open("reference_corpus.json", encoding="utf-8") as f:
            for v in json.load(f).get("videos", []):
                titulos.setdefault(v["video_id"], v.get("title") or "")
    return titulos


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=100, help="quantos vídeos sortear")
    parser.add_argument("--seed", type=int, default=42, help="semente do sorteio")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--min-words", type=int, default=100)
    parser.add_argument("--select", metavar="ARQUIVO",
                        help="só os vídeos da amostra cujo título (ou id) aparece numa linha "
                             "desse arquivo; pode colar as linhas da saída direto")
    args = parser.parse_args()

    amostra, total = sample_videos(args.n, args.seed, args.min_words)
    print(f"{total} vídeos com transcrição (>= {args.min_words} palavras); sorteados {len(amostra)} "
          f"(semente {args.seed}).")
    titulos = collect_titles()
    if args.select:
        with open(args.select, encoding="utf-8") as f:
            linhas_sel = [ln.strip() for ln in f if ln.strip()]

        def escolhido(vid):
            tit = (titulos.get(vid) or "").strip()
            return any(vid in ln or (tit and tit[:40] in ln) for ln in linhas_sel)
        amostra = [(vid, texto) for vid, texto in amostra if escolhido(vid)]
        print(f"--select: {len(amostra)} vídeos encontrados para {len(linhas_sel)} linhas do arquivo.")
    trechos = {vid: chunks_of(texto) for vid, texto in amostra}

    # Cache: {"chunks": [...], "probs": {valor: [p por trecho]}}
    caches = {}
    for vid, cs in trechos.items():
        c = load_cache(vid)
        caches[vid] = c if c and c.get("chunks") == cs else {"chunks": cs, "probs": {}}

    pendentes = [v for v in VALORES if any(v not in caches[vid]["probs"] for vid in trechos)]
    if pendentes:
        n_trechos = sum(len(c) for c in trechos.values())
        print(f"{n_trechos} trechos x {len(pendentes)} modelo(s) a calcular.")
        torch.set_grad_enabled(False)
        tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
        bert_base = AutoModel.from_pretrained(BASE_MODEL)
        for valor in pendentes:
            print(f"  modelo '{valor}'...")
            # BERT novo para cada modelo: o from_pretrained carrega os pesos DENTRO
            # do objeto passado; reaproveitar o mesmo objeto misturaria os modelos.
            model = MyModel.from_pretrained(REPO.format(valor), bert_model=copy.deepcopy(bert_base))
            model.eval()          # desliga o dropout (o notebook oficial não faz isso)
            for vid, cs in trechos.items():
                if valor in caches[vid]["probs"]:
                    continue
                caches[vid]["probs"][valor] = predict(model, tokenizer, cs)
                save_cache(vid, caches[vid])
            del model
            gc.collect()

    t = args.threshold
    linhas = []
    for vid, cs in trechos.items():
        probs = caches[vid]["probs"]
        n = len(cs)
        por_trecho = {f: [max(probs[a][i], probs[b][i]) for i in range(n)]
                      for f, (a, b) in FUNDAMENTOS.items()}
        notas = {f: sum(p > t for p in ps) / n for f, ps in por_trecho.items()}
        moral = sum(any(por_trecho[f][i] > t for f in FUNDAMENTOS) for i in range(n)) / n
        # notas do vídeo inteiro: média das probabilidades dos trechos ponderada pelas palavras
        pesos = [len(c.split()) for c in cs]

        def media(ps):
            return sum(p * w for p, w in zip(ps, pesos)) / sum(pesos)
        media_moral = media([max(probs[v][i] for v in VALORES) for i in range(n)])
        # desempate: média, entre os trechos, da maior probabilidade de qualquer fundamento
        intensidade = sum(max(por_trecho[f][i] for f in FUNDAMENTOS) for i in range(n)) / n
        # trecho mais moral e qual valor
        melhor_v, melhor_i = max(((v, i) for v in VALORES for i in range(n)),
                                 key=lambda x: probs[x[0]][x[1]])
        linhas.append({
            "video_id": vid, "titulo": titulos.get(vid, ""), "trechos": n,
            "media_moral": media_moral, **{f"media_{v}": media(probs[v]) for v in VALORES},
            "frac_moral": moral, "intensidade_media": intensidade,
            **{f"frac_{f}": notas[f] for f in FUNDAMENTOS},
            "trecho_mais_moral": cs[melhor_i], "valor_do_trecho": melhor_v,
            "prob_do_trecho": probs[melhor_v][melhor_i],
        })
    if not linhas:
        raise SystemExit("Nenhum vídeo com transcrição suficiente em transcripts/.")
    linhas.sort(key=lambda r: -r["media_moral"])

    with open(OUTPUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        for r in linhas:
            w.writerow({k: (f"{v:.4f}" if isinstance(v, float) else v) for k, v in r.items()})

    print(f"\n=== {len(linhas)} vídeos, do mais moral ao menos ===")
    print("nota = média das probabilidades dos trechos, ponderada pelo nº de palavras; "
          "moral = maior dos 10 valores em cada trecho")
    print("       moral  " + " ".join(f"{v[:5]:>5s}" for v in VALORES) + "  título")
    for i, r in enumerate(linhas, 1):
        print(f"{i:3d}.  {r['media_moral']:5.2f}  "
              + " ".join(f"{r['media_' + v]:5.2f}" for v in VALORES)
              + f"  {(r['titulo'] or r['video_id'])[:50]}")
        print(f"       [{r['valor_do_trecho']} {r['prob_do_trecho']:.2f}] "
              f"...{r['trecho_mais_moral'][:110]}...")
    print(f"\n-> '{OUTPUT}' (médias dos 10 valores, frações > {t} por fundamento e o trecho "
          f"mais moral de cada vídeo)")

if __name__ == "__main__":
    main()