#!/usr/bin/env python3
"""
Mente Colmeia: o "robô" que busca as notícias todo dia.

Como funciona (resumo):
  1. Para cada famoso do config.json, faz 2 buscas no Google News (RSS):
     a normal e a do RADAR (Comic Con, pré-venda, turnê, Brasil/Argentina...).
     Faz isso em português e em inglês. O RSS é grátis e não precisa de chave.
  2. FILTRO: só fica a notícia que tem o nome do famoso NO TÍTULO
     (antes vinha qualquer matéria que só citava o nome no meio do texto).
     Também tira sites bloqueados e notícias repetidas.
  3. Classifica cada título:
       - evento   -> show, estreia, lançamento (vira ingresso 🎫 no app)
       - radar    -> Comic Con, ingressos, turnê, América Latina
       - rumor    -> "parece rumor", "anúncio" ou "desmentido" (pelas palavras do título)
  4. Traduz para o português só os TÍTULOS que vieram em outra língua.
  5. Salva tudo em docs/dados/ (o app lê dali) e, se configurado, avisa no Telegram/e-mail.
  6. Opcional: com uma chave do TMDB, salva os projetos (filmes/séries) de cada um.

Uso:
  python monitor.py            # busca, salva e envia
  python monitor.py --teste    # busca e salva, mas não envia nada

Só usa a biblioteca padrão do Python (não precisa instalar nada).
"""

import html
import json
import os
import re
import smtplib
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PASTA = Path(__file__).resolve().parent
ARQ_CONFIG = PASTA / "config.json"
ARQ_VISTOS = PASTA / "vistos.json"       # memória do que já foi mostrado
PASTA_DADOS = PASTA / "docs" / "dados"   # o app (site) lê os arquivos daqui
DIAS_MEMORIA = 14                        # esquece links depois de 14 dias
DIAS_HISTORICO = 30                      # o app mostra até 30 dias para trás

# O "dia" é o dia de Brasília. No Windows o Python não traz a tabela de fusos
# (ela vem no pacote 'tzdata'), então, se faltar, usa UTC-3 fixo: o Brasil não
# tem mais horário de verão desde 2019, então dá no mesmo.
try:
    FUSO = ZoneInfo("America/Sao_Paulo")
except Exception:
    FUSO = timezone(timedelta(hours=-3), "BRT")


# ---------------------------------------------------------------- utilidades

def ler_json(caminho, padrao):
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


def salvar_json(caminho, dados):
    caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")


def sem_acento(texto):
    """'Pré-venda São Paulo' -> 'pre-venda sao paulo'. Facilita comparar palavras."""
    texto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in texto if not unicodedata.combining(c)).lower()


def tem_alguma(texto_normalizado, termos):
    """True se alguma palavra/expressão da lista aparece como palavra inteira."""
    for termo in termos:
        t = re.escape(sem_acento(termo))
        if re.search(rf"(?<!\w){t}(?!\w)", texto_normalizado):
            return True
    return False


def limpar_titulo(titulo):
    """Tira o ' - Nome do Site' que o Google News põe no fim do título."""
    return re.sub(r"\s+-\s+[^-]+$", "", titulo)


def normalizar_titulo(titulo):
    """Serve para perceber que duas notícias iguais de sites diferentes são a mesma."""
    return re.sub(r"[^\w]+", " ", sem_acento(limpar_titulo(titulo))).strip()


# ---------------------------------------------------------------- busca

def montar_url(busca, edicao, janela_horas):
    dias = max(1, round(janela_horas / 24))
    params = {"q": f"{busca} when:{dias}d", **edicao}    # 'when:1d' = só último dia
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)


def baixar(url, tentativas=3, cabecalhos=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (mente-colmeia)", **(cabecalhos or {})})
    for i in range(tentativas):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except Exception as e:
            if i == tentativas - 1:
                print(f"  ! falhou ao baixar: {e}", file=sys.stderr)
                return None
            time.sleep(2 * (i + 1))


def ler_rss(xml_bytes):
    """Transforma o XML do RSS numa lista de dicionários."""
    itens = []
    try:
        raiz = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return itens
    for item in raiz.iter("item"):
        titulo = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        fonte_el = item.find("source")
        fonte = (fonte_el.text or "").strip() if fonte_el is not None else ""
        site = fonte_el.get("url", "") if fonte_el is not None else ""   # endereço do site da notícia
        data_txt = item.findtext("pubDate")
        try:
            data = parsedate_to_datetime(data_txt) if data_txt else None
        except (TypeError, ValueError):
            data = None
        if titulo and link:
            if not fonte and " - " in titulo:
                fonte = titulo.rsplit(" - ", 1)[-1]
            itens.append({"titulo": titulo, "link": link, "fonte": fonte, "site": site, "data": data})
    return itens


def fonte_na_lista(it, lista):
    alvo = sem_acento(it["fonte"] + " " + it.get("site", ""))
    return any(sem_acento(f) in alvo for f in lista if f)


# ---------------------------------------------------------------- classificação

def classificar_rumor(titulo, regras):
    """Rumor Control por palavras. NÃO checa se é verdade: só lê como o título fala.
    Devolve 'rumor', 'desmentido', 'oficial' ou None."""
    t = sem_acento(titulo)
    if tem_alguma(t, regras["desmentido"]):
        return "desmentido"
    if tem_alguma(t, regras["confirma_rumor"]):       # "Harry confirma rumores" é anúncio
        return "oficial"
    if tem_alguma(t, regras["rumor"]) or t.rstrip().endswith("?"):
        return "rumor"
    if tem_alguma(t, regras["oficial"]):
        return "oficial"
    return None


def classificar_radar(titulo, categorias):
    """Devolve as etiquetas do radar, ex.: ['Comic Con', 'América Latina']."""
    t = sem_acento(titulo)
    return [nome for nome, termos in categorias.items() if tem_alguma(t, termos)]


def eh_radar(etiquetas, cfg_radar):
    return any(e in cfg_radar["contam_como_radar"] for e in etiquetas)


# ---------------------------------------------------------------- busca de um famoso

def buscar_famoso(famoso, cfg, vistos, agora):
    limite = agora - timedelta(hours=cfg["janela_horas"])
    encontrados, titulos = [], set()
    radar_cfg = cfg["radar"]
    buscas = [famoso["busca"], f'{famoso["busca"]} {radar_cfg["busca_extra"]}']
    filtrados = 0

    for busca in buscas:
        for edicao in cfg["edicoes"]:
            xml = baixar(montar_url(busca, edicao, cfg["janela_horas"]))
            if not xml:
                continue
            for it in ler_rss(xml):
                chave = normalizar_titulo(it["titulo"])
                if it["link"] in vistos or chave in titulos:
                    continue                                   # já mostrei ou é repetida
                if it["data"] and it["data"] < limite:
                    continue                                   # velha demais
                if not tem_alguma(sem_acento(limpar_titulo(it["titulo"])), famoso["no_titulo"]):
                    filtrados += 1
                    continue                                   # o nome não está no título
                if fonte_na_lista(it, cfg.get("fontes_bloqueadas", [])):
                    filtrados += 1
                    continue
                titulos.add(chave)
                limpo = limpar_titulo(it["titulo"])
                it["idioma"] = edicao["hl"][:2]
                it["evento"] = tem_alguma(sem_acento(limpo), cfg["palavras_evento"])
                it["rumor"] = classificar_rumor(limpo, cfg["rumor"])
                it["radar"] = classificar_radar(limpo, radar_cfg["categorias"])
                if not eh_radar(it["radar"], radar_cfg):
                    it["radar"] = []
                it["confiavel"] = fonte_na_lista(it, cfg.get("fontes_confiaveis", []))
                encontrados.append(it)
            time.sleep(1)                                      # educação com o servidor do Google

    if filtrados:
        print(f"  {filtrados} notícias descartadas pelo filtro")
    # radar primeiro, depois eventos, depois fontes confiáveis, depois as mais recentes
    encontrados.sort(key=lambda x: (not x["radar"], not x["evento"], not x["confiavel"],
                                    -(x["data"].timestamp() if x["data"] else 0)))
    return encontrados[: cfg["max_por_famoso"]]


# ---------------------------------------------------------------- tradução

def traduzir(texto, idioma_origem, destino="pt"):
    """Traduz UM título. Devolve None se já estiver em português ou se falhar.
    Tenta: 1) Google Tradutor (grátis, não oficial)  2) MyMemory (grátis, oficial).
    Se os dois falharem, o app mostra o título original."""
    url = "https://translate.googleapis.com/translate_a/single?" + urllib.parse.urlencode(
        {"client": "gtx", "sl": "auto", "tl": destino, "dt": "t", "q": texto})
    bruto = baixar(url, tentativas=2)
    if bruto:
        try:
            dados = json.loads(bruto)
            if dados[2] == destino:                       # já estava em português
                return None
            traducao = "".join(parte[0] for parte in dados[0] if parte and parte[0])
            if traducao.strip():
                return traducao.strip()
        except (ValueError, IndexError, TypeError):
            pass

    if idioma_origem == destino:
        return None
    url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode(
        {"q": texto, "langpair": f"{idioma_origem}|{destino}"})
    bruto = baixar(url, tentativas=2)
    if bruto:
        try:
            dados = json.loads(bruto)
            traducao = html.unescape(dados["responseData"]["translatedText"] or "")
            if dados.get("responseStatus") == 200 and traducao and "MYMEMORY" not in traducao.upper():
                return traducao.strip()
        except (ValueError, KeyError, TypeError):
            pass
    return None


def traduzir_resultados(resultados):
    feitas = 0
    for itens in resultados.values():
        for it in itens:
            original = limpar_titulo(it["titulo"])
            pt = traduzir(original, it.get("idioma", "en"))
            if pt and pt.lower() != original.lower():
                it["titulo_pt"] = pt
                feitas += 1
            time.sleep(0.3)
    print(f"Traduzidos: {feitas} títulos.")


def titulo_exibido(it):
    return it.get("titulo_pt") or limpar_titulo(it["titulo"])


# ---------------------------------------------------------------- arquivos do app

def para_o_app(it):
    return {
        "titulo": titulo_exibido(it),                                  # em português
        "original": limpar_titulo(it["titulo"]) if it.get("titulo_pt") else None,
        "fonte": it["fonte"],
        "link": it["link"],
        "quando": it["data"].isoformat() if it["data"] else None,
        "evento": it["evento"],
        "rumor": it.get("rumor"),
        "radar": it.get("radar", []),
        "confiavel": it.get("confiavel", False),
    }


def salvar_para_o_app(resultados, data_txt, agora, cfg):
    """Grava:
       docs/dados/AAAA-MM-DD.json  -> notícias do dia
       docs/dados/indice.json      -> lista de dias disponíveis
       docs/dados/radar.json       -> alertas do radar dos últimos 60 dias"""
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    arq_dia = PASTA_DADOS / f"{data_txt}.json"
    anterior = {f["nome"]: f["itens"] for f in ler_json(arq_dia, {}).get("famosos", [])}

    famosos = []
    for famoso in cfg["famosos"]:
        nome = famoso["nome"]
        novos = [para_o_app(it) for it in resultados.get(nome, [])]
        links = {n["link"] for n in novos}
        novos += [v for v in anterior.get(nome, []) if v["link"] not in links]
        famosos.append({"nome": nome, "slug": famoso["slug"], "itens": novos})
    salvar_json(arq_dia, {"data": data_txt, "famosos": famosos})

    # radar: acumula e guarda por mais tempo que o resto
    arq_radar = PASTA_DADOS / "radar.json"
    radar = ler_json(arq_radar, {}).get("itens", [])
    ja = {r["link"] for r in radar}
    for famoso in famosos:
        for it in famoso["itens"]:
            if it.get("radar") and it["link"] not in ja:
                radar.append({**it, "nome": famoso["nome"], "slug": famoso["slug"], "dia": data_txt})
                ja.add(it["link"])
    corte_radar = (datetime.now(FUSO) - timedelta(days=cfg["radar"].get("dias", 60))).strftime("%Y-%m-%d")
    radar = sorted((r for r in radar if r["dia"] >= corte_radar),
                   key=lambda r: (r["dia"], r.get("quando") or ""), reverse=True)
    salvar_json(arq_radar, {"atualizado": agora.isoformat(), "itens": radar})

    # apaga dias velhos e atualiza o índice
    limite = (datetime.now(FUSO) - timedelta(days=DIAS_HISTORICO)).strftime("%Y-%m-%d")
    datas = []
    for arq in PASTA_DADOS.glob("????-??-??.json"):
        if arq.stem < limite:
            arq.unlink()
        else:
            datas.append(arq.stem)
    salvar_json(PASTA_DADOS / "indice.json", {
        "atualizado": agora.isoformat(),
        "datas": sorted(datas, reverse=True),
    })


# ---------------------------------------------------------------- projetos (TMDB, opcional)

def tmdb(caminho, token, **params):
    params.setdefault("language", "pt-BR")
    url = f"https://api.themoviedb.org/3/{caminho}?" + urllib.parse.urlencode(params)
    bruto = baixar(url, tentativas=2, cabecalhos={"Authorization": f"Bearer {token}", "accept": "application/json"})
    return json.loads(bruto) if bruto else None


def atualizar_projetos(cfg):
    """Filmes e séries de cada famoso, pelo TMDB (banco de filmes grátis).
    Só roda se existir o secret TMDB_TOKEN. Sem ele, o app só esconde a aba Projetos."""
    token = os.getenv("TMDB_TOKEN")
    if not token:
        return
    print("Atualizando projetos (TMDB)...")
    hoje = datetime.now(FUSO).strftime("%Y-%m-%d")
    saida = {}
    for famoso in cfg["famosos"]:
        if not famoso.get("tmdb"):
            continue
        pessoa_id = famoso.get("tmdb_id")
        if not pessoa_id:
            achou = tmdb("search/person", token, query=famoso["nome"])
            if not achou or not achou.get("results"):
                continue
            pessoa_id = achou["results"][0]["id"]              # o mais popular com esse nome
        creditos = tmdb(f"person/{pessoa_id}/combined_credits", token)
        if not creditos:
            continue
        vistos_ids, projetos = set(), []
        for c in creditos.get("cast", []):
            chave = (c.get("media_type"), c.get("id"))
            if chave in vistos_ids:
                continue
            vistos_ids.add(chave)
            if c.get("media_type") == "tv" and c.get("character", "").lower() in ("self", "himself", "ele mesmo"):
                continue                                       # tira talk shows e premiações
            projetos.append({
                "titulo": c.get("title") or c.get("name") or "",
                "tipo": "filme" if c.get("media_type") == "movie" else "série",
                "data": c.get("release_date") or c.get("first_air_date") or "",
                "personagem": c.get("character") or "",
                "link": f"https://www.themoviedb.org/{c.get('media_type')}/{c.get('id')}",
            })
        proximos = sorted([p for p in projetos if not p["data"] or p["data"] >= hoje],
                          key=lambda p: p["data"] or "9999")
        recentes = sorted([p for p in projetos if p["data"] and p["data"] < hoje],
                          key=lambda p: p["data"], reverse=True)[:10]
        saida[famoso["nome"]] = {
            "perfil": f"https://www.themoviedb.org/person/{pessoa_id}",
            "proximos": proximos, "recentes": recentes,
        }
        time.sleep(0.3)
    if saida:
        salvar_json(PASTA_DADOS / "projetos.json",
                    {"atualizado": datetime.now(timezone.utc).isoformat(), "famosos": saida})


# ---------------------------------------------------------------- resumo e envio

def montar_markdown(resultados, data_txt):
    linhas = [f"# Mente Colmeia, {data_txt}", ""]
    for nome, itens in resultados.items():
        linhas.append(f"## {nome}")
        if not itens:
            linhas.append("_Nada novo._")
        for it in itens:
            marcas = ("📡 " if it.get("radar") else "") + ("🎫 " if it["evento"] else "") + \
                     ("(parece rumor) " if it.get("rumor") == "rumor" else "")
            linhas.append(f"- {marcas}[{titulo_exibido(it)}]({it['link']})")
        linhas.append("")
    return "\n".join(linhas)


def montar_html_telegram(resultados, data_txt):
    """Telegram aceita um HTML bem limitado (<b>, <a>, <i>)."""
    def linha(it, marca):
        extra = " <i>(parece rumor)</i>" if it.get("rumor") == "rumor" else ""
        return f'{marca}<a href="{html.escape(it["link"])}">{html.escape(titulo_exibido(it))}</a>{extra}'

    partes = [f"<b>🐝 Mente Colmeia, {data_txt}</b>"]
    radar = [(n, it) for n, itens in resultados.items() for it in itens if it.get("radar")]
    if radar:
        partes.append("\n<b>📡 Radar</b>")
        partes += [linha(it, f"• {html.escape(n)}: ") for n, it in radar]
    for nome, itens in resultados.items():
        resto = [it for it in itens if not it.get("radar")]
        if resto:
            partes.append(f"\n<b>{html.escape(nome)}</b>")
            partes += [linha(it, "🎫 " if it["evento"] else "• ") for it in resto]
    if len(partes) == 1:
        partes.append("\nNada novo hoje.")
    return "\n".join(partes)


def enviar_telegram(texto):
    token = os.getenv("TELEGRAM_TOKEN")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    pedacos, atual = [], ""                  # Telegram: no máximo 4096 caracteres por mensagem
    for linha in texto.split("\n"):
        if len(atual) + len(linha) + 1 > 4000:
            pedacos.append(atual)
            atual = ""
        atual += linha + "\n"
    pedacos.append(atual)
    for p in pedacos:
        dados = urllib.parse.urlencode({
            "chat_id": chat, "text": p, "parse_mode": "HTML", "disable_web_page_preview": "true",
        }).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=dados, timeout=20)
    return True


def enviar_email(assunto, corpo_md):
    host, usuario = os.getenv("SMTP_HOST"), os.getenv("SMTP_USER")
    senha, para = os.getenv("SMTP_PASS"), os.getenv("EMAIL_PARA")
    if not (host and usuario and senha and para):
        return False
    msg = MIMEText(corpo_md, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = assunto, usuario, para
    with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=30) as s:
        s.starttls()
        s.login(usuario, senha)
        s.send_message(msg)
    return True


# ---------------------------------------------------------------- principal

def main():
    teste = "--teste" in sys.argv
    cfg = ler_json(ARQ_CONFIG, None)
    if not cfg:
        sys.exit("config.json não encontrado ou inválido.")

    agora = datetime.now(timezone.utc)
    vistos = ler_json(ARQ_VISTOS, {})
    corte = (agora - timedelta(days=DIAS_MEMORIA)).isoformat()
    vistos = {link: quando for link, quando in vistos.items() if quando >= corte}

    resultados = {}
    for famoso in cfg["famosos"]:
        print(f"Buscando {famoso['nome']}...")
        resultados[famoso["nome"]] = buscar_famoso(famoso, cfg, vistos, agora)

    if cfg.get("traduzir_titulos", True):
        print("Traduzindo títulos...")
        traduzir_resultados(resultados)

    data_txt = datetime.now(FUSO).strftime("%Y-%m-%d")
    md = montar_markdown(resultados, data_txt)
    salvar_para_o_app(resultados, data_txt, agora, cfg)
    try:
        atualizar_projetos(cfg)
    except Exception as e:                    # projetos são extra: nunca derrubam o resto
        print(f"Erro no TMDB: {e}", file=sys.stderr)

    if teste:
        print("\n" + md)
        return

    enviado = False
    try:
        enviado |= enviar_telegram(montar_html_telegram(resultados, data_txt))
    except Exception as e:
        print(f"Erro no Telegram: {e}", file=sys.stderr)
    try:
        enviado |= enviar_email(f"Mente Colmeia, {data_txt}", md)
    except Exception as e:
        print(f"Erro no e-mail: {e}", file=sys.stderr)
    if not enviado:
        print("Sem Telegram/e-mail configurado: tudo bem, o resumo foi salvo para o app.")

    for itens in resultados.values():
        for it in itens:
            vistos[it["link"]] = agora.isoformat()
    salvar_json(ARQ_VISTOS, vistos)
    total = sum(len(v) for v in resultados.values())
    print(f"Pronto: {total} notícias novas.")


if __name__ == "__main__":
    main()
