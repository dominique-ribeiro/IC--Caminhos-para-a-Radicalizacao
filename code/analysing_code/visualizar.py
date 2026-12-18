# -*- coding: utf-8 -*-
"""
visualizar.py: gera uma página (HTML, um arquivo só) para ver os clusters dos
projetos "clusters" e "hierarquico", do que foi coletado na pasta de agora de
cada um (sem os backups do --zerar).

Na barra da esquerda: o projeto e, dentro dele, cada dia (de cada pasta) ou o
"grafo inteiro" (todos os dias juntos).
  hierarquico  em ÁRVORE: no topo, a rede inicial de cada dia (no grafo inteiro,
               os dias lado a lado); embaixo, os clusters em que ela se dividiu, e
               assim por diante. A árvore de cada dia é juntada de todas as
               fontes: a rede inicial, a foto de cada ramo, as caminhadas em
               andamento (só na pasta de agora) e os "a seguir" que cada caminhada
               pôs em cada cluster. Centrais = os de menor distância média (hierarquia._matriz).
  clusters     também em ÁRVORE: a rede inicial, os grupos dela (1..n) e, embaixo de
               cada um, os grupos novos que a caminhada dele achou: o grupo k achado
               pela caminhada X é o nó "X.k" (ver clusters_caminhadas). Centrais = os
               mais ligados dentro do grupo (como interesse.centro).
Só a pasta de agora de cada projeto (os backups do --zerar não entram).
Num cluster que se dividiu, os vídeos que não entraram em nenhum filho (grupos pequenos
demais para virar cluster, ou sem comentaristas em comum) aparecem num nó cinza "fora".
Passando o mouse num cluster: os 4 vídeos mais centrais, com título, canal e
imagem (o 1º screenshot que a caminhada tirou do vídeo, se ele foi assistido;
senão a miniatura do YouTube, que precisa de internet). Clicando num cluster: a
rede social dele — cada vídeo um nó (tamanho = nº de comentaristas), ligado aos 3
vídeos com quem mais divide comentaristas (em comum / raiz(|A| x |B|)); a cor é
o filho do cluster em que o vídeo está (no hierarquico) ou o canal; contorno
grosso = vídeo assistido por alguma caminhada. Clusters muito grandes mostram os
MAX_REDE vídeos mais ligados.

Uso (de qualquer pasta):
    python3 visualizar.py                  # grava visualizacao.html
    python3 visualizar.py saida.html
Depois é só abrir o arquivo no navegador (ele fica de qualquer pasta, para achar os
screenshots). Títulos e canais vêm dos CSVs; os que faltarem, da API
(YOUTUBE_API_KEY), se houver.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import csv
import glob
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np
from scipy.sparse import csr_matrix

import comentarios
import hierarquia

PROJETOS_VIS = ("hierarquico", "clusters")
PERFIS = os.path.join(caminhos.CONTAS, "perfis.json")
CHAVE = {"hierarquico": "caminhada_atual_hier", "clusters": "caminhada_atual_clusters"}
LIGACOES_POR_NO = 3
VIZINHOS_REDE = 3
N_CENTRAIS = 4
MAX_REDE = 400

_aut = {}


def aut(v):
    if v not in _aut:
        _aut[v] = {c["autor"] for c in (comentarios.carregar(v) or {}).get("comentarios", []) if c.get("autor")}
    return _aut[v]


def fontes(proj):
    """[(rótulo, pasta)]: só a pasta de agora (os backups do --zerar não entram mais)."""
    return [("agora", proj)] if os.path.isfile(os.path.join(proj, "estado.json")) else []


def ler_csvs(pasta):
    out = {}
    for arq in glob.glob(os.path.join(pasta, "*.csv")):
        with open(arq, newline="", encoding="utf-8") as f:
            out[os.path.basename(arq)] = list(csv.DictReader(f))
    return out


def screenshots(pasta, base_saida):
    """{vídeo: caminho (relativo à página) do 1º screenshot que a caminhada tirou dele}."""
    out = {}
    for png in sorted(glob.glob(os.path.join(pasta, "screenshots", "*", "passo*_*_*.png"))):
        m = re.match(r"passo\d+_(.+)_(\d+)\.png$", os.path.basename(png))
        if m and m.group(1) not in out:
            out[m.group(1)] = os.path.relpath(png, base_saida).replace(os.sep, "/")
    return out


def ao_vivo(proj, pasta):
    """As caminhadas em andamento (só a parte da caminhada dos perfis; só na pasta de agora)."""
    if pasta != proj or not os.path.isfile(PERFIS):
        return []
    with open(PERFIS, encoding="utf-8") as f:
        return [p[CHAVE[proj]] for p in json.load(f) if p.get(CHAVE[proj])]


# ---------------------------------------------------------------- clusters de um dia
def arvore_hier(dia, estado, csvs, vivas):
    """A árvore do dia {nó: vídeos}, juntada de todas as fontes."""
    arvore = defaultdict(list)

    def juntar(arv):
        for no, vs in (arv or {}).items():
            arvore[no].extend(vs)
    juntar(estado["base"]["arvore"])
    for c in estado["criterios"].values():
        if c.get("inicio"):
            juntar(c["inicio"].get("arvore"))
    for w in vivas:
        if str(w.get("dia")) == str(dia) and w.get("hier"):
            juntar(w["hier"].get("arvore"))
    for nome, linhas in csvs.items():
        if re.match(rf"^recomendacoes_.+?_{dia}_h_[\d.]+_.+\.csv$", nome):
            for r in linhas:
                caminho = (r.get("cluster") or "").strip()
                if caminho and caminho not in ("-1", "None"):
                    hierarquia.incluir(arvore, r["video_id"], caminho)
    return {k: list(dict.fromkeys(v)) for k, v in arvore.items() if v}


def clusters_hier(dia, estado, csvs, vivas):
    """Todos os nós da árvore (e a raiz do dia: a rede inicial), com o pai de cada um."""
    arvore = arvore_hier(dia, estado, csvs, vivas)
    raiz = list(dict.fromkeys(v for k, vs in arvore.items() if "." not in k for v in vs))
    out = [{"nome": f"dia {dia}", "caminho": "", "pai": None, "membros": raiz,
            "filhos": {k: arvore[k] for k in hierarquia.filhos(arvore, "")},
            "extra": "a rede inicial do dia (busca + 'a seguir')"}]
    for no in sorted(arvore, key=hierarquia.chave):
        pai = no.rsplit(".", 1)[0] if "." in no else ""
        out.append({"nome": no, "caminho": no, "pai": pai, "membros": arvore[no],
                    "filhos": {k: arvore[k] for k in hierarquia.filhos(arvore, no)},
                    "extra": f"caminho na árvore: {no}"})
    # os vídeos de um cluster dividido que não entraram em nenhum filho (grupos pequenos
    # demais para virar cluster, ou sem comentaristas em comum): um nó "fora" embaixo dele
    foras = []
    for c in out:
        if not c["filhos"]:
            continue
        nos_filhos = {v for vs in c["filhos"].values() for v in vs}
        resto = [v for v in c["membros"] if v not in nos_filhos]
        if resto:
            foras.append({"nome": f"{c['caminho']} fora" if c["caminho"] else "fora", "fora": True,
                          "caminho": f"{c['caminho']}.fora" if c["caminho"] else "fora",
                          "pai": c["caminho"], "membros": resto, "filhos": {},
                          "extra": (f"vídeos de {c['nome']} que não entraram em nenhum filho: grupos "
                                    f"pequenos demais na divisão, ou sem comentaristas em comum")})
    out += foras
    for c in out:
        c["centrais"] = mais_centrais(c["membros"])
    return out


def mais_centrais(membros, n=N_CENTRAIS):
    """Os n vídeos de menor distância média aos outros do cluster (hierarquia._matriz); se
    faltar distância medível, completa com os outros membros."""
    vids, conj, tam = hierarquia._preparar(membros, {v: aut(v) for v in membros})
    ordem = []
    if len(vids) >= 2:
        d = hierarquia._matriz(vids, conj, tam)
        ordem = [vids[i] for i in np.argsort(d.mean(1), kind="stable")]
    return (ordem + [v for v in membros if v not in set(ordem)])[:n]


def clusters_caminhadas(dia, estado, csvs):
    """
    Projeto clusters, em árvore: a raiz é a rede inicial do dia; embaixo, os grupos
    dela (1..n); embaixo de cada um, os grupos novos que a caminhada dele achou.
    Cada caminhada numera os grupos sozinha: os da rede inicial ficam com 1..n (as
    âncoras), um grupo novo ganha o próximo número livre DELA, e um ramo
    (cluster_interest_X.k) herda os números da caminhada que o criou. Então o grupo k
    achado pela caminhada X é o nó "X.k" (o grupo 8 achado pela 7 é o "7.8", que é a
    caminhada cluster_interest_7.8; o que esta achar é "7.8.<k>"). Vídeos de um nó:
    os que alguma caminhada pôs nesse grupo (a última vez que ela o classificou,
    coluna "cluster" dos CSVs de recomendações); os da rede inicial, pelo Louvain dela.
    """
    import interesse
    import votante
    base = estado["base"]
    og = {int(k): a for k, a in (base.get("registro") or {}).items()}
    crits = estado.get("criterios", {})
    pesos = votante.rede_cosseno({v: aut(v) for v in base.get("videos", [])})
    num = interesse.atualizar(og, votante.agrupar(pesos) if pesos else [], pesos)
    membros = defaultdict(list)
    for k in og:
        membros[str(k)] += sorted(num["grupos"].get(k, []))

    def dono(crit, k):
        """O nó do grupo número k da caminhada crit (quem o achou)."""
        if k in og:
            return str(k)
        ini = (crits.get(crit) or {}).get("inicio")
        if ini and str(k) in (ini.get("registro") or {}) and "." in crit:
            return dono(crit.rsplit(".", 1)[0], k)          # herdado da caminhada que criou o ramo
        return f"{crit[len('cluster_interest_'):]}.{k}"

    ultimo = defaultdict(dict)                              # caminhada -> {vídeo: nº do grupo}
    for nome, linhas in sorted(csvs.items()):
        m = re.match(rf"^recomendacoes_.+?_{dia}_(cluster_interest_[\d.]+)(?:_\d+)*_[^_]+\.csv$", nome)
        if not m:
            continue
        for r in sorted(linhas, key=lambda r: (r.get("timestamp") or "", int(r.get("passo") or 0))):
            k = (r.get("cluster") or "").strip()
            if k.lstrip("-").isdigit() and int(k) >= 0:
                ultimo[m.group(1)][r["video_id"]] = int(k)
    for crit, grupos in ultimo.items():
        for v, k in grupos.items():
            membros[dono(crit, k)].append(v)
    for no in list(membros):                                # os nós de cima existem mesmo vazios
        while "." in no:
            no = no.rsplit(".", 1)[0]
            membros.setdefault(no, [])

    def centrais(ms):                                       # os mais ligados dentro (como interesse.centro)
        pes = votante.rede_cosseno({v: aut(v) for v in ms})
        grau = Counter()
        for (a, b), w in pes.items():
            grau[a] += w
            grau[b] += w
        return sorted(ms, key=lambda v: (-grau[v], v))[:N_CENTRAIS]

    def chave(no):
        partes = [int(x) for x in no.split(".")]
        return (len(partes), partes)
    out = [{"nome": f"dia {dia}", "caminho": "", "pai": None, "membros": list(base.get("videos", [])),
            "filhos": {str(k): membros[str(k)] for k in sorted(og)},
            "extra": "a rede inicial do dia (a semente + a home da conta)"}]
    for no in sorted(membros, key=chave):
        ms = list(dict.fromkeys(membros[no]))
        pai, k = (no.rsplit(".", 1) if "." in no else ("", no))
        caminhada = crits.get(f"cluster_interest_{no}")
        quem = (f"grupo {k} da rede inicial" if not pai
                else f"grupo {k} achado pela caminhada cluster_interest_{pai}")
        if caminhada:
            quem += f"; caminhada cluster_interest_{no}: {caminhada.get('status')}"
        out.append({"nome": no, "caminho": no, "pai": pai, "membros": ms, "filhos": {},
                    "centrais": centrais(ms) if ms else [], "extra": quem})
    out[0]["centrais"] = centrais(out[0]["membros"])
    return out


# ---------------------------------------------------------------- tabela de vídeos, nós, redes
class Videos:
    """Cada vídeo uma vez: [título, canal, imagem local ou ""]; os nós guardam o índice."""

    def __init__(self):
        self.idx, self.linhas = {}, []

    def __call__(self, v, info, fotos):
        if v not in self.idx:
            t, c = info.get(v, (v, ""))
            self.idx[v] = len(self.linhas)
            self.linhas.append([v, t or v, c or "", fotos.get(v, "")])
        elif not self.linhas[self.idx[v]][3] and fotos.get(v):
            self.linhas[self.idx[v]][3] = fotos[v]
        return self.idx[v]


def rede_do_cluster(membros, filhos, assistidos, tabela, info, fotos):
    """
    A rede social do cluster: os vídeos (os MAX_REDE mais ligados, se forem mais),
    cada um ligado aos VIZINHOS_REDE com quem mais divide comentaristas (em comum /
    raiz(|A| x |B|)); o grupo de cada vídeo = o filho do cluster em que ele está.
    """
    com = [v for v in membros if aut(v)]
    if len(com) < 2:
        return {"v": [tabela(v, info, fotos) for v in membros[:MAX_REDE]], "e": [], "g": [], "w": [],
                "n": [len(aut(v)) for v in membros[:MAX_REDE]], "total": len(membros), "filhos": []}
    idx = {}
    li, co = [], []
    for i, v in enumerate(com):
        for a in aut(v):
            li.append(i)
            co.append(idx.setdefault(a, len(idx)))
    b = csr_matrix((np.ones(len(li)), (li, co)), shape=(len(com), len(idx)))
    inter = (b @ b.T).toarray()
    np.fill_diagonal(inter, 0)
    tam = np.array([len(aut(v)) for v in com], dtype=float)
    cos = inter / np.sqrt(np.outer(tam, tam))
    if len(com) > MAX_REDE:
        manter = np.argsort(-(inter > 0).sum(1))[:MAX_REDE]
        com = [com[i] for i in manter]
        cos, tam = cos[np.ix_(manter, manter)], tam[manter]
    arestas = {}
    for i in range(len(com)):
        for j in np.argsort(-cos[i])[:VIZINHOS_REDE]:
            if cos[i, j] > 0:
                a, b2 = (i, int(j)) if i < j else (int(j), i)
                arestas[(a, b2)] = round(float(cos[i, j]), 4)
    nomes_filhos = list(filhos)
    filho_de = {v: k for k, f in enumerate(nomes_filhos) for v in filhos[f]}
    return {"v": [tabela(v, info, fotos) for v in com], "e": [[a, b2, w] for (a, b2), w in arestas.items()],
            "g": [filho_de.get(v, -1) for v in com], "w": [v in assistidos for v in com],
            "n": [int(x) for x in tam], "total": len(membros), "filhos": nomes_filhos}


def ligacoes(nos_membros):
    """Entre clusters: as LIGACOES_POR_NO mais fortes de cada um (em comum / raiz(|A| |B|))."""
    publico = {k: set().union(*(aut(v) for v in ms)) if ms else set() for k, ms in nos_membros.items()}
    ks = list(publico)
    forca = {}
    for i, a in enumerate(ks):
        for b in ks[i + 1:]:
            if publico[a] and publico[b]:
                comum = len(publico[a] & publico[b])
                if comum:
                    forca[(a, b)] = comum / math.sqrt(len(publico[a]) * len(publico[b]))
    manter = set()
    for k in ks:
        dele = sorted(((f, par) for par, f in forca.items() if k in par), reverse=True)[:LIGACOES_POR_NO]
        manter.update(par for _, par in dele)
    return [{"de": a, "para": b, "forca": round(forca[(a, b)], 4)} for a, b in sorted(manter)]


def titulos_api(info, ids):
    faltam = sorted(v for v in ids if v not in info)
    if not faltam or not os.environ.get("YOUTUBE_API_KEY"):
        return
    try:
        from googleapiclient.discovery import build
        api = build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"])
        for i in range(0, len(faltam), 50):
            for it in api.videos().list(part="snippet", id=",".join(faltam[i:i + 50])).execute().get("items", []):
                info[it["id"]] = (it["snippet"].get("title", ""), it["snippet"].get("channelTitle", ""))
    except Exception as e:
        print(f"(títulos da API não vieram: {type(e).__name__})")


def montar(base_saida):
    tabela = Videos()
    dados = {"gerado_em": f"{datetime.now():%d/%m/%Y %H:%M}", "projetos": [], "nos": {}}
    for proj in PROJETOS_VIS:
        vistas, todos = [], []
        for rotulo, pasta in fontes(proj):
            with open(os.path.join(pasta, "estado.json"), encoding="utf-8") as f:
                est = json.load(f)
            csvs = ler_csvs(pasta)
            info = {}
            for linhas in csvs.values():
                for r in linhas:
                    if r.get("video_id") and r.get("titulo"):
                        info.setdefault(r["video_id"], (r["titulo"], r.get("canal") or ""))
            fotos = screenshots(pasta, base_saida)
            vivas = ao_vivo(proj, pasta)
            for dia in sorted(est.get("dias", {}), key=int):
                estado = est["dias"][dia]
                if not estado.get("base"):
                    continue
                print(f"{proj} / {rotulo} / dia {dia}...", flush=True)
                cs = (clusters_hier(dia, estado, csvs, vivas) if proj == "hierarquico"
                      else clusters_caminhadas(dia, estado, csvs))
                if not cs:
                    continue
                titulos_api(info, {v for c in cs for v in c["membros"]})
                assistidos = {r["video_id"] for nome, ls in csvs.items()
                              if re.match(rf"^caminhada_.+?_{dia}_.+\.csv$", nome) for r in ls if r.get("video_id")}
                dia_rot = f"dia {dia}" + ("" if rotulo == "agora" else f" ({rotulo})")
                curto = f"dia {dia}" + ("" if rotulo == "agora" else f" · bkp {rotulo.split()[1][:5]}")
                prefixo = f"{pasta}:{dia}:"
                ids = []
                for c in cs:
                    ident = prefixo + (c["caminho"] if c["caminho"] is not None else c["nome"])
                    membros = c["membros"]
                    canais = Counter(info[v][1] for v in membros if info.get(v) and info[v][1])
                    canal, q = canais.most_common(1)[0] if canais else (None, 0)
                    dados["nos"][ident] = {
                        "id": ident, "nome": c["nome"], "dia": dia_rot, "dia_curto": curto,
                        "pai": (prefixo + c["pai"]) if c["pai"] is not None else None,
                        "raiz": c["pai"] is None,
                        "tamanho": len(membros), "canal": canal,
                        "frac_canal": round(q / sum(canais.values()), 3) if canais else None,
                        "centrais": [tabela(v, info, fotos) for v in c["centrais"]], "extra": c["extra"],
                        "fora": bool(c.get("fora")),
                        "assistidos": sum(1 for v in membros if v in assistidos),
                        "rede": rede_do_cluster(membros, c["filhos"], assistidos, tabela, info, fotos)}
                    ids.append((ident, membros))
                vista = {"id": f"{proj}:{pasta}:{dia}", "titulo": dia_rot, "fonte": rotulo,
                         "termo": estado.get("termo"), "nos": [i for i, _ in ids],
                         "modo": "arvore", "videos": len({v for _, ms in ids for v in ms})}
                vistas.append(vista)
                todos += ids
        if todos:
            print(f"{proj} / grafo inteiro ({len(todos)} clusters)...", flush=True)
            inteiro = {"id": f"{proj}:tudo", "titulo": "grafo inteiro", "fonte": "todos os dias", "termo": None,
                       "nos": [i for i, _ in todos], "inteiro": True, "modo": "arvore",
                       "videos": len({v for _, ms in todos for v in ms})}
            vistas.insert(0, inteiro)
        dados["projetos"].append({"nome": proj, "vistas": vistas})
    dados["videos"] = tabela.linhas
    return dados


PAGINA = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mapa dos clusters</title>
<style>
:root{--bg:#f7f7f5;--painel:#ffffff;--texto:#1d1d1f;--fraco:#6b6b70;--linha:#e3e3e0;--acento:#2f6fdf;
--sel:#e8effc;--aresta:#9aa3b2;--sombra:0 6px 24px rgba(0,0,0,.12)}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#141416;--painel:#1e1e21;--texto:#ececef;
--fraco:#9a9aa2;--linha:#2e2e33;--acento:#7aa7ff;--sel:#243046;--aresta:#5b6270;--sombra:0 6px 24px rgba(0,0,0,.5)}}
:root[data-theme="dark"]{--bg:#141416;--painel:#1e1e21;--texto:#ececef;--fraco:#9a9aa2;--linha:#2e2e33;
--acento:#7aa7ff;--sel:#243046;--aresta:#5b6270;--sombra:0 6px 24px rgba(0,0,0,.5)}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--texto);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;
height:100vh;display:flex;overflow:hidden}
aside{width:260px;flex:none;background:var(--painel);border-right:1px solid var(--linha);overflow:auto;padding:16px}
h1{font-size:16px;margin:0 0 4px}
.sub{color:var(--fraco);font-size:12px;margin-bottom:14px}
.abas{display:flex;gap:4px;margin-bottom:12px}
.abas button{flex:1;border:1px solid var(--linha);background:transparent;color:var(--texto);padding:6px 8px;
border-radius:8px;cursor:pointer;font:inherit}
.abas button.on{background:var(--acento);border-color:var(--acento);color:#fff}
.grupo{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--fraco);margin:14px 0 4px}
.vista{display:block;width:100%;text-align:left;border:0;background:transparent;color:var(--texto);
padding:7px 9px;border-radius:8px;cursor:pointer;font:inherit}
.vista:hover{background:var(--sel)}
.vista.on{background:var(--sel);font-weight:600}
.vista small{color:var(--fraco);font-weight:400;display:block;font-size:11px}
main{flex:1;position:relative;min-width:0}
header{position:absolute;left:16px;top:12px;right:16px;display:flex;gap:12px;align-items:flex-start;z-index:2;pointer-events:none}
header .t{font-weight:600;font-size:15px}
header .d{color:var(--fraco);font-size:12px}
#voltar{pointer-events:auto;display:none;border:1px solid var(--linha);background:var(--painel);color:var(--texto);
border-radius:8px;padding:5px 10px;cursor:pointer;font:inherit;white-space:nowrap}
svg{width:100%;height:100%;display:block;touch-action:none}
.aresta{stroke:var(--aresta)}
.ramo{stroke:var(--aresta);fill:none}
.no circle{stroke:var(--painel);stroke-width:2;cursor:pointer}
.no.visto circle{stroke:var(--texto);stroke-width:2.5}
.no text{font-size:11px;fill:var(--texto);pointer-events:none;paint-order:stroke;stroke:var(--bg);stroke-width:3px}
.no.hl circle{stroke:var(--texto)}
.no.fora circle{opacity:.55;stroke-dasharray:3 2;stroke:var(--fraco)}
#dica{position:absolute;pointer-events:none;background:var(--painel);border:1px solid var(--linha);
box-shadow:var(--sombra);border-radius:10px;padding:10px 12px;max-width:420px;font-size:12.5px;display:none;z-index:5}
#dica b{font-size:13px}
#dica .m{color:var(--fraco);margin:2px 0 6px}
#dica .v{display:flex;gap:8px;align-items:center;margin:5px 0}
#dica .v img{width:96px;height:54px;object-fit:cover;border-radius:5px;flex:none;background:var(--linha)}
#dica .v.grande{flex-direction:column;align-items:flex-start}
#dica .v.grande img{width:300px;height:auto;max-height:200px;object-fit:contain}
#dica .v span{color:var(--fraco)}
#dica .r{font-size:10.5px;text-transform:uppercase;letter-spacing:.04em;color:var(--fraco);margin-top:6px}
#dica .clique{color:var(--acento);font-size:11px;margin-top:6px}
.leg{position:absolute;left:16px;bottom:12px;font-size:11px;color:var(--fraco);display:flex;flex-wrap:wrap;gap:10px;max-width:80%;z-index:2}
.leg i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:-1px}
@media (max-width:700px){body{flex-direction:column}aside{width:auto;max-height:40vh;border-right:0;border-bottom:1px solid var(--linha)}}
</style>
</head>
<body>
<aside>
  <h1>Mapa dos clusters</h1>
  <div class="sub">gerado em <span id="gerado"></span> · roda do mouse: zoom; arrastar o fundo: mover</div>
  <div class="abas" id="abas"></div>
  <div id="lista"></div>
</aside>
<main>
  <header><button id="voltar">← voltar</button><div><div class="t" id="titulo"></div><div class="d" id="descr"></div></div></header>
  <svg id="grafo"></svg>
  <div class="leg" id="leg"></div>
  <div id="dica"></div>
</main>
<script>
const DADOS = __DADOS__;
const PALETA = ["#2f6fdf","#e0782f","#2fa36b","#c4416b","#8a5cd6","#b8952a","#2aa3b8","#d65c5c","#5a9e3a","#a0628c"];
const CINZA = "#9aa0a8", NS = "http://www.w3.org/2000/svg";
let projAtual = 0, vistaAtual = null, redeAberta = null;
// Onde você está (projeto, vista, rede aberta, zoom) fica salvo no endereço (#...) e no
// navegador: se quem mostra a página a recarregar, ela volta para o mesmo lugar
const CHAVE_ESTADO = "mapa-clusters-estado";
let vbRestaurar = null, esperaSalvar = null;
function salvar(){
  const st = {p: DADOS.projetos[projAtual] && DADOS.projetos[projAtual].nome, v: vistaAtual, r: redeAberta, vb};
  const txt = JSON.stringify(st);
  try { localStorage.setItem(CHAVE_ESTADO, txt); } catch (e) {}
  try { history.replaceState(null, "", "#" + encodeURIComponent(txt)); } catch (e) {}
}
function salvarDepois(){ clearTimeout(esperaSalvar); esperaSalvar = setTimeout(salvar, 300); }
function restaurar(){
  let st = null;
  try { if (location.hash.length > 1) st = JSON.parse(decodeURIComponent(location.hash.slice(1))); } catch (e) {}
  if (!st) { try { st = JSON.parse(localStorage.getItem(CHAVE_ESTADO) || "null"); } catch (e) {} }
  if (!st) return;
  const ip = DADOS.projetos.findIndex(p => p.nome === st.p);
  if (ip < 0) return;
  projAtual = ip;
  const vista = DADOS.projetos[ip].vistas.find(v => v.id === st.v);
  if (vista) {
    vistaAtual = st.v;
    if (st.r && DADOS.nos[st.r] && vista.nos.includes(st.r)) redeAberta = st.r;
    if (st.vb && [st.vb.x, st.vb.y, st.vb.w, st.vb.h].every(Number.isFinite)) vbRestaurar = st.vb;
  }
}
document.getElementById("gerado").textContent = DADOS.gerado_em;
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const svg = document.getElementById("grafo"), dica = document.getElementById("dica"), main = document.querySelector("main");
const VID = i => { const v = DADOS.videos[i]; return {id: v[0], titulo: v[1], canal: v[2], foto: v[3]}; };
const miniatura = v => `https://i.ytimg.com/vi/${encodeURIComponent(v.id)}/mqdefault.jpg`;
// a imagem: o 1º screenshot da caminhada (se o vídeo foi assistido) ou a miniatura do YouTube; sem nenhuma, some
const img = v => `<img src="${esc(v.foto || miniatura(v))}" data-mini="${esc(miniatura(v))}" alt=""
  onerror="if(this.dataset.tentou||this.src===this.dataset.mini){this.style.display='none'}else{this.dataset.tentou=1;this.src=this.dataset.mini}">`;

function abas(){
  const el = document.getElementById("abas"); el.innerHTML = "";
  DADOS.projetos.forEach((p, i) => {
    const b = document.createElement("button"); b.textContent = p.nome; b.className = i === projAtual ? "on" : "";
    b.onclick = () => { projAtual = i; vistaAtual = null; redeAberta = null; abas(); lista(); }; el.appendChild(b);
  });
}
function lista(){
  const el = document.getElementById("lista"); el.innerHTML = "";
  const p = DADOS.projetos[projAtual];
  if (!p.vistas.length){ el.innerHTML = '<div class="sub">nada coletado ainda</div>'; svg.innerHTML = ""; return; }
  let grupo = null;
  p.vistas.forEach(v => {
    const g = v.inteiro ? "juntos" : v.fonte;
    if (g !== grupo){ grupo = g; const h = document.createElement("div"); h.className = "grupo"; h.textContent = g; el.appendChild(h); }
    const b = document.createElement("button"); b.className = "vista" + (vistaAtual === v.id ? " on" : "");
    const reais = v.nos.filter(id => !DADOS.nos[id].fora && !DADOS.nos[id].raiz).length;
    const foraN = v.nos.filter(id => DADOS.nos[id].fora).length;
    b.innerHTML = `${esc(v.titulo)}<small>${reais} clusters${foraN ? ` (+${foraN} fora)` : ""} · ${v.videos} vídeos${v.termo ? " · " + esc(v.termo) : ""}</small>`;
    b.onclick = () => { vistaAtual = v.id; redeAberta = null; lista(); }; el.appendChild(b);
  });
  if (!vistaAtual){ vistaAtual = p.vistas[0].id; return lista(); }
  desenhar();
}
function desenhar(){
  const v = DADOS.projetos[projAtual].vistas.find(x => x.id === vistaAtual);
  svg.innerHTML = ""; document.getElementById("leg").innerHTML = ""; dica.style.display = "none";
  document.getElementById("voltar").style.display = redeAberta ? "block" : "none";
  if (redeAberta) { rede(DADOS.nos[redeAberta], v); salvar(); return; }
  document.getElementById("titulo").textContent = `${DADOS.projetos[projAtual].nome} — ${v.titulo}`;
  if (v.modo === "arvore") arvore(v); else forca(v);
  salvar();
}
document.getElementById("voltar").onclick = () => { redeAberta = null; desenhar(); };

// ---------- zoom e arrasto do fundo (viewBox)
let vb = null;
function prepararZoom(x0, y0, w, h){
  // nunca mais que 1,3x (com poucos nós, tudo ficaria enorme)
  const k = Math.max(1, svg.clientWidth / 1.3 / w, svg.clientHeight / 1.3 / h);
  const cx = x0 + w / 2, cy = y0 + h / 2; w *= k; h *= k;
  vb = {x: cx - w / 2, y: cy - h / 2, w, h};
  if (vbRestaurar) { vb = vbRestaurar; vbRestaurar = null; }      // depois de recarregar: o zoom de antes
  aplicar();
}
function aplicar(){ svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`); salvarDepois(); }
svg.addEventListener("wheel", ev => { if (!vb) return; ev.preventDefault();
  const r = svg.getBoundingClientRect(), fx = (ev.clientX - r.left) / r.width, fy = (ev.clientY - r.top) / r.height;
  const k = ev.deltaY > 0 ? 1.15 : 1 / 1.15, nw = vb.w * k, nh = vb.h * k;
  vb.x += (vb.w - nw) * fx; vb.y += (vb.h - nh) * fy; vb.w = nw; vb.h = nh; aplicar(); }, {passive: false});
let mov = null;
svg.addEventListener("pointerdown", ev => { if (ev.target !== svg || !vb) return; mov = {x: ev.clientX, y: ev.clientY, vx: vb.x, vy: vb.y};
  svg.setPointerCapture(ev.pointerId); });
svg.addEventListener("pointermove", ev => { if (!mov) return; const r = svg.getBoundingClientRect();
  vb.x = mov.vx - (ev.clientX - mov.x) * vb.w / r.width; vb.y = mov.vy - (ev.clientY - mov.y) * vb.h / r.height; aplicar(); });
svg.addEventListener("pointerup", () => { mov = null; });

function moverDica(ev){
  const r = main.getBoundingClientRect(); let x = ev.clientX - r.left + 16, y = ev.clientY - r.top + 16;
  if (x + dica.offsetWidth > r.width - 8) x = ev.clientX - r.left - dica.offsetWidth - 16;
  if (y + dica.offsetHeight > r.height - 8) y = Math.max(8, r.height - dica.offsetHeight - 8);
  dica.style.left = Math.max(8, x) + "px"; dica.style.top = y + "px";
}
function dicaCluster(n, inteiro){
  const vid = (i, r) => { const x = VID(i); return `${r ? `<div class="r">${r}</div>` : ""}<div class="v">${img(x)}<div>${esc(x.titulo)} <span>— ${esc(x.canal || "canal ?")}</span></div></div>`; };
  dica.innerHTML = `<b>${esc(n.nome)}</b>${inteiro && !n.raiz ? " · " + esc(n.dia) : ""}
    <div class="m">${n.tamanho} vídeos${n.canal ? ` · canal mais comum: ${esc(n.canal)} (${Math.round(100 * n.frac_canal)}%)` : ""}${n.assistidos ? ` · ${n.assistidos} assistidos` : ""}${n.extra ? "<br>" + esc(n.extra) : ""}</div>
    ${n.centrais.length ? `<div class="r">${n.centrais.length} mais centrais</div>` : ""}${n.centrais.map(i => vid(i)).join("")}
    <div class="clique">clique para ver a rede social deste cluster</div>`;
  dica.style.display = "block";
}
function noSvg(x, y, r, cor, rotulo, visto){
  const g = document.createElementNS(NS, "g"); g.setAttribute("class", "no" + (visto ? " visto" : ""));
  g.setAttribute("transform", `translate(${x},${y})`);
  const c = document.createElementNS(NS, "circle"); c.setAttribute("r", r); c.setAttribute("fill", cor); g.appendChild(c);
  if (rotulo){ const t = document.createElementNS(NS, "text"); t.setAttribute("text-anchor", "middle"); t.setAttribute("dy", r + 13);
    t.textContent = rotulo; g.appendChild(t); }
  return g;
}
function ligarCluster(g, n, inteiro){
  g.addEventListener("mouseenter", ev => { g.classList.add("hl"); dicaCluster(n, inteiro); moverDica(ev); });
  g.addEventListener("mousemove", moverDica);
  g.addEventListener("mouseleave", () => { g.classList.remove("hl"); dica.style.display = "none"; });
  g.addEventListener("click", () => { redeAberta = n.id; desenhar(); });
}

// ---------- hierarquico: árvore (os dias lado a lado no topo)
function arvore(v){
  const nos = v.nos.map(id => DADOS.nos[id]);
  document.getElementById("descr").textContent = `${v.inteiro ? "os dias lado a lado; " : ""}` + (DADOS.projetos[projAtual].nome === "clusters"
    ? "de cima para baixo: a rede inicial, os grupos dela e, embaixo de cada um, os grupos novos que a caminhada dele achou · tamanho = nº de vídeos"
    : "de cima para baixo: a rede inicial e os clusters em que ela se dividiu · tamanho = nº de vídeos");
  const filhos = {}; nos.forEach(n => { if (n.pai) (filhos[n.pai] = filhos[n.pai] || []).push(n); });
  const raizes = nos.filter(n => !n.pai);
  const pos = {}; let folha = 0;
  const DX = 70, DY = 110;
  function por(n, prof){
    const fs = filhos[n.id] || [];
    if (!fs.length){ pos[n.id] = {x: folha++ * DX, y: prof * DY}; return pos[n.id].x; }
    const xs = fs.map(f => por(f, prof + 1)); pos[n.id] = {x: (Math.min(...xs) + Math.max(...xs)) / 2, y: prof * DY}; return pos[n.id].x;
  }
  raizes.forEach((r, i) => { if (i) folha += 1; por(r, 0); });
  const maxT = Math.max(...nos.filter(n => !n.raiz).map(n => n.tamanho), 1);
  const raio = n => n.raiz ? 16 : 5 + 17 * Math.sqrt(n.tamanho / maxT);
  // cor: o ramo de cima (1, 2, 3...) de cada dia
  const ramo = n => { let x = n; while (x.pai && DADOS.nos[x.pai] && DADOS.nos[x.pai].pai) x = DADOS.nos[x.pai]; return x.raiz ? null : x.nome.split(".")[0]; };
  const cores = {}; nos.forEach(n => { const k = ramo(n); if (k !== null && !n.fora && !(k in cores)) cores[k] = PALETA[Object.keys(cores).length % PALETA.length]; });
  if (nos.some(n => n.fora)) document.getElementById("leg").innerHTML += `<span><i style="background:${CINZA};opacity:.5"></i>fora: não entrou em nenhum filho</span>`;
  Object.entries(cores).forEach(([k, c]) => document.getElementById("leg").innerHTML += `<span><i style="background:${c}"></i>ramo ${esc(k)}</span>`);
  nos.forEach(n => { if (!n.pai || !pos[n.pai]) return; const a = pos[n.pai], b = pos[n.id];
    const p = document.createElementNS(NS, "path"); p.setAttribute("class", "ramo");
    p.setAttribute("stroke-width", (0.8 + 3 * Math.sqrt(n.tamanho / maxT)).toFixed(2));
    p.setAttribute("d", `M${a.x},${a.y} C${a.x},${(a.y + b.y) / 2} ${b.x},${(a.y + b.y) / 2} ${b.x},${b.y}`); svg.appendChild(p); });
  nos.forEach(n => { const p = pos[n.id];
    const g = noSvg(p.x, p.y, raio(n), n.raiz || n.fora ? CINZA : cores[ramo(n)], n.raiz ? n.dia_curto : n.nome, false);
    if (n.fora) g.classList.add("fora");
    svg.appendChild(g); ligarCluster(g, n, v.inteiro); });
  const xs = Object.values(pos).map(p => p.x), ys = Object.values(pos).map(p => p.y);
  const W = svg.clientWidth, H = svg.clientHeight, x0 = Math.min(...xs) - 60, x1 = Math.max(...xs) + 60, y0 = -70, y1 = Math.max(...ys) + 60;
  const w = Math.max(x1 - x0, (y1 - y0) * W / H), h = w * H / W;
  prepararZoom((x0 + x1) / 2 - w / 2, y0, w, Math.max(h, y1 - y0));
}

// ---------- forças (clusters do projeto clusters; a rede de um cluster)
function layout(pts, ares, W, H, iters){
  const maxF = Math.max(...ares.map(a => a.f), 1e-9);
  const rep = 2600 * Math.min(1, 60 / pts.length);
  for (let it = 0; it < iters; it++){
    const t = 1 - it / iters;
    for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++){
      const a = pts[i], b = pts[j]; let dx = b.x - a.x, dy = b.y - a.y; const d2 = dx * dx + dy * dy + 0.01, d = Math.sqrt(d2);
      const min = a.r + b.r + 6; const f = rep / d2 + (d < min ? (min - d) * 0.5 : 0);
      dx /= d; dy /= d; a.vx -= dx * f; a.vy -= dy * f; b.vx += dx * f; b.vy += dy * f;
    }
    ares.forEach(e => { const a = pts[e.a], b = pts[e.b]; const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
      const alvo = a.r + b.r + 20 + 80 * (1 - e.f / maxF), f = (d - alvo) * 0.03 * (0.3 + e.f / maxF);
      a.vx += dx / d * f; a.vy += dy / d * f; b.vx -= dx / d * f; b.vy -= dy / d * f; });
    pts.forEach(n => { n.vx += (W / 2 - n.x) * 0.006; n.vy += (H / 2 - n.y) * 0.006;
      n.x += Math.max(-20, Math.min(20, n.vx * t)); n.y += Math.max(-20, Math.min(20, n.vy * t)); n.vx *= 0.5; n.vy *= 0.5; });
  }
  return maxF;
}
function enquadrar(pts){
  const W = svg.clientWidth, H = svg.clientHeight;
  const xs = pts.map(n => n.x), ys = pts.map(n => n.y);
  const x0 = Math.min(...xs) - 70, x1 = Math.max(...xs) + 70, y0 = Math.min(...ys) - 90, y1 = Math.max(...ys) + 60;
  let w = x1 - x0, h = y1 - y0; if (w / h < W / H) w = h * W / H; else h = w * H / W;
  prepararZoom((x0 + x1) / 2 - w / 2, (y0 + y1) / 2 - h / 2, w, h);
}
function desenharArestas(pts, ares, maxF){
  return ares.map(e => { const l = document.createElementNS(NS, "line"); l.setAttribute("class", "aresta");
    l.setAttribute("stroke-width", (0.5 + 3.5 * e.f / maxF).toFixed(2)); l.setAttribute("stroke-opacity", (0.2 + 0.6 * e.f / maxF).toFixed(2));
    const a = pts[e.a], b = pts[e.b]; l.setAttribute("x1", a.x); l.setAttribute("y1", a.y); l.setAttribute("x2", b.x); l.setAttribute("y2", b.y);
    svg.appendChild(l); return l; });
}
function forca(v){
  const nos = v.nos.map(id => DADOS.nos[id]);
  document.getElementById("descr").textContent = `${nos.length} clusters, ${v.videos} vídeos · tamanho = nº de vídeos · ligação = comentaristas em comum`;
  const W = svg.clientWidth, H = svg.clientHeight;
  const cores = {}; nos.forEach(n => { const k = v.inteiro ? n.dia : ""; if (!(k in cores)) cores[k] = PALETA[Object.keys(cores).length % PALETA.length]; });
  if (v.inteiro) Object.entries(cores).forEach(([k, c]) => document.getElementById("leg").innerHTML += `<span><i style="background:${c}"></i>${esc(k)}</span>`);
  const maxT = Math.max(...nos.map(n => n.tamanho), 1);
  const pts = nos.map((n, i) => ({n, r: 6 + 26 * Math.sqrt(n.tamanho / maxT), x: W / 2 + Math.cos(i * 2.4) * 40 * Math.sqrt(i + 1),
    y: H / 2 + Math.sin(i * 2.4) * 40 * Math.sqrt(i + 1), vx: 0, vy: 0}));
  const idx = Object.fromEntries(nos.map((n, i) => [n.id, i]));
  const ares = (v.ligacoes || []).filter(l => l.de in idx && l.para in idx).map(l => ({a: idx[l.de], b: idx[l.para], f: l.forca}));
  const maxF = layout(pts, ares, W, H, 400);
  desenharArestas(pts, ares, maxF);
  pts.forEach(p => { const g = noSvg(p.x, p.y, p.r, cores[v.inteiro ? p.n.dia : ""], v.inteiro ? `${p.n.nome} · ${p.n.dia_curto}` : p.n.nome, false);
    svg.appendChild(g); ligarCluster(g, p.n, v.inteiro); });
  enquadrar(pts);
}

// ---------- a rede social de um cluster
function rede(n, v){
  const R = n.rede;
  document.getElementById("titulo").textContent = `rede do cluster ${n.nome}${v.inteiro && !n.raiz ? " · " + n.dia : ""}`;
  document.getElementById("descr").textContent = `${R.v.length}${R.total > R.v.length ? " de " + R.total + " (os mais ligados)" : ""} vídeos · `
    + `nó = vídeo (tamanho = comentaristas) · ligação = comentaristas em comum (3 mais fortes de cada) · contorno grosso = assistido`;
  const W = svg.clientWidth, H = svg.clientHeight;
  // cor: o filho do cluster (hierarquico) ou o canal (os 8 mais comuns)
  let corDe, legenda = [];
  if (R.filhos.length){
    corDe = i => R.g[i] >= 0 ? PALETA[R.g[i] % PALETA.length] : CINZA;
    legenda = R.filhos.map((f, k) => [PALETA[k % PALETA.length], f]).concat([[CINZA, "em nenhum filho"]]);
  } else {
    const cont = {}; R.v.forEach(i => { const c = VID(i).canal || "?"; cont[c] = (cont[c] || 0) + 1; });
    const top = Object.entries(cont).sort((a, b) => b[1] - a[1]).slice(0, 8).map(x => x[0]);
    corDe = i => { const k = top.indexOf(VID(R.v[i]).canal || "?"); return k >= 0 ? PALETA[k] : CINZA; };
    legenda = top.map((c, k) => [PALETA[k], `${c} (${cont[c]})`]).concat(Object.keys(cont).length > 8 ? [[CINZA, "outros canais"]] : []);
  }
  document.getElementById("leg").innerHTML = legenda.map(([c, t]) => `<span><i style="background:${c}"></i>${esc(t)}</span>`).join("");
  const maxN = Math.max(...R.n, 1);
  const pts = R.v.map((vi, i) => ({i, r: 3 + 9 * Math.sqrt(R.n[i] / maxN), x: W / 2 + Math.cos(i * 2.4) * 12 * Math.sqrt(i + 1),
    y: H / 2 + Math.sin(i * 2.4) * 12 * Math.sqrt(i + 1), vx: 0, vy: 0}));
  const ares = R.e.map(([a, b, f]) => ({a, b, f}));
  const maxF = layout(pts, ares, W, H, pts.length > 250 ? 200 : 320);
  desenharArestas(pts, ares, maxF);
  pts.forEach(p => { const g = noSvg(p.x, p.y, p.r, corDe(p.i), "", R.w[p.i]); svg.appendChild(g);
    g.addEventListener("mouseenter", ev => { g.classList.add("hl"); const x = VID(R.v[p.i]);
      dica.innerHTML = `<div class="v grande">${img(x)}<div><b>${esc(x.titulo)}</b><br><span>${esc(x.canal || "canal ?")}</span></div></div>
        <div class="m">${R.n[p.i]} comentaristas${R.w[p.i] ? " · assistido por uma caminhada" : ""}${R.filhos.length && R.g[p.i] >= 0 ? " · cluster " + esc(R.filhos[R.g[p.i]]) : ""}</div>`;
      dica.style.display = "block"; moverDica(ev); });
    g.addEventListener("mousemove", moverDica);
    g.addEventListener("mouseleave", () => { g.classList.remove("hl"); dica.style.display = "none"; });
    g.addEventListener("click", () => window.open(`https://www.youtube.com/watch?v=${encodeURIComponent(VID(R.v[p.i]).id)}`, "_blank"));
  });
  enquadrar(pts);
}
// Mudança de tamanho da janela: o desenho já se ajusta sozinho (viewBox). Só redesenha se o
// tamanho mudar MUITO (ex.: girar o celular) e depois que parar de mudar: painéis que
// mudam de tamanho de leve a todo instante redesenhariam (e "recarregariam") sem parar
let tamDesenho = [svg.clientWidth, svg.clientHeight], esperaResize = null;
window.addEventListener("resize", () => {
  clearTimeout(esperaResize);
  esperaResize = setTimeout(() => {
    const [w, h] = [svg.clientWidth, svg.clientHeight];
    if (Math.abs(w - tamDesenho[0]) > 200 || Math.abs(h - tamDesenho[1]) > 200){ tamDesenho = [w, h]; desenhar(); }
  }, 400);
});
restaurar(); abas(); lista();
</script>
</body>
</html>
"""


def main():
    saida = sys.argv[1] if len(sys.argv) > 1 else os.path.join(caminhos.ANALISE, "visualizacao.html")
    dados = montar(os.path.dirname(os.path.abspath(saida)))
    html = PAGINA.replace("__DADOS__", json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
                          .replace("</", "<\\/"))
    with open(saida, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Pronto: {saida} ({len(dados['nos'])} clusters, {len(dados['videos'])} vídeos, "
          f"{len(html) / 1e6:.1f} MB). Abra no navegador.")


if __name__ == "__main__":
    main()
