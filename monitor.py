#!/usr/bin/env python3
"""
Monitor diário de notícias e eventos sobre famosos.

Como funciona (resumo):
  1. Para cada famoso do config.json, monta uma busca no Google News (RSS).
     O RSS é grátis e não precisa de chave de API.
  2. Baixa os resultados em português e em inglês.
  3. Joga fora o que é mais velho que a janela (24h) e o que já foi enviado antes.
  4. Traduz para o português só os TÍTULOS que vieram em outra língua.
  5. Marca como "evento" as notícias com palavras como show, turnê, estreia...
  6. Salva o resumo em docs/dados/ (o app Mente Colmeia lê dali) e, se
     configurado, também avisa por Telegram e/ou e-mail.

Uso:
  python3 monitor.py            # busca e envia
  python3 monitor.py --teste    # busca e só mostra na tela (não envia nada)

Só usa a biblioteca padrão do Python (não precisa instalar nada).
"""

import html
import json
import os
import re
import smtplib
import sys
import time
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
ARQ_VISTOS = PASTA / "vistos.json"   # memória do que já foi enviado
PASTA_DADOS = PASTA / "docs" / "dados"   # o app (site) lê os arquivos daqui
DIAS_MEMORIA = 14                    # esquece links depois de 14 dias
DIAS_HISTORICO = 30                  # o app mostra até 30 dias para trás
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


def normalizar_titulo(titulo):
    """Tira o ' - Nome do Site' do fim e deixa só letras/números minúsculos.
    Serve para perceber que duas notícias iguais de sites diferentes são a mesma."""
    titulo = re.sub(r"\s+-\s+[^-]+$", "", titulo)
    return re.sub(r"[^\w]+", " ", titulo.lower()).strip()


# ---------------------------------------------------------------- busca

def montar_url(busca, edicao, janela_horas):
    dias = max(1, round(janela_horas / 24))
    q = f"{busca} when:{dias}d"      # 'when:1d' = só último dia
    params = {"q": q, **edicao}
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)


def baixar(url, tentativas=3):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (monitor-famosos)"})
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
        fonte = (item.findtext("source") or "").strip()
        data_txt = item.findtext("pubDate")
        try:
            data = parsedate_to_datetime(data_txt) if data_txt else None
        except (TypeError, ValueError):
            data = None
        if titulo and link:
            itens.append({"titulo": titulo, "link": link, "fonte": fonte, "data": data})
    return itens


def eh_evento(titulo, palavras):
    t = titulo.lower()
    return any(re.search(rf"\b{re.escape(p.lower())}\b", t) for p in palavras)


def buscar_famoso(famoso, cfg, vistos, agora):
    limite = agora - timedelta(hours=cfg["janela_horas"])
    encontrados, titulos = [], set()

    for edicao in cfg["edicoes"]:
        xml = baixar(montar_url(famoso["busca"], edicao, cfg["janela_horas"]))
        if not xml:
            continue
        for it in ler_rss(xml):
            chave = normalizar_titulo(it["titulo"])
            if it["link"] in vistos or chave in titulos:
                continue                       # já mandei ou é repetida
            if it["data"] and it["data"] < limite:
                continue                       # velha demais
            titulos.add(chave)
            it["evento"] = eh_evento(it["titulo"], cfg["palavras_evento"])
            it["idioma"] = edicao["hl"][:2]           # "pt" ou "en"
            encontrados.append(it)
        time.sleep(1)                          # educação com o servidor do Google

    # eventos primeiro, depois as mais recentes
    encontrados.sort(key=lambda x: (not x["evento"],
                                    -(x["data"].timestamp() if x["data"] else 0)))
    return encontrados[: cfg["max_por_famoso"]]


# ---------------------------------------------------------------- tradução

def limpar_titulo(titulo):
    """Tira o ' - Nome do Site' que o Google News põe no fim do título."""
    return re.sub(r"\s+-\s+[^-]+$", "", titulo)


def traduzir(texto, idioma_origem, destino="pt"):
    """Traduz UM título. Devolve None se já estiver em português ou se falhar.

    Tenta dois serviços grátis e sem chave:
      1. Google Tradutor (endereço 'gtx', o mesmo que extensões usam; não é oficial)
      2. MyMemory (API oficial grátis; ~5 mil caracteres/dia sem cadastro)
    Se os dois falharem, o app simplesmente mostra o título original."""
    # 1) Google: com sl=auto ele também diz em que idioma o texto estava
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

    # 2) MyMemory (precisa saber o idioma de origem)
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
    """Coloca it['titulo_pt'] em cada notícia que não está em português."""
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


# ---------------------------------------------------------------- resumo

def montar_markdown(resultados, data_txt):
    linhas = [f"# Famosos — {data_txt}", ""]
    for nome, itens in resultados.items():
        linhas.append(f"## {nome}")
        if not itens:
            linhas.append("_Nada novo._")
        for it in itens:
            marca = "🎤 " if it["evento"] else ""
            linhas.append(f"- {marca}[{titulo_exibido(it)}]({it['link']})")
        linhas.append("")
    return "\n".join(linhas)


def montar_html_telegram(resultados, data_txt):
    """Telegram aceita um HTML bem limitado (<b>, <a>, <i>)."""
    partes = [f"<b>📰 Famosos — {data_txt}</b>"]
    for nome, itens in resultados.items():
        if not itens:
            continue
        partes.append(f"\n<b>{html.escape(nome)}</b>")
        for it in itens:
            marca = "🎤 " if it["evento"] else "• "
            partes.append(f'{marca}<a href="{html.escape(it["link"])}">{html.escape(titulo_exibido(it))}</a>')
    if len(partes) == 1:
        partes.append("\nNada novo hoje.")
    return "\n".join(partes)


def salvar_para_o_app(resultados, data_txt, agora):
    """Grava os arquivos JSON que o app Mente Colmeia lê:
       docs/dados/AAAA-MM-DD.json  -> notícias do dia
       docs/dados/indice.json      -> lista de dias disponíveis
    Se rodar duas vezes no mesmo dia, junta com o que já tinha."""
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    arq_dia = PASTA_DADOS / f"{data_txt}.json"
    anterior = {f["nome"]: f["itens"] for f in ler_json(arq_dia, {}).get("famosos", [])}

    famosos = []
    for nome, itens in resultados.items():
        novos = [{
            "titulo": titulo_exibido(it),                       # em português
            "original": limpar_titulo(it["titulo"]) if it.get("titulo_pt") else None,
            "fonte": it["fonte"] or (it["titulo"].rsplit(" - ", 1)[-1] if " - " in it["titulo"] else ""),
            "link": it["link"],
            "quando": it["data"].isoformat() if it["data"] else None,
            "evento": it["evento"],
        } for it in itens]
        links = {n["link"] for n in novos}
        novos += [v for v in anterior.get(nome, []) if v["link"] not in links]
        famosos.append({"nome": nome, "itens": novos})

    salvar_json(arq_dia, {"data": data_txt, "famosos": famosos})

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


# ---------------------------------------------------------------- envio

def enviar_telegram(texto):
    token = os.getenv("TELEGRAM_TOKEN")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    # Telegram limita 4096 caracteres por mensagem: quebra em pedaços
    pedacos, atual = [], ""
    for linha in texto.split("\n"):
        if len(atual) + len(linha) + 1 > 4000:
            pedacos.append(atual)
            atual = ""
        atual += linha + "\n"
    pedacos.append(atual)

    for p in pedacos:
        dados = urllib.parse.urlencode({
            "chat_id": chat, "text": p, "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage",
                               data=dados, timeout=20)
    return True


def enviar_email(assunto, corpo_md):
    host = os.getenv("SMTP_HOST")
    usuario = os.getenv("SMTP_USER")
    senha = os.getenv("SMTP_PASS")
    para = os.getenv("EMAIL_PARA")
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
    # limpa a memória antiga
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
    salvar_para_o_app(resultados, data_txt, agora)

    if teste:
        print("\n" + md)
        return

    enviado = False
    try:
        enviado |= enviar_telegram(montar_html_telegram(resultados, data_txt))
    except Exception as e:
        print(f"Erro no Telegram: {e}", file=sys.stderr)
    try:
        enviado |= enviar_email(f"Famosos — {data_txt}", md)
    except Exception as e:
        print(f"Erro no e-mail: {e}", file=sys.stderr)

    if not enviado:
        print("Sem Telegram/e-mail configurado: tudo bem, o resumo foi salvo para o app.")

    # só marca como visto o que realmente foi processado
    for itens in resultados.values():
        for it in itens:
            vistos[it["link"]] = agora.isoformat()
    salvar_json(ARQ_VISTOS, vistos)
    total = sum(len(v) for v in resultados.values())
    print(f"Pronto: {total} notícias novas.")


if __name__ == "__main__":
    main()
