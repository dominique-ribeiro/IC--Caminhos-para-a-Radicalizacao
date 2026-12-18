# -*- coding: utf-8 -*-
"""
politics_nli.py

Filtro de tópico por NLI zero-shot: estima a chance de cada vídeo ser de
POLÍTICA, sem treinar nada.

Como funciona
  Um modelo de NLI (inferência textual) recebe um texto e uma hipótese, e diz
  a probabilidade de a hipótese ser verdadeira dado o texto. Usamos:
      texto    = um trecho de ~100 palavras da transcrição
      hipótese = "This text is about politics, government, elections or social issues."
  Para cada vídeo:
    - pega até --max-chunks trechos espalhados ao longo da transcrição
      (todos, se o vídeo for curto);
    - prob_politica = média das probabilidades dos trechos, ponderada pelo
      número de palavras;
    - frac_politica = fração dos trechos com probabilidade > 0,5.

Sorteio: mesma função e mesma semente do moralbert_score.py, então com os
padrões são os MESMOS 100 vídeos da validação do MoralBERT (dá para cruzar).
Cache em nli_cache/ (pode interromper e rodar de novo).

Requer: pip install torch transformers   (o modelo base tem ~740 MB)

Uso:
  python3 politics_nli.py
  python3 politics_nli.py --label "politics or government"     # definição estrita
  python3 politics_nli.py --model MoritzLaurer/deberta-v3-large-zeroshot-v2.0   # maior, mais lento
  python3 politics_nli.py --max-chunks 0                        # usa todos os trechos
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import json
import os

from transformers import pipeline

from moralbert_score import chunks_of, collect_titles, sample_videos

MODEL = "MoritzLaurer/deberta-v3-base-zeroshot-v2.0"
LABEL = "politics, government, elections, news, religion,  social issues"
TEMPLATE = "This text is about {}."
CACHE_DIR = "nli_cache"
OUTPUT = os.path.join(caminhos.ANALISE, "politica_nli.csv")
BATCH_SIZE = 16


def spread(chunks, k):
    """Até k trechos espalhados uniformemente (todos se k <= 0 ou o vídeo for curto)."""
    if k <= 0 or len(chunks) <= k:
        return chunks
    return [chunks[round(i * (len(chunks) - 1) / (k - 1))] for i in range(k)] if k > 1 else chunks[:1]


def cache_file(vid):
    return os.path.join(CACHE_DIR, f"{vid}.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-words", type=int, default=100)
    parser.add_argument("--max-chunks", type=int, default=10,
                        help="trechos por vídeo (0 = todos)")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--label", default=LABEL, help="o que conta como política")
    args = parser.parse_args()

    amostra, total = sample_videos(args.n, args.seed, args.min_words)
    print(f"{total} vídeos com transcrição; sorteados {len(amostra)} (semente {args.seed}).")
    print(f"Hipótese: \"{TEMPLATE.format(args.label)}\"  |  modelo: {args.model}")

    chave = f"{args.model}|{args.label}"          # cache separado por modelo/definição
    clf = None
    os.makedirs(CACHE_DIR, exist_ok=True)
    resultados = {}
    for k, (vid, texto) in enumerate(amostra, 1):
        trechos = spread(chunks_of(texto), args.max_chunks)
        cache = {}
        if os.path.isfile(cache_file(vid)):
            with open(cache_file(vid), encoding="utf-8") as f:
                cache = json.load(f)
        item = cache.get(chave)
        if not item or item["chunks"] != trechos:
            if clf is None:
                print("Carregando o modelo (na 1ª vez baixa ~740 MB)...")
                clf = pipeline("zero-shot-classification", model=args.model)
            saidas = clf(trechos, candidate_labels=[args.label], hypothesis_template=TEMPLATE,
                         multi_label=True, batch_size=BATCH_SIZE)
            if isinstance(saidas, dict):
                saidas = [saidas]
            item = {"chunks": trechos, "probs": [s["scores"][0] for s in saidas]}
            cache[chave] = item
            tmp = cache_file(vid) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cache, f)
            os.replace(tmp, cache_file(vid))
            print(f"  {k}/{len(amostra)}", end="\r", flush=True)
        resultados[vid] = item

    titulos = collect_titles()
    linhas = []
    for vid, item in resultados.items():
        pesos = [len(t.split()) for t in item["chunks"]]
        probs = item["probs"]
        i = max(range(len(probs)), key=lambda j: probs[j])
        linhas.append({
            "video_id": vid, "titulo": titulos.get(vid, ""),
            "prob_politica": sum(p * w for p, w in zip(probs, pesos)) / sum(pesos),
            "frac_politica": sum(p > 0.5 for p in probs) / len(probs),
            "trechos": len(probs), "trecho_mais_politico": item["chunks"][i],
        })
    linhas.sort(key=lambda r: -r["prob_politica"])

    with open(OUTPUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        for r in linhas:
            w.writerow({k: (f"{v:.4f}" if isinstance(v, float) else v) for k, v in r.items()})

    print(f"\n=== {len(linhas)} vídeos, do mais ao menos político ===")
    print("        prob   frac  título")
    for k, r in enumerate(linhas, 1):
        print(f"{k:3d}.   {r['prob_politica']:.2f}   {r['frac_politica']:.2f}  "
              f"{(r['titulo'] or r['video_id'])[:75]}")
    n_pol = sum(r["prob_politica"] > 0.5 for r in linhas)
    print(f"\n{n_pol} de {len(linhas)} com prob > 0.5  ->  '{OUTPUT}'")


if __name__ == "__main__":
    main()