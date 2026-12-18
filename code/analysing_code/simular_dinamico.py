# -*- coding: utf-8 -*-
"""
simular_dinamico.py: SIMULA o projeto dynamic com as regras de verdade (dinamico.py:
CPM, rastreamento de Greene, direções, replay), sobre recomendações já gravadas.
Substitui simular.py e comparar_e.py, que tinham as regras antigas (f/g com P = 0,5,
gamma crescendo com o grafo) e as copiavam em vez de usar dinamico.py. Este arquivo não
tem regra própria nenhuma: só faz o papel do YouTube e da conta.

"YouTube" da simulação: o que as caminhadas de verdade gravaram na pasta do projeto
(--pasta: dynamic, clusters...). Clicar num vídeo traz os recomendados (os N primeiros
"a seguir" + a home, como na caminhada) lidos quando alguma caminhada ASSISTIU esse
vídeo (o round mais antigo). Só dá para clicar em vídeos que alguma caminhada assistiu:
os outros não têm lista gravada (é o limite da simulação: a caminhada simulada que cai
num vídeo sem lista acaba com "sem_lista").

Uma conta só, como a caminhada: pega a primeira direção aberta (1, 1.1, 1.2, 2, ...),
começa na raiz do dia, refaz o caminho de quem criou a direção (decidir_replay), depois
clica por cluster (proximo). Cada round: dinamico.atualizar (um reagrupamento por round:
sem caminhadas em paralelo, o lote tem um round só). Os comentaristas de cada vídeo: os
K primeiros do cache (coletor_rapido.K_COMENTARIOS), como na caminhada.

Saída em <análise do projeto>/simulacao_dinamica/dia<d>_theta<θ>/: rodadas.csv (um round
por linha), direcoes.csv (a árvore no fim), eventos.csv (cluster por round). Com vários
θ (--thetas 0.2,0.3,0.4) roda um de cada vez com a mesma semente aleatória e mostra a
comparação (o teste de sensibilidade de θ); também --feitas (RODADAS_FEITA) e --gammas.

Uso (de code/):
    python3 analysing_code/simular_dinamico.py --pasta dynamic --dia 1
    python3 analysing_code/simular_dinamico.py --pasta dynamic --dia 1 --thetas 0.2,0.3,0.4
    python3 analysing_code/simular_dinamico.py --pasta dynamic --dia 1 --comentarios ../arquivo_chave_antiga/comentarios
    python3 analysing_code/simular_dinamico.py --so-contar     # só a cobertura do "YouTube" gravado
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import json
import random
import re
import time
from collections import Counter, defaultdict

import comentarios
import coletor_rapido
import dinamico as D

ap = argparse.ArgumentParser()
ap.add_argument("--pasta", default="dynamic", help="a pasta do projeto em data_pure (dynamic, clusters...)")
ap.add_argument("--dia", default="1")
ap.add_argument("--comentarios", help="pasta do cache de comentários (padrão: a de comentarios.py)")
ap.add_argument("--n-barra", type=int, default=30, help="quantos 'a seguir' cada clique traz")
ap.add_argument("--sem-home", action="store_true", help="o clique traz só os 'a seguir' (sem a home)")
ap.add_argument("--thetas", default=str(D.THETA), help="um ou mais θ, separados por vírgula")
ap.add_argument("--gammas", default=str(D.GAMMA), help="um ou mais γ do CPM, separados por vírgula")
ap.add_argument("--feitas", default=str(D.RODADAS_FEITA), help="continues seguidos até 'feita' (um ou mais)")
ap.add_argument("--max-rodadas", type=int, default=500)
ap.add_argument("--semente", type=int, default=0, help="semente dos sorteios (cliques por cluster)")
ap.add_argument("--so-contar", action="store_true")
args = ap.parse_args()

if args.comentarios:
    comentarios.COMENTARIOS_DIR = os.path.abspath(args.comentarios)
PASTA = args.pasta
SAIDA_BASE = os.path.join(caminhos.analise(args.pasta), "simulacao_dinamica")


def num(r, col):
    x = (r.get(col) or "").strip()
    try:
        return int(float(x)) if x not in ("", "None") else None
    except ValueError:
        return None


def recomendados(linhas):
    """Os recomendados de um round, como a caminhada monta: os n primeiros "a seguir"
    (posicao_barra) e depois os da home (posicao_home) que não estavam nos "a seguir"."""
    barra = [v for _, v in sorted((num(r, "posicao_barra"), r["video_id"]) for r in linhas
                                  if num(r, "posicao_barra") is not None)][:args.n_barra]
    if not barra:                                   # CSV antigo, sem posicao_barra
        barra = [v for _, v in sorted((num(r, "posicao") or 0, r["video_id"]) for r in linhas
                                      if (r.get("origem") or "barra") in ("barra", "barra+home", "a_seguir"))]
        barra = barra[:args.n_barra]
    if args.sem_home:
        return barra
    home = [v for _, v in sorted((num(r, "posicao_home"), r["video_id"]) for r in linhas
                                 if num(r, "posicao_home") is not None)][:args.n_barra]
    return barra + [v for v in home if v not in barra]


def carregar_dados():
    with open(os.path.join(PASTA, "estado.json"), encoding="utf-8") as f:
        est = json.load(f)
    if args.dia not in est.get("dias", {}):
        sys.exit(f"o dia {args.dia} não está em {PASTA}/estado.json (dias: {sorted(est.get('dias', {}))})")
    dia = est["dias"][args.dia]
    assistido = {}                                  # (sufixo, passo) -> (vídeo, timestamp)
    for arq in glob.glob(os.path.join(PASTA, "caminhada_*.csv")):
        suf = os.path.basename(arq)[len("caminhada_"):-4]
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("video_id") and (r.get("passo") or "").lstrip("-").isdigit():
                    assistido[(suf, int(r["passo"]))] = (r["video_id"], r.get("timestamp") or "")
    listas = {}                                     # vídeo assistido -> (timestamp, [recomendados])
    diag = Counter(rounds_assistidos=len(assistido))
    rec = re.compile(r"^recomendacoes_(?!sem_login_)(.+)\.csv$")
    for arq in glob.glob(os.path.join(PASTA, "recomendacoes_*.csv")):
        m = rec.match(os.path.basename(arq))
        if not m:
            continue
        suf = m.group(1)
        por_passo = defaultdict(list)
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("video_id") and (r.get("passo") or "").lstrip("-").isdigit():
                    por_passo[int(r["passo"])].append(r)
        for passo, linhas in por_passo.items():
            diag["rounds_gravados"] += 1
            if (suf, passo) not in assistido:
                diag["rounds_sem_caminhada"] += 1
                continue
            vid, ts = assistido[(suf, passo)]
            cands = recomendados(linhas)
            if cands and (vid not in listas or ts < listas[vid][0]):
                listas[vid] = (ts, cands)
    sem = dia.get("semente")
    raiz = sem.get("video_id") if isinstance(sem, dict) else sem
    base = list(dict.fromkeys([raiz] + list((dia.get("base") or {}).get("videos", []))))
    return raiz, base, {v: c for v, (_, c) in listas.items()}, diag


_aut = {}


def aut(v):
    """Os K primeiros comentaristas do cache (como _comentaristas da caminhada)."""
    if v not in _aut:
        lista = (comentarios.carregar(v) or {}).get("comentarios", [])[:coletor_rapido.K_COMENTARIOS]
        _aut[v] = {c["autor"] for c in lista if c.get("autor")}
    return _aut[v]


def proxima_aberta(est):
    abertas = [r for r, d in est["direcoes"].items() if d["status"] == "aberta"]
    return min(abertas, key=D.chave_rotulo) if abertas else None


def simular(raiz, base, listas, theta, gamma, feita):
    D.THETA, D.GAMMA, D.RODADAS_FEITA = theta, gamma, feita
    random.seed(args.semente)
    est, rede = D.iniciar(base, aut)
    rodadas, eventos = [], []
    perfil = "simulada"
    t0 = time.time()
    while est["rodada"] < args.max_rodadas:
        d = proxima_aberta(est)
        if d is None:
            break
        est["direcoes"][d].update(status="explorando", perfil=perfil, seguidos=0, achou=False)
        plano = D.plano_replay(est, d)
        atual, caminho, vistos = raiz, [], set()
        while est["rodada"] < args.max_rodadas:
            cands = listas.get(atual)
            if cands is None:                       # nenhuma caminhada assistiu este vídeo
                D.fechar(est, d, "sem_saida", "simulação: vídeo sem lista gravada")
                rodadas.append({"rodada": est["rodada"], "direcao": d, "video": atual, "motivo": "sem_lista"})
                break
            caminho.append(atual)
            vistos.add(atual)
            r = D.atualizar(est, rede, cands, aut, perfil, d, atual, caminho=list(caminho), conta=perfil)
            cont = Counter(e["tipo"] for e in r["eventos"].values())
            for k, e in r["eventos"].items():
                eventos.append({"rodada": est["rodada"], "cluster": k, "tipo": e["tipo"],
                                "de": " ".join(e.get("de") or []), "direcao": e.get("direcao") or "",
                                "tamanho": e.get("n"), "em_comum": e.get("em_comum")})
            linha = {"rodada": est["rodada"], "direcao": d, "video": atual, "fim": r["fim"] or "",
                     "videos_grafo": r["info"].get("videos_grafo"), "clusters": r["info"].get("clusters"),
                     "ari_anterior": r["info"].get("ari_anterior"),
                     "criadas": " ".join(r["criadas"]), "fechadas": " ".join(r["fechadas"]),
                     **{f"n_{t}": cont.get(t, 0) for t in ("continue", "split", "merge", "birth")}}
            nova = r["direcao"]
            if nova is None:                        # feita, absorvida sem sobrevivente livre, morta...
                linha["motivo"] = f"fim:{r['fim']}"
                rodadas.append(linha)
                break
            d = nova
            if plano.get("fase"):
                prox, motivo, desistir = D.decidir_replay(est, rede, d, plano, cands, vistos)
                if desistir:
                    D.fechar(est, d, "sem_saida", f"refazendo o caminho ({motivo})")
            else:
                prox, motivo = D.proximo(est, rede, d, cands, vistos)
                if prox is None:
                    D.fechar(est, d, "sem_saida", "nenhum vídeo do cluster por ver")
            linha["motivo"] = motivo
            linha["seguidos"] = est["direcoes"][d].get("seguidos", 0)
            rodadas.append(linha)
            if prox is None:
                break
            atual = prox
        if est["rodada"] % 25 == 0 or est["rodada"] >= args.max_rodadas:
            print(f"    round {est['rodada']}: {len(rede.ordem):,} vídeos no grafo, "
                  f"{len(est['direcoes'])} direções [{time.time() - t0:.0f} s]", flush=True)
    return est, rede, rodadas, eventos


def gravar(pasta, est, rodadas, eventos):
    os.makedirs(pasta, exist_ok=True)

    def csv_de(nome, linhas):
        if not linhas:
            return
        campos = list(dict.fromkeys(k for l in linhas for k in l))
        with open(os.path.join(pasta, nome), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=campos)
            w.writeheader()
            w.writerows(linhas)
    csv_de("rodadas.csv", rodadas)
    csv_de("eventos.csv", eventos)
    csv_de("direcoes.csv", [{"rotulo": r, "pai": d.get("pai") or "", "tipo": d.get("tipo"),
                             "status": d["status"], "motivo": d.get("motivo") or "",
                             "criada": d.get("criada"), "fechada": d.get("fechada") or "",
                             "rodadas": d.get("rodadas", 0), "frente": len(d.get("frente") or []),
                             "eventos": " ".join(f"{h['rodada']}:{h['evento']}" for h in d.get("historico", []))}
                            for r, d in sorted(est["direcoes"].items(), key=lambda x: D.chave_rotulo(x[0]))])


def resumo(est, rede, rodadas):
    st = Counter(d["status"] for d in est["direcoes"].values())
    tipos = Counter(d.get("tipo") for d in est["direcoes"].values())
    exploradas = [d for d in est["direcoes"].values() if d.get("rodadas", 0) > 0]
    mot = Counter((l.get("motivo") or "").split(":")[0] for l in rodadas)
    no_cluster = sum(1 for l in rodadas if l.get("motivo") in ("no_cluster", "replay_achou_cluster"))
    return {"rounds": est["rodada"], "videos_grafo": len(rede.ordem),
            "clusters_fim": len(set(est["particao"].values())), "direcoes": len(est["direcoes"]),
            "birth": tipos.get("birth", 0), "split": tipos.get("split", 0),
            "feitas": st.get("feita", 0), "absorvidas": st.get("absorvida", 0), "mortas": st.get("morta", 0),
            "sem_saida": st.get("sem_saida", 0), "abertas": st.get("aberta", 0),
            "rounds_por_direcao": round(sum(d["rodadas"] for d in exploradas) / max(1, len(exploradas)), 1),
            "clique_no_cluster": round(no_cluster / max(1, len(rodadas)), 3),
            "sem_lista": mot.get("sem_lista", 0)}


def main():
    raiz, base, listas, diag = carregar_dados()
    clicaveis = sum(1 for v in listas)
    print(f"dia {args.dia} ({PASTA}): raiz {raiz}, rede inicial {len(base)} vídeos; "
          f"{clicaveis:,} vídeos com lista gravada (clicáveis); "
          + ", ".join(f"{k} {n:,}" for k, n in sorted(diag.items())))
    sem_coment = sum(1 for v in base if not aut(v))
    print(f"  rede inicial: {sem_coment} de {len(base)} vídeos sem comentários no cache "
          f"({comentarios.COMENTARIOS_DIR})")
    if raiz not in listas:
        print("  ! a raiz não tem lista gravada: nenhuma caminhada simulada sai do lugar.")
    if args.so_contar:
        return
    configs = [(float(t), float(g), int(k)) for t in args.thetas.split(",") for g in args.gammas.split(",")
               for k in args.feitas.split(",")]
    linhas = []
    for theta, gamma, feita in configs:
        nome = f"dia{args.dia}_theta{theta:g}_gamma{gamma:g}_feita{feita}"
        print(f"\n  θ {theta:g}, γ {gamma:g}, feita {feita}:", flush=True)
        est, rede, rodadas, eventos = simular(raiz, base, listas, theta, gamma, feita)
        gravar(os.path.join(SAIDA_BASE, nome), est, rodadas, eventos)
        res = {"theta": theta, "gamma": gamma, "feita": feita, **resumo(est, rede, rodadas)}
        linhas.append(res)
        print("    " + ", ".join(f"{k} {v}" for k, v in res.items()), flush=True)
    if len(linhas) > 1:
        print("\ncomparação:")
        cols = list(linhas[0])
        print(" ".join(f"{c[:11]:>11}" for c in cols))
        for l in linhas:
            print(" ".join(f"{str(l[c])[:11]:>11}" for c in cols))
    os.makedirs(SAIDA_BASE, exist_ok=True)
    arq = os.path.join(SAIDA_BASE, f"comparacao_dia{args.dia}.csv")
    with open(arq, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)
    print(f"\nsaída: {SAIDA_BASE}")


if __name__ == "__main__":
    main()