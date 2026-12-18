"""
Testa chaves HMAC candidatas contra o cache das caminhadas e a coleta completa.
Lê ~100 nomes frescos de 3 vídeos pela API (3 unidades de quota; nomes só na memória)
e diz, para cada chave, quantos pseudônimos caem em cada lado. Não imprime nomes nem chaves.

Rode de code/:
  python3 analysing_code/testar_chaves.py CAMINHO1 [CAMINHO2 ...]
(sem caminhos, testa só a chave atual)
"""
import os, sys, gzip, json, glob, hmac, hashlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
caminhos_chaves = [os.path.abspath(p) for p in sys.argv[1:]]
import caminhos  # noqa: E402,F401
import comentarios  # noqa: E402
caminhos_chaves.insert(0, os.path.abspath(comentarios.CHAVE_PATH))

chaves = {}
for p in caminhos_chaves:
    try:
        with open(p, "rb") as f:
            bruto = f.read()
        chaves[p] = (bytes.fromhex(bruto.decode().strip()), hashlib.sha256(bruto).hexdigest()[:12])
    except (OSError, ValueError, UnicodeDecodeError) as e:
        print(f"  {p}: não deu para ler como chave ({type(e).__name__})")

completos, cache = {}, {}
for arq in glob.glob("comentarios_completos/*.json.gz"):
    with gzip.open(arq, "rt") as f:
        d = json.load(f)
    v = d["video_id"]
    completos[v] = {c["autor"] for c in d.get("comentarios", []) if c.get("autor")}
    k = {c["autor"] for c in (comentarios.carregar(v) or {}).get("comentarios", []) if c.get("autor")}
    if k:
        cache[v] = k
vids = sorted(cache, key=lambda v: -len(cache[v]))[:3]

from googleapiclient.discovery import build  # noqa: E402
api = build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"], cache_discovery=False)
nomes = {}
for v in vids:
    r = api.commentThreads().list(part="snippet", videoId=v, maxResults=100,
                                  order="relevance", textFormat="plainText").execute()
    nomes[v] = [it["snippet"]["topLevelComment"]["snippet"].get("authorDisplayName") or ""
                for it in r.get("items", [])]

for p, (chave, impressao) in chaves.items():
    no_k = no_c = tot = 0
    for v in vids:
        ps = {hmac.new(chave, n.strip().lstrip("@").lower().encode(), hashlib.sha256).hexdigest()[:16]
              for n in nomes[v] if n.strip()}
        tot += len(ps); no_k += len(ps & cache[v]); no_c += len(ps & completos[v])
    print(f"{p}\n   sha256sum {impressao}…  no cache das caminhadas: {no_k}/{tot}   na coleta completa: {no_c}/{tot}")