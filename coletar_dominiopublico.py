import re
import json
import os
import urllib3
from datetime import datetime, timezone
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

# Desativa avisos de certificado SSL antigos comuns em portais .gov.br
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = "https://www.dominiopublico.gov.br/pesquisa/"
PAGINAS_PARA_VARRER = [1, 2, 3]  # Página 1 (first=0), Página 2 (first=50), Página 3 (first=100)...
ARQUIVO_JSON = "canais.json"
MAX_WORKERS = 15
TIMEOUT = 12

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def extrair_obras_pagina(pagina):
    skip = (pagina - 1) * 50
    url_busca = (
        f"{BASE_URL}ResultadoPesquisaObraForm.do"
        f"?first={skip}&skip={skip}&ds_titulo=&co_autor=&no_autor="
        f"&co_categoria=&pagina={pagina}&select_action=Submit"
        f"&co_midia=6&co_obra=&co_idioma=&colunaOrdenar=null&ordem=null"
    )
    print(f"Lendo página {pagina} ({url_busca})...")
    resp = requests.get(url_busca, headers=HEADERS, timeout=TIMEOUT, verify=False)
    resp.encoding = resp.apparent_encoding or "iso-8859-1"
    html = resp.text

    # Captura links para DetalheObraForm.do?select_action=&co_obra=12345 e o título da obra
    padrao = re.compile(
        r'href=["\']([^"\']*DetalheObraForm\.do\?[^"\']*co_obra=(\d+)[^"\']*)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL
    )

    obras = {}
    for _, co_obra, titulo_raw in padrao.findall(html):
        titulo_limpo = re.sub(r"<[^>]+>", "", titulo_raw)
        titulo_limpo = re.sub(r"\s+", " ", titulo_limpo).strip()
        if titulo_limpo and co_obra not in obras:
            obras[co_obra] = {
                "co_obra": co_obra,
                "name": titulo_limpo
            }

    print(f" -> {len(obras)} obras encontradas na página {pagina}.")
    return list(obras.values())


def resolver_e_testar_video(obra):
    co_obra = obra["co_obra"]
    # Endpoint padrão de mídia/download do Domínio Público
    url_download = f"https://www.dominiopublico.gov.br/download/texto/bv{co_obra.zfill(6)}.mp4"
    url_redirect = f"{BASE_URL}Download.do?select_action=&co_obra={co_obra}&co_midia=2"

    for candidato in (url_redirect, url_download):
        try:
            with requests.get(
                candidato,
                headers=HEADERS,
                timeout=TIMEOUT,
                stream=True,
                allow_redirects=True,
                verify=False
            ) as r:
                content_type = r.headers.get("Content-Type", "").lower()
                final_url = r.url

                # Confirma se retornou vídeo real e não uma página HTML de erro
                if r.status_code in (200, 206) and (
                    "video" in content_type
                    or "octet-stream" in content_type
                    or any(final_url.lower().endswith(ext) for ext in (".mp4", ".mpg", ".mpeg", ".wmv", ".avi", ".webm"))
                ):
                    chunk = next(r.iter_content(chunk_size=512), None)
                    if chunk:
                        return {
                            "co_obra": co_obra,
                            "name": obra["name"],
                            "url": final_url,
                            "content_type": content_type
                        }
        except Exception:
            continue

    return None


def processar():
    todas_obras = []
    vistos = set()

    for pag in PAGINAS_PARA_VARRER:
        try:
            for item in extrair_obras_pagina(pag):
                if item["co_obra"] not in vistos:
                    vistos.add(item["co_obra"])
                    todas_obras.append(item)
        except Exception as e:
            print(f"Falha ao ler página {pag}: {e}")

    print(f"\nTotal único coletado: {len(todas_obras)} obras. Verificando endereços de vídeo...")

    validos = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futuros = [executor.submit(resolver_e_testar_video, o) for o in todas_obras]
        for f in as_completed(futuros):
            res = f.result()
            if res:
                print(f"[OK] {res['name']} -> {res['url']}")
                validos.append(res)

    # Carrega canais.json existente para mesclar sem apagar seus canais de TV
    if os.path.exists(ARQUIVO_JSON):
        with open(ARQUIVO_JSON, "r", encoding="utf-8") as f:
            dados = json.load(f)
    else:
        dados = {"app": "Via TV", "channels": []}

    canais = dados.get("channels", [])
    nomes_existentes = {c["name"].strip().lower() for c in canais}
    maior_num = max([c.get("number", 0) for c in canais], default=0)

    adicionados = 0
    for v in validos:
        if v["name"].strip().lower() in nomes_existentes:
            continue
        maior_num += 1
        canais.append({
            "number": maior_num,
            "name": v["name"],
            "group": "VOD • Domínio Público",
            "url": v["url"],
            "urls": [v["url"]],
            "logo": "",
            "active": True,
            "health": "online",
            "okCount": 1
        })
        nomes_existentes.add(v["name"].strip().lower())
        adicionados += 1

    dados["updated_at"] = datetime.now(timezone.utc).isoformat()
    dados["channels"] = canais

    with open(ARQUIVO_JSON, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

    print(f"\nConcluído! {len(validos)} vídeos online encontrados e {adicionados} adicionados ao {ARQUIVO_JSON}.")


if __name__ == "__main__":
    processar()
