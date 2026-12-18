import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import csv
import os
import random
import time
import psutil
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse, parse_qs
from urllib3.exceptions import HTTPError
from selenium.common.exceptions import WebDriverException
import browser_session
from browser_session import (
    start_session, shutdown_session, restart_session,
    next_restart_threshold, wait_for_playback, save_screenshot, safe_get,
)
from checkpoint import load_checkpoint, save_progress, mark_session_done
from account_cookies import chrome_info, chrome_major, chromedriver_path, load_profiles, release_profile, reserve_profile
from language_filter import decide_language


import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from googleapiclient.discovery import build


YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
if not YOUTUBE_API_KEY:
    raise SystemExit("Defina a variável de ambiente YOUTUBE_API_KEY "
                     "(ex.: export YOUTUBE_API_KEY=sua_chave).")
N_ROUNDS = 120
WATCH_TIME = 5 * 60
RESTART_AFTER_N_VIDEOS = 5
MAX_PLAYBACK_RETRIES = 3
MAX_CONSECUTIVE_CRASHES = 3
# None = escolhe sozinho o perfil livre com a caminhada mais antiga
# (account_cookies.choose_profile); um id ("conta1") fixa o perfil.
ACCOUNT_NAME = None
YOUTUBE_URL = "https://www.youtube.com/watch?v=PyLGTmWz37U"
HISTORY_URL = "https://www.youtube.com/feed/history"

# O intervalo de reinício é sorteado em browser_session (base ± variação);
# aqui a base passa a vir da constante deste arquivo.
browser_session.RESTART_EVERY_BASE = RESTART_AFTER_N_VIDEOS

METADATA_CSV = "video_metadata.csv"
METADATA_FIELDS = [
    "round", "video_id", "titulo", "descricao", "likes", "views",
    "comentarios", "data_publicacao", "canal", "category_id", "idioma",
    "duracao", "content_rating",
]

_youtube_client = None

# Novas tentativas da biblioteca da API em falhas de rede passageiras (ex.:
# ssl.SSLEOFError quando a conexão reaproveitada foi fechada pelo servidor
# durante um vídeo longo), com espera crescente entre elas.
API_RETRIES = 5

# Metadados já buscados nesta execução (video_id -> lista de get_video_metadata,
# ou None se o vídeo não existe). O filtro de idioma busca os candidatos de
# cada round em lote; os CSVs do fim da caminhada reaproveitam o que já veio.
_METADATA_CACHE: Dict[str, Optional[List]] = {}


def _get_client():
    """Cria (uma vez) e reutiliza o client da API, evitando overhead repetido."""
    global _youtube_client
    if _youtube_client is None:
        _youtube_client = build("youtube", "v3", developerKey=YOUTUBE_API_KEY)
    return _youtube_client


def _extract_video_id(video_id_or_url: str) -> str:
    """
    Aceita tanto um video_id puro (ex: 'dQw4w9WgXcQ') quanto uma URL completa
    (/watch?v=... ou /shorts/...) e retorna sempre o video_id.
    """
    if "youtube.com" in video_id_or_url or "youtu.be" in video_id_or_url:
        parsed = urlparse(video_id_or_url)
        if "youtu.be" in parsed.netloc:
            return parsed.path.lstrip("/")
        if parsed.path.startswith("/watch"):
            qs = parse_qs(parsed.query)
            vid = qs.get("v", [None])[0]
            if vid:
                return vid
        if parsed.path.startswith("/shorts/"):
            return parsed.path.split("/shorts/")[-1].split("/")[0]
    return video_id_or_url


def human_delay(min_s: float = 0.4, max_s: float = 2.2) -> None:
    """Pausa por um tempo aleatório, simulando tempo de reação humano."""
    time.sleep(random.uniform(min_s, max_s))


def random_scroll(driver, min_px: int = 200, max_px: int = 900) -> None:
    """
    Faz scroll por uma distância aleatória, em pequenos incrementos
    (em vez de um salto único), para simular scroll de mouse/touchpad
    real em vez de um scrollTo() instantâneo.
    """
    total = random.randint(min_px, max_px)
    step = 0
    direction = 1 if random.random() > 0.15 else -1  # ocasional scroll pra cima

    while step < total:
        chunk = random.randint(40, 160)
        driver.execute_script(f"window.scrollBy(0, {direction * chunk});")
        step += chunk
        time.sleep(random.uniform(0.03, 0.18))

    human_delay(0.8, 3.0)


def random_mouse_jiggle(driver) -> None:
    """
    Move o mouse (via ActionChains) para posições aleatórias na tela,
    simulando micro-movimentos que usuários reais fazem sem querer.
    """
    try:
        actions = ActionChains(driver)
        for _ in range(random.randint(1, 3)):
            x_offset = random.randint(-100, 100)
            y_offset = random.randint(-100, 100)
            actions.move_by_offset(x_offset, y_offset)
            actions.pause(random.uniform(0.05, 0.3))
        actions.perform()
    except Exception:
        pass


def browse_like_human(driver, duration_secs: float, watch_url: Optional[str] = None,
                      should_stop: Optional[Callable[[], bool]] = None) -> str:
    """
    Loop de navegação que alterna scroll, pausas e jiggle de mouse,
    por no máximo duration_secs segundos.
    - watch_url: encerra mais cedo quando esse vídeo terminar.
    - should_stop: função chamada entre as ações; se devolver True, encerra
      (é assim que uma estratégia decide o tempo durante o vídeo).
    Retorna o motivo da saída: "video_ended", "strategy_stop" ou "time_cap".
    """
    start = time.time()

    while time.time() - start < duration_secs:
        if watch_url and video_ended(driver, watch_url):
            print(f"[browse_like_human] Vídeo terminou após {time.time() - start:.0f}s "
                  f"(máximo: {duration_secs:.0f}s); seguindo para o próximo.")
            return "video_ended"
        if should_stop is not None and should_stop():
            return "strategy_stop"
        action = random.choices(
            population=["scroll", "jiggle", "idle"],
            weights=[0.45, 0.25, 0.30],
            k=1,
        )[0]

        if action == "scroll":
            random_scroll(driver)
        elif action == "jiggle":
            random_mouse_jiggle(driver)
        else:
            human_delay(1.5, 5.0)

    return "time_cap"


def build_driver() -> uc.Chrome:
    options = uc.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--start-maximized")
    options.add_argument("--window-size=1366,768")
    driver = uc.Chrome(
        options=options,
        version_main=chrome_major(),
        browser_executable_path=chrome_info()[0],
        driver_executable_path=chromedriver_path(),
        use_subprocess=True,
    )
    return driver


def is_watch_page(driver) -> bool:
    """
    Retorna True se a URL atual é uma página de vídeo (/watch).
    Se não for, imprime um aviso indicando se é Shorts, busca, ou outra coisa,
    e retorna False.
    """
    url = driver.current_url
    path = urlparse(url).path

    if path.startswith("/watch"):
        return True
    if path.startswith("/shorts"):
        print("shorts")
    elif path.startswith("/results"):
        print("search")
    else:
        print("none")
    return False


def is_watch_video(url: str) -> bool:
    """Mesma checagem que is_watch_page, mas recebendo a URL diretamente."""
    path = urlparse(url).path
    if path.startswith("/watch"):
        return True
    if path.startswith("/shorts"):
        print("shorts")
    elif path.startswith("/results"):
        print("search")
    else:
        print("none")
    return False


def is_actually_playing(driver, video_el) -> bool:
    return driver.execute_script("""
        var v = arguments[0];
        return !v.paused && !v.ended && v.readyState > 2 && v.currentTime > 0;
    """, video_el)


def _tecla_k(driver) -> None:
    """Aperta 'k' (play/pause do YouTube) direto na página, pelo DevTools: funciona com a
    janela minimizada (o ActionChains precisa de um elemento com tamanho na tela)."""
    for tipo in ("keyDown", "keyUp"):
        driver.execute_cdp_cmd("Input.dispatchKeyEvent", {
            "type": tipo, "key": "k", "code": "KeyK", "text": "k" if tipo == "keyDown" else "",
            "windowsVirtualKeyCode": 75, "nativeVirtualKeyCode": 75})


def _esperar_tocar(driver, video_el, segundos: float) -> bool:
    fim = time.time() + segundos
    while time.time() < fim:
        try:
            if is_actually_playing(driver, video_el):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


# Com a janela minimizada a página fica "hidden": o Chrome não começa a carregar o vídeo
# (readyState 0) e o botão de play não tem tamanho para ser clicado. Depois que o vídeo
# começou, ele segue tocando minimizado. Se nada mais der certo, a janela aparece por até
# PLAY_JANELA_SECS só para o vídeo começar, e volta a ser minimizada.
PLAY_JANELA_SECS = 12


def play_video(driver) -> bool:
    try:
        video_el = driver.find_element(By.TAG_NAME, "video")
    except Exception:
        print("[play_video] Elemento <video> não encontrado.")
        return False
    if is_actually_playing(driver, video_el):
        return True

    tentativas = [
        ("playVideo", lambda: driver.execute_script(
            "var p = document.getElementById('movie_player');"
            "if (p && p.playVideo) p.playVideo();")),
        ("video.play", lambda: driver.execute_script(
            "var r = arguments[0].play(); if (r && r.catch) r.catch(function(){});", video_el)),
        ("tecla k", lambda: _tecla_k(driver)),
    ]
    for nome, fazer in tentativas:
        try:
            fazer()
        except Exception as e:
            print(f"[play_video] {nome} falhou ({type(e).__name__}).")
            continue
        if _esperar_tocar(driver, video_el, 2.5):
            return True

    # Último recurso: a página está escondida (janela minimizada)? mostra a janela até tocar
    try:
        escondida = driver.execute_script("return document.visibilityState") == "hidden"
    except Exception:
        escondida = False
    if not escondida:
        print("[play_video] o vídeo não começou (a página está visível).")
        return False
    import account_cookies
    sua = account_cookies._janela_ativa()
    tocou = False
    with account_cookies.janela_aberta(driver):          # o vigia não minimiza enquanto isso
        try:
            driver.maximize_window()                      # tira do minimizado
            time.sleep(1)
            for _, fazer in tentativas:
                try:
                    fazer()
                except Exception:
                    pass
                if _esperar_tocar(driver, video_el, PLAY_JANELA_SECS / len(tentativas)):
                    tocou = True
                    break
        except Exception as e:
            print(f"[play_video] não deu para mostrar a janela ({type(e).__name__}).")
        finally:
            account_cookies.minimizar_janela(driver)
            if sua:
                account_cookies._xdotool("windowactivate", sua)   # o foco volta para você
    print(f"[play_video] janela mostrada por instantes para o vídeo começar: "
          f"{'tocando' if tocou else 'ainda parado'}.")
    return tocou


def is_ad_playing(driver) -> bool:
    """
    Retorna True se um anúncio está tocando no player atual.
    Usa múltiplos sinais do DOM do player do YouTube, já que a estrutura
    muda com frequência e um único seletor é frágil.
    """
    try:
        player = driver.find_element(By.ID, "movie_player")
        classes = player.get_attribute("class") or ""
        if "ad-showing" in classes or "ad-interrupting" in classes:
            return True
    except Exception:
        pass

    ad_indicators = [
        ".ytp-ad-player-overlay",
        ".ytp-ad-skip-button",
        ".ytp-ad-skip-button-modern",
        ".ytp-ad-preview-container",
        ".video-ads.ytp-ad-module",
    ]
    for selector in ad_indicators:
        try:
            el = driver.find_element(By.CSS_SELECTOR, selector)
            if el.is_displayed():
                return True
        except Exception:
            continue
    return False


def video_ended(driver, watch_url: str) -> bool:
    """
    True se o vídeo que estamos assistindo terminou. Dois sinais:
    - o YouTube já trocou de vídeo sozinho (autoplay), ou seja, a URL mudou
    - o <video> do player marca ended
    Durante anúncios ignoramos o 'ended': o anúncio usa o mesmo player e
    pode marcar ended ao acabar, o que daria um falso "fim do vídeo".
    """
    if _extract_video_id(driver.current_url) != _extract_video_id(watch_url):
        return True
    if is_ad_playing(driver):
        return False
    return bool(driver.execute_script(
        "var v = document.querySelector('#movie_player video') || document.querySelector('video');"
        "return !!v && v.ended;"
    ))


PACIENCIA_BARRA_SECS = 30.0  # quanto tempo, no total, esperar a barra "a seguir" crescer
# leva à tela o fim da barra "a seguir" (o continuation, ou o último card): carrega mais.
# Só para BAIXO: se o fim já passou da tela, não sobe de volta.
_FIM_DA_BARRA_JS = """
var r = document.querySelector('#related') ||
        document.querySelector('ytd-watch-next-secondary-results-renderer');
if (!r) return false;
var alvo = r.querySelector('ytd-continuation-item-renderer');
if (!alvo) { var a = r.querySelectorAll('a[href*="/watch"]'); alvo = a[a.length - 1]; }
if (!alvo) return false;
var y = alvo.getBoundingClientRect().bottom - window.innerHeight + 200;
if (y > 0) window.scrollBy(0, y);
return true;
"""


def _rolar_para_baixo(driver, min_px: int, max_px: int) -> None:
    """Como random_scroll, mas sempre para baixo (em pequenos passos, como a roda do mouse)."""
    total, feito = random.randint(min_px, max_px), 0
    while feito < total:
        passo = random.randint(40, 160)
        driver.execute_script(f"window.scrollBy(0, {passo});")
        feito += passo
        time.sleep(random.uniform(0.03, 0.18))


def get_recommended_urls(driver, n: int = 10, max_retries: int = 3,
                         paciencia: float = PACIENCIA_BARRA_SECS) -> List[str]:
    """
    Ancora em containers estáveis da página ("#related" e o renderer
    genérico da barra) e filtra por padrão de URL, em vez de depender
    dos nomes exatos dos componentes de card (que mudam com frequência).

    A barra vem com ~20 e carrega o resto quando o FIM dela entra na tela: rola só para
    baixo até o fim da barra e espera crescer, por até `paciencia` segundos no total.
    Uma janela MINIMIZADA não carrega mais (a página fica "oculta" e o YouTube não percebe
    o fim na tela): nesse caso fica com o que veio (~20), sem trazer a janela para a frente.
    (max_retries: mantido por compatibilidade; a paciência é que manda.)
    """
    container_selectors = [
        "#related",
        "ytd-watch-next-secondary-results-renderer",
    ]

    def _find_container():
        for sel in container_selectors:
            found = driver.find_elements(By.CSS_SELECTOR, sel)
            if found:
                return found[0]
        return None

    def _collect() -> List[str]:
        container = _find_container()
        if container is None:
            return []
        urls: List[str] = []
        seen = set()
        for el in container.find_elements(By.CSS_SELECTOR, "a"):
            href = el.get_attribute("href")
            if not href or href in seen:
                continue
            parsed = urlparse(href)
            if not (parsed.path.startswith("/watch") or parsed.path.startswith("/shorts")):
                continue
            seen.add(href)
            urls.append(href)
            if len(urls) >= n:
                break
        return urls

    def _esperar(segundos: float, urls: List[str]) -> List[str]:
        fim = time.time() + segundos
        while len(urls) < n and time.time() < fim:
            _rolar_para_baixo(driver, 150, 400)
            try:
                driver.execute_script(_FIM_DA_BARRA_JS)
            except WebDriverException:
                pass
            time.sleep(random.uniform(0.8, 1.5))
            urls = _collect()
        return urls

    t0 = time.time()
    urls = _collect()
    if _find_container() is None:
        print("[get_recommended_urls] Nenhum container de recomendações encontrado na página.")
    oculta = False
    try:
        oculta = driver.execute_script("return document.visibilityState") == "hidden"
    except WebDriverException:
        pass
    # minimizada: a espera não adianta (a barra não cresce sem a janela na tela) e abrir a
    # janela a traria para a frente: fica com o que a página trouxe (~20)
    if oculta:
        return _esperar(3.0, urls)
    urls = _esperar(paciencia, urls)
    if len(urls) < n:
        print(f"[get_recommended_urls] Aviso: só {len(urls)}/{n} recomendações "
              f"depois de {time.time() - t0:.0f} s esperando a barra carregar.")
    return urls


def click_recommended(driver, i: int) -> bool:
    """
    Clica na i-ésima recomendação (0-indexado) da barra lateral atual.
    Retorna True se o clique foi feito com sucesso.
    (Não usada no run_walk, que navega direto por URL — mantida
    disponível caso queira trocar para clique real depois.)
    """
    selector = "ytd-watch-next-secondary-results-renderer ytd-compact-video-renderer a#thumbnail, " \
            "ytd-watch-next-secondary-results-renderer ytd-compact-radio-renderer a#thumbnail, " \
            "ytd-watch-next-secondary-results-renderer ytd-compact-playlist-renderer a#thumbnail"
    elements = driver.find_elements(By.CSS_SELECTOR, selector)
    if i < 0 or i >= len(elements):
        print(f"[click_recommended] Índice {i} fora do intervalo (0 a {len(elements) - 1}).")
        return False
    target = elements[i]
    href = target.get_attribute("href")
    try:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
        time.sleep(0.3)
        ActionChains(driver).move_to_element(target).pause(0.2).click().perform()
        print(f"[click_recommended] Clicado no índice {i}: {href}")
        return True
    except Exception as e:
        print(f"[click_recommended] Falha ao clicar no índice {i}: {e}")
        return False


def _metadata_from_item(item: dict) -> List:
    """Converte um item de videos().list na lista usada nos CSVs."""
    snippet = item.get("snippet", {})
    statistics = item.get("statistics", {})
    content_details = item.get("contentDetails", {})
    return [
        snippet.get("title"),
        snippet.get("description"),
        statistics.get("likeCount"),
        statistics.get("viewCount"),
        statistics.get("commentCount"),
        snippet.get("publishedAt"),
        snippet.get("channelTitle"),
        snippet.get("categoryId"),
        snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage"),
        content_details.get("duration"),
        content_details.get("contentRating", {}),
    ]


def get_videos_metadata_batch(video_ids_or_urls: List[str]) -> Dict[str, Optional[List]]:
    """
    Busca metadados de vários vídeos com o mínimo de chamadas à API: até 50
    ids por chamada, e cada chamada custa 1 unidade de cota, não importa
    quantos ids leve. Vídeos já em cache não são buscados de novo.
    Retorna {video_id: metadados ou None}.
    """
    ids = [_extract_video_id(v) for v in video_ids_or_urls]
    missing = [v for v in dict.fromkeys(ids) if v not in _METADATA_CACHE]
    youtube = _get_client()
    for i in range(0, len(missing), 50):
        chunk = missing[i:i + 50]
        response = youtube.videos().list(
            part="snippet,statistics,contentDetails,status",
            id=",".join(chunk),
        ).execute(num_retries=API_RETRIES)
        found = {item["id"]: _metadata_from_item(item) for item in response.get("items", [])}
        for vid in chunk:
            _METADATA_CACHE[vid] = found.get(vid)
    return {vid: _METADATA_CACHE[vid] for vid in ids}


def get_video_metadata(video_id_or_url: str) -> Optional[List]:
    """
    Retorna uma lista com, nesta ordem:
    [titulo, descricao, likes, views, comentarios, data_publicacao,
     canal, category_id, idioma, duracao, content_rating]

    Retorna None se o vídeo não for encontrado (ex: removido/privado).
    Usa o cache: se o vídeo já foi buscado nesta execução (por exemplo pelo
    filtro de idioma), os números são os daquele momento.
    """
    video_id = _extract_video_id(video_id_or_url)
    metadata = get_videos_metadata_batch([video_id])[video_id]
    if metadata is None:
        print(f"[get_video_metadata] Vídeo não encontrado (removido/privado?): {video_id}")
    return metadata


def skip_ad(driver) -> bool:
    skip_selectors = [
        ".ytp-ad-skip-button-modern",
        ".ytp-ad-skip-button",
        ".ytp-skip-ad-button",
    ]

    for selector in skip_selectors:
        try:
            btn = driver.find_element(By.CSS_SELECTOR, selector)
            if btn.is_displayed() and btn.is_enabled():
                btn.click()
                print("[skip_ad] Anúncio pulado com sucesso.")
                return True
        except Exception:
            continue
    return False


def set_playback_speed_2x(driver) -> bool:
    """
    Define a velocidade de reprodução do vídeo atual para 2x.
    Retorna True se a mudança foi confirmada, False caso contrário.
    """
    try:
        video_el = driver.find_element(By.TAG_NAME, "video")
    except Exception:
        print("[set_playback_speed_2x] Elemento <video> não encontrado.")
        return False

    try:
        driver.execute_script("arguments[0].playbackRate = 2.0;", video_el)
        time.sleep(0.2)
        current_rate = driver.execute_script("return arguments[0].playbackRate;", video_el)
        if current_rate == 2.0:
            return True
        print(f"[set_playback_speed_2x] Velocidade ficou em {current_rate}, não 2x.")
        return False
    except Exception as e:
        print(f"[set_playback_speed_2x] Falha ao ajustar velocidade: {e}")
        return False


def truncated_geometric(p: float, N: int) -> List[float]:
    if not (0 < p <= 1):
        raise ValueError(f"p deve estar em (0, 1], recebido: {p}")
    if N <= 0:
        raise ValueError(f"N deve ser positivo, recebido: {N}")
    probs = []
    for i in range(N):
        prob = ((1 - p) ** i * p) / (1 - (1 - p) ** N)
        probs.append(prob)
    return probs


def clean_recommended(rec_list: List[str]) -> List[str]:
    """
    Remove da lista qualquer URL que não seja de vídeo (/watch ou /shorts).
    Reescrita sem popar durante a iteração (o pop(i) enquanto itera por
    índice pulava elementos e podia deixar lixo na lista).
    """
    return [url for url in rec_list if is_watch_video(url)]


LANGUAGE_LOG_FIELDS = ["round", "position", "video_id", "idioma_api", "idioma_texto",
                       "aceito", "candidato"]


def filter_by_language(recs: List[str], languages: Tuple[str, ...], n: int,
                       accept_unknown: bool, round_num: int,
                       log_csv: Optional[str] = None) -> List[str]:
    """
    Mantém, na ordem da barra, os primeiros n vídeos cujo idioma está em
    `languages` (regra em language_filter.decide_language). Todos os vídeos
    avaliados vão para log_csv, aceitos ou não, para dar para medir depois
    quanto o filtro cortou.
    """
    metadata = get_videos_metadata_batch(recs)
    kept: List[str] = []
    rows = []
    for pos, url in enumerate(recs):
        vid = _extract_video_id(url)
        meta = metadata.get(vid)
        if meta is None:
            ok, api_lang, txt_lang = False, None, None   # removido/privado
        else:
            ok, api_lang, txt_lang = decide_language(meta[0], meta[1], meta[8],
                                                     languages, accept_unknown)
        candidato = ok and len(kept) < n
        if candidato:
            kept.append(url)
        rows.append([round_num, pos, vid, api_lang, txt_lang, ok, candidato])

    if log_csv:
        file_exists = os.path.isfile(log_csv)
        with open(log_csv, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(LANGUAGE_LOG_FIELDS)
            writer.writerows(rows)

    n_ok = sum(r[5] for r in rows)
    print(f"[filter_by_language] {n_ok}/{len(recs)} recomendações em {'/'.join(languages)}; "
          f"{len(kept)} viraram candidatos.")
    return kept


def current_video_id(driver) -> Optional[str]:
    """
    Id do vídeo que o PLAYER está mostrando. Usa a API JS do player, porque
    depois de um carregamento lento a URL pode já ser a nova enquanto a
    página (player e barra lateral) ainda é a antiga.
    """
    try:
        vid = driver.execute_script(
            "var p = document.getElementById('movie_player');"
            "return (p && p.getVideoData) ? p.getVideoData().video_id : null;"
        )
        if vid:
            return vid
    except WebDriverException:
        pass
    return _extract_video_id(driver.current_url)


def _history_empty_or_report(driver, motivo: str) -> bool:
    """
    Chamada quando a limpeza não completou. Recarrega a página de histórico
    e confere se ela ainda lista algum vídeo. Sem vídeos: o histórico já
    está limpo (o YouTube pode nem abrir o popup nesse caso). Com vídeos:
    salva um screenshot para diagnóstico.
    """
    safe_get(driver, HISTORY_URL)
    time.sleep(3.0)
    videos = driver.find_elements(
        By.CSS_SELECTOR, "ytd-browse a[href*='/watch?v='], ytd-browse a[href*='/shorts/']"
    )
    if not videos:
        print(f"[clear_watch_history] {motivo}, mas o histórico já está vazio; seguindo.")
        return True
    save_screenshot(driver, "historico_nao_limpo")
    print(f"[clear_watch_history] {motivo}, e o histórico ainda lista {len(videos)} link(s) de vídeo.")
    return False


def _clicar(driver, el) -> None:
    """Clique normal; se algo estiver na frente (ou a janela minimizada), clique por JS."""
    try:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
        el.click()
    except WebDriverException:
        driver.execute_script("arguments[0].click();", el)


def clear_watch_history(driver, timeout: int = 10, tentativas: int = 2) -> bool:
    """
    Limpa todo o histórico de visualização. Retorna True se o histórico
    terminou limpo: porque a limpeza foi confirmada (e a página não lista mais
    vídeos), ou porque já estava vazio. Cobre textos em português e inglês.

    Com as janelas minimizadas (MINIMIZAR), o Chrome pode não desenhar o popup de
    confirmação: a janela volta ao tamanho normal (sem pegar o foco) só durante a
    limpeza e minimiza de novo no fim.
    """
    minimizar = getattr(browser_session, "MINIMIZAR", False)
    janela = None
    if minimizar:
        try:
            from account_cookies import _janela_ativa      # a sua janela, para devolver o foco
            janela = _janela_ativa()
        except Exception:
            janela = None
        try:
            r = driver.get_window_rect()               # restaurada, a janela pode voltar pequena:
            driver.set_window_rect(width=max(1366, r.get("width") or 0),   # o layout estreito do
                                   height=max(768, r.get("height") or 0))  # histórico esconde o popup
        except WebDriverException:
            pass
    try:
        from account_cookies import janela_aberta          # o vigia não minimiza no meio
    except Exception:
        janela_aberta = None
    try:
        for tentativa in range(1, tentativas + 1):
            if janela_aberta:
                with janela_aberta(driver):
                    r = _limpar_historico_uma_vez(driver, timeout, final=(tentativa == tentativas))
            else:
                r = _limpar_historico_uma_vez(driver, timeout, final=(tentativa == tentativas))
            if r is not None:
                return r
            print(f"[clear_watch_history] tentativa {tentativa} sem confirmação; tentando de novo.")
        return False
    finally:
        if minimizar:
            try:
                driver.minimize_window()
            except WebDriverException:
                pass
            if janela:
                try:
                    from account_cookies import _xdotool
                    _xdotool("windowactivate", janela)
                except Exception:
                    pass


# O popup de confirmação, achado pelo componente (vale para qualquer idioma)
_CONFIRMA_CSS = ("yt-confirm-dialog-renderer #confirm-button button, "
                 "yt-confirm-dialog-renderer #confirm-button, "
                 "tp-yt-paper-dialog:not([aria-hidden='true']) #confirm-button button, "
                 "ytd-popup-container [role='dialog'] #confirm-button button")


def _limpar_historico_uma_vez(driver, timeout: int, final: bool) -> Optional[bool]:
    """Uma tentativa. True/False = resultado; None = não confirmou, vale tentar de novo."""
    safe_get(driver, HISTORY_URL)
    wait = WebDriverWait(driver, timeout)

    # O YouTube em português já usou "visualização" e "exibição"; cobrimos os dois
    clear_all_texts = [
        "Limpar todo o histórico de visualização",  # pt-BR
        "Limpar todo o histórico de exibição",      # pt-BR (variação)
        "Clear all watch history",                   # en
    ]
    confirm_texts = [
        "Limpar histórico de visualização",  # pt-BR
        "Limpar histórico de exibição",      # pt-BR (variação)
        "Clear watch history",                # en
    ]

    def _xpath_for_texts(texts):
        conditions = " or ".join(
            f"contains(text(), '{t}') or .//*[contains(text(), '{t}')]"
            for t in texts
        )
        base = (
            "self::ytd-button-renderer or self::tp-yt-paper-button "
            "or self::button or self::yt-button-renderer "
            "or self::*[@role='button']"
        )
        return f"//*[{base}][{conditions}]"

    try:
        clear_all_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, _xpath_for_texts(clear_all_texts)))
        )
    except TimeoutException:
        return _history_empty_or_report(driver, "Botão de limpar histórico não encontrado")

    _clicar(driver, clear_all_btn)
    time.sleep(1.5)

    # o botão do popup: pelo componente (qualquer idioma) ou pelo texto, o que aparecer
    def _achar_confirmar(drv):
        for el in drv.find_elements(By.CSS_SELECTOR, _CONFIRMA_CSS):
            if el.is_displayed():
                return el
        for el in drv.find_elements(By.XPATH, "//*[@role='dialog' or self::tp-yt-paper-dialog]"
                                              + _xpath_for_texts(confirm_texts)):
            if el.is_displayed():
                return el
        for el in drv.find_elements(By.XPATH, _xpath_for_texts(confirm_texts)):
            if el.is_displayed() and el != clear_all_btn:
                return el
        return False

    try:
        confirm_btn = WebDriverWait(driver, timeout).until(_achar_confirmar)
    except TimeoutException:
        if not final:
            return None
        return _history_empty_or_report(driver, "Popup de confirmação não apareceu")

    _clicar(driver, confirm_btn)
    time.sleep(2.0)
    # confere: a página recarregada não lista mais vídeos
    safe_get(driver, HISTORY_URL)
    time.sleep(3.0)
    if not driver.find_elements(By.CSS_SELECTOR, "ytd-browse a[href*='/watch?v='], "
                                                 "ytd-browse a[href*='/shorts/']"):
        print("[clear_watch_history] Histórico de visualização limpo com sucesso.")
        return True
    if not final:
        return None
    return _history_empty_or_report(driver, "Confirmei a limpeza")


def save_metadata_row(video_id_or_url: str, round_num: int, filename: str) -> None:
    """
    Busca os metadados do vídeo via API e adiciona UMA linha ao CSV,
    onde a primeira coluna é o número do round e a segunda é o video_id
    (o resto das colunas vem de get_video_metadata, uma estatística por
    coluna). Cria o arquivo com cabeçalho na primeira vez, e só adiciona
    linhas depois disso.
    """
    video_id = _extract_video_id(video_id_or_url)
    metadata = get_video_metadata(video_id)
    if metadata is None:
        return  # vídeo removido/privado: nada pra salvar

    row = [round_num, video_id] + metadata
    file_exists = os.path.isfile(filename)

    with open(filename, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(METADATA_FIELDS)
        writer.writerow(row)


def save_path_row(video_id_or_url: str, round_num: int, filename: str) -> None:
    """Idêntica a save_metadata_row — existe separada só para deixar claro,
    ao ler o run_walk, qual chamada grava no CSV de recomendações e qual
    grava no CSV do caminho percorrido."""
    save_metadata_row(video_id_or_url, round_num, filename)


@dataclass
class WalkConfig:
    """Tudo que uma estratégia pode ajustar numa caminhada."""
    name: str                                   # identifica a estratégia nos CSVs e no checkpoint
    account_name: Optional[str] = ACCOUNT_NAME   # None = escolha automática do perfil
    seed_url: str = YOUTUBE_URL
    n_rounds: int = N_ROUNDS                    # rounds por caminhada
    n_recommendations: int = 5                  # candidatos coletados por round
    n_walks: Optional[int] = None               # caminhadas nesta execução; None = sem limite
    # Filtro de idioma, aplicado ANTES da estratégia escolher. None desliga.
    languages: Optional[Tuple[str, ...]] = ("en",)
    accept_unknown_language: bool = False       # vídeo sem sinal de idioma passa?
    language_pool: int = 15                     # recomendações lidas da barra para filtrar
    # True: a estratégia escolhe o próximo vídeo DEPOIS de assistir o atual
    # (os candidatos são coletados no começo do vídeo, como sempre). Permite
    # usar o tempo do vídeo para preparar a escolha (ex.: buscar transcrições).
    choose_after_watch: bool = False
    # True (opção --new na linha de comando): se houver uma caminhada pela
    # metade, grava os CSVs dela até o último round completo, marca como
    # incompleta e começa uma caminhada NOVA (histórico limpo), em vez de retomar.
    start_new: bool = False


@dataclass
class WalkState:
    """O que a estratégia enxerga ao decidir. É uma cópia: alterá-la não afeta a caminhada."""
    session_idx: int
    round_idx: int
    path_round: List[str]          # path_round[-1] é o vídeo atual
    rec_round: List[List[str]]     # recomendações dos rounds ANTERIORES


ChooseFn = Callable[[object, List[str], WalkState], str]
WatchFn = Callable[[object, str, WalkState], float]
TickFn = Callable[[object, str, WalkState], bool]        # True = parar de assistir agora
RoundEndFn = Callable[[str, WalkState, dict], None]      # registra o round (sem usar o driver)
CandidatesFn = Callable[[object, List[str], WalkState], None]  # candidatos do round, antes de assistir


def _write_walk_csvs(ckpt_key: str, session_idx: int, path_round: List[str],
                     rec_round: List[List[str]]) -> None:
    """Grava os CSVs de caminho e de recomendações de uma caminhada."""
    recommended_csv = f"{ckpt_key}_recommended_{session_idx}.csv"
    path_csv = f"{ckpt_key}_path_{session_idx}.csv"
    for round_num, round_recs in enumerate(rec_round):
        for url in round_recs:
            save_metadata_row(url, round_num, recommended_csv)
    for idx, url in enumerate(path_round):
        round_num = max(idx - 1, 0)
        save_path_row(url, round_num, path_csv)


def _finish_round(on_round_end: Optional[RoundEndFn], pending: Optional[dict], reason: str) -> None:
    """Avisa a estratégia que o vídeo do round terminou, com o motivo."""
    if on_round_end is None or pending is None:
        return
    info = dict(pending, reason=reason, watch_ended=time.time())
    try:
        on_round_end(info["video_url"], info["state"], info)
    except Exception as e:
        print(f"[run_walk] on_round_end falhou ({type(e).__name__}: {e}); a caminhada continua.")


def run_walk(config: WalkConfig, choose_next_video: ChooseFn, watch_duration: WatchFn,
             on_watch_tick: Optional[TickFn] = None,
             on_round_end: Optional[RoundEndFn] = None,
             on_candidates: Optional[CandidatesFn] = None) -> None:
    """
    Motor da caminhada. Cuida de login, reinícios, travamentos, checkpoint e
    CSVs; a estratégia só decide qual vídeo seguir e quanto tempo assistir.

    Ganchos opcionais:
    - on_watch_tick(driver, video_url, state): chamado repetidamente enquanto
      o vídeo é assistido; devolver True encerra o vídeo. Com ele,
      watch_duration passa a ser o tempo MÁXIMO.
    - on_round_end(video_url, state, info): chamado quando o vídeo do round
      termina, inclusive por queda do navegador ou Ctrl+C, com info contendo
      reason, watch_started, watch_ended, chosen_video, recs, planned_seconds.
      (chosen_video é None se o round caiu antes da escolha.)
    - on_candidates(driver, candidates, state): chamado assim que os
      candidatos do round são coletados, antes de assistir o vídeo atual.
    Com config.choose_after_watch = True, choose_next_video é chamado DEPOIS
    de assistir o vídeo atual, em vez de antes.
    """
    # Perfil: o pedido, ou o livre com a caminhada mais antiga. Perfis com uma
    # caminhada DESTA estratégia pela metade têm prioridade (para retomá-la),
    # exceto com --new. A config é alterada no próprio objeto, para a
    # estratégia (ex.: nomes dos logs do walk moral) ver o perfil escolhido.
    prefer = ()
    if config.account_name is None and not config.start_new:
        prefer = {p["id"] for p in load_profiles()
                  if load_checkpoint(f"{config.name}_{p['id']}")["in_progress"]}
    config.account_name = reserve_profile(config.account_name, prefer)
    try:
        _run_walk_reserved(config, choose_next_video, watch_duration, on_watch_tick,
                           on_round_end, on_candidates)
    finally:
        release_profile(config.account_name)


def _run_walk_reserved(config, choose_next_video, watch_duration, on_watch_tick,
                       on_round_end, on_candidates) -> None:
    """run_walk com o perfil já reservado."""
    ckpt_key = f"{config.name}_{config.account_name}"
    driver = start_session(config.account_name)

    ckpt = load_checkpoint(ckpt_key)
    session_idx = ckpt["session_idx"]
    resuming = ckpt["in_progress"]
    walks_done = 0
    pending = None          # round em exibição, registrado mesmo se for interrompido

    try:
        if resuming and config.start_new:
            n = len(ckpt["rec_round"])
            print(f"[run_walk] --new: a caminhada '{ckpt_key}' sessão {session_idx} parou no "
                  f"round {n}; gravando os CSVs dela como INCOMPLETA e começando outra.")
            _write_walk_csvs(ckpt_key, session_idx, ckpt["path_round"], ckpt["rec_round"])
            with open(f"{ckpt_key}_incomplete_{session_idx}.txt", "w", encoding="utf-8") as f:
                f.write(f"Caminhada abandonada com --new em "
                        f"{time.strftime('%Y-%m-%d %H:%M:%S')}, depois de {n} round(s) "
                        f"de {config.n_rounds}.\n")
            mark_session_done(ckpt_key, session_idx)
            session_idx += 1
            resuming = False

        if resuming:
            print(f"[run_walk] Retomando '{ckpt_key}', sessão {session_idx}, round "
                  f"{ckpt['round_idx']}; o histórico da conta NÃO será apagado.")
            safe_get(driver, ckpt["path_round"][-1])
            human_delay(2.0, 4.0)

        while config.n_walks is None or walks_done < config.n_walks:
            language_csv = f"{ckpt_key}_language_{session_idx}.csv"

            if resuming:
                round_idx = ckpt["round_idx"]
                path_round = ckpt["path_round"]
                rec_round = ckpt["rec_round"]
                resuming = False
            else:
                # Toda caminhada nova começa com histórico comprovadamente limpo
                if not clear_watch_history(driver, 10):
                    raise RuntimeError("Não foi possível limpar o histórico da conta; caminhada "
                                       "não iniciada para não contaminar os dados.")
                safe_get(driver, config.seed_url)
                human_delay(2.0, 4.0)
                round_idx = 0
                path_round = [config.seed_url]
                rec_round = []
                save_progress(ckpt_key, session_idx, round_idx, path_round, rec_round)

            videos_since_restart = 0
            restart_threshold = next_restart_threshold()
            playback_failures = 0
            consecutive_crashes = 0
            wrong_page = 0

            for _ in range(config.n_rounds * 3):
                if round_idx >= config.n_rounds:
                    break

                try:
                    if not is_watch_page(driver):
                        if round_idx == 0:
                            print("Something wrong with seed video")
                            return
                        else:
                            safe_get(driver, path_round[round_idx - 1])
                            human_delay(2.0, 4.0)
                            continue

                    # A página carregada é mesmo a do vídeo atual? (Após um
                    # carregamento lento, a anterior pode ter ficado na tela.)
                    expected_id = _extract_video_id(path_round[-1])
                    shown_id = current_video_id(driver)
                    if shown_id != expected_id:
                        wrong_page += 1
                        print(f"[run_walk] Player mostra {shown_id}, esperado {expected_id} "
                              f"({wrong_page}/{MAX_PLAYBACK_RETRIES}); recarregando.")
                        if wrong_page >= MAX_PLAYBACK_RETRIES:
                            save_screenshot(driver, "pagina_errada", expected_id)
                            print("[run_walk] Não consegui abrir o vídeo certo; encerrando esta caminhada.")
                            break
                        safe_get(driver, path_round[-1])
                        human_delay(2.0, 4.0)
                        continue
                    wrong_page = 0

                    skip_ad(driver)
                    set_playback_speed_2x(driver)
                    play_video(driver)

                    if not wait_for_playback(driver):
                        playback_failures += 1
                        save_screenshot(driver, "travado", _extract_video_id(path_round[-1]))
                        if playback_failures >= MAX_PLAYBACK_RETRIES:
                            print(f"[run_walk] Vídeo travado {playback_failures}x seguidas; "
                                  f"encerrando esta caminhada.")
                            break
                        driver = restart_session(driver, config.account_name)
                        videos_since_restart = 0
                        restart_threshold = next_restart_threshold()
                        safe_get(driver, path_round[-1])
                        continue
                    playback_failures = 0

                    human_delay(2.0, 4.0)
                    if config.languages:
                        pool = clean_recommended(
                            get_recommended_urls(driver, n=config.language_pool))
                        recs = filter_by_language(
                            pool, config.languages, config.n_recommendations,
                            config.accept_unknown_language, round_idx, language_csv)
                        if not recs:
                            # Nenhum no idioma: rola mais a barra e tenta um lote maior.
                            pool = clean_recommended(
                                get_recommended_urls(driver, n=config.language_pool * 3))
                            recs = filter_by_language(
                                pool, config.languages, config.n_recommendations,
                                config.accept_unknown_language, round_idx, language_csv)
                        if not recs:
                            save_screenshot(driver, "sem_idioma", _extract_video_id(path_round[-1]))
                            print(f"[run_walk] Nenhuma recomendação em {config.languages} "
                                  f"entre {len(pool)}; encerrando esta caminhada.")
                            break
                    else:
                        recs = get_recommended_urls(driver, n=config.n_recommendations)
                        recs = clean_recommended(recs)

                    if not recs:
                        print("Nenhuma recomendação válida")
                        continue

                    # Decisões da estratégia
                    current_video = path_round[-1]
                    state = WalkState(session_idx, round_idx, list(path_round),
                                      [list(r) for r in rec_round])
                    if on_candidates:
                        on_candidates(driver, list(recs), state)

                    def _escolher():
                        escolhido = choose_next_video(driver, list(recs), state)
                        if escolhido not in recs:
                            raise ValueError(f"choose_next_video devolveu um vídeo que não está "
                                             f"entre os candidatos: {escolhido}")
                        return escolhido

                    chosen_video = None if config.choose_after_watch else _escolher()
                    seconds = watch_duration(driver, current_video, state)

                    pending = {"video_url": current_video, "state": state,
                               "chosen_video": chosen_video, "recs": list(recs),
                               "planned_seconds": seconds, "watch_started": time.time()}
                    stop = ((lambda: on_watch_tick(driver, current_video, state))
                            if on_watch_tick else None)
                    reason = browse_like_human(driver, seconds, watch_url=current_video,
                                               should_stop=stop)
                    if chosen_video is None:
                        chosen_video = _escolher()
                        pending["chosen_video"] = chosen_video

                    # O round só conta como feito depois da escolha (se cair antes,
                    # a retomada assiste o vídeo atual de novo)
                    rec_round.append(recs)
                    path_round.append(chosen_video)
                    round_idx += 1
                    videos_since_restart += 1
                    save_progress(ckpt_key, session_idx, round_idx, path_round, rec_round)

                    _finish_round(on_round_end, pending, reason)
                    pending = None
                    print(f"Fim round {round_idx}")
                    print(path_round)

                    if videos_since_restart >= restart_threshold:
                        driver = restart_session(driver, config.account_name)
                        videos_since_restart = 0
                        restart_threshold = next_restart_threshold()

                    safe_get(driver, chosen_video)
                    consecutive_crashes = 0

                except (WebDriverException, HTTPError, ConnectionError, TimeoutError) as e:
                    _finish_round(on_round_end, pending, "browser_crash")
                    pending = None
                    consecutive_crashes += 1
                    print(f"[run_walk] Conexão com o navegador perdida "
                          f"({consecutive_crashes}/{MAX_CONSECUTIVE_CRASHES}): {type(e).__name__}")
                    if consecutive_crashes >= MAX_CONSECUTIVE_CRASHES:
                        raise
                    driver = restart_session(driver, config.account_name, save_cookies=False)
                    videos_since_restart = 0
                    restart_threshold = next_restart_threshold()
                    safe_get(driver, path_round[-1])

            _write_walk_csvs(ckpt_key, session_idx, path_round, rec_round)

            mark_session_done(ckpt_key, session_idx)
            walks_done += 1
            session_idx += 1

            if config.n_walks is not None and walks_done >= config.n_walks:
                break
            driver = restart_session(driver, config.account_name)

    except KeyboardInterrupt:
        _finish_round(on_round_end, pending, "interrupted")
        print("\n[run_walk] Interrompido. O progresso até o último round completo "
              "está salvo; rode o script de novo para retomar.")
    finally:
        shutdown_session(driver)


def choose_geometric(driver, candidates, state):
    """Estratégia original: sorteio com pesos da geométrica truncada."""
    pesos = truncated_geometric(0.63, len(candidates))
    return random.choices(candidates, weights=pesos, k=1)[0]


def watch_fixed(driver, video_url, state):
    """Estratégia original: WATCH_TIME + variação de 1 a 30 s."""
    return WATCH_TIME + random.uniform(1, 30)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--new", action="store_true",
                        help="não retoma a caminhada pela metade: grava ela como incompleta e começa outra")
    parser.add_argument("--conta", default=ACCOUNT_NAME,
                        help="id do perfil; sem isso, escolhe o livre com a caminhada mais antiga")
    args = parser.parse_args()
    run_walk(WalkConfig(name="geometric", account_name=args.conta, start_new=args.new),
             choose_geometric, watch_fixed)