import json
import os
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

ARQUIVO_JSON = "canais.json"
MAX_WORKERS = 25
TIMEOUT = 7

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def testar_url(url):
    if not url or not url.startswith("http"):
        return False
    try:
        with requests.get(url, headers=HEADERS, timeout=TIMEOUT, stream=True, allow_redirects=True) as r:
            if r.status_code in (200, 206):
                chunk = next(r.iter_content(chunk_size=512), None)
                return bool(chunk)
    except Exception:
        pass
    return False


def processar():
    if not os.path.exists(ARQUIVO_JSON):
        print(f"Arquivo {ARQUIVO_JSON} não encontrado. Nada para verificar.")
        return

    with open(ARQUIVO_JSON, "r", encoding="utf-8") as f:
        dados = json.load(f)

    canais = dados.get("channels", [])
    if not canais:
        print("Lista de canais vazia.")
        return

    # Coleta todas as URLs únicas para testar em paralelo
    todas_urls = set()
    for ch in canais:
        urls = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])
        for u in urls:
            todas_urls.add(u.strip())

    print(f"Testando {len(todas_urls)} links de {len(canais)} canais...")
    resultados = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futuros = {executor.submit(testar_url, u): u for u in todas_urls}
        for futuro in as_completed(futuros):
            url = futuros[futuro]
            resultados[url] = futuro.result()

    ativos = 0
    offline = 0

    for ch in canais:
        urls = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])
        urls = [u.strip() for u in urls if u.strip()]

        # Reordena colocando os links que estão respondendo primeiro (prioridade automática)
        urls_online = [u for u in urls if resultados.get(u, False)]
        urls_offline = [u for u in urls if not resultados.get(u, False)]
        urls_ordenadas = urls_online + urls_offline

        ch["urls"] = urls_ordenadas
        ch["url"] = urls_ordenadas[0] if urls_ordenadas else ""
        ch["okCount"] = len(urls_online)

        if len(urls_online) == 0:
            ch["health"] = "offline"
            ch["active"] = False
            offline += 1
        elif len(urls_online) < len(urls):
            ch["health"] = "partial"
            ch["active"] = True
            ativos += 1
        else:
            ch["health"] = "online"
            ch["active"] = True
            ativos += 1

    dados["updated_at"] = datetime.now(timezone.utc).isoformat()
    dados["channels"] = canais

    with open(ARQUIVO_JSON, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

    print(f"Concluído: {ativos} canais ativos, {offline} desativados por falta de sinal.")


if __name__ == "__main__":
    processar()
