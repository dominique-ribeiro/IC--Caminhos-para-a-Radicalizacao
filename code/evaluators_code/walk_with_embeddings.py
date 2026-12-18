import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import csv
import os
import random
import time
from typing import List, Optional
from urllib.parse import urlparse, parse_qs
from semaxis import SemAxisScorer

import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from googleapiclient.discovery import build


YOUTUBE_API_KEY = "AIzaSyAUSp1Gzn1c6dA_rxLcB6V4UueYkvqJOjc"
CHROME_VERSION_MAIN = 150
YOUTUBE_URL = "https://www.youtube.com/watch?v=Fsl5T3n9F8w"
HISTORY_URL = "https://www.youtube.com/feed/history"

METADATA_CSV = "video_metadata.csv"
METADATA_FIELDS = [
    "round", "video_id", "titulo", "descricao", "likes", "views",
    "comentarios", "data_publicacao", "canal", "category_id", "idioma",
    "duracao", "content_rating",
]

_youtube_client = None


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


def browse_like_human(driver, duration_secs: float) -> None:
    """
    Loop de navegação que alterna scroll, pausas e jiggle de mouse,
    por uma duração total aproximada.
    """
    start = time.time()

    while time.time() - start < duration_secs:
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


def build_driver() -> uc.Chrome:
    options = uc.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--start-maximized")
    options.add_argument("--window-size=1366,768")
    driver = uc.Chrome(
        options=options,
        version_main=CHROME_VERSION_MAIN,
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


def play_video(driver) -> bool:
    try:
        video_el = driver.find_element(By.TAG_NAME, "video")
    except Exception:
        print("[play_video] Elemento <video> não encontrado.")
        return False

    if is_actually_playing(driver, video_el):
        return True
    body = driver.find_element(By.TAG_NAME, "body")
    ActionChains(driver).move_to_element(body).send_keys("k").perform()
    time.sleep(0.5)
    if is_actually_playing(driver, video_el):
        return True
    try:
        driver.execute_script("arguments[0].play();", video_el)
        time.sleep(0.5)
        if is_actually_playing(driver, video_el):
            return True
    except Exception:
        pass
    try:
        player = driver.find_element(By.ID, "movie_player")
        ActionChains(driver).move_to_element(player).click().perform()
        time.sleep(0.5)
        return is_actually_playing(driver, video_el)
    except Exception as e:
        print(f"[play_video] Falha ao tentar dar play: {e}")
        return False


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


def get_recommended_urls(driver, n: int = 10, max_retries: int = 3) -> List[str]:
    """
    Ancora em containers estáveis da página ("#related" e o renderer
    genérico da barra) e filtra por padrão de URL, em vez de depender
    dos nomes exatos dos componentes de card (que mudam com frequência).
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
            print("[get_recommended_urls] Nenhum container de recomendações encontrado na página.")
            return []

        links = container.find_elements(By.CSS_SELECTOR, "a")

        urls: List[str] = []
        seen = set()
        for el in links:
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

    urls = _collect()

    attempt = 0
    while len(urls) < n and attempt < max_retries:
        attempt += 1
        print(f"[get_recommended_urls] Só {len(urls)}/{n} encontradas, "
              f"tentativa {attempt}/{max_retries}: rolando a barra e tentando de novo.")
        random_scroll(driver, min_px=300, max_px=700)
        time.sleep(random.uniform(0.6, 1.2))
        urls = _collect()

    if len(urls) < n:
        print(f"[get_recommended_urls] Aviso: só {len(urls)}/{n} recomendações "
              f"encontradas após {attempt} tentativa(s).")
    return urls


def click_recommended(driver, i: int) -> bool:
    """
    Clica na i-ésima recomendação (0-indexado) da barra lateral atual.
    Retorna True se o clique foi feito com sucesso.
    (Não usada no main atual, que navega direto por URL — mantida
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


def get_video_metadata(video_id_or_url: str) -> Optional[List]:
    """
    Retorna uma lista com, nesta ordem:
    [titulo, descricao, likes, views, comentarios, data_publicacao,
     canal, category_id, idioma, duracao, content_rating]

    Retorna None se o vídeo não for encontrado (ex: removido/privado).
    """
    video_id = _extract_video_id(video_id_or_url)
    youtube = _get_client()

    response = youtube.videos().list(
        part="snippet,statistics,contentDetails,status",
        id=video_id,
    ).execute()

    items = response.get("items", [])
    if not items:
        print(f"[get_video_metadata] Vídeo não encontrado (removido/privado?): {video_id}")
        return None

    item = items[0]
    snippet = item.get("snippet", {})
    statistics = item.get("statistics", {})
    content_details = item.get("contentDetails", {})

    titulo = snippet.get("title")
    descricao = snippet.get("description")
    likes = statistics.get("likeCount")
    views = statistics.get("viewCount")
    comentarios = statistics.get("commentCount")
    data_publicacao = snippet.get("publishedAt")
    canal = snippet.get("channelTitle")
    category_id = snippet.get("categoryId")
    idioma = snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage")
    duracao = content_details.get("duration")
    content_rating = content_details.get("contentRating", {})

    return [
        titulo, descricao, likes, views, comentarios, data_publicacao,
        canal, category_id, idioma, duracao, content_rating,
    ]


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


def clear_watch_history(driver, timeout: int = 10) -> bool:
    """
    Vai até a página de histórico e limpa todo o histórico de visualização.
    Cobre textos em português e inglês, já que os perfis variam de idioma.
    """
    driver.get(HISTORY_URL)

    wait = WebDriverWait(driver, timeout)

    clear_all_texts = [
        "Limpar todo o histórico de visualização",  # pt-BR
        "Clear all watch history",                   # en
    ]
    confirm_texts = [
        "Limpar histórico de visualização",  # pt-BR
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

    clear_all_xpath = _xpath_for_texts(clear_all_texts)

    try:
        clear_all_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, clear_all_xpath))
        )
    except TimeoutException:
        print("[clear_watch_history] Botão 'Limpar todo o histórico de "
              "visualização' / 'Clear all watch history' não encontrado.")
        return False

    clear_all_btn.click()
    time.sleep(1.0)

    confirm_xpath = _xpath_for_texts(confirm_texts)

    try:
        confirm_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, confirm_xpath))
        )
    except TimeoutException:
        print("[clear_watch_history] Popup de confirmação não apareceu ou "
              "o botão de confirmação não foi encontrado a tempo.")
        return False

    confirm_btn.click()
    print("[clear_watch_history] Histórico de visualização limpo com sucesso.")
    time.sleep(1.0)
    return True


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
    ao ler o main(), qual chamada grava no CSV de recomendações e qual
    grava no CSV do caminho percorrido."""
    save_metadata_row(video_id_or_url, round_num, filename)




#immodestly	modestly
#disrespectable	respectable
#divided	undivided
#traditional	nontraditional
#undisciplined	disciplined
#modern	classical
#damned	sacred
#uncivil	civil
#inacceptable	acceptable
#following	leading
#unequal	same
#immorally	morally
#untraditionally	traditionally


#immaturely	maturely
#single	each
#ashamed	unashamed
#disagreeable	agreeable
#dependently	independently
#artificial	natural
#uncorrectable	correctable
#foreign	domestic
#many	one
#egoistic	altruistic
#idealistic	pragmatic
#uncertainly	certainly
#irresponsibly	accountably
#political	nonpolitical
#unpolished	civilized
#unfavorable	favorable
#worldly	spiritual
#actual	possible
#offensive	inoffensive
#her	his
#dead	alive
#inflexibly	flexibly
#inhumanly	humanly
#illogically	logically
#dangerously	safely
#homologous	heterologous
#negative	affirmative
#authoritarian	modest
#inegalitarian	egalitarian
#disliking	like
#capricious	conscientious
#unrighteous	just
#badly	well
#disrespectable	respectable
#damaging	beneficial
#bad	good
#different	alike

def main() -> None:
    driver = build_driver()
    driver.get(YOUTUBE_URL)
    x = input()
    clear_watch_history(driver, 10)
    driver.get(YOUTUBE_URL)
    human_delay(2.0, 4.0)
    watching = 300.0
    session_idx = 0
    scorer = SemAxisScorer("glove-wiki-gigaword-100")  # carrega uma vez só
    while True:
        recommended_csv = f"video_metadata_recommended_{session_idx}.csv"
        path_csv = f"video_metadata_path_{session_idx}.csv"
        round_idx = 0
        path_round = [YOUTUBE_URL]
        rec_round = []
        #peso = truncated_geometric(0.63, 5)

        for _ in range(30):
            if not is_watch_page(driver):
                if round_idx == 0:
                    print("Something wrong with seed video")
                    driver.quit()
                    return
                else:
                    driver.get(path_round[round_idx - 1])
                    human_delay(2.0, 4.0)
                    continue

            skip_ad(driver)
            set_playback_speed_2x(driver)
            play_video(driver)
            human_delay(2.0, 4.0)
            
            recs = get_recommended_urls(driver, n=5)
            recs = clean_recommended(recs)
            
            if not recs:
                print("Nenhuma recomendação válida")
                continue

            rec_round.append(recs)
            # Busca título+descrição de cada candidato via API, monta as
            # tuplas que o SemAxisScorer espera, e escolhe determinist-
            # icamente o de maior score combinado nos eixos moral que
            # queremos (loyalty + authority + purity).
            candidatos_com_metadata = []
            for url in recs:
                metadata = get_video_metadata(url)
                if metadata is None:
                    continue  # vídeo removido/privado, pula
                titulo, descricao = metadata[0], metadata[1]
                candidatos_com_metadata.append((url, titulo, descricao))
            if not candidatos_com_metadata:
                print("[main] Nenhum candidato com metadados válidos, pulando passo.")
                continue

            chosen_video, scores_debug = scorer.choose_deterministic(candidatos_com_metadata)
            print(f"[main] Scores dos candidatos: {scores_debug}")
            print(f"[main] Escolhido: {chosen_video}")
            path_round.append(chosen_video)

            browse_like_human(driver, watching + random.uniform(1, 30))
            round_idx += 1
            print(f"Fim round {round_idx}")
            print(path_round)
            driver.get(chosen_video)
        for round_num, round_recs in enumerate(rec_round):
            for url in round_recs:
                save_metadata_row(url, round_num, recommended_csv)
        for idx, url in enumerate(path_round):
            round_num = max(idx - 1, 0)
            save_path_row(url, round_num, path_csv)

        clear_watch_history(driver, 10)
        session_idx += 1
        driver.get(YOUTUBE_URL)


if __name__ == "__main__":
    main()