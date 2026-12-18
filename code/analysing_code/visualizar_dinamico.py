# -*- coding: utf-8 -*-
"""
visualizar_dinamico.py: a página (HTML) das caminhadas de verdade do projeto dynamic, round a
round, com um controle de tempo. Dois grafos lado a lado:

  grafo da caminhada (esquerda)   uma fileira por direção (1, 1.1, 2, ...); nó = um round de
                                  uma conta (cor = conta/país); aresta cheia = o clique de um
                                  round para o próximo. Cada direção começa num "toco" (círculo
                                  vazado) ligado por uma aresta PONTILHADA ao nó do round em que
                                  ela apareceu (birth: verde; split: laranja; round 0: cinza, da
                                  raiz). Direção FEITA (RODADAS_FEITA continues seguidos): a fileira fica
                                  VERMELHA a partir do round em que fechou. Morta / absorvida /
                                  sem saída: cinza claro.
  grafo dos vídeos (direita)      cada ponto é um vídeo (posição fixa: layout do grafo final);
                                  cor = a direção do cluster dele naquele reagrupamento; contorno
                                  = entrou no grafo neste passo; anel vermelho = assistido neste
                                  passo. Clique num ponto, num toco ou na legenda: só aquele cluster.

O tempo (a régua) anda por REAGRUPAMENTO (dinamico.processar). O estado salvo
(estado.json) só guarda o último; os anteriores são REFEITOS aqui com o próprio dinamico.py
(mesma ordem de entrada dos vídeos e partida quente: o mesmo Leiden), a partir do tamanho do
grafo que cada round gravou no CSV da caminhada (videos_rede_dinamica) e, nas caminhadas
novas, do número do reagrupamento (rodada_dinamica). Sem a coluna rodada_dinamica (CSVs
antigos), reagrupamentos que não acrescentaram vídeo nenhum se juntam ao anterior. O
refeito fica guardado (refeito.pkl) e só os reagrupamentos novos são calculados na próxima vez.

As direções, os status e quando fecharam vêm do estado de verdade; birth/split e o round em
que nasceram, do refeito (o programa avisa se algum rótulo não bater).

Uso (de qualquer pasta):
    python3 analysing_code/visualizar_dinamico.py              # o último dia
    python3 analysing_code/visualizar_dinamico.py --dia 1
    python3 analysing_code/visualizar_dinamico.py --refazer    # ignora o refeito.pkl

Saída: data_analysed/analyse-dynamic/dia<d>/caminhadas.html (abra no navegador).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import hashlib
import json
import pickle
import random
import re
import time
from collections import Counter, defaultdict

import comentarios
import dinamico as D

try:
    from coletor_rapido import K_COMENTARIOS
except Exception:                                   # sem as dependências da coleta: o mesmo valor
    K_COMENTARIOS = 1500

ap = argparse.ArgumentParser()
ap.add_argument("--dia", help="o dia (padrão: o último com caminhadas dinâmicas)")
ap.add_argument("--pasta", default="dynamic", help="a pasta do projeto em data_pure/")
ap.add_argument("--comentarios", help="outra pasta de cache de comentários (testes)")
ap.add_argument("--saida", help="onde gravar (padrão: data_analysed/analyse-dynamic/dia<d>)")
ap.add_argument("--refazer", action="store_true", help="refaz todos os reagrupamentos (ignora refeito.pkl)")
args = ap.parse_args()
if args.comentarios:
    comentarios.COMENTARIOS_DIR = args.comentarios

_aut = {}


def autores(v):
    """Como caminhada_eleicoes._comentaristas: os K primeiros do cache."""
    if v not in _aut:
        lista = (comentarios.carregar(v) or {}).get("comentarios", [])[:K_COMENTARIOS]
        _aut[v] = {c["autor"] for c in lista if c.get("autor")}
    return _aut[v]


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- leitura
def carregar():
    with open(os.path.join(args.pasta, "estado.json"), encoding="utf-8") as f:
        est = json.load(f)
    dias = [d for d, x in est.get("dias", {}).items() if x.get("dinamico")]
    if not dias:
        sys.exit(f"nenhum dia com caminhada dinâmica em {args.pasta}/estado.json")
    d = args.dia or max(dias, key=int)
    if d not in dias:
        sys.exit(f"o dia {d} não tem caminhada dinâmica (dias: {', '.join(sorted(dias, key=int))})")
    E = est["dias"][d]["dinamico"]

    linhas, titulos = [], {}
    for arq in sorted(glob.glob(os.path.join(args.pasta, f"caminhada_*_{d}_dynamic_*.csv"))):
        nome = os.path.basename(arq)[:-4]
        m = re.match(rf"caminhada_.+?_{re.escape(d)}_dynamic_(.+)_([^_]+)$", nome)
        if not m or m.group(1).endswith("INCOMPLETA"):
            continue
        rotulo, perfil = m.group(1), m.group(2)
        with open(arq, newline="", encoding="utf-8") as f:
            for i, r in enumerate(csv.DictReader(f)):
                if not r.get("video_id"):
                    continue
                linhas.append({"arquivo": nome, "criterio": rotulo, "perfil": perfil, "i": i,
                               "passo": _int(r.get("passo")), "timestamp": r.get("timestamp") or "",
                               "video": r["video_id"], "direcao": r.get("direcao") or rotulo,
                               "tam": _int(r.get("videos_rede_dinamica")),
                               "rodada": _int(r.get("rodada_dinamica")),
                               "motivo": r.get("motivo_dinamico") or "", "aberto_por": r.get("aberto_por") or ""})
                if r.get("titulo"):
                    titulos[r["video_id"]] = [r["titulo"], r.get("canal") or ""]
    for arq in glob.glob(os.path.join(args.pasta, f"recomendacoes_*_{d}_dynamic_*.csv")):
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("video_id") and r.get("titulo") and r["video_id"] not in titulos:
                    titulos[r["video_id"]] = [r["titulo"], r.get("canal") or ""]
    linhas.sort(key=lambda r: (r["timestamp"], r["arquivo"], r["i"]))
    return d, est["dias"][d], E, linhas, titulos


# ---------------------------------------------------------------- os passos (reagrupamentos)
def passos_do_tempo(E, linhas):
    """[(tamanho do grafo, rodada ou None)], o passo 0 = a rede inicial."""
    ordem = E["ordem"]
    iniciais = set(E.get("paises_iniciais") or {})
    n0 = 0
    if iniciais:
        while n0 < len(ordem) and ordem[n0] in iniciais:
            n0 += 1
    if not n0:                                    # sem a rede inicial no estado: o menor tamanho gravado
        tams = [r["tam"] for r in linhas if r["tam"]]
        n0 = min(tams) if tams else len(ordem)
        print(f"  aviso: o estado não diz quais vídeos eram da rede inicial; usando {n0} (aproximado)")
    por_tam = defaultdict(set)
    for r in linhas:
        if r["tam"] and r["tam"] >= n0:
            por_tam[min(r["tam"], len(ordem))].add(r["rodada"])
    passos = [(n0, 0)]
    for tam in sorted(por_tam):
        rs = sorted(x for x in por_tam[tam] if x)
        if rs:
            passos += [(tam, x) for x in rs]
        elif tam > n0:
            passos.append((tam, None))
    if passos[-1][0] < len(ordem):                # o último reagrupamento ainda sem linha no CSV
        passos.append((len(ordem), E.get("rodada")))
    return passos


def refazer(E, passos, saida):
    """Roda dinamico.iniciar + dinamico.processar em cada passo; o que já foi calculado antes
    (mesmos passos no começo) vem do refeito.pkl."""
    ordem = E["ordem"]
    arq = os.path.join(saida, "refeito.pkl")
    assin = hashlib.sha1(json.dumps([D.GAMMA, D.THETA, D.TAM_MIN, D.TAM_MIN_CASAR, D.RODADAS_MORTE,
                                     ordem[:passos[0][0]]]).encode()).hexdigest()
    guardado = None
    if os.path.isfile(arq) and not args.refazer:
        with open(arq, "rb") as f:
            guardado = pickle.load(f)
        if guardado.get("assin") != assin or "pontos" not in guardado:
            guardado = None
    feitos, estado, rede = [], None, None
    pontos = {}                                   # {passo: estado em JSON}: a cada 20 e o último
    if guardado:
        n = 0
        while (n < len(guardado["passos"]) and n < len(passos) and guardado["passos"][n] == passos[n]
               and guardado["ordem"][:passos[n][0]] == ordem[:passos[n][0]]):
            n += 1
        base = max((i for i in guardado["pontos"] if i < n), default=None)
        if base is not None:
            feitos = guardado["resultados"][:base + 1]
            pontos = {i: e for i, e in guardado["pontos"].items() if i <= base}
            estado = json.loads(pontos[base])
            rede = D.Rede()
            rede.adicionar(ordem[:passos[base][0]], autores)
            print(f"  {base + 1} de {len(passos)} reagrupamentos já refeitos antes (refeito.pkl)")
    t0 = time.time()
    if not feitos:
        estado, rede = D.iniciar(ordem[:passos[0][0]], autores)
        feitos.append(_foto(estado, None, rede))
        pontos[0] = json.dumps(estado)
    for i in range(len(feitos), len(passos)):
        tam, _ = passos[i]
        antes = len(rede.ordem)
        estado["lote_pendente"] = [{"perfil": "_refeito", "direcao": None, "assistido": "",
                                    "lote": ordem[antes:tam], "caminho": []}]
        r = D.processar(estado, rede, autores)
        if len(rede.ordem) != tam:
            print(f"  aviso: passo {i}: o grafo refeito tem {len(rede.ordem)} vídeos, o gravado {tam} "
                  f"(comentários do cache mudaram?)")
        feitos.append(_foto(estado, r, rede))
        if i % 20 == 0 or i == len(passos) - 1:
            pontos[i] = json.dumps(estado)
        if i % 10 == 0 or i == len(passos) - 1:
            print(f"  reagrupamento {i}/{len(passos) - 1}: {len(rede.ordem)} vídeos, "
                  f"{r['info'].get('clusters')} clusters [{time.time() - t0:.0f} s]")
    with open(arq + ".tmp", "wb") as f:
        pickle.dump({"assin": assin, "passos": passos, "ordem": ordem, "resultados": feitos,
                     "pontos": {i: e for i, e in pontos.items() if i % 20 == 0 or i == len(passos) - 1}}, f)
    os.replace(arq + ".tmp", arq)
    return feitos, estado, rede


def _foto(estado, r, rede):
    rot = estado.get("rotulos") or {}
    memb = {v: rot.get(str(k), f"c{k}") for v, k in estado["particao"].items()}
    criadas = [{"rotulo": x, "tipo": estado["direcoes"][x]["tipo"], "pai": estado["direcoes"][x]["pai"]}
               for x in (r["criadas"] if r else sorted(estado["direcoes"], key=D.chave_rotulo))]
    eventos = []
    if r:
        for k, e in sorted(r["eventos"].items()):
            if e["tipo"] != "continue":
                eventos.append({"n": e["n"], "tipo": e["tipo"], "de": e.get("de_direcoes") or [],
                                "sim": e.get("sim") or {}, "direcao": e.get("direcao")})
    com = Counter(c["evento"] for c in (r or {}).get("comunidades", {}).values())
    fechadas = [{"rotulo": x, "status": estado["direcoes"][x]["status"]} for x in (r or {}).get("fechadas", [])]
    info = (r or {}).get("info", {})
    return {"memb": memb, "n": len(rede.ordem), "criadas": criadas, "eventos": eventos,
            "mortes": com.get("death", 0), "fechadas": fechadas,
            "clusters": len(set(estado["particao"].values())), "ari": info.get("ari_anterior")}


# ---------------------------------------------------------------- layout dos vídeos
def layout(rede):
    """Posição fixa por vídeo: o grafo final com as 8 ligações mais fortes de cada um."""
    nos = list(rede.ordem)
    idx = {v: i for i, v in enumerate(nos)}
    pares = set()
    for v in nos:
        for u, _ in sorted(rede.viz[v].items(), key=lambda x: (-x[1], x[0]))[:8]:
            pares.add((min(idx[u], idx[v]), max(idx[u], idx[v])))
    pares = sorted(pares)
    pesos = [rede.viz[nos[i]][nos[j]] for i, j in pares]
    if not nos:
        return [], []
    import igraph
    random.seed(0)
    igraph.set_random_number_generator(random)
    gi = igraph.Graph(n=len(nos), edges=pares)
    xy = [tuple(p) for p in gi.layout_fruchterman_reingold(weights=pesos or None, niter=1000)]
    xs, ys = [p[0] for p in xy], [p[1] for p in xy]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pos = [[round((x - x0) / ((x1 - x0) or 1), 4), round((y - y0) / ((y1 - y0) or 1), 4)] for x, y in xy]
    return pos, [list(p) for p in pares]


# ---------------------------------------------------------------- juntar tudo
def montar(d, dia, E, linhas, titulos, passos, feitos, rede):
    T = len(passos) - 1
    ordem = E["ordem"][:len(rede.ordem)]
    # o passo de cada linha (round de uma conta)
    passo_de = {}
    for i, (tam, rod) in enumerate(passos):
        passo_de.setdefault((tam, rod), i)
        passo_de.setdefault((tam, None), i)
    rod_passo = {rod: i for i, (_, rod) in enumerate(passos) if rod is not None}
    ultimo = 0
    for r in linhas:
        p = rod_passo.get(r["rodada"]) if r["rodada"] else None
        if p is None and r["tam"]:
            p = passo_de.get((min(r["tam"], len(E["ordem"])), r["rodada"]),
                             passo_de.get((min(r["tam"], len(E["ordem"])), None)))
        r["t"] = p
    # sem tamanho (o cálculo falhou): o passo do round anterior da mesma caminhada
    por_arq = defaultdict(list)
    for r in linhas:
        por_arq[r["arquivo"]].append(r)
    for rs in por_arq.values():
        ultimo = 0
        for r in rs:
            if r["t"] is None:
                r["t"] = ultimo
            ultimo = r["t"]

    # as direções: criadas no refeito (passo, tipo); status e fechamento do estado de verdade
    nasc = {}
    for t, f in enumerate(feitos):
        for c in f["criadas"]:
            nasc.setdefault(c["rotulo"], (t, c["tipo"], c["pai"]))
    fech_ref = {c["rotulo"]: (t, c["status"]) for t, f in enumerate(feitos) for c in f["fechadas"]}
    R = max(E.get("rodada") or 1, 1)
    def de_rodada(x):
        if x is None:
            return None
        return rod_passo.get(x, min(T, round(x * T / R)))
    # births ainda em prova (provisoria) ou que não passaram nela (descartada) não viram
    # caminhada: ficam fora do grafo das caminhadas (os vídeos deles seguem no da direita)
    EM_PROVA = ("provisoria", "descartada")
    sem_par = [r for r, x in E["direcoes"].items() if r not in nasc and x["status"] not in EM_PROVA]
    if sem_par:
        print(f"  aviso: {len(sem_par)} direção(ões) do estado não apareceram no refeito "
              f"({', '.join(sorted(sem_par, key=D.chave_rotulo)[:8])}...): nascimento pelo nº do round")
    ultimo_da = defaultdict(lambda: -1)
    rounds_da = Counter()
    for r in linhas:
        ultimo_da[r["criterio"]] = max(ultimo_da[r["criterio"]], r["t"])
        rounds_da[r["criterio"]] += 1
    direcoes = []
    for rot, x in E["direcoes"].items():
        if x["status"] in EM_PROVA:
            continue
        t_nasc, tipo, pai = nasc.get(rot, (de_rodada(x.get("criada", 0)), x.get("tipo"), x.get("pai")))
        t_fech = None
        if x.get("fechada") is not None:
            if x["status"] in ("feita", "sem_saida") and ultimo_da[rot] >= 0:
                t_fech = ultimo_da[rot]            # fechou no reagrupamento do último round dela
            elif rot in fech_ref and fech_ref[rot][1] == x["status"]:
                t_fech = fech_ref[rot][0]
            else:
                t_fech = de_rodada(x["fechada"])
            t_fech = max(t_fech, t_nasc or 0)
        cam = x.get("caminho") or []
        direcoes.append({"rotulo": rot, "tipo": x.get("tipo") or tipo, "pai": x.get("pai"), "t": t_nasc or 0,
                         "origem": cam[-1] if len(cam) > 1 else None, "status": x["status"], "fechada": t_fech,
                         "motivo": x.get("motivo") or "", "perfil": x.get("perfil"),
                         "rounds": rounds_da.get(rot, 0)})
    direcoes.sort(key=lambda x: D.chave_rotulo(x["rotulo"]))

    # vídeos: índice global, memb por passo em diferenças
    idx = {v: i for i, v in enumerate(ordem)}
    rotulos, rid = [], {}
    def lab(x):
        if x not in rid:
            rid[x] = len(rotulos)
            rotulos.append(x)
        return rid[x]
    memb, ant = [], {}
    for f in feitos:
        atual = {idx[v]: lab(k) for v, k in f["memb"].items() if v in idx}
        dif = [[i, k] for i, k in atual.items() if ant.get(i) != k] + [[i, -1] for i in ant if i not in atual]
        memb.append(dif)
        ant = atual
    pos, lig = layout(rede)
    assistidos = {r["video"] for r in linhas}
    contas = E.get("contas") or {}
    raiz = (dia.get("semente") or {}).get("video_id") or (E["ordem"][0] if E["ordem"] else None)
    vids_info = [titulos.get(v, ["", ""]) for v in ordem]
    return {
        "dia": d, "gamma": D.GAMMA, "theta": D.THETA, "feita_em": D.RODADAS_FEITA, "morte": D.RODADAS_MORTE,
        "passos": [{"n": f["n"], "rodada": passos[t][1], "clusters": f["clusters"], "ari": f["ari"],
                    "eventos": f["eventos"], "mortes": f["mortes"],
                    "fechadas": [c["rotulo"] for c in f["fechadas"]]} for t, f in enumerate(feitos)],
        "direcoes": direcoes, "contas": contas,
        "raiz": raiz, "titulos": {v: titulos[v] for v in {r["video"] for r in linhas} | {raiz} if v in titulos},
        "nos": [{"arq": r["arquivo"], "crit": r["criterio"], "perfil": r["perfil"], "passo": r["passo"],
                 "t": r["t"], "video": r["video"], "direcao": r["direcao"], "motivo": r["motivo"],
                 "aberto": r["aberto_por"], "ts": r["timestamp"]} for r in linhas],
        "videos": {"ids": ordem, "pos": pos, "lig": lig, "info": vids_info,
                   "assistido": [1 if v in assistidos else 0 for v in ordem]},
        "rotulos": rotulos, "memb": memb,
    }


PAGINA = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Caminhadas dinâmicas</title>
<style>
:root{--bg:#f7f7f5;--painel:#fff;--texto:#1d1d1f;--fraco:#6b6b70;--linha:#e3e3e0;--acento:#2f6fdf;
--feita:#d6452a;--fechada:#b9b9bd;--birth:#2aa876;--split:#d69a2a;--merge:#b05ad6;--inicial:#8a8a90;--death:#1d1d1f}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#141416;--painel:#1e1e21;--texto:#ececef;
--fraco:#9a9aa2;--linha:#2e2e33;--acento:#7aa7ff;--fechada:#55555c;--death:#ececef}}
:root[data-theme="dark"]{--bg:#141416;--painel:#1e1e21;--texto:#ececef;--fraco:#9a9aa2;--linha:#2e2e33;--acento:#7aa7ff;--fechada:#55555c;--death:#ececef}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--texto);font:13px/1.45 system-ui,sans-serif}
header{padding:12px 16px;border-bottom:1px solid var(--linha);background:var(--painel)}
h1{font-size:16px;margin:0}.sub{color:var(--fraco);font-size:12px}
.tempo{position:sticky;top:0;z-index:5;display:flex;gap:10px;align-items:center;padding:10px 16px;background:var(--painel);border-bottom:1px solid var(--linha);flex-wrap:wrap}
.tempo input[type=range]{flex:1;min-width:160px}button{font:inherit;border:1px solid var(--linha);background:transparent;color:var(--texto);border-radius:6px;padding:4px 10px;cursor:pointer}
main{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:12px 16px}
@media (max-width:900px){main{grid-template-columns:1fr}}
section{background:var(--painel);border:1px solid var(--linha);border-radius:10px;padding:10px;min-width:0}
h2{font-size:13px;margin:0 0 6px}svg{width:100%;display:block}
.leg span{display:inline-flex;align-items:center;gap:4px;margin-right:10px;font-size:11px;color:var(--fraco)}
.leg i{width:10px;height:10px;border-radius:50%;display:inline-block}
.leg b.l{display:inline-block;width:18px;border-top:2px solid;vertical-align:middle}
table{border-collapse:collapse;width:100%;font-size:11.5px}td,th{border-bottom:1px solid var(--linha);padding:3px 5px;text-align:left;vertical-align:top}
.rolar{max-height:300px;overflow:auto}.rolarw{max-height:560px;overflow:auto}.full{grid-column:1/-1}.num{font-variant-numeric:tabular-nums}
.legc{cursor:pointer}.legc.off{opacity:.35}tr.sel td{background:color-mix(in srgb,var(--acento) 14%,transparent)}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px;margin-top:8px}
.card{display:block;color:inherit;text-decoration:none;border:1px solid var(--linha);border-radius:8px;overflow:hidden;background:var(--bg)}
.card:hover{border-color:var(--acento)}.card img{width:100%;aspect-ratio:16/9;object-fit:cover;display:block;background:var(--linha)}
.card div{padding:5px 7px}.card b{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:12px;font-weight:600}
.card span{display:block;color:var(--fraco);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card em{font-style:normal;font-size:10.5px;color:var(--feita);font-weight:600}
.tip img{width:160px;aspect-ratio:16/9;object-fit:cover;display:block;margin-bottom:4px;border-radius:4px}
.tip{position:fixed;pointer-events:none;background:var(--painel);border:1px solid var(--linha);border-radius:6px;padding:6px 8px;font-size:12px;max-width:380px;display:none;z-index:9}
</style></head><body>
<header><h1>Caminhadas dinâmicas</h1><div class="sub" id="sub"></div></header>
<div class="tempo"><button id="play">▶</button><span>reagrupamento</span><input type="range" id="t" min="0" value="0"><b id="tlabel" class="num"></b><span id="tinfo" class="sub"></span></div>
<main>
<section><h2>Grafo da caminhada <span class="sub">(uma fileira por direção; nó = round de uma conta; pontilhado = direção nova)</span></h2>
<div class="leg" id="legw"></div><div class="rolarw"><svg id="gw"></svg></div><div class="leg" id="legc"></div></section>
<section><h2>Grafo dos vídeos <span class="sub" id="gvsub"></span></h2>
<div style="display:flex;gap:10px;align-items:center;margin-bottom:6px;flex-wrap:wrap"><label class="sub"><input type="checkbox" id="cliga"> ligações mais fortes</label><button id="vertudo">ver tudo</button><span class="sub">roda do mouse: zoom · arrastar: mover · clique: abrir o cluster</span><span class="sub" id="selinfo"></span></div>
<canvas id="cv" style="width:100%;height:520px;display:block;cursor:crosshair;touch-action:none"></canvas>
<div class="leg" id="legv"></div></section>
<section class="full" id="det" style="display:none"><div style="display:flex;gap:10px;align-items:baseline;flex-wrap:wrap"><h2 id="dettit" style="margin:0"></h2><span class="sub" id="detsub"></span><button id="detfechar" style="margin-left:auto">fechar</button></div>
<div class="cards" id="cards"></div><div style="margin-top:8px"><button id="detmais">mostrar mais</button></div></section>
<section><h2>Eventos por reagrupamento</h2><svg id="ge" height="170"></svg><div class="leg" id="lege"></div></section>
<section><h2>Eventos deste reagrupamento</h2><div class="rolar"><table id="tev"></table></div></section>
<section class="full"><h2>Direções</h2><div class="rolar"><table id="tdir"></table></div></section>
</main><div class="tip" id="tip"></div>
<script>
const D = __DADOS__;
const cor = t => getComputedStyle(document.documentElement).getPropertyValue('--' + t).trim() || '#999';
const NS = 'http://www.w3.org/2000/svg';
function el(tag, at, pai){const e=document.createElementNS(NS,tag);for(const k in at)e.setAttribute(k,at[k]);if(pai)pai.appendChild(e);return e}
const tip = document.getElementById('tip');
function dica(e, html){tip.innerHTML=html;tip.style.display='block';tip.style.left=Math.min(e.clientX+12,innerWidth-390)+'px';tip.style.top=(e.clientY+12)+'px'}
function semDica(){tip.style.display='none'}
const esc = s => String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const titulo = v => (D.titulos[v]||[v])[0] || v;
const chave = r => r.split('.').map(Number);
const cmpRot = (a,b)=>{const A=chave(a),B=chave(b);for(let i=0;i<Math.max(A.length,B.length);i++){if((A[i]??-1)!==(B[i]??-1))return (A[i]??-1)-(B[i]??-1)}return 0};
const T = document.getElementById('t'); T.max = D.passos.length - 1;
const nDir = D.direcoes.length, nFeitas = D.direcoes.filter(d=>d.status==='feita').length;
document.getElementById('sub').textContent = `dia ${D.dia} · CPM γ = ${D.gamma} · θ = ${D.theta} · feita com ${D.feita_em} continues · morte com ${D.morte} rounds sem casar · ${D.passos.length-1} reagrupamentos · ${D.nos.length} rounds de caminhada · ${nDir} direções (${nFeitas} feitas)`;
let selecionado = null;
let vista = {s: 1, tx: 0, ty: 0}, cvW = 0, cvH = 0;     // zoom do grafo dos vídeos
// Onde você está (reagrupamento, direção, cluster aberto, zoom, rolagem) fica no endereço (#...)
// e no navegador: recarregando a página (ou gerando de novo), ela volta para o mesmo lugar
const CHAVE = `caminhadas-dia${D.dia}`;
let esperaSalvar = null, pronto = false;
function salvar(){ if (!pronto) return;
  const t = +T.value;
  const st = {t, fim: t === +T.max, sel: selecionado, ab: aberto, mais: mostrar, liga: document.getElementById('cliga').checked,
              v: vista, y: Math.round(scrollY)};
  const txt = JSON.stringify(st);
  try { localStorage.setItem(CHAVE, txt); } catch (e) {}
  try { history.replaceState(null, '', '#' + encodeURIComponent(txt)); } catch (e) {} }
function salvarDepois(){ clearTimeout(esperaSalvar); esperaSalvar = setTimeout(salvar, 250); }
function restaurar(){ let st = null;
  try { if (location.hash.length > 1) st = JSON.parse(decodeURIComponent(location.hash.slice(1))); } catch (e) {}
  if (!st) { try { st = JSON.parse(localStorage.getItem(CHAVE) || 'null'); } catch (e) {} }
  if (!st) return null;
  const existe = r => r != null && D.direcoes.some(d => d.rotulo === r);
  if (existe(st.sel)) selecionado = st.sel;
  if (existe(st.ab)) { aberto = st.ab; mostrar = Math.max(48, +st.mais || 48); }
  if (st.v && [st.v.s, st.v.tx, st.v.ty].every(Number.isFinite)) vista = st.v;
  document.getElementById('cliga').checked = !!st.liga;
  // estava no último: fica no último (a página gerada de novo pode ter mais reagrupamentos)
  const t = st.fim ? +T.max : Math.max(0, Math.min(+T.max, +st.t || 0));
  return {t, y: +st.y || 0}; }
addEventListener('scroll', salvarDepois, {passive: true});

// ---- contas: uma cor cada
const CONTAS = [...new Set(D.nos.map(n=>n.perfil))].sort();
const PAL = ['#2f6fdf','#2aa876','#d69a2a','#b05ad6','#d6452a','#1fa3b5','#8c6d3f','#e0559a'];
const corConta = p => PAL[CONTAS.indexOf(p) % PAL.length];
document.getElementById('legc').innerHTML = CONTAS.map(p=>`<span><i style="background:${corConta(p)}"></i>${esc(p)}${D.contas[p]?' ('+esc(D.contas[p])+')':''}</span>`).join('');
document.getElementById('legw').innerHTML =
  `<span><b class="l" style="border-color:${cor('birth')};border-top-style:dotted"></b>birth</span>`+
  `<span><b class="l" style="border-color:${cor('split')};border-top-style:dotted"></b>split</span>`+
  `<span><b class="l" style="border-color:${cor('inicial')};border-top-style:dotted"></b>round 0</span>`+
  `<span><b class="l" style="border-color:${cor('acento')}"></b>caminhada</span>`+
  `<span><b class="l" style="border-color:${cor('feita')}"></b>feita</span>`+
  `<span><b class="l" style="border-color:${cor('fechada')}"></b>morta / absorvida / sem saída</span>`;

// ---- grafo da caminhada
const FILA = {}; D.direcoes.forEach((d,i)=>FILA[d.rotulo]=i);
const DIR = Object.fromEntries(D.direcoes.map(d=>[d.rotulo,d]));
for (const n of D.nos) if (!(n.crit in FILA)) { FILA[n.crit] = Object.keys(FILA).length; }
const nFilas = Object.keys(FILA).length;
// x de cada nó: o passo; rounds da mesma caminhada no mesmo passo ficam lado a lado
const XN = []; { const ult = {}; D.nos.forEach((n,i)=>{ const a = ult[n.arq]; let x = n.t; if (a!=null && x <= a) x = a + 0.35; XN[i] = x; ult[n.arq] = x; }); }
const MAXX = Math.max(1, D.passos.length-1, ...XN);
function estadoEm(d, t){ if (d.fechada!=null && d.fechada<=t) return d.status; return 'viva'; }
function desenharCaminhada(t){
  const svg = document.getElementById('gw'); svg.innerHTML='';
  const W = svg.clientWidth || 600, LH = 15, top = 30, H = top + LH*nFilas + 14; svg.setAttribute('height', H);
  const x = v => 64 + (W-80)*v/MAXX, y = f => top + LH*f;
  const raiz = [x(0)-34, 12];
  // rótulos das fileiras
  for (const [rot,f] of Object.entries(FILA)) { const d = DIR[rot]; if (d && d.t > t) continue;
    const st = d ? estadoEm(d,t) : 'viva';
    const tx = el('text',{x:4,y:y(f)+3.5,'font-size':10,fill:st==='feita'?cor('feita'):(st==='viva'?cor('texto'):cor('fraco')),style:'cursor:pointer','font-weight':selecionado===rot?700:400},svg);
    tx.textContent = rot; tx.addEventListener('click',()=>selecionar(rot)); }
  // linhas guia
  el('line',{x1:x(t),x2:x(t),y1:top-10,y2:H-6,stroke:cor('linha'),'stroke-dasharray':'2 3'},svg);
  const posNo = {}; D.nos.forEach((n,i)=>{ posNo[i] = [x(XN[i]), y(FILA[n.crit])]; });
  const toco = d => [x(d.t)+ (d.t===0? 6:0), y(FILA[d.rotulo])];
  // pontilhados: de onde a direção nasceu até o toco
  for (const d of D.direcoes) { if (d.t > t) continue;
    let o = raiz;
    if (d.origem) { let melhor = -1; D.nos.forEach((n,i)=>{ if (n.video===d.origem && n.t<=d.t && (melhor<0 || XN[i]>=XN[melhor])) melhor=i; }); if (melhor>=0) o = posNo[melhor]; }
    const [x2,y2] = toco(d); const tp = d.tipo==='split'?'split':(d.tipo==='inicial'?'inicial':'birth');
    const l = el('line',{x1:o[0],y1:o[1],x2,y2,stroke:cor(tp),'stroke-width':1.3,'stroke-dasharray':'2 3',opacity:selecionado&&selecionado!==d.rotulo?0.25:0.9},svg);
    l.addEventListener('mousemove',e=>dica(e,`direção <b>${esc(d.rotulo)}</b>: ${tp}${d.pai?' de '+esc(d.pai):''} no reagrupamento ${d.t}`)); l.addEventListener('mouseleave',semDica); }
  // arestas das caminhadas
  const ant = {}; const corFila = (crit, tt) => { const d = DIR[crit]; const st = d ? estadoEm(d, tt) : 'viva';
    return st==='feita' ? cor('feita') : (st==='viva' ? cor('acento') : cor('fechada')); };
  D.nos.forEach((n,i)=>{ if (n.t > t) { return; } const [x2,y2] = posNo[i];
    const a = ant[n.arq]; let x1, y1;
    if (a==null) { const d = DIR[n.crit]; [x1,y1] = d ? toco(d) : [x(0), y2]; } else [x1,y1] = posNo[a];
    el('line',{x1,y1,x2,y2,stroke:corFila(n.crit,t),'stroke-width':a==null?1:1.8,opacity:selecionado&&selecionado!==n.crit?0.25:1},svg);
    ant[n.arq] = i; });
  // tocos
  for (const d of D.direcoes) { if (d.t > t) continue; const [cx,cy] = toco(d); const st = estadoEm(d,t);
    const c = el('circle',{cx,cy,r:4,fill:cor('painel'),stroke:st==='feita'?cor('feita'):(st==='viva'?cor('texto'):cor('fechada')),'stroke-width':1.4,style:'cursor:pointer'},svg);
    c.addEventListener('mousemove',e=>dica(e,`direção <b>${esc(d.rotulo)}</b> (${d.tipo}${d.pai?' de '+esc(d.pai):''})<br>nasceu no reagrupamento ${d.t}<br>${st==='viva'?'aberta / em exploração':'<b>'+st+'</b> no reagrupamento '+d.fechada+(d.motivo?'<br>'+esc(d.motivo):'')}<br>${d.rounds} rounds caminhados`));
    c.addEventListener('mouseleave',semDica); c.addEventListener('click',()=>selecionar(d.rotulo)); }
  // nós
  D.nos.forEach((n,i)=>{ if (n.t > t) return; const [cx,cy] = posNo[i]; const agora = n.t===t;
    const c = el('circle',{cx,cy,r:agora?4.2:3,fill:corConta(n.perfil),stroke:corFila(n.crit,t)===cor('feita')?cor('feita'):'none','stroke-width':1.2,opacity:selecionado&&selecionado!==n.crit?0.25:1},svg);
    c.addEventListener('mousemove',e=>dica(e,`<b>${esc(titulo(n.video))}</b><br>${esc(n.perfil)}${D.contas[n.perfil]?' ('+esc(D.contas[n.perfil])+')':''} · caminhada ${esc(n.crit)}, round ${n.passo}<br>direção da conta: ${esc(n.direcao)} · reagrupamento ${n.t}${n.motivo?'<br>próximo: '+esc(n.motivo):''}${n.aberto?'<br>aberto por: '+esc(n.aberto):''}`));
    c.addEventListener('mouseleave',semDica); c.addEventListener('click',()=>selecionar(n.crit)); });
  const r0 = el('circle',{cx:raiz[0],cy:raiz[1],r:6,fill:cor('texto')},svg);
  r0.addEventListener('mousemove',e=>dica(e,`raiz<br>${esc(titulo(D.raiz))}`)); r0.addEventListener('mouseleave',semDica);
}

// ---- grafo dos vídeos
const V = D.videos; const NV = V.ids.length;
const entrada = new Array(NV).fill(0); { let ant = 0; D.passos.forEach((p,t)=>{ for (let i=ant;i<Math.min(p.n,NV);i++) entrada[i]=t; ant=Math.max(ant,p.n); }); }
const MEMB = []; { let m = new Array(NV).fill(-1); for (const dif of D.memb) { m = m.slice(); for (const [i,k] of dif) m[i]=k; MEMB.push(m); } }
const IDXR = Object.fromEntries(D.direcoes.map((d,i)=>[d.rotulo,i]));
function corRotulo(r){ if (!r || !(r in IDXR)) return '#a9a9ad'; const i = IDXR[r];
  return `hsl(${(i*137.508+200)%360},${62+(i%3)*10}%,${40+(i%4)*6}%)`; }
let pontos = [];
function desenharVideos(t){
  const cv = document.getElementById('cv'), dpr = devicePixelRatio || 1;
  const W = cv.clientWidth || 600, H = 520; cv.width = W*dpr; cv.height = H*dpr; const g = cv.getContext('2d'); g.scale(dpr, dpr);
  const m = MEMB[t], n = Math.min(D.passos[t].n, NV), pad = 12;
  cvW = W; cvH = H;
  const X = i => (pad + V.pos[i][0]*(W-2*pad))*vista.s + vista.tx*W, Y = i => (pad + V.pos[i][1]*(H-2*pad))*vista.s + vista.ty*H;
  const zr = Math.min(2.2, Math.sqrt(vista.s));
  if (document.getElementById('cliga').checked) { g.strokeStyle = cor('linha'); g.lineWidth = 0.5; g.beginPath();
    for (const [a,b] of V.lig) if (a < n && b < n) { g.moveTo(X(a),Y(a)); g.lineTo(X(b),Y(b)); } g.stroke(); }
  pontos = [];
  const vistos = new Set(D.nos.filter(x=>x.t===t).map(x=>x.video));
  const ordem = [...Array(n).keys()].sort((a,b)=>(m[a]>=0)-(m[b]>=0));
  for (const i of ordem) { const r = m[i] >= 0 ? D.rotulos[m[i]] : null; const x = X(i), y = Y(i);
    const apagado = selecionado !== null && r !== selecionado;
    g.globalAlpha = apagado ? 0.1 : (r ? 0.9 : 0.5);
    g.fillStyle = r ? corRotulo(r) : cor('linha');
    const novo = entrada[i] === t && t > 0, rad = (novo ? 4.2 : (r ? 3 : 2)) * zr;
    g.beginPath(); g.arc(x, y, rad, 0, 7); g.fill();
    if (novo && !apagado) { g.globalAlpha = 1; g.strokeStyle = cor('texto'); g.lineWidth = 1; g.stroke(); }
    pontos.push([x, y, i, r]); }
  g.globalAlpha = 1; g.strokeStyle = cor('feita'); g.lineWidth = 2.2;
  for (let i=0;i<n;i++) if (vistos.has(V.ids[i])) { g.beginPath(); g.arc(X(i), Y(i), 8*zr, 0, 7); g.stroke(); }
  const tam = {}; for (let i=0;i<n;i++) { const k = m[i]; if (k >= 0) { const r = D.rotulos[k]; tam[r]=(tam[r]||0)+1; } }
  const top = Object.entries(tam).sort((a,b)=>b[1]-a[1]);
  document.getElementById('legv').innerHTML = top.slice(0, 30).map(([r,c])=>`<span class="legc${selecionado!==null&&selecionado!==r?' off':''}" data-r="${esc(r)}"><i style="background:${corRotulo(r)}"></i>${esc(r)} (${c})</span>`).join('') + (top.length > 30 ? `<span>+${top.length-30}</span>` : '');
  for (const s of document.querySelectorAll('#legv .legc')) s.onclick = () => abrirCluster(s.dataset.r);
  const fora = [...Array(n).keys()].filter(i=>m[i]<0).length;
  document.getElementById('selinfo').textContent = selecionado !== null ? `só a direção ${selecionado} (clique de novo para ver todas)` : '';
  document.getElementById('gvsub').textContent = `(ponto = vídeo; perto = comentaristas em comum; cor = direção do cluster; contorno = entrou agora; anel vermelho = assistido agora; ${n} vídeos, ${fora} fora de cluster)`;
}
const mini = id => `https://i.ytimg.com/vi/${encodeURIComponent(id)}/mqdefault.jpg`;
(function(){ const cv = document.getElementById('cv');
  const achar = e => { const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top; let melhor = null, d = 64 * Math.max(1, Math.min(4, vista.s));
    for (const p of pontos) { const dd = (p[0]-x)**2 + (p[1]-y)**2; if (dd < d) { d = dd; melhor = p; } } return melhor; };
  let arrasto = null;
  cv.addEventListener('pointerdown', e => { arrasto = {x: e.clientX, y: e.clientY, tx: vista.tx, ty: vista.ty, moveu: false}; cv.setPointerCapture(e.pointerId); });
  cv.addEventListener('pointermove', e => {
    if (arrasto) { const dx = e.clientX - arrasto.x, dy = e.clientY - arrasto.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) arrasto.moveu = true;
      if (arrasto.moveu) { semDica(); vista.tx = arrasto.tx + dx / cvW; vista.ty = arrasto.ty + dy / cvH; desenharVideos(+T.value); salvarDepois(); return; } }
    const p = achar(e); if (!p) return semDica(); const i = p[2], inf = V.info[i] || ['',''];
    dica(e, `<img src="${mini(V.ids[i])}" alt="" onerror="this.style.display='none'"><b>${esc(inf[0] || V.ids[i])}</b><br>${esc(inf[1]||'')}<br>direção: <b>${esc(p[3] || 'nenhuma')}</b> · entrou no reagrupamento ${entrada[i]}${V.assistido[i] ? ' · assistido por alguma caminhada' : ''}`); });
  cv.addEventListener('pointerup', e => { const a = arrasto; arrasto = null; if (a && a.moveu) return;
    const p = achar(e); if (p && p[3]) abrirCluster(p[3]); else if (!p) selecionar(null); });
  cv.addEventListener('mouseleave', semDica);
  cv.addEventListener('wheel', e => { e.preventDefault(); const r = cv.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top, k = e.deltaY > 0 ? 1/1.2 : 1.2;
    const ns = Math.max(0.5, Math.min(60, vista.s * k)), kk = ns / vista.s;
    vista.tx = (mx - (mx - vista.tx*cvW) * kk) / cvW; vista.ty = (my - (my - vista.ty*cvH) * kk) / cvH; vista.s = ns;
    desenharVideos(+T.value); salvarDepois(); }, {passive: false});
})();
document.getElementById('vertudo').onclick = () => { vista = {s: 1, tx: 0, ty: 0}; desenharVideos(+T.value); salvarDepois(); };
// leva a vista até os vídeos da direção r no reagrupamento atual
function enquadrar(r){ const t = +T.value, m = MEMB[t], n = Math.min(D.passos[t].n, NV), pad = 12, W = cvW || 600, H = cvH || 520;
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9, c = 0;
  for (let i=0;i<n;i++) if (m[i] >= 0 && D.rotulos[m[i]] === r) { const bx = pad + V.pos[i][0]*(W-2*pad), by = pad + V.pos[i][1]*(H-2*pad);
    x0 = Math.min(x0,bx); x1 = Math.max(x1,bx); y0 = Math.min(y0,by); y1 = Math.max(y1,by); c++; }
  if (!c) return; const s = Math.max(1, Math.min(20, (W-60)/Math.max(x1-x0, 1), (H-60)/Math.max(y1-y0, 1)));
  vista = {s, tx: (W/2 - (x0+x1)/2*s)/W, ty: (H/2 - (y0+y1)/2*s)/H}; }

// ---- o cluster aberto: os vídeos dele (miniaturas), os mais ligados dentro dele primeiro
const VIZ = Array.from({length: NV}, () => []); for (const [a,b] of V.lig) { VIZ[a].push(b); VIZ[b].push(a); }
let aberto = null, mostrar = 48;
function abrirCluster(r){ if (selecionado === r && aberto === r) { selecionar(null); return; }
  selecionado = r; aberto = r; mostrar = 48; enquadrar(r); ir(T.value);
  document.getElementById('det').scrollIntoView({behavior: 'smooth', block: 'nearest'}); }
function desenharDetalhe(t){
  const sec = document.getElementById('det');
  if (!aberto) { sec.style.display = 'none'; return; }
  sec.style.display = '';
  const m = MEMB[t], n = Math.min(D.passos[t].n, NV), d = DIR[aberto];
  const membros = []; for (let i=0;i<n;i++) if (m[i] >= 0 && D.rotulos[m[i]] === aberto) membros.push(i);
  const dentro = new Set(membros);
  const grau = i => VIZ[i].filter(j => dentro.has(j)).length;
  const vistosAgora = new Set(D.nos.filter(x=>x.t===t).map(x=>x.video));
  membros.sort((a,b) => (grau(b) - grau(a)) || (V.assistido[b] - V.assistido[a]));
  const canais = {}; for (const i of membros) { const c = (V.info[i]||[])[1] || '?'; canais[c] = (canais[c]||0) + 1; }
  const topc = Object.entries(canais).sort((a,b)=>b[1]-a[1]).slice(0,3);
  document.getElementById('dettit').textContent = `Direção ${aberto}`;
  const st = d ? estadoEm(d, t) : null;
  document.getElementById('detsub').textContent = membros.length
    ? `${membros.length} vídeos no reagrupamento ${t}` + (d ? ` · ${d.tipo}${d.pai ? ' de ' + d.pai : ''}, nasceu no ${d.t} · ${st === 'viva' ? 'aberta / explorando' : st}` : '')
      + ` · canais mais comuns: ${topc.map(([c,k]) => `${c} (${k})`).join(', ')} · ordem: os mais ligados dentro do cluster primeiro`
    : `a direção ${aberto} não tem cluster neste reagrupamento`;
  document.getElementById('cards').innerHTML = membros.slice(0, mostrar).map(i => { const inf = V.info[i] || ['',''], id = V.ids[i];
    const marca = [vistosAgora.has(id) ? 'assistido agora' : (V.assistido[i] ? 'assistido' : ''), entrada[i] === t && t > 0 ? 'entrou agora' : ''].filter(Boolean).join(' · ');
    return `<a class="card" href="https://www.youtube.com/watch?v=${encodeURIComponent(id)}" target="_blank" rel="noopener"><img loading="lazy" src="${mini(id)}" alt="" onerror="this.style.visibility='hidden'"><div><b>${esc(inf[0] || id)}</b><span>${esc(inf[1] || '')}</span>${marca ? `<em>${marca}</em>` : ''}</div></a>`; }).join('');
  const mais = document.getElementById('detmais'); mais.style.display = membros.length > mostrar ? '' : 'none';
  mais.textContent = `mostrar mais (${membros.length - mostrar} restantes)`;
}
document.getElementById('detmais').onclick = () => { mostrar += 96; desenharDetalhe(+T.value); salvarDepois(); };
document.getElementById('detfechar').onclick = () => { aberto = null; desenharDetalhe(+T.value); salvarDepois(); };
document.getElementById('cliga').onchange = () => ir(T.value);
function selecionar(r){ selecionado = (r && selecionado !== r) ? r : null;
  if (selecionado === null) { aberto = null; vista = {s: 1, tx: 0, ty: 0}; }
  else if (aberto) { aberto = selecionado; mostrar = 48; enquadrar(selecionado); }
  ir(T.value); }

// ---- eventos por reagrupamento
const TIPOS = ['birth','split','merge','death'];
document.getElementById('lege').innerHTML = TIPOS.map(k=>`<span><i style="background:${cor(k)}"></i>${k}</span>`).join('') + '<span>(clusters com evento que não é continue; death = comunidades)</span>';
function contagem(p){ const c = {birth:0,split:0,merge:0,death:p.mortes||0}; for (const e of p.eventos) if (e.tipo in c) c[e.tipo]++; return c; }
function desenharEventos(t){
  const svg = document.getElementById('ge'); svg.innerHTML=''; const W = svg.clientWidth||600, H=170, P = D.passos.slice(1);
  if (!P.length) return; const C = P.map(contagem); const mx = Math.max(1, ...C.map(c=>TIPOS.reduce((s,k)=>s+c[k],0)));
  const bw = (W-40)/P.length;
  C.forEach((c,i)=>{ let y = H-20; for (const k of TIPOS){ const h = c[k]/mx*(H-40); if(!h) continue;
    const r = el('rect',{x:30+i*bw,y:y-h,width:Math.max(bw-0.5,0.5),height:h,fill:cor(k),opacity:i+1<=t?1:0.25},svg); y-=h; } });
  el('line',{x1:30,x2:W-10,y1:H-20,y2:H-20,stroke:cor('linha')},svg);
  el('line',{x1:30+(t-0.5)*bw,x2:30+(t-0.5)*bw,y1:14,y2:H-20,stroke:cor('feita'),'stroke-dasharray':'2 3'},svg);
  const a = el('text',{x:30,y:11,'font-size':10,fill:cor('fraco')},svg); a.textContent = `máx. ${mx} eventos num reagrupamento`;
}
function tabelas(t){
  const p = D.passos[t];
  document.getElementById('tev').innerHTML = p.eventos.length || p.fechadas.length ?
    '<tr><th>evento</th><th>vídeos</th><th>de (direções, sim)</th><th>direção</th></tr>' +
    p.eventos.map(e=>`<tr><td><i style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${cor(e.tipo)}"></i> ${e.tipo}</td><td class="num">${e.n}</td><td>${esc(e.de.map(r=>r+(e.sim[r]!=null?' ('+e.sim[r]+')':'')).join(', '))}</td><td>${esc(e.direcao||'')}</td></tr>`).join('') +
    D.direcoes.filter(d=>d.fechada===t).map(d=>`<tr><td><b style="color:${d.status==='feita'?cor('feita'):cor('fraco')}">${d.status}</b></td><td></td><td>${esc(d.motivo)}</td><td>${esc(d.rotulo)}</td></tr>`).join('')
    : `<tr><td class="sub">${t ? 'só continues neste reagrupamento' : 'reagrupamento 0: a rede inicial'}</td></tr>`;
  const ds = D.direcoes.filter(d=>d.t<=t);
  document.getElementById('tdir').innerHTML = '<tr><th>direção</th><th>nasceu</th><th>por</th><th>status</th><th>rounds caminhados</th><th>conta</th><th>motivo</th></tr>' + ds.map(d=>{ const st = estadoEm(d,t);
    return `<tr class="${selecionado===d.rotulo?'sel':''}" style="cursor:pointer" data-r="${esc(d.rotulo)}"><td><b>${esc(d.rotulo)}</b></td><td class="num">${d.t}</td><td>${d.tipo}${d.pai?' de '+esc(d.pai):''}</td><td style="color:${st==='feita'?cor('feita'):'inherit'}">${st==='viva'?'aberta / explorando':st}</td><td class="num">${d.rounds}</td><td>${esc(d.perfil||'')}</td><td>${st!=='viva'?esc(d.motivo):''}</td></tr>`}).join('');
  for (const tr of document.querySelectorAll('#tdir tr[data-r]')) tr.onclick = () => abrirCluster(tr.dataset.r);
}
function ir(t){ t=+t; T.value=t; const p = D.passos[t];
  document.getElementById('tlabel').textContent = t;
  const rs = D.nos.filter(n=>n.t===t);
  document.getElementById('tinfo').textContent = `${p.n} vídeos, ${p.clusters} clusters` + (p.ari!=null?` · ARI com o anterior ${p.ari}`:'') + (rs.length ? ` · rounds: ${rs.map(n=>n.perfil+' em '+n.crit).join(', ')}` : '');
  desenharCaminhada(t); desenharVideos(t); desenharDetalhe(t); desenharEventos(t); tabelas(t); salvarDepois(); }
T.addEventListener('input', ()=>ir(T.value));
let tocando = null; document.getElementById('play').onclick = function(){ if (tocando){clearInterval(tocando);tocando=null;this.textContent='▶';return}
  this.textContent='❚❚'; if (+T.value >= +T.max) ir(0); tocando = setInterval(()=>{ if (+T.value >= +T.max){clearInterval(tocando);tocando=null;document.getElementById('play').textContent='▶';return} ir(+T.value+1) }, 450); };
addEventListener('keydown', e=>{ if (e.target.tagName==='INPUT' && e.target.type!=='range') return; if (e.key==='ArrowRight') ir(Math.min(+T.max, +T.value+1)); if (e.key==='ArrowLeft') ir(Math.max(0, +T.value-1)); });
let rz; addEventListener('resize', ()=>{clearTimeout(rz); rz=setTimeout(()=>ir(T.value),200)});
{ const r = restaurar(); ir(r ? r.t : D.passos.length-1); pronto = true;
  if (r && r.y) requestAnimationFrame(() => scrollTo(0, r.y)); salvar(); }
</script></body></html>
"""


def main():
    d, dia, E, linhas, titulos = carregar()
    saida = args.saida or os.path.join(caminhos.analise("dynamic"), f"dia{d}")
    os.makedirs(saida, exist_ok=True)
    passos = passos_do_tempo(E, linhas)
    sem_rodada = sum(1 for r in linhas if r["tam"] and not r["rodada"])
    print(f"dia {d}: {len(E['ordem']):,} vídeos no grafo, {len(E['direcoes'])} direções, "
          f"{len(linhas)} rounds de caminhada em {len({r['arquivo'] for r in linhas})} CSVs; "
          f"{len(passos) - 1} reagrupamentos a mostrar (estado: {E.get('rodada')})"
          + (f"; {sem_rodada} rounds sem rodada_dinamica (CSVs antigos: pelo tamanho do grafo)" if sem_rodada else ""))
    feitos, _, rede = refazer(E, passos, saida)
    dados = montar(d, dia, E, linhas, titulos, passos, feitos, rede)
    arq = os.path.join(saida, "caminhadas.html")
    with open(arq, "w", encoding="utf-8") as f:
        f.write(PAGINA.replace("__DADOS__", json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
                               .replace("</", "<\\/")))
    print(f"\npágina: {arq} ({os.path.getsize(arq) / 1e6:.1f} MB; abra no navegador)")


if __name__ == "__main__":
    main()