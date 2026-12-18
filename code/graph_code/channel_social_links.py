# -*- coding: utf-8 -*-
"""
channel_social_links.py

Para TODOS os canais dos vídeos coletados até agora (caminhadas geométricas,
morais e antigas; vídeos assistidos e recomendados), verifica se o canal
tem link ou menção a Instagram ou X/Twitter em duas fontes:

  1. Descrição do canal (o texto do "Sobre"), via YouTube Data API.
     Barato: 1 unidade de cota a cada 50 canais.
  2. Links do "Sobre" (os ícones/links que aparecem no popup "Sobre" /
     "More about this channel"). A API NÃO devolve esses links, então eles
     são lidos da página do canal num Chrome anônimo, sem login (nada entra
     no histórico de nenhuma conta). Leva alguns segundos por canal.

Tudo fica em cache (canais_cache.json): pode interromper com Ctrl+C e rodar
de novo, que continua de onde parou.

Saídas:
  canais_redes_sociais.csv   uma linha por canal, com o que foi achado
  (e um resumo na tela: quantos canais têm Instagram, X, algum dos dois)

Uso:
  python3 channel_social_links.py                 # descrição + links do "Sobre"
  python3 channel_social_links.py --no-browser    # só a descrição (rápido, só API)
  python3 channel_social_links.py --paths-only    # só canais de vídeos ASSISTIDOS
  python3 channel_social_links.py --limit 20      # teste com poucos canais
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import json
import os
import random
import re
import time
from collections import Counter
from urllib.parse import parse_qs, unquote, urlparse

CACHE_PATH = "canais_cache.json"
OUTPUT = os.path.join(caminhos.ANALISE, "canais_redes_sociais.csv")

PAGE_SETTLE_SECS = (3.0, 5.0)
PAUSE_BETWEEN_CHANNELS = (2.0, 5.0)
RESTART_EVERY = 40
MAX_CONSECUTIVE_FAILURES = 8

# --- Reconhecimento de Instagram e X/Twitter ---------------------------------

_INSTAGRAM_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:https?://)?(?:www\.|m\.)?instagram\.com/([A-Za-z0-9_.]{2,30})",
    re.IGNORECASE)
_X_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:https?://)?(?:www\.|mobile\.)?(?:twitter|x)\.com/(?:#!/)?([A-Za-z0-9_]{1,15})\b",
    re.IGNORECASE)
# Caminhos dessas redes que não são perfis
_NAO_PERFIL = {"p", "reel", "reels", "stories", "explore", "accounts", "tv", "share",
               "intent", "home", "i", "search", "hashtag", "login", "signup", "settings"}
# Menções sem link: "IG: @fulano", "Instagram - @fulano", "Twitter @fulano", "X: @fulano"
_MENCAO_RE = {
    "instagram": re.compile(r"\b(?:instagram|insta|ig)\b\s*[:\-–|]?\s*@([A-Za-z0-9_.]{2,30})", re.IGNORECASE),
    "x": re.compile(r"(?:\btwitter\b|(?<![A-Za-z0-9])x(?![A-Za-z0-9]))\s*[:\-–|]?\s*@([A-Za-z0-9_]{1,15})",
                    re.IGNORECASE),
}


def _handles(regex, texto):
    achados = []
    for m in regex.finditer(texto or ""):
        h = m.group(1).rstrip(".").lower()
        if h and h not in _NAO_PERFIL and h not in achados:
            achados.append(h)
    return achados


def find_social(texto: str) -> dict:
    """{'instagram': [...], 'x': [...], 'mencao_instagram': [...], 'mencao_x': [...]}"""
    return {
        "instagram": _handles(_INSTAGRAM_RE, texto),
        "x": _handles(_X_RE, texto),
        "mencao_instagram": _handles(_MENCAO_RE["instagram"], texto),
        "mencao_x": _handles(_MENCAO_RE["x"], texto),
    }


def decode_youtube_redirect(href: str) -> str:
    """Links externos do YouTube passam por youtube.com/redirect?...&q=<url real>."""
    if not href:
        return ""
    p = urlparse(href)
    if p.netloc.endswith("youtube.com") and p.path == "/redirect":
        q = parse_qs(p.query).get("q", [""])[0]
        return unquote(q)
    return href


# --- Cache ---------------------------------------------------------------------

def load_cache():
    if os.path.isfile(CACHE_PATH):
        with open(CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"video_channel": {}, "channels": {}}


def save_cache(cache):
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE_PATH)


# --- Passo 1: vídeos -> canais (API) ------------------------------------------

def videos_to_channels(video_ids, cache):
    from walk import _get_client, API_RETRIES
    faltando = [v for v in video_ids if v not in cache["video_channel"]]
    if faltando:
        print(f"Buscando o canal de {len(faltando)} vídeo(s) na API "
              f"(~{(len(faltando) + 49) // 50} unidade(s) de cota)...")
    yt = _get_client()
    for i in range(0, len(faltando), 50):
        lote = faltando[i:i + 50]
        resp = yt.videos().list(part="snippet", id=",".join(lote)).execute(num_retries=API_RETRIES)
        achados = {it["id"]: it["snippet"].get("channelId") for it in resp.get("items", [])}
        for v in lote:
            cache["video_channel"][v] = achados.get(v)     # None = removido/privado
        save_cache(cache)


# --- Passo 2: descrição dos canais (API) ---------------------------------------

def channel_descriptions(channel_ids, cache):
    from walk import _get_client, API_RETRIES
    faltando = [c for c in channel_ids if "description" not in cache["channels"].get(c, {})]
    if faltando:
        print(f"Buscando a descrição de {len(faltando)} canal(is) na API "
              f"(~{(len(faltando) + 49) // 50} unidade(s) de cota)...")
    yt = _get_client()
    for i in range(0, len(faltando), 50):
        lote = faltando[i:i + 50]
        resp = yt.channels().list(part="snippet", id=",".join(lote)).execute(num_retries=API_RETRIES)
        achados = {it["id"]: it["snippet"] for it in resp.get("items", [])}
        for c in lote:
            sn = achados.get(c) or {}
            entry = cache["channels"].setdefault(c, {})
            entry["title"] = sn.get("title", "")
            entry["custom_url"] = sn.get("customUrl", "")
            entry["description"] = sn.get("description", "")
            entry["exists"] = c in achados
        save_cache(cache)


# --- Passo 3: links do "Sobre" (navegador anônimo) ------------------------------

_ABOUT_JS = """
const root = document.querySelector('ytd-about-channel-renderer, #about-container, tp-yt-paper-dialog')
             || document;
const hrefs = [...root.querySelectorAll('a[href]')].map(a => a.href);
const texto = (root.innerText || '').slice(0, 20000);
return [hrefs, texto, !!document.querySelector('ytd-about-channel-renderer')];
"""


def read_about_links(driver, channel_id):
    from browser_session import safe_get
    safe_get(driver, f"https://www.youtube.com/channel/{channel_id}/about")
    time.sleep(random.uniform(*PAGE_SETTLE_SECS))
    if "/sorry/" in driver.current_url:
        return None, "bot_check"
    hrefs, texto, achou_sobre = driver.execute_script(_ABOUT_JS)
    if not achou_sobre:
        # Às vezes o popup só abre clicando em "...more" no cabeçalho do canal
        driver.execute_script(
            "const b = document.querySelector('yt-description-preview-view-model "
            "truncated-text button, yt-description-preview-view-model'); if (b) b.click();")
        time.sleep(2.5)
        hrefs, texto, achou_sobre = driver.execute_script(_ABOUT_JS)
    urls = [decode_youtube_redirect(h) for h in hrefs]
    if not achou_sobre:
        return {"urls": urls, "text": texto}, "about_not_found"
    return {"urls": urls, "text": texto}, "ok"


def fetch_about(channel_ids, cache, limit=None):
    from fetch_reference_transcripts import _start_browser
    from browser_session import shutdown_session, save_screenshot
    pendentes = [c for c in channel_ids
                 if cache["channels"].get(c, {}).get("exists")
                 and cache["channels"][c].get("about_status") not in ("ok", "about_not_found")]
    if limit:
        pendentes = pendentes[:limit]
    print(f"Lendo o 'Sobre' de {len(pendentes)} canal(is) no navegador "
          f"(~{len(pendentes) * 8 / 60:.0f} min).")
    if not pendentes:
        return
    driver = _start_browser()
    desde, falhas = 0, 0
    try:
        for n, c in enumerate(pendentes, 1):
            if desde >= RESTART_EVERY + random.randint(-10, 10):
                shutdown_session(driver)
                time.sleep(random.uniform(15, 40))
                driver = _start_browser()
                desde = 0
            try:
                dados, status = read_about_links(driver, c)
            except Exception as e:
                dados, status = None, f"erro: {type(e).__name__}"
            desde += 1
            if status == "bot_check":
                save_screenshot(driver, "canais_verificacao_robo", c)
                print("O YouTube pediu verificação de robô. Parando; rode de novo mais tarde.")
                break
            entry = cache["channels"][c]
            entry["about_status"] = status
            if dados:
                social = find_social(" ".join(dados["urls"]) + "\n" + dados["text"])
                entry["about_instagram"] = social["instagram"]
                entry["about_x"] = social["x"]
            falhas = 0 if status == "ok" else falhas + 1
            if falhas >= MAX_CONSECUTIVE_FAILURES:
                save_screenshot(driver, "canais_sobre_falhou", c)
                print(f"{falhas} canais seguidos sem achar o 'Sobre': o layout pode ter mudado. "
                      f"Parando para inspecionar o screenshot.")
                break
            if n % 10 == 0:
                save_cache(cache)
                print(f"  {n}/{len(pendentes)}")
            time.sleep(random.uniform(*PAUSE_BETWEEN_CHANNELS))
    except KeyboardInterrupt:
        print("\nInterrompido; o que já foi lido está salvo.")
    finally:
        save_cache(cache)
        shutdown_session(driver)


# --- Principal -------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true", help="só a descrição (API)")
    parser.add_argument("--paths-only", action="store_true", help="só canais de vídeos assistidos")
    parser.add_argument("--limit", type=int, default=None, help="no máximo N canais no navegador")
    args = parser.parse_args()

    from build_all_graph import collect_walks
    walks, _ = collect_walks()
    videos = Counter()
    assistidos = set()
    for w in walks:
        for v in w["path"]:
            videos[v] += 1
            assistidos.add(v)
        if not args.paths_only and w["recs"]:
            for cands in w["recs"].values():
                for v in cands:
                    videos[v] += 1
    print(f"{len(walks)} caminhadas, {len(videos)} vídeos únicos.")

    cache = load_cache()
    videos_to_channels(sorted(videos), cache)
    por_canal = Counter()
    assistido_canal = Counter()
    for v, n in videos.items():
        c = cache["video_channel"].get(v)
        if c:
            por_canal[c] += n
            if v in assistidos:
                assistido_canal[c] += 1
    canais = sorted(por_canal)
    print(f"{len(canais)} canais únicos.")

    channel_descriptions(canais, cache)
    if not args.no_browser:
        fetch_about(canais, cache, args.limit)

    linhas = []
    for c in canais:
        e = cache["channels"].get(c, {})
        if not e.get("exists"):
            continue
        d = find_social(e.get("description", ""))
        ig_sobre, x_sobre = e.get("about_instagram", []), e.get("about_x", [])
        tem_ig = bool(d["instagram"] or ig_sobre)
        tem_x = bool(d["x"] or x_sobre)
        linhas.append({
            "channel_id": c, "titulo": e.get("title", ""), "custom_url": e.get("custom_url", ""),
            "aparicoes_nos_dados": por_canal[c], "videos_assistidos": assistido_canal[c],
            "instagram_descricao": " ".join(d["instagram"]), "x_descricao": " ".join(d["x"]),
            "instagram_sobre": " ".join(ig_sobre), "x_sobre": " ".join(x_sobre),
            "sobre_lido": e.get("about_status", "nao_lido"),
            "mencao_instagram_sem_link": " ".join(d["mencao_instagram"]),
            "mencao_x_sem_link": " ".join(d["mencao_x"]),
            "tem_instagram": int(tem_ig), "tem_x": int(tem_x), "tem_algum": int(tem_ig or tem_x),
        })

    with open(OUTPUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]) if linhas else ["channel_id"])
        w.writeheader()
        w.writerows(linhas)

    n = len(linhas)
    lidos = sum(1 for r in linhas if r["sobre_lido"] == "ok")

    def pct(k):
        return f"{k} ({100 * k / n:.0f}%)" if n else "0"
    print(f"\n=== {n} canais existentes ({lidos} com o 'Sobre' lido no navegador)")
    print(f"  Instagram (descrição ou Sobre): {pct(sum(r['tem_instagram'] for r in linhas))}")
    print(f"  X/Twitter (descrição ou Sobre): {pct(sum(r['tem_x'] for r in linhas))}")
    print(f"  Algum dos dois:                 {pct(sum(r['tem_algum'] for r in linhas))}")
    print(f"  Só pela descrição — Instagram: {sum(1 for r in linhas if r['instagram_descricao'])}, "
          f"X: {sum(1 for r in linhas if r['x_descricao'])}")
    print(f"  Menção sem link (ex.: 'IG: @fulano') — Instagram: "
          f"{sum(1 for r in linhas if r['mencao_instagram_sem_link'])}, "
          f"X: {sum(1 for r in linhas if r['mencao_x_sem_link'])}")
    if lidos < n and not args.no_browser:
        print(f"  ({n - lidos} canais sem o 'Sobre' lido: rode de novo para completar)")
    print(f"-> '{OUTPUT}'")


if __name__ == "__main__":
    main()