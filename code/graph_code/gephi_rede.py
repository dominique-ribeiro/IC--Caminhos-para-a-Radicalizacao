# -*- coding: utf-8 -*-
"""
gephi_rede.py

Linha do tempo da rede de opiniões de cada caminhada (critérios de rede),
para o Gephi: um .gexf DINÂMICO por caminhada, montado dos retratos que a
caminhada salva a cada round (rede_nos_*.csv e rede_arestas_*.csv).

No Gephi (File > Open), a barra de tempo (Window > Timeline) passeia pelos
rounds: os vídeos aparecem no round em que entraram na rede, as arestas no
round em que surgiram, e os atributos mudam a cada round:
- spin_<característica> (o vetor depois do modelo de Axelrod/votante), cluster
  (grupo Louvain), papel (assistido / candidato / anterior), escolhido,
  comentaristas;
- fixos: titulo, canal e vetor_<característica> (o vetor original do vídeo).
- Peso da aresta (comentaristas em comum) também muda com o tempo ("peso").
Também entra um nó "USUARIO", com a opinião do usuário em cada round (nos
mesmos atributos spin_*), ligado ao vídeo assistido naquele round.

Também (sempre) uma versão ESTÁTICA, a rede mais completa até agora: o último
retrato da caminhada (todos os vídeos que já entraram na rede), com o spin e o
grupo (Louvain) do último round, o peso mais recente de cada aresta e, por vídeo:
assistido (e em que round: ordem_assistido), semente, quantas vezes foi
candidato, primeiro_round. No Gephi: Appearance > Nodes > Partition > cluster
para colorir os grupos; Ranking > spin_* para o gradiente; Filters > assistido
para ver o caminho.

Projeto clusters (pasta com estado.json de dias com "base"): as caminhadas não
guardam retratos por round; então, por DIA (semente), a rede é refeita do que
está no disco: os 50 vídeos da rede inicial + todos os assistidos e
considerados por TODAS as caminhadas do dia (CSVs), ligados pelos comentaristas
em comum (cache de comentários), grupos de Louvain numerados como nas
caminhadas (1..n pelos centros da rede inicial; grupos novos, os próximos
números). Saída: <pasta>/grafo/rede_clusters_dia<d>.gexf, com, por vídeo:
cluster, titulo, canal, origem (inicial / assistido / considerado), centro
(âncora de qual cluster), assistido_por e considerado_por (quais caminhadas),
ordem_assistido (o 1º round em que foi assistido), comentaristas.

Uso (de qualquer pasta):
    python3 gephi_rede.py                 # pasta temas/ (projeto temas)
    python3 gephi_rede.py --pasta feminismo
    python3 gephi_rede.py --pasta clusters    # uma rede por dia (semente)
Saída: <pasta>/grafo/rede_<dia>_<critério>_<perfil>.gexf (linha do tempo) e
       <pasta>/grafo/rede_final_<dia>_<critério>_<perfil>.gexf (a rede de agora)
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import ast
import csv
import glob
import os
import re
from typing import Dict, List, Optional
from xml.sax.saxutils import quoteattr

from caracteristicas import NOMES

# Critérios com "_" no nome (voter_moral...): os conhecidos primeiro, os mais longos antes
CRITERIOS_CONHECIDOS = sorted([f"{m}_{t}" for t in NOMES for m in ("voter", "cluster")]
                              + ["voter", "cluster"], key=len, reverse=True)
_NOME = re.compile(r"^rede_nos_([a-z]+)_(\d+)_(" + "|".join(CRITERIOS_CONHECIDOS)
                   + r"|\w+?)_(.+)\.csv$")
_INVALIDO_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
USUARIO = "USUARIO"
# Um valor do round p vale no intervalo [p, p + FIM_ROUND] (fechado, como lê o Gephi
# e o networkx): termina antes do round seguinte, sem dois valores no mesmo instante
FIM_ROUND = 0.999


def _ler(path: str) -> List[Dict]:
    if not os.path.isfile(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _vetor(texto) -> Optional[List[float]]:
    try:
        v = ast.literal_eval(texto) if texto else None
    except (ValueError, SyntaxError):
        return None
    return [float(x) for x in v] if isinstance(v, (list, tuple)) and v else None


def _txt(v) -> str:
    return quoteattr(_INVALIDO_XML.sub("", str(v)))


def nomes_do_criterio(criterio: str, dims: int) -> List[str]:
    """Nomes das dimensões: voter_emotions -> NOMES["emotions"]; voter/cluster -> moral."""
    tema = criterio.split("_", 1)[1] if "_" in criterio else "moral"
    nomes = NOMES.get(tema, [])
    return nomes if len(nomes) == dims else [f"d{k}" for k in range(dims)]


def montar(pasta: str, prefixo: str, dia: str, criterio: str, perfil: str) -> Optional[str]:
    base = f"{prefixo}_{dia}_{criterio}_{perfil}.csv"
    nos = _ler(os.path.join(pasta, f"rede_nos_{base}"))
    if not nos:
        return None
    arestas = _ler(os.path.join(pasta, f"rede_arestas_{base}"))
    caminhada = _ler(os.path.join(pasta, f"caminhada_{base}"))
    info = {}                                          # vídeo -> (título, canal)
    for r in caminhada + _ler(os.path.join(pasta, f"recomendacoes_{base}")):
        if r.get("video_id") and r.get("titulo"):
            info.setdefault(r["video_id"], (r["titulo"], r.get("canal") or ""))
    passos = sorted({int(r["passo"]) for r in nos})
    fim = passos[-1] + 1

    # Por vídeo: em quais rounds aparece e os valores em cada round
    por_video: Dict[str, Dict[int, Dict]] = {}
    for r in nos:
        por_video.setdefault(r["video_id"], {})[int(r["passo"])] = r
    dims = len(_vetor(nos[0]["vetor"]) or [])
    nomes = nomes_do_criterio(criterio, dims)

    # Usuário: a opinião de cada round (CSV da caminhada) e o vídeo assistido
    opinioes = {int(r["passo"]): (_vetor(r.get("opiniao_usuario")), r["video_id"])
                for r in caminhada if r.get("opiniao_usuario")}

    din = ([(f"spin_{n}", "double") for n in nomes]
           + [("cluster", "integer"), ("papel", "string"), ("escolhido", "boolean"),
              ("comentaristas", "integer")])
    fixos = [("canal", "string")] + [(f"vetor_{n}", "double") for n in nomes]
    idx_din = {n: i for i, (n, _) in enumerate(din)}
    idx_fixo = {n: len(din) + i for i, (n, _) in enumerate(fixos)}

    saida = os.path.join(pasta, "grafo", f"rede_{dia}_{criterio}_{perfil}.gexf")
    os.makedirs(os.path.dirname(saida), exist_ok=True)
    with open(saida, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<gexf xmlns="http://gexf.net/1.3" version="1.3">\n'
                f'<meta><creator>gephi_rede.py</creator><description>Rede de opiniões, '
                f'dia {dia}, critério {criterio}, {perfil}</description></meta>\n'
                '<graph mode="dynamic" defaultedgetype="undirected" timeformat="double" '
                'timerepresentation="interval">\n')
        f.write('<attributes class="node" mode="dynamic">\n')
        for i, (n, t) in enumerate(din):
            f.write(f'<attribute id="{i}" title="{n}" type="{t}"/>\n')
        f.write('</attributes>\n<attributes class="node" mode="static">\n')
        for n, t in fixos:
            f.write(f'<attribute id="{idx_fixo[n]}" title="{n}" type="{t}"/>\n')
        f.write('</attributes>\n<attributes class="edge" mode="dynamic">\n'
                '<attribute id="0" title="peso" type="integer"/>\n</attributes>\n<nodes>\n')

        def valor(i, v, ini):
            # Valor de um round: vale de ini até logo antes do round seguinte
            return f'<attvalue for="{i}" value={_txt(v)} start="{ini}" end="{ini + FIM_ROUND}"/>'

        for vid, rounds in por_video.items():
            titulo, canal = info.get(vid, (vid, ""))
            primeiro = min(rounds)
            partes = []
            for p, r in sorted(rounds.items()):
                spin = _vetor(r.get("spin")) or []
                for n, x in zip(nomes, spin):
                    partes.append(valor(idx_din[f"spin_{n}"], x, p))
                partes.append(valor(idx_din["cluster"], int(r.get("cluster") or -1), p))
                partes.append(valor(idx_din["papel"], r.get("papel") or "", p))
                partes.append(valor(idx_din["escolhido"], str(r.get("escolhido") == "True").lower(), p))
                partes.append(valor(idx_din["comentaristas"], int(r.get("comentaristas") or 0), p))
            vetor = _vetor(rounds[primeiro].get("vetor")) or []
            partes.append(f'<attvalue for="{idx_fixo["canal"]}" value={_txt(canal)}/>')
            for n, x in zip(nomes, vetor):
                partes.append(f'<attvalue for="{idx_fixo[f"vetor_{n}"]}" value="{x}"/>')
            f.write(f'<node id={_txt(vid)} label={_txt(titulo)} start="{primeiro}" '
                    f'end="{fim}"><attvalues>{"".join(partes)}</attvalues></node>\n')
        if opinioes:
            partes = []
            for p, (op, _) in sorted(opinioes.items()):
                for n, x in zip(nomes, op or []):
                    partes.append(valor(idx_din[f"spin_{n}"], x, p))
                partes.append(valor(idx_din["papel"], "usuario", p))
            f.write(f'<node id="{USUARIO}" label="usuário" start="{min(opinioes)}" '
                    f'end="{fim}"><attvalues>{"".join(partes)}</attvalues></node>\n')
        f.write('</nodes>\n<edges>\n')

        # Arestas: o peso muda nos rounds em que o retrato registrou mudança
        mudancas: Dict[tuple, List[tuple]] = {}
        for r in arestas:
            mudancas.setdefault((r["origem"], r["destino"]), []).append((int(r["passo"]), int(r["peso"])))
        k = 0
        for (i, j), lista in mudancas.items():
            if i not in por_video or j not in por_video:
                continue
            lista.sort()
            partes = [f'<attvalue for="0" value="{peso}" start="{p}" '
                      f'end="{lista[n + 1][0] - (1 - FIM_ROUND) if n + 1 < len(lista) else fim}"/>'
                      for n, (p, peso) in enumerate(lista)]
            f.write(f'<edge id="{k}" source={_txt(i)} target={_txt(j)} weight="{lista[-1][1]}" '
                    f'start="{lista[0][0]}" end="{fim}"><attvalues>{"".join(partes)}'
                    f'</attvalues></edge>\n')
            k += 1
        for p, (_, assistido) in sorted(opinioes.items()):     # usuário -> vídeo assistido
            if assistido in por_video:
                f.write(f'<edge id="{k}" source="{USUARIO}" target={_txt(assistido)} weight="1" '
                        f'start="{p}" end="{p + FIM_ROUND}"/>\n')
                k += 1
        f.write('</edges>\n</graph>\n</gexf>\n')
    return saida


def montar_final(pasta: str, prefixo: str, dia: str, criterio: str, perfil: str) -> Optional[str]:
    """A rede do ÚLTIMO round da caminhada (a mais completa), estática, com os grupos."""
    base = f"{prefixo}_{dia}_{criterio}_{perfil}.csv"
    nos = _ler(os.path.join(pasta, f"rede_nos_{base}"))
    if not nos:
        return None
    ultimo = max(int(r["passo"]) for r in nos)
    finais = {r["video_id"]: r for r in nos if int(r["passo"]) == ultimo}
    primeiro, vezes_candidato = {}, {}
    for r in nos:
        v, p = r["video_id"], int(r["passo"])
        primeiro[v] = min(primeiro.get(v, p), p)
        if r.get("papel") == "candidato":
            vezes_candidato[v] = vezes_candidato.get(v, 0) + 1
    caminhada = _ler(os.path.join(pasta, f"caminhada_{base}"))
    info, ordem = {}, {}
    for r in caminhada + _ler(os.path.join(pasta, f"recomendacoes_{base}")):
        if r.get("video_id") and r.get("titulo"):
            info.setdefault(r["video_id"], (r["titulo"], r.get("canal") or ""))
    for r in caminhada:                                 # 1ª vez que cada vídeo foi assistido
        if r.get("video_id"):
            ordem.setdefault(r["video_id"], int(r["passo"]))
    semente = min(ordem, key=ordem.get) if ordem else None
    pesos: Dict[tuple, tuple] = {}                      # par -> (round, peso): o mais recente
    for r in _ler(os.path.join(pasta, f"rede_arestas_{base}")):
        par, p = (r["origem"], r["destino"]), int(r["passo"])
        if par not in pesos or p >= pesos[par][0]:
            pesos[par] = (p, int(r["peso"]))
    dims = len(_vetor(next(iter(finais.values()))["vetor"]) or [])
    nomes = nomes_do_criterio(criterio, dims)
    attrs = ([("cluster", "integer"), ("titulo", "string"), ("canal", "string"),
              ("assistido", "boolean"), ("ordem_assistido", "integer"), ("semente", "boolean"),
              ("vezes_candidato", "integer"), ("primeiro_round", "integer"),
              ("comentaristas", "integer"), ("papel_no_ultimo_round", "string")]
             + [(f"spin_{n}", "double") for n in nomes] + [(f"vetor_{n}", "double") for n in nomes])
    idx = {n: i for i, (n, _) in enumerate(attrs)}
    saida = os.path.join(pasta, "grafo", f"rede_final_{dia}_{criterio}_{perfil}.gexf")
    os.makedirs(os.path.dirname(saida), exist_ok=True)
    with open(saida, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<gexf xmlns="http://gexf.net/1.3" version="1.3">\n'
                f'<meta><creator>gephi_rede.py</creator><description>Rede no round {ultimo} '
                f'(a mais completa), dia {dia}, critério {criterio}, {perfil}</description></meta>\n'
                '<graph mode="static" defaultedgetype="undirected">\n<attributes class="node">\n')
        for i, (n, t) in enumerate(attrs):
            f.write(f'<attribute id="{i}" title="{n}" type="{t}"/>\n')
        f.write('</attributes>\n<nodes>\n')
        for v, r in finais.items():
            titulo, canal = info.get(v, (v, ""))
            valores = {"cluster": int(r.get("cluster") or -1), "titulo": titulo, "canal": canal,
                       "assistido": str(v in ordem).lower(), "ordem_assistido": ordem.get(v, -1),
                       "semente": str(v == semente).lower(),
                       "vezes_candidato": vezes_candidato.get(v, 0), "primeiro_round": primeiro[v],
                       "comentaristas": int(r.get("comentaristas") or 0),
                       "papel_no_ultimo_round": r.get("papel") or ""}
            for n, x in zip(nomes, _vetor(r.get("spin")) or []):
                valores[f"spin_{n}"] = x
            for n, x in zip(nomes, _vetor(r.get("vetor")) or []):
                valores[f"vetor_{n}"] = x
            partes = "".join(f'<attvalue for="{idx[k]}" value={_txt(x)}/>' for k, x in valores.items())
            f.write(f'<node id={_txt(v)} label={_txt(titulo)}><attvalues>{partes}</attvalues></node>\n')
        f.write('</nodes>\n<edges>\n')
        k = 0
        for (i, j), (_, peso) in pesos.items():
            if i in finais and j in finais and peso > 0:
                f.write(f'<edge id="{k}" source={_txt(i)} target={_txt(j)} weight="{peso}"/>\n')
                k += 1
        f.write('</edges>\n</graph>\n</gexf>\n')
    return saida


_NOME_CLUSTERS = re.compile(r"^(caminhada|recomendacoes)_[^_]+_(\d+)_(cluster_interest_[\d_]+)_(.+)\.csv$")


def _titulos_api(ids: List[str]) -> Dict[str, tuple]:
    """(título, canal) pela API do YouTube (YOUTUBE_API_KEY); sem a chave ou com erro: {}."""
    chave = os.environ.get("YOUTUBE_API_KEY")
    if not chave or not ids:
        return {}
    try:
        from googleapiclient.discovery import build
        api = build("youtube", "v3", developerKey=chave)
        out = {}
        for i in range(0, len(ids), 50):
            resp = api.videos().list(part="snippet", id=",".join(ids[i:i + 50])).execute()
            for it in resp.get("items", []):
                sn = it.get("snippet", {})
                out[it["id"]] = (sn.get("title") or it["id"], sn.get("channelTitle") or "")
        return out
    except Exception as e:
        print(f"(títulos da API não vieram: {type(e).__name__}; ficam os ids)")
        return {}


def montar_clusters(pasta: str) -> List[str]:
    """Projeto clusters: uma rede completa por dia (ver o topo do arquivo)."""
    import json
    import comentarios
    import interesse
    import votante
    caminho = os.path.join(pasta, "estado.json")
    if not os.path.isfile(caminho):
        return []
    with open(caminho, encoding="utf-8") as f:
        dias = {d: dia for d, dia in json.load(f).get("dias", {}).items() if dia.get("base")}
    saidas = []
    for d, dia in sorted(dias.items(), key=lambda x: int(x[0])):
        base = dia["base"]
        info: Dict[str, tuple] = {}
        assistido_por: Dict[str, List[str]] = {}
        considerado_por: Dict[str, List[str]] = {}
        ordem: Dict[str, int] = {}
        for arq in sorted(glob.glob(os.path.join(pasta, f"*_{d}_cluster_interest_*.csv"))):
            m = _NOME_CLUSTERS.match(os.path.basename(arq))
            if not m or m.group(2) != d:
                continue
            tipo, _, crit, perfil = m.groups()
            nome = f"{crit.replace('cluster_interest_', 'c')}_{perfil}"
            for r in _ler(arq):
                v = r.get("video_id")
                if not v:
                    continue
                if r.get("titulo"):
                    info.setdefault(v, (r["titulo"], r.get("canal") or ""))
                if tipo == "caminhada":
                    assistido_por.setdefault(v, [])
                    if nome not in assistido_por[v]:
                        assistido_por[v].append(nome)
                    ordem[v] = min(ordem.get(v, 10 ** 6), int(r["passo"]))
                elif r.get("considerado") == "True":
                    considerado_por.setdefault(v, [])
                    if nome not in considerado_por[v]:
                        considerado_por[v].append(nome)
        videos = list(dict.fromkeys(base["videos"] + list(assistido_por) + list(considerado_por)))
        info.update({v: t for v, t in _titulos_api([v for v in videos if v not in info]).items()})
        autores = {}
        for v in videos:
            dados = comentarios.carregar(v) or {}
            autores[v] = {c["autor"] for c in dados.get("comentarios", []) if c.get("autor")}
        pesos = votante.rede(autores)                 # as arestas: comentaristas em comum
        cosseno = votante.rede_cosseno(autores)       # os grupos: como a caminhada (cosseno)
        grupos = votante.agrupar(cosseno)
        reg = {int(k): a for k, a in base["registro"].items()}
        num = interesse.atualizar(reg, grupos, cosseno)
        cluster_de = {v: k for k, g in num["grupos"].items() for v in g}
        ancora_de = {a: k for k, a in num["registro"].items()}
        semente = dia.get("semente", {}).get("video_id")
        attrs = [("cluster", "integer"), ("titulo", "string"), ("canal", "string"),
                 ("origem", "string"), ("centro_do_cluster", "integer"), ("semente", "boolean"),
                 ("assistido_por", "string"), ("considerado_por", "string"),
                 ("ordem_assistido", "integer"), ("comentaristas", "integer"),
                 ("na_rede_inicial", "boolean")]
        idx = {n: i for i, (n, _) in enumerate(attrs)}
        saida = os.path.join(pasta, "grafo", f"rede_clusters_dia{d}.gexf")
        os.makedirs(os.path.dirname(saida), exist_ok=True)
        with open(saida, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<gexf xmlns="http://gexf.net/1.3" version="1.3">\n'
                    f'<meta><creator>gephi_rede.py</creator><description>Projeto clusters, dia {d}: '
                    f'rede inicial + todas as caminhadas</description></meta>\n'
                    '<graph mode="static" defaultedgetype="undirected">\n<attributes class="node">\n')
            for i, (n, t) in enumerate(attrs):
                f.write(f'<attribute id="{i}" title="{n}" type="{t}"/>\n')
            f.write('</attributes>\n<nodes>\n')
            na_base = set(base["videos"])
            for v in videos:
                titulo, canal = info.get(v, (base.get("titulos", {}).get(v, v), ""))
                origem = ("assistido" if v in assistido_por else "considerado" if v in considerado_por
                          else "inicial")
                valores = {"cluster": cluster_de.get(v, -1), "titulo": titulo, "canal": canal,
                           "origem": origem, "centro_do_cluster": ancora_de.get(v, -1),
                           "semente": str(v == semente).lower(),
                           "assistido_por": ";".join(assistido_por.get(v, [])),
                           "considerado_por": ";".join(considerado_por.get(v, [])),
                           "ordem_assistido": ordem.get(v, -1), "comentaristas": len(autores[v]),
                           "na_rede_inicial": str(v in na_base).lower()}
                partes = "".join(f'<attvalue for="{idx[k]}" value={_txt(x)}/>' for k, x in valores.items())
                f.write(f'<node id={_txt(v)} label={_txt(titulo)}><attvalues>{partes}</attvalues></node>\n')
            f.write('</nodes>\n<edges>\n')
            for k, ((i, j), p) in enumerate(pesos.items()):
                f.write(f'<edge id="{k}" source={_txt(i)} target={_txt(j)} weight="{p}"/>\n')
            f.write('</edges>\n</graph>\n</gexf>\n')
        print(f"salvo: {saida}  ({len(videos)} vídeos, {len(pesos)} arestas, {len(num['grupos'])} "
              f"clusters; novos: {num['novos'] or 'nenhum'})")
        saidas.append(saida)
    return saidas


def main() -> None:
    parser = argparse.ArgumentParser(description="Linha do tempo da rede de opiniões para o Gephi.")
    parser.add_argument("--pasta", default="temas", help="pasta do projeto (padrão: temas)")
    args = parser.parse_args()
    feitos = len(montar_clusters(args.pasta))         # projeto clusters (se a pasta for dele)
    for path in sorted(glob.glob(os.path.join(args.pasta, "rede_nos_*.csv"))):
        m = _NOME.match(os.path.basename(path))
        if not m:
            continue
        for funcao in (montar, montar_final):
            saida = funcao(args.pasta, *m.groups())
            if saida:
                print("salvo:", saida)
                feitos += 1
    if not feitos:
        print(f"Nenhum retrato de rede (rede_nos_*.csv) nem dia do projeto clusters em {args.pasta}/.")


if __name__ == "__main__":
    main()