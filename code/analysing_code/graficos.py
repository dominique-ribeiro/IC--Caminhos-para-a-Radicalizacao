# -*- coding: utf-8 -*-
"""
graficos.py

Gráficos das caminhadas já feitas (lê os CSVs de eleitoral/, não muda nada):

1. criterio1_progressao.png: a nota do critério 1 do vídeo assistido em cada
   round, uma linha (cor) por caminhada.
   criterio1_progressao_sem_outliers.png: o mesmo, sem as notas acima de
   OUTLIER_CRITERIO1 (viram buracos na linha; o terminal lista quais saíram).
   criterio1_idade_progressao.png: o mesmo, mas no lugar da nota, a idade do
   vídeo ao ser assistido (horas entre a publicação e o round; idade_videos.py).
   criterio1_idade_progressao_sem_outliers.png: o mesmo, sem os vídeos com mais
   de OUTLIER_IDADE_HORAS horas.
2. criterio2_progressao.png: o mesmo para o critério 2.
4. Recomendações com login x sem login (aba anônima), no mesmo round: quantos
   vídeos aparecem nas DUAS listas (até 20 cada; a posição não importa).
   semelhanca_criterio<c>.png: todas as caminhadas do critério, uma linha cada.
   semelhanca_<dia>_<critério>_<perfil>.png: uma caminhada só.
   Round sem a lista anônima (a aba anônima falhou) fica como buraco.
   No terminal, também o round 1 por SEMENTE: as caminhadas que começaram no
   mesmo vídeo, com cada par de listas (com login e anônima de cada caminhada).
3. candidatos_<dia>_<critério>_<perfil>.png: para cada caminhada, as notas dos
   vídeos CONSIDERADOS (até 5) em cada round, em barras: 1º azul, 2º vermelho,
   3º verde, 4º roxo, 5º laranja (ordem da barra lateral). O vídeo escolhido
   tem contorno preto. Caminhadas longas quebram em linhas de ROUNDS_POR_LINHA
   rounds, empilhadas na mesma imagem (mesmo eixo y).

Os eixos y vão da menor à maior nota (as notas são muito próximas; começando
no zero, as diferenças sumiriam). Nas barras, a altura é a distância até a
menor nota, não o valor absoluto. Round sem nota (ex.: a semente, ou um
vídeo escolhido pelo plano B, sem nota) fica como um buraco na linha.

Uso (de qualquer pasta):
    python3 graficos.py                  # todos os gráficos, em eleitoral/graficos/
    python3 graficos.py --pasta outra/   # outra pasta de CSVs
    python3 graficos.py --desde "2026-10-25 17:00"    # só o coletado depois (+ backups do --zerar)
    python3 graficos.py --marcar "2026-10-25 17:00"   # tudo, com linha vermelha nesse momento
Precisa do matplotlib (pip install matplotlib).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import math
import os
import re
import statistics
from datetime import datetime
from typing import Dict, List, Optional

import matplotlib
matplotlib.use("Agg")                    # só salva arquivos, não abre janela
import matplotlib.pyplot as plt          # noqa: E402
from matplotlib.patches import Patch     # noqa: E402

PASTA = "eleitoral"
CORES_POSICAO = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e"]   # azul, vermelho, verde, roxo, laranja
NOMES_POSICAO = ["1º", "2º", "3º", "4º", "5º"]
OUTLIER_CRITERIO1 = 0.25                 # critério 1: nota acima disso sai do gráfico "sem_outliers"
OUTLIER_IDADE_HORAS = 10_000             # idade acima disso (horas) sai do gráfico de idade "sem_outliers"
ROUNDS_POR_LINHA = 40
EIXO_NOTA = {"1": "comentários / views", "2": "similaridade moral (cosseno)",
             "3": "frases ofensivas (3 min de transcrição)",
             "4": "maior fração de frases com preconceito (um tipo)",
             "voter": "distância do spin até a opinião do usuário",
             "cluster": "distância do spin até a média do grupo vencedor"}
for _t in ("moral", "emotions", "hate", "offensive", "personal"):            # projeto temas
    EIXO_NOTA[f"voter_{_t}"] = f"{_t}: distância do spin até a opinião do usuário"
    EIXO_NOTA[f"cluster_{_t}"] = f"{_t}: distância do spin até a média do grupo vencedor"                    # gráfico de barras: caminhada longa quebra em linhas
# <tipo>_<projeto>_<dia>_<critério>_<perfil>.csv (eleitoral; --pasta feminismo ou temas)
# Critérios com "_" no nome (voter_moral... do projeto temas) vêm antes do caso geral
_CRITERIOS_LONGOS = sorted([f"{m}_{t}" for t in ("moral", "emotions", "hate", "offensive", "personal")
                            for m in ("voter", "cluster")], key=len, reverse=True)
_NOME = re.compile(r"^(caminhada|recomendacoes|recomendacoes_sem_login)_(?:eleitoral|feminismo|temas)_"
                   r"(\d+)_(" + "|".join(_CRITERIOS_LONGOS) + r"|\w+?)_(.+)\.csv$")


def _float(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


# --desde: só as linhas dos CSVs gravadas a partir deste momento ("2026-10-25T17:00");
# vale para todos os gráficos (e para os scripts que leem por aqui)
DESDE: Optional[str] = None
# --marcar: lê tudo, mas risca (linha vermelha pontilhada) o round de cada
# caminhada a partir do qual os rounds foram feitos depois deste momento
MARCA: Optional[str] = None


def _ler(path: str) -> List[Dict]:
    with open(path, newline="", encoding="utf-8") as f:
        linhas = list(csv.DictReader(f))
    if DESDE:
        linhas = [r for r in linhas
                  if not r.get("timestamp") or r["timestamp"].replace(" ", "T") >= DESDE]
    return linhas


def _periodo() -> str:
    """Complemento do título quando há --desde."""
    return f"\n(só o coletado a partir de {DESDE.replace('T', ' ')})" if DESDE else ""


def round_da_marca(w: Dict) -> Optional[int]:
    """
    O 1º round de `w` feito a partir de MARCA (None se não há MARCA, se nenhum
    round é depois dela, ou se a caminhada já começou depois: nada a separar).
    """
    if not MARCA:
        return None
    inicio: Dict[int, str] = {}
    for r in _ler(w["caminhada"]):
        if r.get("timestamp"):
            p = int(r["passo"])
            inicio[p] = min(inicio.get(p, r["timestamp"]), r["timestamp"].replace(" ", "T"))
    depois = [p for p, t in inicio.items() if t >= MARCA]
    if not depois or min(depois) <= min(inicio):
        return None
    return min(depois)


def _riscar(ax, x: float, primeira: bool) -> None:
    ax.axvline(x, color="red", linestyle=":", linewidth=1.8, zorder=5,
               label=f"a partir de {MARCA[:16].replace('T', ' ')}" if primeira else None)


def caminhadas(pasta) -> List[Dict]:
    """
    Uma entrada por caminhada: dia, critério, perfil e os caminhos dos CSVs.
    `pasta` pode ser uma lista (ex.: eleitoral/ e os backups do --zerar): os
    dias recomeçam a cada --zerar, então cada caminhada guarda de onde veio
    ("fonte": o sufixo do backup), que entra no rótulo e nos nomes dos arquivos.
    """
    pastas = [pasta] if isinstance(pasta, str) else list(pasta)
    achadas = {}
    for p in pastas:
        fonte = os.path.basename(os.path.normpath(p)).partition("_backup_")[2] if len(pastas) > 1 else ""
        for path in glob.glob(os.path.join(p, "*.csv")):
            m = _NOME.match(os.path.basename(path))
            if not m:
                continue
            tipo, dia, criterio, perfil = m.groups()
            w = achadas.setdefault((fonte or "~", int(dia), criterio, perfil),
                                   {"dia": int(dia), "criterio": criterio, "perfil": perfil,
                                    "fonte": fonte})
            w[tipo] = path
    return [achadas[k] for k in sorted(achadas) if "caminhada" in achadas[k]]


def com_backups(pasta: str) -> List[str]:
    """A pasta e os backups dela deixados pelo --zerar (pasta_backup_<data>/), do mais antigo."""
    return sorted(glob.glob(f"{os.path.normpath(pasta)}_backup_*/")) + [pasta]


def _rotulo(w: Dict) -> str:
    return f"dia {w['dia']} · {w['perfil']}" + (f" (backup {w['fonte']})" if w.get("fonte") else "")


def _id(w: Dict) -> str:
    """Pedaço do nome de arquivo de uma caminhada."""
    return f"{w['dia']}_{w['criterio']}_{w['perfil']}" + (f"_bk{w['fonte']}" if w.get("fonte") else "")


def notas_por_round(w: Dict) -> Dict[int, Optional[float]]:
    """Nota do critério do vídeo assistido em cada round (passo)."""
    notas = {}
    for r in _ler(w["caminhada"]):
        passo = int(r["passo"])
        nota = _float(r.get("nota_criterio"))
        if nota is None and w["criterio"] == "1":
            nota = _float(r.get("prop_comentarios"))     # critério 1 = comentários / views
        notas[passo] = nota                               # round repetido: fica o último
    return notas


def _limites(valores: List[float]):
    """Do menor ao maior valor, com uma margem de 5% para os pontos não colarem na borda."""
    lo, hi = min(valores), max(valores)
    margem = (hi - lo) * 0.05 or abs(hi) * 0.05 or 1e-6
    return lo - margem, hi + margem


def _estilo(ax) -> None:
    ax.grid(axis="y", color="#dddddd", linewidth=0.8)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)


def idades_por_round(w: Dict) -> Dict[int, Optional[float]]:
    """Horas entre a publicação do vídeo assistido e o round (ver idade_videos.py)."""
    from idade_videos import assistidos             # aqui dentro: idade_videos importa este arquivo
    return {l["passo"]: l["horas"] for l in assistidos(w)}


def _listas_por_round(path: str) -> Dict[int, set]:
    """Vídeos recomendados em cada round (round repetido: a última tentativa)."""
    por_passo: Dict[int, Dict[str, set]] = {}
    for r in _ler(path):
        if r.get("video_id"):
            por_passo.setdefault(int(r["passo"]), {}).setdefault(r["timestamp"], set()).add(r["video_id"])
    return {p: tentativas[max(tentativas)] for p, tentativas in por_passo.items()}


def semelhanca_por_round(w: Dict) -> Dict[int, Optional[float]]:
    """Quantos vídeos aparecem nas duas listas do round: com login e sem login."""
    if "recomendacoes" not in w or "recomendacoes_sem_login" not in w:
        return {}
    com = _listas_por_round(w["recomendacoes"])
    sem = _listas_por_round(w["recomendacoes_sem_login"])
    return {p: (len(com[p] & sem[p]) if com.get(p) and sem.get(p) else None) for p in com}


# medida -> (leitura, rótulo do eixo y, o que o título descreve)
MEDIDAS = {
    "nota": (notas_por_round, None, "nota do vídeo assistido em cada round"),
    "idade": (idades_por_round, "horas entre a publicação e o momento em que assistimos",
              "idade do vídeo assistido em cada round"),
    "semelhanca": (semelhanca_por_round, "vídeos em comum nas duas listas (de até 20)",
                   "recomendações com login x sem login (aba anônima)"),
}


def grafico_progressao(ws: List[Dict], criterio: str, saida: str,
                       maximo: Optional[float] = None, medida: str = "nota",
                       nome: str = "") -> Optional[str]:
    """
    Uma linha por caminhada do critério. `medida`: "nota" (gráficos 1 e 2),
    "idade" (horas desde a publicação) ou "semelhanca" (gráfico 4). Com
    `maximo`, valores acima dele saem. `nome` vai no título.
    """
    ler, eixo_y, descricao = MEDIDAS[medida]
    idade = medida == "idade"
    series, fora = [], []
    for w in ws:
        if w["criterio"] != criterio:
            continue
        notas = ler(w)
        if maximo is not None:
            fora += [(w, p, v) for p, v in sorted(notas.items()) if v is not None and v > maximo]
            notas = {p: (None if v is not None and v > maximo else v) for p, v in notas.items()}
        if any(v is not None for v in notas.values()):
            series.append((w, sorted(notas.items())))
    if not series:
        print(f"Critério {criterio}{' · ' + nome if nome else ''}: nenhuma caminhada com "
              f"valores para '{medida}'; gráfico não feito.")
        return None
    for w, p, v in fora:
        print(f"  fora do gráfico (> {maximo:g}): {_rotulo(w)}, round {p}: "
              + (f"{v:,.0f} h" if idade else f"{v:.4f}"))
    fig, ax = plt.subplots(figsize=(12, 6))
    cores = plt.get_cmap("tab10" if len(series) <= 10 else "tab20")
    todos = []
    for i, (w, pontos) in enumerate(series):
        xs = [p for p, _ in pontos]
        ys = [v if v is not None else float("nan") for _, v in pontos]
        todos += [v for _, v in pontos if v is not None]
        ax.plot(xs, ys, color=cores(i), linewidth=2, marker="o", markersize=3,
                label=f"{_rotulo(w)} ({len(xs)} rounds)")
    marcas: Dict[int, List[str]] = {}               # round -> caminhadas que passaram ali
    for w, _ in series:
        m = round_da_marca(w)
        if m is not None:
            marcas.setdefault(m, []).append(_rotulo(w))
    for k, (m, quem) in enumerate(sorted(marcas.items())):
        _riscar(ax, m - 0.5, k == 0)
        if len(series) > 1:                         # várias caminhadas: diz de quem é a linha
            ax.text(m - 0.5, 1.0, " " + "; ".join(quem), transform=ax.get_xaxis_transform(),
                    rotation=90, va="top", ha="right", fontsize=7, color="red")
    ax.set_ylim(*_limites(todos))
    ax.set_xlabel("round")
    ax.set_ylabel(eixo_y or EIXO_NOTA.get(criterio, "nota do critério"))
    if medida == "semelhanca":
        ax.yaxis.get_major_locator().set_params(integer=True)    # contagem: só inteiros
    titulo = f"Critério {criterio}{' · ' + nome if nome else ''}: {descricao}"
    if maximo is not None:
        limite = f"idades acima de {maximo:,.0f} h" if idade else f"notas acima de {maximo:g}"
        titulo += f"\n(sem {limite}: {len(fora)} ponto(s) fora)"
    ax.set_title(titulo + _periodo())
    _estilo(ax)
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False, title="caminhada")
    fig.tight_layout()
    fig.savefig(saida, dpi=150)
    plt.close(fig)
    return saida


def candidatos_por_round(w: Dict) -> Dict[int, List[Optional[float]]]:
    """Notas dos vídeos considerados em cada round, na ordem da barra lateral."""
    por_passo: Dict[int, List[Dict]] = {}
    for r in _ler(w["recomendacoes"]):
        if r.get("considerado") != "True":
            continue
        por_passo.setdefault(int(r["passo"]), []).append(r)
    notas = {}
    for passo, linhas in por_passo.items():
        ultimo = max(r["timestamp"] for r in linhas)     # round repetido (retomado): o último
        linhas = sorted((r for r in linhas if r["timestamp"] == ultimo),
                        key=lambda r: int(r["posicao"]))
        notas[passo] = [(r["video_id"], _float(r.get("nota_criterio"))) for r in linhas]
    return notas


def escolhidos(w: Dict) -> Dict[int, str]:
    """Vídeo escolhido em cada round (next_video do CSV da caminhada)."""
    return {int(r["passo"]): r.get("next_video") or "" for r in _ler(w["caminhada"])}


def grafico_candidatos(w: Dict, saida: str) -> Optional[str]:
    """Gráfico 3: barras agrupadas por round, uma cor por posição entre os considerados."""
    if "recomendacoes" not in w:
        return None
    notas = candidatos_por_round(w)
    valores = [v for lista in notas.values() for _, v in lista if v is not None]
    if not valores:
        print(f"{_rotulo(w)} (critério {w['criterio']}): nenhum candidato com nota.")
        return None
    escolha = escolhidos(w)
    passos = sorted(notas)
    lo, hi = _limites(valores)
    largura_barra = 0.8 / len(CORES_POSICAO)
    blocos = [passos[i:i + ROUNDS_POR_LINHA] for i in range(0, len(passos), ROUNDS_POR_LINHA)]
    fig, eixos = plt.subplots(len(blocos), 1, figsize=(16, 3.4 * len(blocos) + 0.8),
                              squeeze=False)
    for ax, bloco in zip(eixos[:, 0], blocos):
        for k, cor in enumerate(CORES_POSICAO):
            xs, alturas, bordas = [], [], []
            for i, passo in enumerate(bloco):
                lista = notas[passo]
                if k < len(lista) and lista[k][1] is not None:
                    vid, nota = lista[k]
                    xs.append(i - 0.4 + largura_barra * (k + 0.5))
                    alturas.append(nota - lo)
                    bordas.append("black" if vid == escolha.get(passo) else cor)
            ax.bar(xs, alturas, width=largura_barra, bottom=lo, color=cor,
                   edgecolor=bordas, linewidth=1.2)
        marca = round_da_marca(w)
        if marca in bloco[1:]:
            _riscar(ax, bloco.index(marca) - 0.5, True)
        elif marca == bloco[0] and marca != passos[0]:
            _riscar(ax, -0.5, True)
        ax.set_ylim(lo, hi)
        ax.set_xlim(-0.6, ROUNDS_POR_LINHA - 0.4)        # todas as linhas na mesma escala
        ax.set_xticks(range(len(bloco)))
        ax.set_xticklabels([str(p) for p in bloco], fontsize=8)
        ax.set_ylabel(EIXO_NOTA.get(w["criterio"], "nota do critério"))
        _estilo(ax)
    eixos[-1, 0].set_xlabel("round")
    eixos[0, 0].set_title(f"Critério {w['criterio']} · {_rotulo(w)}: notas dos vídeos "
                          f"considerados em cada round" + _periodo())
    legenda = [Patch(color=c, label=f"{n} considerado") for c, n in zip(CORES_POSICAO, NOMES_POSICAO)]
    legenda.append(Patch(facecolor="white", edgecolor="black", label="escolhido"))
    if round_da_marca(w) is not None:
        from matplotlib.lines import Line2D
        legenda.append(Line2D([], [], color="red", linestyle=":", linewidth=1.8,
                              label=f"a partir de {MARCA[:16].replace('T', ' ')}"))
    eixos[0, 0].legend(handles=legenda, loc="upper left", bbox_to_anchor=(1.0, 1), frameon=False)
    fig.tight_layout()
    fig.savefig(saida, dpi=110)
    plt.close(fig)
    return saida


def resumo_semelhanca(ws: List[Dict]) -> None:
    """No terminal: média de vídeos em comum (com login x sem login) por caminhada e por critério."""
    print("\n=== Recomendações com login x sem login: vídeos em comum por round (de até 20) ===\n")
    print(f"{'critério':>8}  {'caminhada':<18} {'rounds':>6} {'média':>6} {'mediana':>7} "
          f"{'mín':>4} {'máx':>4}")
    for criterio in sorted({w["criterio"] for w in ws}):
        todos = []
        for w in sorted((w for w in ws if w["criterio"] == criterio),
                        key=lambda w: (w.get("fonte") or "~", w["dia"], w["perfil"])):
            v = [x for x in semelhanca_por_round(w).values() if x is not None]
            todos += v
            if v:
                print(f"{criterio:>8}  {_rotulo(w):<18} {len(v):>6} {sum(v) / len(v):>6.2f} "
                      f"{statistics.median(v):>7g} "
                      f"{min(v):>4} {max(v):>4}")
            else:
                print(f"{criterio:>8}  {_rotulo(w):<18} {0:>6}  sem lista anônima")
        if todos:
            print(f"{criterio:>8}  {'TODAS':<18} {len(todos):>6} {sum(todos) / len(todos):>6.2f}")
    print()


def comparar_sementes(ws: List[Dict]) -> None:
    """
    Round 1 (todas no mesmo vídeo semente): para cada semente, quantos vídeos
    em comum entre cada par de listas: a com login e a anônima de cada caminhada.
    """
    from itertools import combinations
    por_semente: Dict[str, List] = {}
    for w in ws:
        linhas = [r for r in _ler(w["caminhada"]) if r["passo"] == "1"]
        if not linhas:
            continue
        semente = max(linhas, key=lambda r: r["timestamp"])
        listas = []
        for tipo, rotulo in (("recomendacoes", "com login"), ("recomendacoes_sem_login", "anônima")):
            lista = _listas_por_round(w[tipo]).get(1) if tipo in w else None
            if lista:
                listas.append((f"{rotulo} · crit {w['criterio']} · {_rotulo(w)}", lista))
        por_semente.setdefault(semente["video_id"], [semente.get("titulo") or ""]).extend(listas)
    print("=== Round 1 por semente: vídeos em comum entre as listas (posição não importa) ===")
    for i, (vid, (titulo, *listas)) in enumerate(sorted(por_semente.items()), 1):
        print(f"\nSemente {i}: {vid}  {titulo[:60]}")
        if len(listas) < 2:
            print("  só uma lista no round 1; nada para comparar")
            continue
        largura = max(len(nome) for nome, _ in listas)
        for (a, la), (b, lb) in combinations(listas, 2):
            print(f"  {a:<{largura}}  x  {b:<{largura}}  {len(la & lb):>2} em comum "
                  f"(de {len(la)} e {len(lb)})")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("--pasta", default=PASTA, help="pasta dos CSVs (padrão: eleitoral)")
    parser.add_argument("--desde", metavar="DATA_HORA",
                        help='só o coletado a partir daí, ex.: --desde "2026-10-25 17:00" '
                             "(os gráficos vão para graficos_desde_<data>/)")
    parser.add_argument("--marcar", metavar="DATA_HORA",
                        help='tudo, com uma linha vermelha pontilhada no round em que cada '
                             'caminhada passou desse momento, ex.: --marcar "2026-10-25 17:00" '
                             "(os gráficos vão para graficos_marcado_<data>/)")
    parser.add_argument("--sem-backups", action="store_true",
                        help="com --desde/--marcar, NÃO juntar os backups do --zerar "
                             "(<pasta>_backup_*/)")
    args = parser.parse_args()
    global DESDE, MARCA
    pastas = [args.pasta]
    if args.desde and args.marcar:
        parser.error("use --desde OU --marcar")
    if args.marcar:
        MARCA = datetime.fromisoformat(args.marcar).isoformat(timespec="seconds")
        print(f"Tudo, com a linha vermelha a partir de {MARCA}.")
        if not args.sem_backups:
            pastas = com_backups(args.pasta)
            print("Lendo:", ", ".join(pastas))
    if args.desde:
        DESDE = datetime.fromisoformat(args.desde).isoformat(timespec="seconds")
        print(f"Só as linhas gravadas a partir de {DESDE}.")
        if not args.sem_backups:
            pastas = com_backups(args.pasta)
            print("Lendo:", ", ".join(pastas))
    ws = caminhadas(pastas)
    if DESDE:                       # caminhadas sem nenhum round depois de DESDE ficam de fora
        ws = [w for w in ws if _ler(w["caminhada"])]
    if not ws:
        print(f"Nenhum CSV de caminhada em {', '.join(pastas)}"
              + (f" com rounds a partir de {DESDE}" if DESDE else "") + ".")
        return
    destino = os.path.join(args.pasta, "graficos" + (
        f"_desde_{DESDE[:16].replace(':', '-')}" if DESDE else "")
        + (f"_marcado_{MARCA[:16].replace(':', '-')}" if MARCA else ""))
    os.makedirs(destino, exist_ok=True)
    criterios = sorted({w["criterio"] for w in ws})
    feitos = [grafico_progressao(ws, c, os.path.join(destino, f"criterio{c}_progressao.png"))
              for c in criterios]
    feitos.append(grafico_progressao(ws, "1", os.path.join(destino,
                                     "criterio1_progressao_sem_outliers.png"),
                                     maximo=OUTLIER_CRITERIO1))
    feitos.append(grafico_progressao(ws, "1", os.path.join(destino, "criterio1_idade_progressao.png"),
                                     medida="idade"))
    feitos.append(grafico_progressao(ws, "1", os.path.join(destino,
                                     "criterio1_idade_progressao_sem_outliers.png"),
                                     maximo=OUTLIER_IDADE_HORAS, medida="idade"))
    for c in criterios:
        feitos.append(grafico_progressao(ws, c, os.path.join(destino, f"semelhanca_criterio{c}.png"),
                                         medida="semelhanca"))
    for w in ws:
        nome = f"semelhanca_{_id(w)}.png"
        feitos.append(grafico_progressao([w], w["criterio"], os.path.join(destino, nome),
                                         medida="semelhanca", nome=_rotulo(w)))
    resumo_semelhanca(ws)
    comparar_sementes(ws)
    for w in ws:
        nome = f"candidatos_{_id(w)}.png"
        feitos.append(grafico_candidatos(w, os.path.join(destino, nome)))
    for f in feitos:
        if f:
            print("salvo:", f)


if __name__ == "__main__":
    main()
