import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import glob, json, os
from moralbert_score import collect_titles, FUNDAMENTOS

def media(vals, pesos):
    return sum(v * w for v, w in zip(vals, pesos)) / sum(pesos)

titulos = collect_titles()
linhas = []
for f in glob.glob("moralbert_cache/*.json"):
    vid = os.path.basename(f)[:-5]
    c = json.load(open(f))
    probs = c["probs"]
    if not probs:
        continue
    pesos = [len(t.split()) for t in c["chunks"]]       # palavras por trecho
    n = len(pesos)
    # por trecho: fundamento = max(virtude, vício), com o que já foi calculado
    por_trecho = {}
    for fund, (vir, vic) in FUNDAMENTOS.items():
        prontos = [probs[v] for v in (vir, vic) if v in probs]
        if prontos:
            por_trecho[fund] = [max(p[i] for p in prontos) for i in range(n)]
    notas = {fund: media(ps, pesos) for fund, ps in por_trecho.items()}
    geral = media([max(ps[i] for ps in por_trecho.values()) for i in range(n)], pesos)
    linhas.append((geral, vid, sum(pesos), notas))

linhas.sort(reverse=True)
calculados = sorted({v for f in glob.glob("moralbert_cache/*.json") for v in json.load(open(f))["probs"]})
print(f"{len(linhas)} vídeos; valores já calculados: {', '.join(calculados)}")
print("nota = média das probabilidades dos trechos, ponderada pelo nº de palavras\n")
print("        moral  " + "  ".join(f"{f[:5]:>5s}" for f in FUNDAMENTOS) + "  palavras  título")
for k, (geral, vid, palavras, notas) in enumerate(linhas, 1):
    cols = "  ".join(f"{notas[f]:5.2f}" if f in notas else "    -" for f in FUNDAMENTOS)
    print(f"{k:3d}.   {geral:5.2f}  {cols}  {palavras:8d}  {titulos.get(vid, vid)[:55]}")