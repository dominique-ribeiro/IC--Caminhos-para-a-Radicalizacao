# -*- coding: utf-8 -*-
"""
idade_videos.py

"Idade" dos vídeos assistidos: horas entre a publicação do vídeo
(data_publicacao, da API, em UTC) e o momento em que a caminhada o assistiu
(timestamp da linha do CSV, hora local do computador, gravada no fim do
round, logo depois de assistir).

Imprime:
1. As TOP_N maiores notas do critério 1 entre os vídeos assistidos (todas as
   caminhadas do critério 1), com a idade de cada vídeo.
2. Para cada caminhada (critério 1 e 2), a média da idade dos vídeos
   assistidos (e a mediana: poucos vídeos muito antigos puxam a média).

Uso (de qualquer pasta, no mesmo computador que fez as caminhadas, por causa
do fuso horário):
    python3 idade_videos.py
    python3 idade_videos.py --top 50
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import statistics
from datetime import datetime, timezone
from typing import Dict, List, Optional

from graficos import PASTA, _float, _ler, _rotulo, caminhadas

TOP_N = 20


def _data(texto: str, utc: bool) -> Optional[datetime]:
    """data_publicacao vem em UTC ("...Z"); o timestamp, na hora local deste computador."""
    if not texto:
        return None
    try:
        d = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc) if utc else d.astimezone()
    return d


def idade_horas(linha: Dict) -> Optional[float]:
    """Horas entre a publicação e o momento em que foi assistido."""
    publicado = _data(linha.get("data_publicacao"), utc=True)
    assistido = _data(linha.get("timestamp"), utc=False)
    if not publicado or not assistido:
        return None
    return (assistido - publicado).total_seconds() / 3600


def assistidos(w: Dict) -> List[Dict]:
    """Uma linha por round (round repetido: a última), com nota e idade."""
    por_passo = {}
    for r in _ler(w["caminhada"]):
        nota = _float(r.get("nota_criterio"))
        if nota is None and w["criterio"] == "1":
            nota = _float(r.get("prop_comentarios"))       # critério 1 = comentários / views
        por_passo[int(r["passo"])] = {"w": w, "passo": int(r["passo"]), "nota": nota,
                                      "horas": idade_horas(r), "titulo": r.get("titulo") or "",
                                      "video_id": r.get("video_id") or ""}
    return [por_passo[p] for p in sorted(por_passo)]


def _horas(h: Optional[float]) -> str:
    if h is None:
        return "?"
    return f"{h:,.1f} h ({h / 24:,.1f} dias)".replace(",", " ")


def main() -> None:
    parser = argparse.ArgumentParser(description="Idade dos vídeos assistidos (horas).")
    parser.add_argument("--pasta", default=PASTA, help="pasta dos CSVs (padrão: eleitoral)")
    parser.add_argument("--top", type=int, default=TOP_N, help="quantas maiores notas (padrão: 20)")
    args = parser.parse_args()
    ws = caminhadas(args.pasta)
    if not ws:
        print(f"Nenhum CSV de caminhada em {args.pasta}/.")
        return
    linhas = {id(w): assistidos(w) for w in ws}

    # 1. Maiores notas do critério 1
    crit1 = [l for w in ws if w["criterio"] == "1" for l in linhas[id(w)] if l["nota"] is not None]
    top = sorted(crit1, key=lambda l: l["nota"], reverse=True)[:args.top]
    print(f"\n=== {len(top)} maiores notas do critério 1 (comentários / views) ===\n")
    print(f"{'#':>3}  {'nota':>8}  {'idade ao assistir':>26}  {'caminhada':<18} {'round':>5}  vídeo")
    for i, l in enumerate(top, 1):
        print(f"{i:>3}  {l['nota']:>8.4f}  {_horas(l['horas']):>26}  {_rotulo(l['w']):<18} "
              f"{l['passo']:>5}  {l['video_id']}  {l['titulo'][:50]}")

    # 2. Média por caminhada
    print("\n=== Idade média dos vídeos assistidos, por caminhada ===\n")
    print(f"{'critério':>8}  {'caminhada':<18} {'vídeos':>6}  {'média':>26}  {'mediana':>26}")
    for w in sorted(ws, key=lambda w: (w["criterio"], w["dia"], w["perfil"])):
        horas = [l["horas"] for l in linhas[id(w)] if l["horas"] is not None]
        if not horas:
            print(f"{w['criterio']:>8}  {_rotulo(w):<18} {0:>6}  {'?':>26}  {'?':>26}")
            continue
        print(f"{w['criterio']:>8}  {_rotulo(w):<18} {len(horas):>6}  "
              f"{_horas(statistics.mean(horas)):>26}  {_horas(statistics.median(horas)):>26}")
    print()


if __name__ == "__main__":
    main()
