"""
Robô do Tesouro Direto — Minhas Finanças

Baixa o arquivo oficial "Taxas dos Títulos Ofertados pelo Tesouro Direto"
(Tesouro Transparente, dados abertos) e gera um tesouro.json pequeno com:
  - os títulos à venda na data mais recente (taxa e preço);
  - o histórico da taxa de compra dos últimos ~90 dias de cada título.

Roda no GitHub Actions (ver .github/workflows/atualizar.yml). Só usa a
biblioteca padrão do Python.
Fonte: Tesouro Nacional / Tesouro Transparente.
"""

import csv
import io
import json
import sys
import unicodedata
import urllib.request
from datetime import date, datetime, timedelta

DATASET = "df56aa42-484a-4a59-8184-7676580c81e3"
CKAN = f"https://www.tesourotransparente.gov.br/ckan/api/3/action/package_show?id={DATASET}"
URL_PADRAO = (
    "https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3"
    "/resource/796d2059-14e9-44e3-80c9-2d9e30b405c1/download/precotaxatesourodireto.csv"
)
DIAS_HISTORICO = 90


def baixar(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "minhas-financas-robo/1.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def url_do_csv() -> str:
    """Descobre o link atual do CSV pela API do portal (cai no link conhecido se falhar)."""
    try:
        dados = json.loads(baixar(CKAN))
        for res in dados["result"]["resources"]:
            if (res.get("format") or "").upper() == "CSV":
                return res["url"]
    except Exception as e:  # noqa: BLE001
        print(f"Aviso: não consegui consultar o CKAN ({e}); usando o link conhecido.")
    return URL_PADRAO


def sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def decodificar(conteudo: bytes) -> str:
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return conteudo.decode(cod)
        except UnicodeDecodeError:
            continue
    return conteudo.decode("latin-1", errors="replace")


def num(v: str) -> float:
    v = (v or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return 0.0


def data_br(v: str) -> date:
    return datetime.strptime(v.strip(), "%d/%m/%Y").date()


def indexador(tipo: str) -> str:
    t = sem_acento(tipo)
    if "selic" in t:
        return "selic"
    if "igp" in t:
        return "igpm"
    if "ipca" in t or "renda+" in t or "educa+" in t:
        return "ipca"
    if "prefixado" in t:
        return "prefixado"
    return "outro"


def coluna(cabecalho: list[str], *partes: str) -> int:
    norm = [sem_acento(c) for c in cabecalho]
    for i, c in enumerate(norm):
        if all(p in c for p in partes):
            return i
    raise KeyError(f"Coluna com {partes} não encontrada em {cabecalho}")


def gerar(csv_texto: str) -> dict:
    leitor = csv.reader(io.StringIO(csv_texto), delimiter=";")
    cab = next(leitor)
    i_tipo = coluna(cab, "tipo")
    i_venc = coluna(cab, "vencimento")
    i_base = coluna(cab, "data base")
    i_tx_c = coluna(cab, "taxa compra")
    i_tx_v = coluna(cab, "taxa venda")
    i_pu_c = coluna(cab, "pu compra")
    i_pu_v = coluna(cab, "pu venda")

    linhas = []
    for row in leitor:
        if len(row) <= max(i_tipo, i_venc, i_base, i_tx_c, i_tx_v, i_pu_c, i_pu_v):
            continue
        try:
            linhas.append({
                "tipo": row[i_tipo].strip(),
                "venc": data_br(row[i_venc]),
                "base": data_br(row[i_base]),
                "txc": num(row[i_tx_c]),
                "txv": num(row[i_tx_v]),
                "puc": num(row[i_pu_c]),
                "puv": num(row[i_pu_v]),
            })
        except ValueError:
            continue

    if not linhas:
        raise RuntimeError("CSV sem linhas válidas")

    ultima = max(l["base"] for l in linhas)
    corte = ultima - timedelta(days=DIAS_HISTORICO)

    # Títulos à venda na data mais recente (taxa de compra > 0).
    atuais = [l for l in linhas if l["base"] == ultima and l["txc"] > 0 and l["puc"] > 0]

    historico: dict[tuple, list] = {}
    for l in linhas:
        if l["base"] >= corte and l["txc"] > 0:
            historico.setdefault((l["tipo"], l["venc"]), []).append((l["base"], l["txc"]))

    titulos = []
    for l in sorted(atuais, key=lambda x: (indexador(x["tipo"]), x["tipo"], x["venc"])):
        hist = sorted(historico.get((l["tipo"], l["venc"]), []))
        titulos.append({
            "nome": f'{l["tipo"]} {l["venc"].year}',
            "tipo": l["tipo"],
            "indexador": indexador(l["tipo"]),
            "vencimento": l["venc"].isoformat(),
            "taxaCompra": l["txc"],
            "taxaVenda": l["txv"],
            "precoCompra": l["puc"],
            "precoVenda": l["puv"],
            "historico": [[d.isoformat(), t] for d, t in hist],
        })

    return {
        "atualizado": ultima.isoformat(),
        "geradoEm": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "fonte": "Tesouro Nacional / Tesouro Transparente",
        "titulos": titulos,
    }


def main() -> int:
    url = url_do_csv()
    print(f"Baixando {url}")
    dados = gerar(decodificar(baixar(url)))
    with open("tesouro.json", "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, separators=(",", ":"))
    print(f'OK: {len(dados["titulos"])} títulos à venda em {dados["atualizado"]}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
