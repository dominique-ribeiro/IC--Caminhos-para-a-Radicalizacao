# -*- coding: utf-8 -*-
"""
comparar_traducoes.py

Compara 4 jeitos de traduzir os candidatos (pt -> en) ANTES de mudar a
caminhada, usando só o que já está no cache (sem navegador):

  atual   OPUS-MT (Helsinki-NLP/opus-mt-ROMANCE-en), pedaços de até 400
          caracteres, busca gulosa  — o que a caminhada usa hoje
  A       OPUS-MT, mas cortando em pedaços MENORES: título e cada comentário
          traduzidos SEPARADOS; transcrição frase a frase (frases longas sem
          pontuação cortadas em até 200 caracteres); busca gulosa
  A+B     A + beam search 4 (como Artetxe et al. 2023 no translate-test)
  A+B+C   A + B com o NLLB-200 distilled 600M (facebook/nllb-200-distilled-600M)

Todas usam a mesma limpeza/glossário (texto_traducao.limpar) e os MESMOS
classificadores; só muda a tradução. Para cada configuração mede:
  - tempo de tradução por vídeo;
  - palavras em inglês / palavras em português (se cair muito: o tradutor
    está PULANDO texto);
  - probabilidade de eleição e nota do critério (as mesmas contas da caminhada);
  - concordância com a "atual" (correlação de Spearman das notas, diferença
    média) e quantos vídeos mudam de lado no filtro de eleição;
  - nos rounds sorteados: se o vídeo ESCOLHIDO mudaria.

Amostra: rounds sorteados dos CSVs de recomendações; entram todos os
candidatos avaliados desses rounds (os que têm tradução em cache).

Saídas (eleitoral/validacao/):
  comparar_traducoes.html   traduções lado a lado + resumo (abra no navegador)
  comparar_traducoes.csv    uma linha por vídeo × configuração
  comparar_traducoes_cache.json   resultados já calculados (pode interromper
                                  com Ctrl+C e rodar de novo: continua)

Uso (com a caminhada PARADA: carrega modelos e usa o processador todo):
  python3 download_models.py nllb          # uma vez: baixa o NLLB-600M (~2,5 GB)
  python3 comparar_traducoes.py            # 8 rounds sorteados
  python3 comparar_traducoes.py --rounds 15 --configs atual A "A+B"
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
import statistics
import sys
import time
from collections import defaultdict
from typing import Dict, List, Optional

import comentarios
import modelos
import texto_traducao
from caminhada_eleicoes import (LIMIAR_ELEICAO, N_VALIDOS, PALAVRAS_POR_PARTE, ROTULOS_ELEICAO,
                                _media, nota_criterio)

PASTA = "eleitoral"
SAIDA_DIR = os.path.join(PASTA, "validacao")
CACHE_PATH = os.path.join(SAIDA_DIR, "comparar_traducoes_cache.json")
CONFIGS = ["atual", "A", "A+B", "A+B+C"]
NLLB = "facebook/nllb-200-distilled-600M"
MAX_CHARS_SEGMENTO = 200
NOMES_PARTES = ["título + 5 comentários", "1 min em 25%", "1 min em 50%", "1 min em 75%"]
_ARQ = re.compile(r"recomendacoes_eleitoral_(\d+)_([\d.]+)_(.+)\.csv$")
_FRASES = re.compile(r"(?<=[.!?…])\s+")


# ---------------------------------------------------------------------------
# Tradutores
# ---------------------------------------------------------------------------

def _marian():
    from transformers import MarianMTModel, MarianTokenizer
    return modelos._obter(modelos.TRADUTOR, lambda: (
        modelos._carregar(MarianTokenizer, modelos.TRADUTOR),
        modelos._carregar(MarianMTModel, modelos.TRADUTOR).eval()))[0]


def _nllb():
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    def carregar():
        try:
            tok = AutoTokenizer.from_pretrained(NLLB, src_lang="por_Latn", local_files_only=True)
        except Exception:
            print(f"Baixando o tokenizador do {NLLB}...")
            tok = AutoTokenizer.from_pretrained(NLLB, src_lang="por_Latn")
        return tok, modelos._carregar(AutoModelForSeq2SeqLM, NLLB).eval()
    return modelos._obter(NLLB, carregar)[0]


def traduzir_lista(segmentos: List[str], motor: str, beams: int) -> List[str]:
    """Traduz cada segmento separadamente (em lotes de 8)."""
    import torch
    segmentos = [s for s in segmentos if s.strip()]
    if not segmentos:
        return []
    if motor == "nllb":
        tok, m = _nllb()
        extra = {"forced_bos_token_id": tok.convert_tokens_to_ids("eng_Latn")}
    else:
        tok, m = _marian()
        extra = {}
    saida = []
    with torch.no_grad():
        for i in range(0, len(segmentos), 8):
            enc = tok(segmentos[i:i + 8], return_tensors="pt", padding=True, truncation=True,
                      max_length=512)
            gerado = m.generate(**enc, num_beams=beams, max_new_tokens=200, **extra)
            saida.extend(tok.batch_decode(gerado, skip_special_tokens=True))
    return [texto_traducao.limpar_saida(s) for s in saida]


# ---------------------------------------------------------------------------
# Segmentação
# ---------------------------------------------------------------------------

def _frases(texto: str) -> List[str]:
    """Frase a frase; frases longas (transcrição sem pontuação) em até 200 caracteres."""
    out = []
    for frase in _FRASES.split(" ".join(texto.split())):
        while len(frase) > MAX_CHARS_SEGMENTO:
            corte = frase.rfind(" ", 0, MAX_CHARS_SEGMENTO)
            corte = corte if corte > 0 else MAX_CHARS_SEGMENTO
            out.append(frase[:corte])
            frase = frase[corte:].strip()
        if frase:
            out.append(frase)
    return out


def _cortar_palavras(textos: List[str], limite: int) -> List[str]:
    """Mantém os textos em ordem até somar `limite` palavras (como a caminhada faz)."""
    out, resta = [], limite
    for t in textos:
        p = t.split()
        if not p or resta <= 0:
            continue
        out.append(" ".join(p[:resta]))
        resta -= len(p[:resta])
    return out


def segmentos_A(vid: str, titulo: str, i: int, parte_pt: str) -> List[str]:
    """
    Pedaços menores. Parte 0 (título + comentários): título e cada comentário
    traduzidos separados, refeitos a partir de comentarios/<id>.json com o
    mesmo corte de 150 palavras da caminhada. Demais partes: frase a frase.
    """
    itens = [parte_pt]
    if i == 0:
        com = (comentarios.carregar(vid) or {}).get("comentarios") or []
        if com:
            itens = _cortar_palavras([titulo or ""] + [c["texto"] for c in com[:5]],
                                     PALAVRAS_POR_PARTE)
    segs = []
    for t in itens:
        segs += _frases(texto_traducao.limpar(t))
    return [s for s in segs if s.strip(" .,;")]


# ---------------------------------------------------------------------------
# Avaliação de um vídeo numa configuração
# ---------------------------------------------------------------------------

def traduzir_partes(cfg: str, vid: str, titulo: str, partes_pt: List[str]) -> Dict:
    t0 = time.time()
    limpo = [texto_traducao.limpar(p) for p in partes_pt]
    if cfg == "atual":
        en = [texto_traducao.limpar_saida(modelos.traduzir(l)) for l in limpo]
        nseg = [len(modelos._pedacos(l)) if l else 0 for l in limpo]
    else:
        motor = "nllb" if cfg == "A+B+C" else "marian"
        beams = 4 if "B" in cfg else 1
        en, nseg = [], []
        for i, p in enumerate(partes_pt):
            segs = segmentos_A(vid, titulo, i, p)
            en.append(" ".join(traduzir_lista(segs, motor, beams)))
            nseg.append(len(segs))
    return {"en": en, "limpo": limpo, "segmentos": nseg, "tempo_traducao": time.time() - t0}


def pontuar(r: Dict, criterio: str) -> None:
    en = r["en"]
    pesos = [len(l.split()) for l in r["limpo"]]
    r["eleicao_partes"] = [max(modelos.zero_shot(t, ROTULOS_ELEICAO).values()) if t.strip() else 0.0
                           for t in en]
    r["prob_eleicao"] = _media(r["eleicao_partes"], pesos)
    r["notas_partes"] = [nota_criterio(criterio, t) if t.strip() else 0.0 for t in en]
    r["nota"] = _media(r["notas_partes"], pesos)
    pt_pal = sum(pesos)
    r["razao_palavras"] = sum(len(t.split()) for t in en) / pt_pal if pt_pal else None


# ---------------------------------------------------------------------------
# Amostra: rounds sorteados
# ---------------------------------------------------------------------------

def ler_rounds() -> Dict[tuple, List[Dict]]:
    """(dia, critério, perfil, passo) -> candidatos avaliados (passou/nao_e_eleicao), na ordem."""
    rounds = defaultdict(list)
    for path in glob.glob(os.path.join(PASTA, "recomendacoes_eleitoral_*.csv")):
        m = _ARQ.search(path)
        if not m:
            continue
        dia, crit, perfil = m.groups()
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("status") in ("passou", "nao_e_eleicao"):
                    rounds[(dia, crit, perfil, row["passo"])].append(row)
    for k in rounds:
        rounds[k].sort(key=lambda r: int(r["posicao"]))
    return rounds


def escolhido(cands: List[Dict], res: Dict[str, Dict]) -> Optional[str]:
    """Regra da caminhada (aproximada: só com os candidatos que foram avaliados)."""
    validos = [c["video_id"] for c in cands
               if res.get(c["video_id"]) and res[c["video_id"]]["prob_eleicao"] >= LIMIAR_ELEICAO]
    validos = validos[:N_VALIDOS]
    return max(validos, key=lambda v: res[v]["nota"]) if validos else None


def spearman(x: List[float], y: List[float]) -> Optional[float]:
    if len(x) < 3:
        return None

    def ranks(v):
        ordem = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[ordem[j + 1]] == v[ordem[i]]:
                j += 1
            for k in range(i, j + 1):
                r[ordem[k]] = (i + j) / 2
            i = j + 1
        return r
    rx, ry = ranks(x), ranks(y)
    try:
        return statistics.correlation(rx, ry)
    except statistics.StatisticsError:
        return None


# ---------------------------------------------------------------------------
# Saídas
# ---------------------------------------------------------------------------

_CSS = """
:root{--bg:#fbfaf8;--fg:#1d1d1b;--mut:#6b6b66;--linha:#e3e1dc;--card:#fff;--alto:#c2410c}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe7;--mut:#a3a29c;--linha:#33322f;--card:#1f1f1d;--alto:#fb923c}}
body{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif;padding:24px 16px;max-width:1500px;margin:auto}
h1{font-size:22px} h2{font-size:17px;margin:28px 0 6px}
.mut{color:var(--mut);font-size:12.5px}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13px;margin:6px 0 14px}
th,td{border-top:1px solid var(--linha);padding:6px;vertical-align:top;text-align:left;overflow-wrap:anywhere}
th{color:var(--mut);font-weight:500;font-size:12px}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.video{background:var(--card);border:1px solid var(--linha);border-radius:8px;padding:10px 12px;margin:12px 0}
.baixo{color:var(--alto);font-weight:600}
@media (max-width:800px){.lado table,.lado thead,.lado tbody,.lado tr,.lado th,.lado td{display:block}.lado thead{display:none}}
"""


def salvar(resultados: Dict, amostra: List[Dict], rounds_sel, configs, resumo_linhas, path_html, path_csv):
    e = html.escape
    with open(path_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["video_id", "titulo", "criterio", "config", "tempo_traducao_s", "razao_palavras_en_pt",
                    "prob_eleicao", "nota", "traducao_en"])
        for c in amostra:
            for cfg in configs:
                r = resultados.get(c["video_id"], {}).get(cfg)
                if r:
                    w.writerow([c["video_id"], c["titulo"], c["criterio"], cfg,
                                round(r["tempo_traducao"], 1), round(r["razao_palavras"] or 0, 2),
                                round(r["prob_eleicao"], 3), round(r["nota"], 3), " || ".join(r["en"])])
    out = [f"<!doctype html><html lang=pt-br><head><meta charset=utf-8>"
           f"<meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>Comparar traduções</title><style>{_CSS}</style></head><body>",
           "<h1>Comparação de traduções</h1>",
           "<p class=mut>atual = OPUS-MT, pedaços de 400 caracteres, gulosa · A = pedaços menores "
           "(cada comentário separado, frase a frase) · B = beam 4 · C = NLLB-200 600M. "
           "Mesma limpeza/glossário e mesmos classificadores em todas. "
           "<b>razão en/pt</b> baixa (&lt; 0,8) indica texto PULADO pelo tradutor.</p>",
           "<h2>Resumo</h2><table><thead><tr>"
           + "".join(f"<th>{e(h)}</th>" for h in resumo_linhas[0]) + "</tr></thead><tbody>"]
    for linha in resumo_linhas[1:]:
        out.append("<tr>" + "".join(f"<td class=num>{e(str(x))}</td>" for x in linha) + "</tr>")
    out.append("</tbody></table>")
    out.append("<h2>Vídeos</h2>")
    for c in amostra:
        res = resultados.get(c["video_id"], {})
        if not res:
            continue
        cfgs = [k for k in configs if k in res]
        out.append(f"<div class=video><b>{e(c['titulo'] or c['video_id'])}</b> "
                   f"<span class=mut>· critério {e(c['criterio'])} · "
                   f"<a href='https://www.youtube.com/watch?v={c['video_id']}' target=_blank>"
                   f"{c['video_id']}</a></span><div class=mut>"
                   + " · ".join(f"{k}: eleição {res[k]['prob_eleicao']:.2f}, nota {res[k]['nota']:.3f}, "
                                f"en/pt {res[k]['razao_palavras'] or 0:.2f}, {res[k]['tempo_traducao']:.0f}s"
                                for k in cfgs) + "</div>")
        out.append("<div class=lado><table><thead><tr><th style='width:9%'>trecho</th>"
                   "<th>português (limpo)</th>"
                   + "".join(f"<th>{e(k)}</th>" for k in cfgs) + "</tr></thead><tbody>")
        base = res[cfgs[0]]
        for i in range(len(base["limpo"])):
            pt_pal = len(base["limpo"][i].split()) or 1
            celulas = []
            for k in cfgs:
                t = res[k]["en"][i] if i < len(res[k]["en"]) else ""
                razao = len(t.split()) / pt_pal
                aviso = f"<div class=baixo>en/pt {razao:.2f}</div>" if razao < 0.8 else ""
                celulas.append(f"<td>{e(t)}<div class=mut>eleição {res[k]['eleicao_partes'][i]:.2f} · "
                               f"nota {res[k]['notas_partes'][i]:.3f}</div>{aviso}</td>")
            out.append(f"<tr><td>{e(NOMES_PARTES[i] if i < 4 else str(i))}</td>"
                       f"<td>{e(base['limpo'][i])}</td>{''.join(celulas)}</tr>")
        out.append("</tbody></table></div></div>")
    out.append("</body></html>")
    with open(path_html, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


def resumir(resultados, amostra, rounds_sel, configs):
    linhas = [["config", "vídeos", "tempo tradução/vídeo (média)", "razão en/pt (média)",
               "trechos com en/pt < 0,8", "Spearman nota vs atual (por critério)", "|Δ nota| médio vs atual",
               "mudam no filtro de eleição vs atual", "escolha muda (rounds)"]]
    for cfg in configs:
        rs = [(c, resultados[c["video_id"]][cfg]) for c in amostra
              if cfg in resultados.get(c["video_id"], {})]
        if not rs:
            continue
        tempos = [r["tempo_traducao"] for _, r in rs]
        razoes = [r["razao_palavras"] for _, r in rs if r["razao_palavras"]]
        baixos = sum(1 for _, r in rs for i, t in enumerate(r["en"])
                     if len(r["limpo"][i].split()) >= 10
                     and len(t.split()) / len(r["limpo"][i].split()) < 0.8)
        pares = [(resultados[c["video_id"]]["atual"], r) for c, r in rs
                 if "atual" in resultados[c["video_id"]]]
        # Spearman POR CRITÉRIO (as escalas dos critérios são diferentes)
        sp = None
        if cfg != "atual":
            por_crit = defaultdict(list)
            for c, r in rs:
                if "atual" in resultados[c["video_id"]]:
                    por_crit[c["criterio"]].append((resultados[c["video_id"]]["atual"]["nota"], r["nota"]))
            partes_sp = []
            for crit in sorted(por_crit):
                v = spearman([a for a, _ in por_crit[crit]], [b for _, b in por_crit[crit]])
                if v is not None:
                    partes_sp.append(f"{crit}: {v:.2f} (n={len(por_crit[crit])})")
            sp = "; ".join(partes_sp) or None
        dif = statistics.mean(abs(a["nota"] - b["nota"]) for a, b in pares) if pares and cfg != "atual" else None
        filtro = sum(1 for a, b in pares if (a["prob_eleicao"] >= LIMIAR_ELEICAO) != (b["prob_eleicao"] >= LIMIAR_ELEICAO))
        muda = total = 0
        if cfg != "atual":
            for k, cands in rounds_sel:
                ra = {c["video_id"]: resultados[c["video_id"]]["atual"] for c in cands
                      if "atual" in resultados.get(c["video_id"], {})}
                rb = {c["video_id"]: resultados[c["video_id"]][cfg] for c in cands
                      if cfg in resultados.get(c["video_id"], {})}
                if len(ra) == len(rb) == len(cands):
                    total += 1
                    muda += escolhido(cands, ra) != escolhido(cands, rb)
        linhas.append([cfg, len(rs), f"{statistics.mean(tempos):.1f}s",
                       f"{statistics.mean(razoes):.2f}" if razoes else "-",
                       baixos, "-" if sp is None else sp,
                       "-" if dif is None else f"{dif:.3f}",
                       "-" if cfg == "atual" else filtro,
                       "-" if cfg == "atual" else f"{muda}/{total}"])
    return linhas


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=8, help="rounds sorteados (padrão 8)")
    ap.add_argument("--configs", nargs="*", default=CONFIGS, choices=CONFIGS)
    ap.add_argument("--semente", type=int, default=7)
    args = ap.parse_args()
    configs = ["atual"] + [c for c in args.configs if c != "atual"]

    rounds = ler_rounds()
    if not rounds:
        sys.exit("Nenhum round com candidatos avaliados em eleitoral/.")
    rng = random.Random(args.semente)
    chaves = sorted(rounds)
    sel = rng.sample(chaves, min(args.rounds, len(chaves)))
    amostra, vistos, rounds_sel = [], set(), []
    for k in sel:
        cands = []
        for row in rounds[k]:
            cache = texto_traducao.ler_cache(row["video_id"])
            if not cache.get("partes_pt"):
                continue
            c = {"video_id": row["video_id"], "titulo": row.get("titulo", ""), "criterio": k[1],
                 "partes_pt": cache["partes_pt"]}
            cands.append(c)
            if (c["video_id"], c["criterio"]) not in vistos:
                vistos.add((c["video_id"], c["criterio"]))
                amostra.append(c)
        rounds_sel.append((k, cands))
    print(f"{len(sel)} rounds, {len(amostra)} vídeos; configurações: {', '.join(configs)}")

    os.makedirs(SAIDA_DIR, exist_ok=True)
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            resultados = json.load(f)
    except (OSError, ValueError):
        resultados = {}
    chave_res = lambda c: c["video_id"]                               # noqa: E731

    try:
        for n, c in enumerate(amostra, 1):
            for cfg in configs:
                ja = resultados.get(chave_res(c), {}).get(cfg)
                if ja and ja.get("criterio") == c["criterio"]:
                    continue
                print(f"[{n}/{len(amostra)}] {cfg:6s} {c['video_id']} {(c['titulo'] or '')[:50]}", flush=True)
                r = traduzir_partes(cfg, c["video_id"], c["titulo"], c["partes_pt"])
                pontuar(r, c["criterio"])
                r["criterio"] = c["criterio"]
                resultados.setdefault(chave_res(c), {})[cfg] = r
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(resultados, f, ensure_ascii=False)
    except KeyboardInterrupt:
        print("\nInterrompido: salvando o que já foi feito (rode de novo para continuar).")

    resumo = resumir(resultados, amostra, rounds_sel, configs)
    path_html = os.path.join(SAIDA_DIR, "comparar_traducoes.html")
    path_csv = os.path.join(SAIDA_DIR, "comparar_traducoes.csv")
    salvar(resultados, amostra, rounds_sel, configs, resumo, path_html, path_csv)
    print()
    larg = [max(len(str(l[i])) for l in resumo) for i in range(len(resumo[0]))]
    for l in resumo:
        print("  ".join(str(x).ljust(larg[i]) for i, x in enumerate(l)))
    print(f"\nPronto: {path_html}\n        {path_csv}")


if __name__ == "__main__":
    main()