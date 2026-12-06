#!/usr/bin/env python3
"""Fatos relevantes e comunicados das empresas (dados abertos da CVM) → fatos.json.
IPE: todos os documentos eventuais entregues à CVM (fato relevante, comunicado ao mercado...).
FCA: liga o CNPJ da empresa ao código de negociação (PETR4, BBAS3...).
Fato relevante: de todas as empresas. Comunicado ao mercado: só dos códigos que você acompanha.
FIIs ficam de fora: os comunicados deles não estão nesses dados."""
import csv, datetime, io, json, os, re, sys, urllib.request, zipfile

IPE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_{ano}.zip"
FCA = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip"
LOCAL = os.environ.get("CVM_LOCAL")  # para testes: pasta com os zips
HOJE = datetime.date.today()
DIAS = 60


def baixar(url):
    if LOCAL:
        p = os.path.join(LOCAL, url.rsplit("/", 1)[1])
        return open(p, "rb").read() if os.path.exists(p) else None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "prumo-fatos/1.0"})
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def sem_acento(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def ler_csv(dados, padrao):
    z = zipfile.ZipFile(io.BytesIO(dados))
    nome = next((n for n in z.namelist() if re.search(padrao, n, re.I)), None)
    if not nome:
        return [], []
    txt = z.read(nome).decode("cp1252", errors="replace")
    linhas = list(csv.reader(io.StringIO(txt), delimiter=";"))
    return (linhas[0], linhas[1:]) if linhas else ([], [])


def col(cab, *padroes):
    for p in padroes:
        for i, c in enumerate(cab):
            if re.search(p, sem_acento(c)):
                return i
    return -1


def so_digitos(s):
    return re.sub(r"\D", "", s or "")


def anos():
    return [HOJE.year - 1, HOJE.year] if HOJE.month <= 3 else [HOJE.year]


def tickers_por_cnpj():
    mapa = {}
    for ano in anos() + [HOJE.year - 1]:
        d = baixar(FCA.format(ano=ano))
        if not d:
            continue
        cab, L = ler_csv(d, r"valor_mobiliario")
        ic, it = col(cab, r"^cnpj"), col(cab, r"codigo_negocia")
        if ic < 0 or it < 0:
            raise RuntimeError("FCA em formato novo: " + ", ".join(cab)[:120])
        for l in L:
            if len(l) > max(ic, it):
                t = (l[it] or "").strip().upper()
                if re.fullmatch(r"[A-Z]{4}\d{1,2}", t):
                    mapa.setdefault(so_digitos(l[ic]), set()).add(t)
    return mapa


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    destino = os.path.join(pasta, "fatos.json")
    try:
        cfg = json.load(open(os.path.join(pasta, "alertas-config.json"), encoding="utf-8"))
    except Exception:
        cfg = {}
    acomp = {str(t).upper() for t in (cfg.get("acompanhar") or [])}
    lim = (HOJE - datetime.timedelta(days=DIAS)).isoformat()
    mapa = tickers_por_cnpj()
    if not mapa:
        raise RuntimeError("não achei os códigos de negociação (FCA)")
    out = {}
    for ano in anos():
        d = baixar(IPE.format(ano=ano))
        if not d:
            continue
        cab, L = ler_csv(d, r"ipe_cia_aberta")
        ic, icat, ias, ide, ilk = col(cab, r"^cnpj"), col(cab, r"^categoria"), col(cab, r"^assunto"), col(cab, r"data_entrega", r"data_referencia"), col(cab, r"link")
        if min(ic, icat, ide) < 0:
            raise RuntimeError("IPE em formato novo: " + ", ".join(cab)[:120])
        for l in L:
            if len(l) <= max(ic, icat, ide):
                continue
            cat = (l[icat] or "").strip(); c = sem_acento(cat)
            if "fato relevante" not in c and "comunicado ao mercado" not in c:
                continue
            data = (l[ide] or "")[:10]
            if re.fullmatch(r"\d{2}/\d{2}/\d{4}", data):
                data = f"{data[6:]}-{data[3:5]}-{data[:2]}"
            if data < lim:
                continue
            for t in mapa.get(so_digitos(l[ic]), ()):
                if "comunicado" in c and t not in acomp:
                    continue
                out.setdefault(t, []).append({"d": data, "c": "Fato Relevante" if "fato" in c else "Comunicado ao Mercado",
                                              "a": (l[ias] if 0 <= ias < len(l) else "").strip()[:110], "u": (l[ilk] if 0 <= ilk < len(l) else "").strip()})
    for t in out:
        vistos, L = set(), []
        for x in sorted(out[t], key=lambda x: x["d"], reverse=True):
            k = (x["d"], x["c"], x["a"])
            if k not in vistos:
                vistos.add(k); L.append(x)
        out[t] = L[:4]
    json.dump({"em": int(datetime.datetime.now().timestamp() * 1000), "dias": DIAS, "t": out}, open(destino, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"ok: fatos ({len(out)} códigos, {sum(len(v) for v in out.values())} documentos)")


if __name__ == "__main__":
    main()
