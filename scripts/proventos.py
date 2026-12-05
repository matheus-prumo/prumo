"""Agenda de proventos do Prumo (Fundamentus).

Lê os códigos que você acompanha (alertas-config.json: carteira + ☆ lista; nunca valores ou quantidades)
e guarda, para cada ação ou FII, os proventos dos últimos 13 meses e os já anunciados:
data-com, data de pagamento, valor por ação/cota e tipo. Saída: proventos.json.
A conta de quanto VOCÊ recebe é feita no app, no seu aparelho, com a sua quantidade.
"""
import datetime, json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from robo import baixar, tabela_html, achar, num, sem_acento  # noqa: E402

HOJE = datetime.date.fromisoformat(os.environ["ROBO_HOJE"]) if os.environ.get("ROBO_HOJE") else datetime.date.today()


def ler(p, padrao):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return padrao


def data(v):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", v or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def proventos(t, fii, dias=400, n=40):
    url = f"https://www.fundamentus.com.br/{'fii_proventos' if fii else 'proventos'}.php?papel={t}&tipo=2"
    cab, linhas = tabela_html(baixar(url, timeout=40, tentativas=2).decode("latin-1"))
    if not cab or not linhas:
        return []
    i_com = achar(cab, r"data com", r"^data$", r"^data\b(?!.*pag)")
    i_pag = achar(cab, r"pagamento")
    i_val = achar(cab, r"valor")
    i_tipo = achar(cab, r"tipo")
    i_fat = achar(cab, r"quantas")
    if i_com < 0 or i_val < 0:
        raise RuntimeError("tabela em formato novo: " + ", ".join(cab)[:80])
    lim = (HOJE - datetime.timedelta(days=dias)).isoformat()
    out = []
    for l in linhas:
        if len(l) <= max(i_com, i_val):
            continue
        com = data(l[i_com]); v = num(l[i_val])
        if not com or v is None or com < lim:
            continue
        fat = num(l[i_fat]) if i_fat >= 0 and i_fat < len(l) else None
        if fat and fat > 1:
            v = v / fat
        tipo = l[i_tipo].strip() if 0 <= i_tipo < len(l) else ("Rendimento" if fii else "Dividendo")
        tipo = "JCP" if re.search(r"jrs|juros|jcp", sem_acento(tipo)) else ("Rendimento" if fii else tipo.title() or "Dividendo")
        out.append({"com": com, "pag": data(l[i_pag]) if 0 <= i_pag < len(l) else None, "v": round(v, 6), "tipo": tipo})
    out.sort(key=lambda x: x["com"], reverse=True)
    return out[:n]


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    cfg = ler(os.path.join(pasta, "alertas-config.json"), {})
    D = ler(os.path.join(pasta, "dados.json"), {})
    fiis = set((D.get("fiis") or {}).keys()); acoes = set((D.get("acoes") or {}).keys())
    lista = [t for t in (cfg.get("acompanhar") or []) if t in fiis or t in acoes][:60]
    antes = ler(os.path.join(pasta, "proventos.json"), {})
    T, erros = {}, []
    for t in lista:
        try:
            T[t] = {"fii": t in fiis, "L": proventos(t, t in fiis)}
        except Exception as e:
            erros.append(f"{t}: {str(e)[:60]}")
            if t in (antes.get("t") or {}):
                T[t] = antes["t"][t]  # mantém o que já tinha
        time.sleep(0.6)
    ok = bool(T) and len(erros) < max(1, len(lista)) or not lista
    out = {"em": int(time.time() * 1000), "fonte": "Fundamentus", "ok": ok, "n": len(lista), "t": T}
    if erros:
        out["erro"] = "; ".join(erros)[:300]
    if not lista:
        out["aviso"] = "sem códigos: envie as suas escolhas pelo app (Alertas › Telegram)"
    json.dump(out, open(os.path.join(pasta, "proventos.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"proventos: {len(T)} de {len(lista)} códigos" + (f" · falhas: {len(erros)}" if erros else ""))


if __name__ == "__main__":
    main()
