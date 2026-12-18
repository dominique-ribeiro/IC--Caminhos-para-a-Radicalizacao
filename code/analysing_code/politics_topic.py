# -*- coding: utf-8 -*-
"""
politics_topic.py

Nota de tópico "política" de cada vídeo, a partir dos COMENTÁRIOS (não da
transcrição): zero-shot (NLI) com o mesmo modelo dos outros filtros.

Regra
  1. pega os 10 comentários com mais likes do vídeo, no cache de comentários
     (só comentários de cima, sem as respostas);
  2. junta os textos num texto só;
  3. politics_topic = P("This text is about Politics." | texto).

Saídas (em data_analysed/analyse-dynamic/):
  politics_topic.csv         uma linha por vídeo (nota, título, canal, comentários usados)
  politics_topic_niveis.txt  para cada nível de 5% (0%, 5%, ..., 100%), os vídeos
                             cuja nota fica mais perto daquele nível (os títulos)

Observações
  - O cache tem os ~1500 comentários MAIS NOVOS de cada vídeo: em vídeo grande, os
    10 "mais curtidos" são os mais curtidos entre esses, não os do vídeo inteiro.
  - O modelo lê até 512 tokens: com 10 comentários longos, o fim é cortado.
  - O modelo é treinado em inglês; comentários em outras línguas valem menos.
  - Cache em politics_topic_cache.json: pode interromper e rodar de novo; só
    reavalia um vídeo se os 10 comentários mudarem.

Uso:
  python3 analysing_code/politics_topic.py                 # todos os vídeos do projeto dynamic
  python3 analysing_code/politics_topic.py --dia 1
  python3 analysing_code/politics_topic.py --por-nivel 10  # até 10 títulos por nível
  python3 analysing_code/politics_topic.py --top 20 --rotulo "politics or government"
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import hashlib
import json
import re
import time

import comentarios

MODELO = "MoritzLaurer/deberta-v3-base-zeroshot-v2.0"   # o mesmo de modelos.ZERO_SHOT
TEMPLATE = "This text is about {}."
LOTE = 8

ap = argparse.ArgumentParser()
ap.add_argument("--pasta", default="dynamic", help="a pasta do projeto em data_pure/")
ap.add_argument("--dia", help="só os vídeos deste dia (padrão: todos os dias)")
ap.add_argument("--top", type=int, default=10, help="quantos comentários mais curtidos (padrão 10)")
ap.add_argument("--rotulo", default="Politics", help='o tópico: "This text is about <rótulo>."')
ap.add_argument("--por-nivel", type=int, default=5, help="títulos mostrados por nível de 5%%")
ap.add_argument("--min-comentarios", type=int, default=3,
                help="vídeos com menos comentários (com texto) que isso ficam sem nota")
ap.add_argument("--modelo", default=MODELO)
ap.add_argument("--comentarios", help="outra pasta de cache de comentários (testes)")
ap.add_argument("--saida", help="pasta de saída (padrão: data_analysed/analyse-dynamic)")
args = ap.parse_args()
if args.comentarios:
    comentarios.COMENTARIOS_DIR = args.comentarios

SAIDA = args.saida or os.path.join(caminhos.ANALISE, "analyse-dynamic")
CACHE = os.path.join(SAIDA, "politics_topic_cache.json")


def likes(x) -> float:
    """"1.2K", "3,4 mil", "15", "" -> número."""
    t = str(x or "").strip().lower().replace(" ", "")
    mult = 1
    for suf, m in (("mil", 1e3), ("k", 1e3), ("mi", 1e6), ("m", 1e6), ("b", 1e9)):
        if t.endswith(suf):
            t, mult = t[:-len(suf)], m
            break
    try:
        return float(t.replace(",", ".")) * mult
    except ValueError:
        return 0.0


def videos_e_titulos():
    """Vídeos das caminhadas e recomendações do projeto, com título e canal."""
    dia = re.escape(args.dia) if args.dia else r"[^_]+"
    titulos = {}
    padroes = ("caminhada_*_dynamic_*.csv", "recomendacoes_*_dynamic_*.csv")
    for padrao in padroes:
        for arq in sorted(glob.glob(os.path.join(args.pasta, padrao))):
            if not re.match(rf"(caminhada|recomendacoes)_.+?_{dia}_dynamic_", os.path.basename(arq)):
                continue
            with open(arq, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    v = r.get("video_id")
                    if v and (v not in titulos or (r.get("titulo") and not titulos[v][0])):
                        titulos[v] = [r.get("titulo") or "", r.get("canal") or ""]
    return titulos


def texto_do_video(v):
    """Os --top comentários mais curtidos, juntos. None se poucos."""
    cs = [c for c in comentarios.principais(comentarios.carregar(v)) if (c.get("texto") or "").strip()]
    if len(cs) < args.min_comentarios:
        return None, len(cs)
    cs.sort(key=lambda c: -likes(c.get("likes")))
    escolhidos = cs[:args.top]
    return "\n".join(c["texto"].strip() for c in escolhidos), len(escolhidos)


def main():
    t0 = time.time()
    titulos = videos_e_titulos()
    if not titulos:
        sys.exit(f"nenhum vídeo nos CSVs de {args.pasta}" + (f" do dia {args.dia}" if args.dia else ""))
    os.makedirs(SAIDA, exist_ok=True)
    cache = {}
    if os.path.isfile(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    chave = f"{args.modelo}|{TEMPLATE.format(args.rotulo)}|top{args.top}"
    notas = cache.setdefault(chave, {})

    textos, sem = {}, {"sem cache": 0, "poucos comentários": 0}
    for v in titulos:
        if comentarios.carregar(v) is None:
            sem["sem cache"] += 1
            continue
        txt, n = texto_do_video(v)
        if txt is None:
            sem["poucos comentários"] += 1
            continue
        textos[v] = (txt, n)
    h = lambda s: hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]
    faltam = [v for v, (txt, _) in textos.items() if notas.get(v, {}).get("h") != h(txt)]
    print(f"{len(titulos):,} vídeos nos CSVs; {len(textos):,} com comentários para avaliar "
          f"({sem['sem cache']:,} sem cache, {sem['poucos comentários']:,} com menos de "
          f"{args.min_comentarios}); {len(faltam):,} novos para o modelo")
    print(f'hipótese: "{TEMPLATE.format(args.rotulo)}"  |  modelo: {args.modelo}')

    if faltam:
        from transformers import pipeline
        print("carregando o modelo (na 1ª vez baixa ~740 MB)...")
        clf = pipeline("zero-shot-classification", model=args.modelo)
        for i in range(0, len(faltam), LOTE):
            bloco = faltam[i:i + LOTE]
            saidas = clf([textos[v][0] for v in bloco], candidate_labels=[args.rotulo],
                         hypothesis_template=TEMPLATE, multi_label=True, truncation=True)
            if isinstance(saidas, dict):
                saidas = [saidas]
            for v, s in zip(bloco, saidas):
                notas[v] = {"h": h(textos[v][0]), "p": round(float(s["scores"][0]), 5)}
            if (i // LOTE) % 10 == 9 or i + LOTE >= len(faltam):
                tmp = CACHE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(cache, f)
                os.replace(tmp, CACHE)
                feitos = min(i + LOTE, len(faltam))
                print(f"  {feitos:,}/{len(faltam):,} vídeos  ({time.time() - t0:.0f} s)", flush=True)

    linhas = [{"video_id": v, "politics_topic": notas[v]["p"], "titulo": titulos[v][0],
               "canal": titulos[v][1], "comentarios_usados": textos[v][1]} for v in textos]
    linhas.sort(key=lambda r: -r["politics_topic"])
    arq_csv = os.path.join(SAIDA, "politics_topic.csv")
    with open(arq_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0].keys()) if linhas else ["video_id"])
        w.writeheader()
        w.writerows(linhas)

    # cada vídeo vai para o nível de 5% mais perto da sua nota
    niveis = {n: [] for n in range(0, 101, 5)}
    for r in linhas:
        p = 100 * r["politics_topic"]
        niveis[min(100, int(5 * round(p / 5)))].append((abs(p - 5 * round(p / 5)), r))
    saida = []
    for n, itens in niveis.items():
        itens.sort(key=lambda x: x[0])
        saida.append(f"{n:3d}%  ({len(itens):,} vídeo(s))")
        for _, r in itens[:args.por_nivel]:
            saida.append(f"        {100 * r['politics_topic']:5.1f}%  {r['titulo'] or r['video_id']}"
                         + (f"  [{r['canal']}]" if r["canal"] else ""))
    texto = "\n".join(saida)
    arq_txt = os.path.join(SAIDA, "politics_topic_niveis.txt")
    with open(arq_txt, "w", encoding="utf-8") as f:
        f.write(texto + "\n")
    print("\n" + texto)
    if linhas:
        ps = sorted(r["politics_topic"] for r in linhas)
        acima = sum(p >= 0.5 for p in ps)
        print(f"\nmediana {ps[len(ps) // 2]:.1%}; {acima:,} de {len(ps):,} vídeos ({acima / len(ps):.0%}) "
              f"com nota >= 50%")
    print(f"saída: {arq_csv}\n       {arq_txt}")


if __name__ == "__main__":
    main()