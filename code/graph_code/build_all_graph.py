# -*- coding: utf-8 -*-
"""
build_all_graph.py

Junta TODAS as caminhadas coletadas até hoje (geométricas, morais e as
antigas de antes do motor run_walk), terminadas ou interrompidas, num grafo
para abrir no Gephi.

Fontes (procuradas na pasta do projeto e em TODAS as subpastas):
  - <estratégia>_<conta>_path_<sessão>.csv        caminho de cada caminhada
  - <estratégia>_<conta>_recommended_<sessão>.csv  candidatos de cada round
  - video_metadata_path_*.csv / video_metadata_recommended_*.csv  (antigas)
  - checkpoints/*.json com "in_progress": true      caminhadas interrompidas
Uma mesma caminhada (estratégia + conta + sessão) só entra uma vez.

Gera dois arquivos:
  todas_caminhadas_caminhos.graphml   só os vídeos assistidos e as arestas
                                      "A foi seguido de B" (o desenho mais limpo)
  todas_caminhadas_completo.graphml   + os candidatos que apareceram e não
                                      foram escolhidos, com arestas
                                      "A recomendou B" (bem mais denso)

Atributos dos vértices (para colorir/filtrar no Gephi):
  label, title, channel, url, visits (vezes assistido), walks (em quantas
  caminhadas), recommended (vezes que apareceu como candidato),
  strategies ("geometric", "moral", "antiga", combinadas com ;),
  in_geometric / in_moral / in_antiga (0/1), seed (0/1)
Atributos das arestas:
  kind ("path" ou "recommended"), weight (quantas vezes aquele passo foi dado,
  ou, nas "recommended", quantas vezes B apareceu como candidato em A),
  times_recommended, strategies

Títulos e canais vêm dos CSVs; os vídeos que só aparecem em checkpoints
são buscados na API em lotes (1 unidade de cota a cada 50 vídeos). Para não
usar a API: python3 build_all_graph.py --no-api

Uso:  python3 build_all_graph.py
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import defaultdict

import networkx as nx

csv.field_size_limit(sys.maxsize)

OUT_PATHS = "todas_caminhadas_caminhos.graphml"
OUT_FULL = "todas_caminhadas_completo.graphml"
_VID_RE = re.compile(r"(?:v=|/shorts/)([A-Za-z0-9_-]{11})")


def _vid(x: str) -> str:
    m = _VID_RE.search(x or "")
    return m.group(1) if m else (x or "").strip()


def _strategy(name: str) -> str:
    if name.startswith("geometric"):
        return "geometric"
    if name.startswith("moral"):
        return "moral"
    return "antiga"


def _read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def collect_walks():
    """Lista de caminhadas: {key, strategy, path: [ids], recs: {i: [ids]} ou None}."""
    walks = {}
    meta = {}   # video_id -> (título, canal)

    def _meta(row):
        vid = row.get("video_id")
        if vid and vid not in meta and row.get("titulo"):
            meta[vid] = (row.get("titulo") or "", row.get("canal") or "")

    # 1. Caminhadas terminadas (CSVs)
    for path_csv in sorted(glob.glob("**/*path_*.csv", recursive=True)):
        base = os.path.basename(path_csv)
        m = re.match(r"(.+)_path_(\d+)\.csv$", base)
        if not m:
            continue
        prefixo, sessao = m.group(1), m.group(2)
        key = f"{prefixo}#{sessao}"
        if key in walks:
            continue
        rows = _read_csv(path_csv)
        for r in rows:
            _meta(r)
        caminho = [r["video_id"] for r in rows if r.get("video_id")]

        recs = None
        rec_csv = os.path.join(os.path.dirname(path_csv), f"{prefixo}_recommended_{sessao}.csv")
        if os.path.isfile(rec_csv):
            por_round = defaultdict(list)
            for r in _read_csv(rec_csv):
                _meta(r)
                try:
                    por_round[int(r["round"])].append(r["video_id"])
                except (KeyError, ValueError):
                    pass
            # Os candidatos do round i foram vistos no vídeo caminho[i]. Só dá
            # para ligar com segurança se nenhum vídeo sumiu do CSV do caminho.
            if por_round and len(caminho) == max(por_round) + 2:
                recs = dict(por_round)
        walks[key] = {"key": key, "strategy": _strategy(prefixo), "path": caminho, "recs": recs}

    # 2. Caminhadas interrompidas (checkpoints)
    for ck in sorted(glob.glob("**/checkpoints/*.json", recursive=True)):
        try:
            with open(ck, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if not data.get("in_progress") or len(data.get("path_round", [])) < 2:
            continue
        prefixo = os.path.basename(ck)[:-len(".json")]
        key = f"{prefixo}#{data.get('session_idx')}"
        if key in walks:
            continue
        walks[key] = {
            "key": key, "strategy": _strategy(prefixo),
            "path": [_vid(u) for u in data["path_round"]],
            "recs": {i: [_vid(u) for u in r] for i, r in enumerate(data.get("rec_round", []))},
        }
    return list(walks.values()), meta


def fill_meta_from_api(ids, meta):
    faltando = [v for v in ids if v not in meta]
    if not faltando:
        return
    print(f"Buscando título/canal de {len(faltando)} vídeo(s) na API "
          f"(~{(len(faltando) + 49) // 50} unidade(s) de cota)...")
    from walk import get_videos_metadata_batch
    for vid, m in get_videos_metadata_batch(faltando).items():
        if m:
            meta[vid] = (m[0] or "", m[6] or "")


def build(walks, meta, with_recs: bool) -> nx.DiGraph:
    G = nx.DiGraph()
    visits = defaultdict(int)
    walks_of = defaultdict(set)
    recommended = defaultdict(int)
    strategies_of = defaultdict(set)
    seeds = set()
    edges = defaultdict(lambda: {"weight": 0, "strategies": set()})

    for w in walks:
        p, s = w["path"], w["strategy"]
        if p:
            seeds.add(p[0])
        for v in p:
            visits[v] += 1
            walks_of[v].add(w["key"])
            strategies_of[v].add(s)
        for a, b in zip(p, p[1:]):
            e = edges[(a, b, "path")]
            e["weight"] += 1
            e["strategies"].add(s)
        if with_recs and w["recs"]:
            for i, cands in w["recs"].items():
                if i >= len(p):
                    continue
                for c in cands:
                    recommended[c] += 1
                    strategies_of[c].add(s)
                    if c == p[i]:
                        continue
                    e = edges[(p[i], c, "recommended")]
                    e["weight"] += 1
                    e["strategies"].add(s)

    nos = set(visits) | (set(recommended) if with_recs else set())
    for v in nos:
        titulo, canal = meta.get(v, ("", ""))
        st = strategies_of[v]
        G.add_node(v, label=titulo or v, title=titulo, channel=canal,
                   url=f"https://www.youtube.com/watch?v={v}",
                   visits=visits[v], walks=len(walks_of[v]), recommended=recommended[v],
                   strategies=";".join(sorted(st)),
                   in_geometric=int("geometric" in st), in_moral=int("moral" in st),
                   in_antiga=int("antiga" in st), seed=int(v in seeds))

    # Se a mesma dupla é "path" e também "recommended", fica uma aresta só, do
    # tipo "path"; quantas vezes foi recomendada vai em times_recommended.
    for (a, b, kind), e in sorted(edges.items(), key=lambda x: x[0][2] != "path"):
        if G.has_edge(a, b):
            G[a][b]["times_recommended"] = e["weight"]
            continue
        G.add_edge(a, b, kind=kind, weight=e["weight"],
                   times_recommended=e["weight"] if kind == "recommended" else 0,
                   strategies=";".join(sorted(e["strategies"])))
    return G


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-api", action="store_true", help="não busca títulos faltantes na API")
    args = parser.parse_args()

    walks, meta = collect_walks()
    if not walks:
        raise SystemExit("Nenhuma caminhada encontrada.")
    por_estrategia = defaultdict(int)
    for w in walks:
        por_estrategia[w["strategy"]] += 1
    sem_recs = sum(1 for w in walks if not w["recs"])
    print(f"{len(walks)} caminhadas: " + ", ".join(f"{k}={v}" for k, v in sorted(por_estrategia.items()))
          + (f" ({sem_recs} sem candidatos ligáveis)" if sem_recs else ""))

    todos = {v for w in walks for v in w["path"]} | \
            {c for w in walks if w["recs"] for cs in w["recs"].values() for c in cs}
    if not args.no_api:
        fill_meta_from_api(sorted(todos), meta)

    for with_recs, out in [(False, OUT_PATHS), (True, OUT_FULL)]:
        G = build(walks, meta, with_recs)
        nx.write_graphml(G, out)
        print(f"-> '{out}': {G.number_of_nodes()} vértices, {G.number_of_edges()} arestas")


if __name__ == "__main__":
    main()