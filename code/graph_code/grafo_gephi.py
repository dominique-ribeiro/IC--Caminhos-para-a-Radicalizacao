# -*- coding: utf-8 -*-
"""
grafo_gephi.py

Grafo de recomendações para o Gephi (arquivo .gexf), com TODAS as caminhadas:

- Nó = vídeo (assistido ou só recomendado). Atributos: título, canal, views,
  likes, comentários, publicação, duração, prop_comentarios, tipo, se foi
  assistido (e quantas vezes), se foi semente, quantas vezes foi recomendado,
  as notas (prob_eleicao, nota do critério 1 e do 2, a última que saiu) e em
  quais caminhadas apareceu.
- Aresta (com direção) = vídeo assistido -> vídeo da barra lateral naquele
  round. A mesma ligação vista em vários rounds/caminhadas vira UMA aresta com
  peso = quantas vezes apareceu; atributos: quantas vezes foi a escolhida (o
  próximo vídeo da caminhada), a melhor posição na barra, quantas vezes estava
  entre os considerados, em quais caminhadas e critérios.
  Recomendações que não escolhemos só recebem arestas (nunca saem delas).

Gera eleitoral/grafo/grafo_todas.gexf e um .gexf por caminhada
(grafo_<dia>_<critério>_<perfil>.gexf). No Gephi: File > Open; dá para
filtrar por "assistido", "caminhadas", "escolhida" etc. (Filters > Attributes).

Uso (de qualquer pasta, com graficos.py ao lado):
    python3 grafo_gephi.py
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import os
import re
from typing import Dict, List
from xml.sax.saxutils import escape, quoteattr

from graficos import PASTA, _float, _ler, caminhadas

ATRIBUTOS_NO = [            # (nome, tipo no GEXF)
    ("titulo", "string"), ("canal", "string"), ("tipo", "string"),
    ("data_publicacao", "string"), ("duracao", "double"), ("num_views", "double"),
    ("num_likes", "double"), ("num_comentarios", "double"), ("prop_comentarios", "double"),
    ("prob_eleicao", "double"), ("nota_criterio_1", "double"), ("nota_criterio_2", "double"),
    ("assistido", "boolean"), ("vezes_assistido", "integer"), ("semente", "boolean"),
    ("vezes_recomendado", "integer"), ("caminhadas", "string"), ("criterios", "string"),
]
ATRIBUTOS_ARESTA = [
    ("escolhida", "integer"), ("melhor_posicao", "integer"), ("vezes_considerado", "integer"),
    ("caminhadas", "string"), ("criterios", "string"),
]
META = ["titulo", "canal", "tipo", "data_publicacao", "duracao", "num_views", "num_likes",
        "num_comentarios", "prop_comentarios"]
_INVALIDO_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _nome(w: Dict) -> str:
    return f"{w['dia']}_{w['criterio']}_{w['perfil']}"


def _ultimo_por_passo(linhas: List[Dict]) -> List[Dict]:
    """Round repetido (caminhada retomada): fica só a última tentativa de cada round."""
    ultimo = {}
    for r in linhas:
        p = r["passo"]
        if r["timestamp"] >= ultimo.get(p, ""):
            ultimo[p] = r["timestamp"]
    return [r for r in linhas if r["timestamp"] == ultimo[r["passo"]]]


class Grafo:
    def __init__(self):
        self.nos: Dict[str, Dict] = {}
        self.arestas: Dict[tuple, Dict] = {}

    def no(self, vid: str, linha: Dict, w: Dict) -> Dict:
        n = self.nos.setdefault(vid, {"assistido": False, "vezes_assistido": 0, "semente": False,
                                      "vezes_recomendado": 0, "caminhadas": set(),
                                      "criterios": set()})
        for campo in META:                       # completa o que faltava (a última que veio)
            if linha.get(campo) not in (None, ""):
                n[campo] = linha[campo]
        if _float(linha.get("prob_eleicao")) is not None:
            n["prob_eleicao"] = linha["prob_eleicao"]
        if _float(linha.get("nota_criterio")) is not None:
            n[f"nota_criterio_{w['criterio']}"] = linha["nota_criterio"]
        n["caminhadas"].add(_nome(w))
        n["criterios"].add(w["criterio"])
        return n

    def adicionar(self, w: Dict) -> None:
        assistidos = {}                                    # passo -> linha do vídeo assistido
        for r in _ultimo_por_passo(_ler(w["caminhada"])):
            assistidos[r["passo"]] = r
        primeiro = min(assistidos, key=int, default=None)
        for passo, r in assistidos.items():
            n = self.no(r["video_id"], r, w)
            n["assistido"] = True
            n["vezes_assistido"] += 1
            if passo == primeiro:
                n["semente"] = True
        if "recomendacoes" not in w:
            return
        for r in _ultimo_por_passo(_ler(w["recomendacoes"])):
            origem = assistidos.get(r["passo"])
            if not origem or not r.get("video_id"):
                continue
            n = self.no(r["video_id"], r, w)
            n["vezes_recomendado"] += 1
            a = self.arestas.setdefault((origem["video_id"], r["video_id"]),
                                        {"peso": 0, "escolhida": 0, "melhor_posicao": None,
                                         "vezes_considerado": 0, "caminhadas": set(),
                                         "criterios": set()})
            a["peso"] += 1
            if r["video_id"] == origem.get("next_video"):
                a["escolhida"] += 1
            pos = int(r["posicao"]) + 1                    # 1 = primeiro da barra
            a["melhor_posicao"] = pos if a["melhor_posicao"] is None else min(a["melhor_posicao"], pos)
            a["vezes_considerado"] += r.get("considerado") == "True"
            a["caminhadas"].add(_nome(w))
            a["criterios"].add(w["criterio"])

    def salvar(self, caminho: str, descricao: str) -> None:
        def valor(v, tipo):
            if isinstance(v, set):
                return ";".join(sorted(v))
            if tipo == "boolean":
                return "true" if v else "false"
            if tipo == "double":
                f = _float(v)
                return None if f is None else repr(f)
            return _INVALIDO_XML.sub("", str(v))

        def atributos(dados, lista):
            partes = []
            for i, (nome, tipo) in enumerate(lista):
                v = dados.get(nome)
                v = None if v is None else valor(v, tipo)
                if v not in (None, ""):
                    partes.append(f'<attvalue for="{i}" value={quoteattr(v)}/>')
            return "<attvalues>" + "".join(partes) + "</attvalues>"

        with open(caminho, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<gexf xmlns="http://gexf.net/1.3" version="1.3">\n'
                    f'<meta><creator>grafo_gephi.py</creator>'
                    f'<description>{escape(descricao)}</description></meta>\n'
                    '<graph defaultedgetype="directed" mode="static">\n<attributes class="node">\n')
            for i, (nome, tipo) in enumerate(ATRIBUTOS_NO):
                f.write(f'<attribute id="{i}" title="{nome}" type="{tipo}"/>\n')
            f.write('</attributes>\n<attributes class="edge">\n')
            for i, (nome, tipo) in enumerate(ATRIBUTOS_ARESTA):
                f.write(f'<attribute id="{i}" title="{nome}" type="{tipo}"/>\n')
            f.write('</attributes>\n<nodes>\n')
            for vid, n in self.nos.items():
                rotulo = _INVALIDO_XML.sub("", n.get("titulo") or vid)
                f.write(f'<node id={quoteattr(vid)} label={quoteattr(rotulo)}>'
                        f'{atributos(n, ATRIBUTOS_NO)}</node>\n')
            f.write('</nodes>\n<edges>\n')
            for i, ((origem, destino), a) in enumerate(self.arestas.items()):
                f.write(f'<edge id="{i}" source={quoteattr(origem)} target={quoteattr(destino)} '
                        f'weight="{a["peso"]}">{atributos(a, ATRIBUTOS_ARESTA)}</edge>\n')
            f.write('</edges>\n</graph>\n</gexf>\n')


def main() -> None:
    parser = argparse.ArgumentParser(description="Grafo de recomendações para o Gephi (.gexf).")
    parser.add_argument("--pasta", default=PASTA, help="pasta dos CSVs (padrão: eleitoral)")
    args = parser.parse_args()
    ws = caminhadas(args.pasta)
    if not ws:
        print(f"Nenhum CSV de caminhada em {args.pasta}/.")
        return
    destino = os.path.join(args.pasta, "grafo")
    os.makedirs(destino, exist_ok=True)
    todas = Grafo()
    for w in ws:
        todas.adicionar(w)
        sozinha = Grafo()
        sozinha.adicionar(w)
        caminho = os.path.join(destino, f"grafo_{_nome(w)}.gexf")
        sozinha.salvar(caminho, f"Caminhada {_nome(w)}")
        print(f"salvo: {caminho} ({len(sozinha.nos)} vídeos, {len(sozinha.arestas)} arestas)")
    caminho = os.path.join(destino, "grafo_todas.gexf")
    todas.salvar(caminho, f"Todas as caminhadas ({len(ws)})")
    assistidos = sum(n["assistido"] for n in todas.nos.values())
    print(f"salvo: {caminho} ({len(todas.nos)} vídeos, {assistidos} assistidos, "
          f"{len(todas.arestas)} arestas)")


if __name__ == "__main__":
    main()