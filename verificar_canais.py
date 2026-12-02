import json
import os
import re
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

ARQUIVO_JSON = "canais.json"

# Adicione aqui uma ou mais URLs .m3u externas que deseja baixar e mesclar automaticamente
URLS_M3U_EXTERNAS = [
    "https://iptv-org.github.io/iptv/countries/br.m3u",
    # "https://outro-servidor.com/lista.m3u",
]

# Se True, importa apenas canais novos se eles estiverem online no teste
IMPORTAR_APENAS_ONLINE = True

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


def parse_m3u(texto):
    linhas = texto.splitlines()
    itens = []
    nome, logo, grupo = "", "", "Geral"

    for raw in linhas:
        linha = raw.strip()
        if not linha:
            continue
        if linha.startswith("#EXTINF:"):
            nome = linha.rsplit(",", 1)[-1].strip()
            m_logo = re.search(r'tvg-logo="([^"]*)"', linha, re.IGNORECASE)
            m_grupo = re.search(r'group-title="([^"]*)"', linha, re.IGNORECASE)
            logo = m_logo.group(1).strip() if m_logo else ""
            grupo = m_grupo.group(1).strip() if (m_grupo and m_grupo.group(1).strip()) else "Geral"
        elif linha.startswith("http") and nome:
            itens.append({
                "name": nome,
                "group": grupo,
                "url": linha,
                "logo": logo
            })
            nome, logo, grupo = "", "", "Geral"
    return itens


def baixar_listas_externas():
    coletados = []
    for url_m3u in URLS_M3U_EXTERNAS:
        if not url_m3u or not url_m3u.startswith("http"):
            continue
        try:
            print(f"Baixando lista externa: {url_m3u}...")
            resp = requests.get(url_m3u, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            itens = parse_m3u(resp.text)
            print(f" -> {len(itens)} canais extraídos de {url_m3u}")
            coletados.extend(itens)
        except Exception as e:
            print(f"Erro ao baixar {url_m3u}: {e}")
    return coletados


def processar():
    if os.path.exists(ARQUIVO_JSON):
        with open(ARQUIVO_JSON, "r", encoding="utf-8") as f:
            dados = json.load(f)
    else:
        dados = {"app": "Via TV", "channels": []}

    canais = dados.get("channels", [])

    # Mapa por nome em minúsculo para mesclar sem duplicar canais
    mapa_canais = {}
    maior_numero = 0
    for idx, ch in enumerate(canais):
        num = ch.get("number") or (idx + 1)
        if num > maior_numero:
            maior_numero = num
        urls = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])
        ch["urls"] = [u.strip() for u in urls if u.strip()]
        mapa_canais[ch["name"].strip().lower()] = ch

    # Baixa e mescla os canais das listas .m3u externas
    externos = baixar_listas_externas()
    novos_adicionados = 0
    links_mesclados = 0

    for item in externos:
        chave = item["name"].strip().lower()
        if chave in mapa_canais:
            existente = mapa_canais[chave]
            if item["url"] not in existente["urls"]:
                existente["urls"].append(item["url"])
                links_mesclados += 1
            if not existente.get("logo") and item["logo"]:
                existente["logo"] = item["logo"]
        else:
            maior_numero += 1
            novo_ch = {
                "number": maior_numero,
                "name": item["name"],
                "group": item["group"],
                "url": item["url"],
                "urls": [item["url"]],
                "logo": item["logo"],
                "active": True
            }
            canais.append(novo_ch)
            mapa_canais[chave] = novo_ch
            novos_adicionados += 1

    print(f"Mesclagem: {novos_adicionados} canais novos e {links_mesclados} links de redundância adicionados.")

    if not canais:
        print("Nenhum canal para verificar.")
        return

    # Coleta todas as URLs únicas para testar em paralelo
    todas_urls = set()
    for ch in canais:
        for u in ch.get("urls", []):
            todas_urls.add(u)

    print(f"Testando {len(todas_urls)} links de {len(canais)} canais...")
    resultados = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futuros = {executor.submit(testar_url, u): u for u in todas_urls}
        for futuro in as_completed(futuros):
            url = futuros[futuro]
            resultados[url] = futuro.result()

    canais_finais = []
    ativos = 0
    offline = 0

    for ch in canais:
        urls = ch.get("urls", [])
        urls_online = [u for u in urls if resultados.get(u, False)]
        urls_offline = [u for u in urls if not resultados.get(u, False)]
        urls_ordenadas = urls_online + urls_offline

        # Se for um canal importado externamente que não respondeu, ignora se IMPORTAR_APENAS_ONLINE=True
        if IMPORTAR_APENAS_ONLINE and len(urls_online) == 0 and ch.get("health") is None:
            continue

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

        canais_finais.append(ch)

    # Reordena por número do canal
    canais_finais.sort(key=lambda x: x.get("number", 9999))

    dados["updated_at"] = datetime.now(timezone.utc).isoformat()
    dados["channels"] = canais_finais

    with open(ARQUIVO_JSON, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

    print(f"Concluído: {ativos} canais ativos, {offline} desativados por falta de sinal.")


if __name__ == "__main__":
    processar()
