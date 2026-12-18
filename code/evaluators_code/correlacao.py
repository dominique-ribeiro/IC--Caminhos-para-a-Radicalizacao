# -*- coding: utf-8 -*-
"""
correlacoes.py

Há tendência ao longo dos rounds? Para cada caminhada, mede a relação entre
o número do round e (a) a nota do critério do vídeo assistido, (b) a idade
dele ao ser assistido (horas desde a publicação; idade_videos.py) e (c)
quantos vídeos as recomendações com login têm em comum com as da aba anônima
(graficos.semelhanca_por_round).

As séries são instáveis e têm outliers, então tudo aqui é baseado em POSTOS
(a ordem dos valores, não o tamanho): um outlier enorme conta só como "o
maior", sem puxar o resultado.

- Spearman (rho) e Kendall (tau): de -1 a +1; positivo = o valor tende a
  subir com os rounds, negativo = a cair, perto de 0 = sem tendência.
- Theil-Sen: inclinação robusta (quanto o valor muda por round): a mediana
  das inclinações entre todos os pares de rounds, com intervalo de 95%.
- Mann-Kendall com a correção de Hamed e Rao (1998): o teste de tendência.
  Rounds seguidos não são independentes (cada vídeo vem das recomendações do
  anterior); sem a correção, o p-valor sairia otimista demais. A correção
  aumenta a variância do teste conforme a autocorrelação da série
  (coluna "autoc.": correlação entre rounds vizinhos, 0 = independentes).
  Mesmo corrigido, com rounds muito dependentes o teste ainda acusa tendência
  a mais (simulação: ~3-8% de alarmes falsos em p < 0,01 com 128 rounds; até
  ~13% com 40 rounds e rounds muito dependentes); por isso só "lê" tendência
  com p < ALFA = 0,01.
- Combinado (por critério): as caminhadas (contas diferentes) são
  independentes entre si; conta quantas sobem e quantas caem e faz o teste
  do sinal. Com poucas caminhadas ele não tem como dar significativo (com
  3 caminhadas, o menor p possível é 0,25): é a consistência que importa.

Rounds sem valor (ex.: a semente não tem nota) ficam de fora. Uma tabela
também é salva em <pasta>/graficos/correlacoes.csv.

Uso (de qualquer pasta, com graficos.py e idade_videos.py ao lado):
    python3 correlacoes.py
Precisa do scipy (pip install scipy).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import math
import os
import statistics
from typing import Dict, List, Optional, Tuple

from scipy import stats

from graficos import (PASTA, _rotulo, caminhadas, idades_por_round, notas_por_round,
                      semelhanca_por_round)

ALFA = 0.01
MEDIDAS = {"nota": ("nota do critério", notas_por_round),
           "idade": ("idade do vídeo (horas)", idades_por_round),
           "semelhanca": ("vídeos em comum com a aba anônima", semelhanca_por_round)}


def mann_kendall_hr(x: List[float], y: List[float]) -> Tuple[float, float, float, float, float]:
    """
    Mann-Kendall com a correção de Hamed e Rao (1998). x = rounds, y = valores.
    Devolve (S, variância corrigida, z, p bilateral, autocorrelação entre vizinhos).
    """
    n = len(y)
    s = sum(math.copysign(1, y[j] - y[i]) if y[j] != y[i] else 0
            for i in range(n - 1) for j in range(i + 1, n))
    empates = {}
    for v in y:
        empates[v] = empates.get(v, 0) + 1
    var_s = (n * (n - 1) * (2 * n + 5)
             - sum(t * (t - 1) * (2 * t + 5) for t in empates.values() if t > 1)) / 18
    # Autocorrelação dos postos da série sem a tendência (Theil-Sen); só as
    # defasagens significativas entram na correção
    inclinacao = stats.theilslopes(y, x)[0]
    postos = stats.rankdata([v - inclinacao * xi for v, xi in zip(y, x)])
    media = sum(postos) / n
    centrados = [p - media for p in postos]
    denominador = sum(c * c for c in centrados)
    limite = stats.norm.ppf(1 - 0.05 / 2) / math.sqrt(n)     # padrão do método (5%), não ALFA
    soma = 0.0
    for k in range(1, n - 1):
        rho = sum(centrados[i] * centrados[i + k] for i in range(n - k)) / denominador
        if abs(rho) > limite:
            soma += (n - k) * (n - k - 1) * (n - k - 2) * rho
    fator = 1 + 2 / (n * (n - 1) * (n - 2)) * soma
    var_s *= max(fator, 1e-9)
    z = (s - math.copysign(1, s)) / math.sqrt(var_s) if s else 0.0
    vizinhos = sum(centrados[i] * centrados[i + 1] for i in range(n - 1)) / denominador
    return s, var_s, z, 2 * stats.norm.sf(abs(z)), vizinhos


def tendencia(x: List[float], y: List[float]) -> Optional[Dict]:
    """Todas as medidas para uma série (round, valor)."""
    n = len(y)
    if n < 10 or len(set(y)) < 3:
        return None
    rho, p_rho = stats.spearmanr(x, y)
    tau, _ = stats.kendalltau(x, y)
    inclinacao, _, baixo, alto = stats.theilslopes(y, x, alpha=0.95)
    s, var_s, z, p, vizinhos = mann_kendall_hr(x, y)
    return {"n": n, "spearman": rho, "p_spearman": p_rho, "kendall": tau,
            "theil_sen": inclinacao, "ic_baixo": baixo, "ic_alto": alto,
            "autocorrelacao": vizinhos, "S": s, "var_S": var_s, "z": z, "p": p}


def _leitura(p: float, valor: float) -> str:
    if p >= ALFA:
        return "sem tendência"
    return "SOBE com os rounds" if valor > 0 else "CAI com os rounds"


def _num(v: float) -> str:
    """Formato curto que serve para notas pequenas (0.0021) e para horas (1234)."""
    if v == 0:
        return "0"
    return f"{v:.3g}" if abs(v) >= 1e-3 else f"{v:.2e}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Tendência das notas e das idades com os rounds.")
    parser.add_argument("--pasta", default=PASTA, help="pasta dos CSVs (padrão: eleitoral)")
    args = parser.parse_args()
    ws = sorted(caminhadas(args.pasta), key=lambda w: (w["criterio"], w["dia"], w["perfil"]))
    if not ws:
        print(f"Nenhum CSV de caminhada em {args.pasta}/.")
        return
    linhas_csv = []
    for medida, (nome, ler) in MEDIDAS.items():
        for criterio in sorted({w["criterio"] for w in ws}):
            print(f"\n=== Critério {criterio}: round x {nome} ===")
            print(f"{'caminhada':<18} {'n':>4} {'Spearman':>9} {'Kendall':>8} "
                  f"{'Theil-Sen/round [IC 95%]':>30} {'autoc.':>7} {'p (MK-HR)':>10}  leitura")
            rhos, taus = [], []
            for w in (w for w in ws if w["criterio"] == criterio):
                pontos = sorted((p, v) for p, v in ler(w).items() if v is not None)
                r = tendencia([p for p, _ in pontos], [v for _, v in pontos])
                if r is None:
                    print(f"{_rotulo(w):<18} {len(pontos):>4}  poucos rounds com valor (mín. 10)")
                    continue
                rhos.append(r["spearman"])
                taus.append(r["kendall"])
                ic = f"{_num(r['theil_sen'])} [{_num(r['ic_baixo'])}, {_num(r['ic_alto'])}]"
                print(f"{_rotulo(w):<18} {r['n']:>4} {r['spearman']:>+9.3f} {r['kendall']:>+8.3f} "
                      f"{ic:>30} {r['autocorrelacao']:>+7.2f} {r['p']:>10.3f}  "
                      f"{_leitura(r['p'], r['kendall'])}")
                linhas_csv.append({"medida": medida, "criterio": criterio, "dia": w["dia"],
                                   "perfil": w["perfil"], **r})
            if len(taus) > 1:
                sobem, caem = sum(t > 0 for t in taus), sum(t < 0 for t in taus)
                p = stats.binomtest(sobem, sobem + caem).pvalue if sobem + caem else 1.0
                print(f"{'COMBINADO':<18} {len(taus):>4} {statistics.median(rhos):>+9.3f} "
                      f"{statistics.median(taus):>+8.3f} {f'{sobem} sobem, {caem} caem':>30} "
                      f"{'':>7} {p:>10.3f}  {_leitura(p, statistics.median(taus))} "
                      f"(mediana; p = teste do sinal)")
                linhas_csv.append({"medida": medida, "criterio": criterio, "dia": "",
                                   "perfil": "COMBINADO", "n": len(taus),
                                   "spearman": statistics.median(rhos),
                                   "kendall": statistics.median(taus), "p": p})
    destino = os.path.join(args.pasta, "graficos")
    os.makedirs(destino, exist_ok=True)
    saida = os.path.join(destino, "correlacoes.csv")
    campos = ["medida", "criterio", "dia", "perfil", "n", "spearman", "p_spearman", "kendall",
              "theil_sen", "ic_baixo", "ic_alto", "autocorrelacao", "S", "var_S", "z", "p"]
    with open(saida, "w", newline="", encoding="utf-8") as f:
        escritor = csv.DictWriter(f, campos)
        escritor.writeheader()
        escritor.writerows(linhas_csv)
    print(f"\np = Mann-Kendall com correção de Hamed-Rao (autocorrelação); COMBINADO: teste do "
          f"sinal entre as caminhadas. 'leitura' usa p < {ALFA}.")
    print(f"Tabela salva em {saida}\n")


if __name__ == "__main__":
    main()