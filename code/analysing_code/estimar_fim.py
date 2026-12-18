# -*- coding: utf-8 -*-
"""
estimar_fim.py: quanto falta para o dia (projeto dynamic) acabar, pelo ritmo até agora.

O dia acaba quando não há mais direção aberta nem em exploração. O trabalho que falta é
medido em ROUNDS de caminhada:
  - cada direção aberta ainda vai custar, em média, o que as direções já fechadas custaram
    (rounds caminhados por direção; as fechadas sem caminhada, morta/absorvida antes de
    alguém pegar, custam 0 e entram na média);
  - cada direção em exploração, o que falta até essa média (no mínimo 1 round);
  - e as direções que ainda vão NASCER (birth/split) no caminho também custam isso.
O ritmo é o das últimas --janela horas: rounds por hora (todas as contas juntas) e direções
novas por hora. Duas pontas:
  otimista   não nasce mais nenhuma direção: falta = trabalho / rounds por hora
  no ritmo   continuam nascendo no ritmo atual: falta = trabalho / (rounds por hora -
             nascimentos por hora x rounds por direção); se nascem mais do que se fecha, o
             dia não acaba nesse ritmo.

Uso: python3 analysing_code/estimar_fim.py [--dia 1] [--janela 6]
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta

ap = argparse.ArgumentParser()
ap.add_argument("--dia")
ap.add_argument("--pasta", default="dynamic")
ap.add_argument("--janela", type=float, default=6.0, help="horas recentes usadas para o ritmo")
args = ap.parse_args()

est = json.load(open(os.path.join(args.pasta, "estado.json"), encoding="utf-8"))
dias = [d for d, x in est["dias"].items() if x.get("dinamico")]
d = args.dia or max(dias, key=int)
E = est["dias"][d]["dinamico"]
# births em prova (provisoria) ou reprovados (descartada) ainda não são / nunca foram caminhada
EM_PROVA = ("provisoria", "descartada")
em_prova = {k: sum(1 for x in E["direcoes"].values() if x["status"] == k) for k in EM_PROVA}
D = {r: x for r, x in E["direcoes"].items() if x["status"] not in EM_PROVA}


def ts(x):
    try:
        return datetime.fromisoformat(x)
    except (TypeError, ValueError):
        return None


# rounds de caminhada (todas as contas) e o instante de cada reagrupamento
rounds, rod_ts, por_dir = [], {}, Counter()
for arq in glob.glob(os.path.join(args.pasta, f"caminhada_*_{d}_dynamic_*.csv")):
    m = re.match(rf"caminhada_.+?_{re.escape(d)}_dynamic_(.+)_([^_]+)\.csv$", os.path.basename(arq))
    if not m:
        continue
    with open(arq, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = ts(r.get("timestamp"))
            if not t:
                continue
            rounds.append(t)
            por_dir[m.group(1)] += 1
            if (r.get("rodada_dinamica") or "").isdigit():
                rod_ts.setdefault(int(r["rodada_dinamica"]), t)
for arq in glob.glob(os.path.join(args.pasta, f"eventos_dynamic_*_{d}.csv")):
    with open(arq, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = ts(r.get("timestamp"))
            if t and (r.get("rodada") or "").isdigit():
                rod_ts[int(r["rodada"])] = min(t, rod_ts.get(int(r["rodada"]), t))
if not rounds:
    sys.exit("nenhum round de caminhada dinâmica gravado ainda")
rounds.sort()
pares = sorted(rod_ts.items())


def quando(rodada):
    """O instante de um reagrupamento (interpolado entre os conhecidos)."""
    if rodada is None or not pares:
        return None
    ant = max((p for p in pares if p[0] <= rodada), default=pares[0])
    dep = min((p for p in pares if p[0] >= rodada), default=pares[-1])
    if dep[0] == ant[0]:
        return ant[1]
    return ant[1] + (dep[1] - ant[1]) * ((rodada - ant[0]) / (dep[0] - ant[0]))


inicio, agora = rounds[0], datetime.now()
desde = agora - timedelta(hours=args.janela)
horas_janela = max((agora - max(desde, inicio)).total_seconds() / 3600, 1e-6)
st = Counter(x["status"] for x in D.values())
fechadas = [r for r, x in D.items() if x["status"] not in ("aberta", "explorando")]
custo = (sum(por_dir[r] for r in fechadas) / len(fechadas)) if fechadas else None
caminhadas = [r for r in fechadas if por_dir[r]]
custo_caminhada = sum(por_dir[r] for r in caminhadas) / len(caminhadas) if caminhadas else None

rph = sum(1 for t in rounds if t >= desde) / horas_janela
nasc = [quando(x.get("confirmada", x.get("criada"))) for x in D.values() if x.get("tipo") in ("birth", "split")]
nph = sum(1 for t in nasc if t and t >= desde) / horas_janela
fech = [quando(x.get("fechada")) for x in D.values() if x.get("fechada") is not None]
fph = sum(1 for t in fech if t and t >= desde) / horas_janela

# o ritmo de nascimentos está caindo? (as duas metades da janela)
meio = desde + (agora - desde) / 2
n1 = sum(1 for t in nasc if t and desde <= t < meio)
n2 = sum(1 for t in nasc if t and t >= meio)

print(f"dia {d}: começou {inicio:%d/%m %H:%M} (há {(agora - inicio).total_seconds() / 3600:.1f} h); "
      f"{len(rounds)} rounds caminhados, {E.get('rodada')} reagrupamentos, {len(E['ordem']):,} vídeos no grafo")
print(f"direções: {len(D)} ({', '.join(f'{k} {v}' for k, v in st.most_common())})"
      + (f"; births em prova: {em_prova['provisoria']}, reprovados: {em_prova['descartada']}"
         if any(em_prova.values()) else ""))
if custo is None:
    sys.exit("nenhuma direção fechou ainda: sem base para estimar quanto custa uma direção")
print(f"custo médio por direção fechada: {custo:.1f} rounds ({len(fechadas)} fechadas; as que foram "
      f"caminhadas: {custo_caminhada or 0:.1f} rounds em média, {len(caminhadas)} delas)")
print(f"ritmo nas últimas {horas_janela:.1f} h: {rph:.1f} rounds/h, {nph:.2f} direções novas/h, "
      f"{fph:.2f} direções fechadas/h")
print(f"nascimentos na 1ª metade da janela: {n1}; na 2ª: {n2}"
      + (" (caindo)" if n2 < n1 else " (não caindo)" if n2 > n1 else ""))

explorando = [r for r, x in D.items() if x["status"] == "explorando"]
falta = st.get("aberta", 0) * custo + sum(max(1.0, custo - por_dir[r]) for r in explorando)
print(f"\ntrabalho que falta nas direções que já existem: ~{falta:.0f} rounds")
if rph <= 0:
    sys.exit("nenhum round na janela: as caminhadas estão paradas?")
h_otim = falta / rph
print(f"  otimista (não nasce mais direção):  {h_otim:.1f} h -> ~{agora + timedelta(hours=h_otim):%d/%m %H:%M}")
liquido = rph - nph * custo
if liquido <= 0:
    print(f"  no ritmo atual de nascimentos: NÃO acaba (nascem {nph:.2f}/h x {custo:.1f} rounds = "
          f"{nph * custo:.1f} rounds/h de trabalho novo, mais do que os {rph:.1f} rounds/h feitos)")
else:
    h_ritmo = falta / liquido
    print(f"  no ritmo atual de nascimentos:     {h_ritmo:.1f} h -> ~{agora + timedelta(hours=h_ritmo):%d/%m %H:%M}")
print("\n(estimativa grosseira: o custo por direção e os nascimentos mudam com o grafo; "
      "rode de novo de tempos em tempos)")