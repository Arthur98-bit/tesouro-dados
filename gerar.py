"""
Robô do Tesouro Direto — Minhas Finanças

Gera um tesouro.json pequeno com os títulos à venda (taxa e preço) e o
histórico da taxa de compra dos últimos ~90 dias de cada título.

Fontes (oficiais), na ordem:
  1. Site do Tesouro Direto (B3): /o/rentabilidade/investir — taxas do dia.
     O histórico é montado guardando um ponto por dia no próprio tesouro.json.
  2. Tesouro Transparente (dados abertos): CSV com o histórico completo.

Roda no GitHub Actions (ver .github/workflows/atualizar.yml). Só usa a
biblioteca padrão do Python.
"""

import csv
import io
import json
import os
import re
import sys
import unicodedata
import urllib.request
from datetime import date, datetime, timedelta

URL_TD = "https://www.tesourodireto.com.br/o/rentabilidade/investir"
URL_CSV = (
    "https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3"
    "/resource/796d2059-14e9-44e3-80c9-2d9e30b405c1/download/precotaxatesourodireto.csv"
)
ARQUIVO = "tesouro.json"
DIAS_HISTORICO = 90
CABECALHOS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "pt-BR,pt;q=0.9",
    "Referer": "https://www.tesourodireto.com.br/produtos/dados-sobre-titulos/rendimento-dos-titulos",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def baixar(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers=CABECALHOS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def indexador(nome: str) -> str:
    t = sem_acento(nome)
    if "selic" in t:
        return "selic"
    if "igp" in t:
        return "igpm"
    if "ipca" in t or "renda+" in t or "educa+" in t:
        return "ipca"
    if "prefixado" in t:
        return "prefixado"
    return "outro"


def num_br(v: str) -> float:
    v = (v or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return 0.0


def taxa_do_texto(texto: str) -> float:
    """'SELIC + 0,1068%' -> 0.1068 ; 'IPCA + 7,44%' -> 7.44 ; '13,55%' -> 13.55"""
    achados = re.findall(r"(-?\d+(?:\.\d{3})*,\d+|-?\d+)\s*%", texto or "")
    return num_br(achados[-1]) if achados else 0.0


# ------------------------- Fonte 1: site do Tesouro Direto -------------------------

def titulos_do_site() -> tuple[date, list[dict]]:
    dados = json.loads(baixar(URL_TD, timeout=40))
    lista = []
    for chave, itens in dados.items():
        if not isinstance(itens, list):
            continue
        for b in itens:
            nome = (b.get("treasuryBondName") or "").strip()
            taxa_txt = b.get("investmentProfitabilityIndexerName") or ""
            preco = float(b.get("unitaryInvestmentValue") or 0)
            if not nome or preco <= 0 or not taxa_txt:
                continue  # título sem venda no momento
            lista.append({
                "nome": nome,
                "tipo": re.sub(r"\s+\d{4}$", "", nome),
                # O texto da taxa ajuda a classificar (ex.: Tesouro Reserva = "SELIC").
                "indexador": indexador(f"{nome} {taxa_txt}"),
                "vencimento": (b.get("maturityDate") or "")[:10],
                "taxaCompra": taxa_do_texto(taxa_txt),
                "taxaVenda": taxa_do_texto(b.get("redemptionProfitabilityFeeIndexerName") or ""),
                "precoCompra": preco,
                "precoVenda": float(b.get("unitaryRedemptionValue") or 0),
                "jurosSemestrais": (b.get("typeReceiptInterest") or "") == "S",
            })
    if not lista:
        raise RuntimeError("O site do Tesouro Direto não retornou títulos")
    datas = [b.get("lastMarketPricingDate") for v in dados.values() if isinstance(v, list) for b in v]
    datas = [d for d in datas if d]
    dia = datetime.fromisoformat(max(datas)[:19]).date() if datas else date.today()
    return dia, lista


# ------------------------- Fonte 2: CSV do Tesouro Transparente -------------------------

def decodificar(conteudo: bytes) -> str:
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return conteudo.decode(cod)
        except UnicodeDecodeError:
            continue
    return conteudo.decode("latin-1", errors="replace")


def coluna(cabecalho: list[str], *partes: str) -> int:
    norm = [sem_acento(c) for c in cabecalho]
    for i, c in enumerate(norm):
        if all(p in c for p in partes):
            return i
    raise KeyError(f"Coluna com {partes} não encontrada em {cabecalho}")


def titulos_do_csv() -> tuple[date, list[dict], dict]:
    texto = decodificar(baixar(URL_CSV, timeout=120))
    leitor = csv.reader(io.StringIO(texto), delimiter=";")
    cab = next(leitor)
    it, iv, ib = coluna(cab, "tipo"), coluna(cab, "vencimento"), coluna(cab, "data base")
    itc, itv = coluna(cab, "taxa compra"), coluna(cab, "taxa venda")
    ipc, ipv = coluna(cab, "pu compra"), coluna(cab, "pu venda")
    dbr = lambda v: datetime.strptime(v.strip(), "%d/%m/%Y").date()  # noqa: E731

    linhas = []
    for row in leitor:
        try:
            linhas.append((row[it].strip(), dbr(row[iv]), dbr(row[ib]),
                           num_br(row[itc]), num_br(row[itv]), num_br(row[ipc]), num_br(row[ipv])))
        except (ValueError, IndexError):
            continue
    ultima = max(l[2] for l in linhas)
    corte = ultima - timedelta(days=DIAS_HISTORICO)
    titulos, hist = [], {}
    for tipo, venc, base, txc, txv, puc, puv in linhas:
        nome = f"{tipo} {venc.year}"
        if base >= corte and txc > 0:
            hist.setdefault(nome, {})[base.isoformat()] = txc
        if base == ultima and txc > 0 and puc > 0:
            titulos.append({
                "nome": nome, "tipo": tipo, "indexador": indexador(tipo),
                "vencimento": venc.isoformat(), "taxaCompra": txc, "taxaVenda": txv,
                "precoCompra": puc, "precoVenda": puv,
                "jurosSemestrais": "semestr" in sem_acento(tipo),
            })
    return ultima, titulos, hist


# ------------------------- Montagem -------------------------

def historico_anterior() -> dict:
    """Lê o tesouro.json anterior para continuar o histórico de cada título."""
    if not os.path.exists(ARQUIVO):
        return {}
    try:
        with open(ARQUIVO, encoding="utf-8") as f:
            antigo = json.load(f)
        return {t["nome"]: {d: v for d, v in t.get("historico", [])} for t in antigo.get("titulos", [])}
    except Exception as e:  # noqa: BLE001
        log(f"Aviso: não li o tesouro.json anterior ({e})")
        return {}


def main() -> int:
    hist = historico_anterior()
    fonte = ""
    try:
        log(f"Fonte 1: {URL_TD}")
        dia, titulos = titulos_do_site()
        fonte = "Tesouro Direto (tesourodireto.com.br)"
    except Exception as e1:  # noqa: BLE001
        log(f"Fonte 1 falhou: {e1}")
        log(f"Fonte 2: {URL_CSV}")
        dia, titulos, hist_csv = titulos_do_csv()
        for nome, pontos in hist_csv.items():
            hist.setdefault(nome, {}).update(pontos)
        fonte = "Tesouro Nacional / Tesouro Transparente"

    corte = (dia - timedelta(days=DIAS_HISTORICO)).isoformat()
    for t in titulos:
        pontos = hist.setdefault(t["nome"], {})
        pontos[dia.isoformat()] = t["taxaCompra"]
        t["historico"] = [[d, v] for d, v in sorted(pontos.items()) if d >= corte]

    ordem = {"selic": 0, "prefixado": 1, "ipca": 2, "igpm": 3, "outro": 4}
    titulos.sort(key=lambda t: (ordem.get(t["indexador"], 9), t["tipo"], t["vencimento"]))

    saida = {
        "atualizado": dia.isoformat(),
        "geradoEm": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "fonte": fonte,
        "titulos": titulos,
    }
    with open(ARQUIVO, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, separators=(",", ":"))
    log(f"OK: {len(titulos)} títulos em {dia.isoformat()} (fonte: {fonte})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
