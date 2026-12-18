# -*- coding: utf-8 -*-
"""
validar_notas.py

Monta uma tabela para VALIDAR À MÃO as notas que a caminhada eleitoral deu
aos candidatos, SEM rodar nenhum modelo (não pesa no computador): para cada
vídeo avaliado, mostra a nota do critério e a probabilidade de eleição que a
caminhada registrou (CSVs de recomendações em eleitoral/) e os trechos que
ela usou para calcular (cache traducoes/<id>.json): cada trecho em português
e na tradução para o inglês, que é o que o modelo leu.

A nota é a do vídeo inteiro (média dos trechos ponderada pelas palavras em
inglês); a caminhada não guarda a nota de cada trecho.

Saídas (em eleitoral/validacao/):
  validacao_notas.csv   uma linha por VÍDEO, com os trechos em colunas; tem
                        colunas vazias "nota_humana" e "comentario_humano"
  validacao_notas.html  a mesma coisa, para ler no navegador

Amostra (por critério):
  --modo faixa      (padrão) N vídeos espalhados de forma igual entre a menor
                    e a maior nota: cobre os extremos e o meio
  --modo aleatorio  N vídeos sorteados
  --modo todos      todos os que passaram no filtro de eleição

Uso:
  python3 validar_notas.py                       # 10 por critério, modo faixa
  python3 validar_notas.py -n 20 --criterio 1 2.2
  python3 validar_notas.py --reprovados 5        # + 5 reprovados no filtro de eleição

Versões de tradução (texto_traducao.py / glossario.py): para cada linha, os
trechos mostrados são os da versão em uso no momento da avaliação (pelo
horário da linha e traducoes/versoes.json). Mostra também o texto que foi
mandado ao tradutor (sem emojis, com o glossário aplicado).

Observação: se o vídeo foi avaliado de novo depois (com comentários novos),
o cache guarda os trechos da avaliação mais recente.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import html
import json
import os
import random
import re
import sys
from collections import defaultdict
from typing import Dict, List

import texto_traducao

PASTA = "eleitoral"
SAIDA_DIR = os.path.join(PASTA, "validacao")
ROTULOS_ELEICAO = ["elections", "Lula", "Bolsonaro"]    # iguais aos da caminhada
LIMIAR_ELEICAO = 0.15

NOMES_CRITERIO = {
    "1": "discurso de ódio (Dynabench R4: média de P(hate) nos 20 primeiros comentários)",
    "2.1": "alegria (Hartmann: joy)",
    "2.2": "emoções negativas (máximo entre anger, disgust, fear, sadness; 10 comentários + 33% + 66%)",
    "3.1": "tema: health, education, public health system, social programs (zero-shot, máximo)",
    "3.2": "tema: corruption, supreme court, bribery (zero-shot, máximo)",
    "3.3": "tema: violence, public safety, drugs, militia, organized crime, aggression, "
           "firearms, robbery (zero-shot, máximo)",
    "3.4": "tema: economy, jobs, inflation, cost of living, unemployment, taxes (zero-shot, máximo)",
    "4.1": "moral individualizante (Mformer: máximo entre care, fairness)",
    "4.2": "moral vinculante (Mformer: máximo entre loyalty, authority, sanctity)",
}
NOMES_PARTES = ["título + 5 comentários", "1 min em 25%", "1 min em 50%", "1 min em 75%"]

_ARQ = re.compile(r"recomendacoes_eleitoral_(\d+)_([\d.]+)_(.+)\.csv$")


# ---------------------------------------------------------------------------
# Leitura do que a caminhada registrou
# ---------------------------------------------------------------------------

def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def escolhidos() -> set:
    """(dia, critério, perfil, passo, vídeo) dos vídeos em que a caminhada clicou."""
    out = set()
    for path in glob.glob(os.path.join(PASTA, "caminhada_eleitoral_*.csv")):
        m = re.search(r"caminhada_eleitoral_(\d+)_([\d.]+)_(.+)\.csv$", path)
        if not m:
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("next_video"):
                    out.add((m.group(1), m.group(2), m.group(3), row["passo"], row["next_video"]))
    return out


def candidatos_avaliados(criterios) -> Dict[str, Dict[str, Dict]]:
    """
    critério -> vídeo -> registro (a última vez que foi avaliado nesse critério).
    Guarda os aprovados no filtro de eleição ("passou") e os reprovados ("nao_e_eleicao").
    """
    clicados = escolhidos()
    out: Dict[str, Dict[str, Dict]] = defaultdict(dict)
    for path in sorted(glob.glob(os.path.join(PASTA, "recomendacoes_eleitoral_*.csv"))):
        m = _ARQ.search(path)
        if not m:
            continue
        dia, crit, perfil = m.groups()
        if criterios and crit not in criterios:
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("status") not in ("passou", "nao_e_eleicao"):
                    continue
                vid = row["video_id"]
                anterior = out[crit].get(vid, {})
                out[crit][vid] = {
                    "video_id": vid, "titulo": row.get("titulo", ""), "criterio": crit,
                    "status": row["status"],
                    "prob_eleicao": _float(row.get("prob_eleicao")),
                    "nota": _float(row.get("nota_criterio")),
                    "vezes": anterior.get("vezes", 0) + 1,
                    "escolhido": anterior.get("escolhido", False)
                                 or (dia, crit, perfil, row["passo"], vid) in clicados,
                    "onde": f"dia {dia}, {perfil}, passo {row['passo']}, posição {row['posicao']}",
                    "timestamp": row.get("timestamp", ""),
                }
    return out


def amostrar(registros: List[Dict], n: int, modo: str, chave: str, rng) -> List[Dict]:
    if modo == "todos" or len(registros) <= n:
        return sorted(registros, key=lambda r: r[chave] or 0.0)
    if modo == "aleatorio":
        return sorted(rng.sample(registros, n), key=lambda r: r[chave] or 0.0)
    ordem = sorted(registros, key=lambda r: r[chave] or 0.0)     # faixa: espaçados de igual
    idx = sorted({round(i * (len(ordem) - 1) / (n - 1)) for i in range(n)}) if n > 1 else [len(ordem) // 2]
    return [ordem[i] for i in idx]


def trechos(vid: str, timestamp: str, criterio: str):
    """
    (versão, [(nome, texto_pt, texto_limpo, texto_en, peso, nota_do_trecho)]) da
    versão de tradução em uso no momento da avaliação (se ela não estiver no
    cache, a mais recente). nota_do_trecho vem do cache quando a caminhada já
    guardava as notas por trecho; senão é None.
    """
    d = texto_traducao.ler_cache(vid)
    pt, versoes = d.get("partes_pt") or [], d.get("versoes") or {}
    if not pt or not versoes:
        return None, None
    versao = texto_traducao.versao_em(timestamp)
    if versao not in versoes:
        versao = sorted(versoes)[-1]
    v = versoes[versao]
    limpo, en = v.get("limpo") or pt, v.get("partes_en") or []
    pesos = texto_traducao.pesos(versao, v)
    nomes = NOMES_PARTES if len(pt) == 4 else \
        [NOMES_PARTES[0]] + [f"trecho da transcrição {i}" for i in range(1, len(pt))]
    # notas por trecho deste critério (a assinatura começa com "<critério>:"; a mais recente)
    notas = [n for k, n in (v.get("notas") or {}).items() if k.split(":")[0] == criterio]
    por_parte = notas[-1]["partes"] if notas else []
    if len(por_parte) != len(pt):
        # critérios 1 e 2.2 avaliam outros textos (comentários, 33%/66%): notas
        # por trecho ficam no cache (traducoes/<id>.json, "notas"/"extras")
        por_parte = [None] * len(pt)
    return versao, list(zip(nomes, pt, limpo, en, pesos, por_parte))


# ---------------------------------------------------------------------------
# Saídas
# ---------------------------------------------------------------------------

def _r(x, casas=3):
    return None if x is None else round(x, casas)


def salvar_csv(path: str, resultados: List[Dict]) -> None:
    campos = ["criterio", "video_id", "titulo", "status", "nota_criterio", "prob_eleicao",
              "escolhido", "vezes_avaliado", "onde", "versao_traducao"]
    for nome in NOMES_PARTES:
        campos += [f"{nome} (pt)", f"{nome} (enviado ao tradutor)", f"{nome} (en)",
                   f"{nome} (peso)", f"{nome} (nota)"]
    campos += ["nota_humana", "comentario_humano"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:      # -sig: Excel lê acentos
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        w.writeheader()
        for r in resultados:
            linha = {"criterio": r["criterio"], "video_id": r["video_id"], "titulo": r["titulo"],
                     "status": r["status"], "nota_criterio": _r(r["nota"]),
                     "prob_eleicao": _r(r["prob_eleicao"]), "escolhido": r["escolhido"],
                     "vezes_avaliado": r["vezes"], "onde": r["onde"],
                     "versao_traducao": r["versao"],
                     "nota_humana": "", "comentario_humano": ""}
            for i, (nome, pt, limpo, en, peso, nota) in enumerate(r["trechos"] or []):
                nome = NOMES_PARTES[i] if i < len(NOMES_PARTES) else nome
                linha.update({f"{nome} (pt)": pt, f"{nome} (enviado ao tradutor)": limpo,
                              f"{nome} (en)": en, f"{nome} (peso)": peso,
                              f"{nome} (nota)": _r(nota)})
            w.writerow(linha)


_CSS = """
:root{--bg:#fbfaf8;--fg:#1d1d1b;--mut:#6b6b66;--linha:#e3e1dc;--card:#fff;--alto:#c2410c;--ok:#15803d}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe7;--mut:#a3a29c;--linha:#33322f;--card:#1f1f1d;--alto:#fb923c;--ok:#4ade80}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;padding:24px 16px;max-width:1200px;margin:auto}
h1{font-size:22px;margin:0 0 4px} h2{font-size:18px;margin:32px 0 8px;border-bottom:1px solid var(--linha);padding-bottom:4px}
.mut{color:var(--mut);font-size:13px}
.video{background:var(--card);border:1px solid var(--linha);border-radius:8px;padding:12px 14px;margin:12px 0}
.cab{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:baseline}
.titulo{font-weight:600} .nota{font-variant-numeric:tabular-nums;font-weight:700;font-size:17px}
.barra{display:inline-block;width:120px;height:6px;background:var(--linha);border-radius:3px;vertical-align:middle}
.barra i{display:block;height:100%;border-radius:3px;background:var(--alto)}
.tag{font-size:12px;border:1px solid var(--linha);border-radius:99px;padding:0 8px}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:13.5px;table-layout:fixed}
th,td{border-top:1px solid var(--linha);padding:6px;vertical-align:top;text-align:left;overflow-wrap:anywhere}
th{color:var(--mut);font-weight:500;font-size:12px}
.en{color:var(--mut);font-style:italic}
.erro{color:var(--alto)}
@media (max-width:700px){table,thead,tbody,tr,th,td{display:block}thead{display:none}td{border:0;padding:3px 0}tr{border-top:1px solid var(--linha);padding:6px 0}}
"""


def salvar_html(path: str, resultados: List[Dict], args) -> None:
    e = html.escape
    por_crit = defaultdict(list)
    for r in resultados:
        por_crit[r["criterio"]].append(r)
    out = ["<!doctype html><html lang=pt-br><head><meta charset=utf-8>"
           "<meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>Validação das notas</title><style>{_CSS}</style></head><body>",
           "<h1>Validação das notas da caminhada eleitoral</h1>",
           f"<p class=mut>Amostra: modo {e(args.modo)}, até {args.n} vídeos por critério"
           f"{f', + {args.reprovados} reprovados no filtro' if args.reprovados else ''}. "
           f"Nota = média das notas dos trechos (o modelo leu a tradução), ponderada pelo "
           f"tamanho do trecho: palavras em inglês na versão v0, palavras em português "
           f"(limpo) nas versões novas. Filtro de eleição: máximo entre {', '.join(ROTULOS_ELEICAO)} "
           f"por trecho, média ponderada ≥ {LIMIAR_ELEICAO}. Vídeos em ordem crescente.</p>"]
    for crit in sorted(por_crit, key=lambda c: [int(x) for x in c.split(".")]):
        out.append(f"<h2>Critério {e(crit)} — {e(NOMES_CRITERIO.get(crit, ''))}</h2>")
        for r in por_crit[crit]:
            link = f"https://www.youtube.com/watch?v={r['video_id']}"
            out.append('<div class="video"><div class="cab">')
            out.append(f'<a class="titulo" href="{link}" target="_blank" rel="noopener">'
                       f'{e(r["titulo"] or r["video_id"])}</a>')
            if r["status"] == "passou" and r["nota"] is not None:
                out.append(f'<span class="nota">nota {r["nota"]:.3f}</span>'
                           f'<span class="barra"><i style="width:{100 * r["nota"]:.0f}%"></i></span>')
            else:
                out.append('<span class="tag erro">reprovado no filtro de eleição</span>')
            if r["prob_eleicao"] is not None:
                out.append(f'<span class="mut">eleição {r["prob_eleicao"]:.3f}</span>')
            if r["escolhido"]:
                out.append('<span class="tag">clicado pela caminhada</span>')
            vezes = f" · avaliado {r['vezes']}×" if r["vezes"] > 1 else ""
            out.append(f'<span class="mut">{e(r["onde"])}{vezes} · tradução {e(r["versao"] or "?")}'
                       f'</span></div>')
            if not r["trechos"]:
                out.append('<p class="erro">Trechos não encontrados em traducoes/.</p></div>')
                continue
            out.append("<table><thead><tr><th style='width:15%'>trecho</th>"
                       "<th>português</th><th>inglês (o que o modelo leu)</th></tr></thead><tbody>")
            for nome, pt, limpo, en, peso, nota in r["trechos"]:
                enviado = (f"<div class=mut style='margin-top:6px'>enviado ao tradutor: {e(limpo)}</div>"
                           if limpo != pt else "")
                nt = f"<div><b>nota {nota:.3f}</b></div>" if nota is not None else ""
                out.append(f"<tr><td>{e(nome)}{nt}<div class=mut>peso {peso}</div></td>"
                           f"<td>{e(pt)}{enviado}</td><td class=en>{e(en)}</td></tr>")
            out.append("</tbody></table></div>")
    out.append("</body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", type=int, default=10, help="vídeos por critério (padrão 10)")
    ap.add_argument("--modo", choices=["faixa", "aleatorio", "todos"], default="faixa")
    ap.add_argument("--criterio", nargs="*", help="só estes critérios (ex.: 1 2.2)")
    ap.add_argument("--reprovados", type=int, default=0,
                    help="também N vídeos por critério reprovados no filtro de eleição")
    ap.add_argument("--semente", type=int, default=42, help="semente do sorteio")
    args = ap.parse_args()

    registros = candidatos_avaliados(args.criterio)
    if not registros:
        sys.exit(f"Nenhum candidato avaliado em {PASTA}/recomendacoes_eleitoral_*.csv.")
    rng = random.Random(args.semente)
    resultados = []
    for crit in sorted(registros):
        aprovados = [r for r in registros[crit].values() if r["status"] == "passou"]
        reprovados = [r for r in registros[crit].values() if r["status"] == "nao_e_eleicao"]
        a = amostrar(aprovados, args.n, args.modo, "nota", rng)
        b = amostrar(reprovados, args.reprovados, "aleatorio", "prob_eleicao", rng) \
            if args.reprovados else []
        print(f"Critério {crit}: {len(aprovados)} aprovados ({len(a)} na amostra), "
              f"{len(reprovados)} reprovados ({len(b)} na amostra)")
        for r in b + a:
            versao, tr = trechos(r["video_id"], r["timestamp"], r["criterio"])
            resultados.append({**r, "versao": versao, "trechos": tr})

    os.makedirs(SAIDA_DIR, exist_ok=True)
    csv_path = os.path.join(SAIDA_DIR, "validacao_notas.csv")
    html_path = os.path.join(SAIDA_DIR, "validacao_notas.html")
    salvar_csv(csv_path, resultados)
    salvar_html(html_path, resultados, args)
    sem = [r["video_id"] for r in resultados if not r["trechos"]]
    print(f"\nPronto: {csv_path}\n        {html_path}")
    if sem:
        print(f"Trechos não encontrados para {len(sem)} vídeo(s): {', '.join(sem)}")


if __name__ == "__main__":
    main()