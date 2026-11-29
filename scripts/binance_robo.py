"""Operar por mim (Binance) — só compra à vista (Spot), só com a sua aprovação no Telegram.

Como funciona (2 vezes por dia, junto com o robô de dados):
  1. Você manda ao seu bot:  /comprar BTC 50     (50 = dólares, USDT)
  2. O robô confere tudo e responde com um código:  "Para confirmar, responda: SIM 4821"
  3. Você responde SIM 4821. Na rodada seguinte (ou rodando o robô na mão) ele compra.
     O código vale 24 h. Sem SIM, nada acontece.
  Outros comandos: /parar (trava tudo até /retomar), /status, /cancelar.

Travas que o robô confere sempre:
  - só compra à vista (Spot), nunca margem, futuros ou alavancagem; não existe venda nem saque aqui;
  - na conta real, a chave NÃO pode ter permissão de saque, margem ou futuros (se tiver, ele se recusa);
  - limite por ordem (BINANCE_LIMITE_ORDEM) e por mês (BINANCE_LIMITE_MES), em USDT;
  - modo: BINANCE_MODO = "teste" (rede de teste, dinheiro de mentira) ou "real". Sem isso: teste.
O estado (ordens, códigos) fica no cache privado do GitHub Actions, não no repositório público.
"""
import datetime, hashlib, hmac, json, os, random, sys, time, urllib.error, urllib.parse, urllib.request

ESTADO = os.environ.get("BINANCE_ESTADO", "binance-estado.json")
MODO = (os.environ.get("BINANCE_MODO") or "teste").strip().lower()
BASE = "https://testnet.binance.vision" if MODO != "real" else "https://api.binance.com"
KEY = (os.environ.get("BINANCE_KEY" if MODO == "real" else "BINANCE_TESTNET_KEY") or "").strip()
SEC = (os.environ.get("BINANCE_SECRET" if MODO == "real" else "BINANCE_TESTNET_SECRET") or "").strip()
LIM_ORDEM = float(os.environ.get("BINANCE_LIMITE_ORDEM") or 50)
LIM_MES = float(os.environ.get("BINANCE_LIMITE_MES") or 150)
TG = os.environ.get("TELEGRAM_TOKEN", "").strip()


def ler(p, padrao):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return padrao


def http(metodo, url, dados=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=dados, headers=headers or {}, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read())
        except Exception:
            j = {}
        raise RuntimeError(f"HTTP {e.code}: {j.get('msg') or j.get('description') or ''}")


def tg(metodo, dados=None):
    return http("POST" if dados else "GET", f"https://api.telegram.org/bot{TG}/{metodo}", urllib.parse.urlencode(dados).encode() if dados else None)


def bn(metodo, caminho, params=None, assinado=False):
    p = dict(params or {})
    if assinado:
        p["timestamp"] = int(time.time() * 1000); p["recvWindow"] = 10000
        q = urllib.parse.urlencode(p); p_sig = hmac.new(SEC.encode(), q.encode(), hashlib.sha256).hexdigest(); q += "&signature=" + p_sig
    else:
        q = urllib.parse.urlencode(p)
    url = BASE + caminho + ("?" + q if q and metodo == "GET" else "")
    corpo = q.encode() if metodo == "POST" else None
    return http(metodo, url, corpo, {"X-MBX-APIKEY": KEY, "Content-Type": "application/x-www-form-urlencoded"})


def falar(est, txt):
    if TG and est.get("chat"):
        try:
            tg("sendMessage", {"chat_id": est["chat"], "text": txt, "parse_mode": "HTML", "disable_web_page_preview": "true"})
        except Exception as e:
            print(f"telegram: {e}", file=sys.stderr)


def gasto_mes(est):
    m = datetime.date.today().strftime("%Y-%m")
    return sum(o["usdt"] for o in est.get("ordens", []) if o.get("ok") and o["data"][:7] == m and o.get("modo") == MODO)


def conferir_chave():
    """Na conta real, a chave não pode sacar nem operar margem/futuros. Na dúvida, recusa."""
    if MODO != "real":
        return None
    r = bn("GET", "/sapi/v1/account/apiRestrictions", assinado=True)
    proib = [n for k, n in (("enableWithdrawals", "saque"), ("enableMargin", "margem"), ("enableFutures", "futuros"), ("enableVanillaOptions", "opções")) if r.get(k)]
    if proib:
        return "a sua chave da Binance permite " + ", ".join(proib) + ". Crie outra chave só com 'Spot' ligado"
    if not r.get("enableSpotAndMarginTrading"):
        return "a chave não tem permissão de compra à vista (Spot)"
    return None


def preparar(est, sym, usdt, riscos):
    if est.get("parado"):
        return f"⛔ Está tudo parado (/parar). Mande /retomar antes."
    if usdt <= 0:
        return "Valor inválido. Exemplo: /comprar BTC 50"
    if usdt > LIM_ORDEM:
        return f"⛔ Acima do limite por ordem: {usdt:.0f} USDT (limite {LIM_ORDEM:.0f})."
    if gasto_mes(est) + usdt > LIM_MES:
        return f"⛔ Passaria do limite do mês: já foram {gasto_mes(est):.0f} de {LIM_MES:.0f} USDT."
    info = bn("GET", "/api/v3/exchangeInfo", {"symbol": sym + "USDT"})
    s = (info.get("symbols") or [{}])[0]
    if s.get("status") != "TRADING" or not s.get("isSpotTradingAllowed", True):
        return f"⛔ {sym}/USDT não está disponível para compra à vista."
    mn = next((float(f.get("minNotional") or f.get("notional") or 0) for f in s.get("filters", []) if f.get("filterType") in ("NOTIONAL", "MIN_NOTIONAL")), 0)
    if mn and usdt < mn:
        return f"⛔ A Binance pede no mínimo {mn:.0f} USDT para {sym}."
    cod = f"{random.SystemRandom().randint(1000, 9999)}"
    est["pendente"] = {"sym": sym, "usdt": usdt, "cod": cod, "ate": int(time.time()) + 24 * 3600}
    r = "\n".join("⚠️ " + x for x in riscos) if riscos else ""
    return (f"🧾 <b>Proposta</b> ({'REDE DE TESTE, dinheiro de mentira' if MODO != 'real' else '<b>CONTA REAL</b>'})\nComprar <b>{usdt:.0f} USDT</b> de <b>{sym}</b> a preço de mercado.\n"
            f"No mês: {gasto_mes(est):.0f} + {usdt:.0f} de {LIM_MES:.0f} USDT.\n{r}\n\nPara confirmar, responda: <b>SIM {cod}</b> (vale 24 h).\nPara desistir: /cancelar")


def executar(est):
    p = est.pop("pendente")
    erro = conferir_chave()
    if erro:
        return f"⛔ Não comprei: {erro}."
    if gasto_mes(est) + p["usdt"] > LIM_MES or p["usdt"] > LIM_ORDEM:
        return "⛔ Não comprei: os limites mudaram e a ordem passaria deles."
    r = bn("POST", "/api/v3/order", {"symbol": p["sym"] + "USDT", "side": "BUY", "type": "MARKET", "quoteOrderQty": f"{p['usdt']:.2f}", "newOrderRespType": "FULL"}, assinado=True)
    qtd = float(r.get("executedQty") or 0); gasto = float(r.get("cummulativeQuoteQty") or 0); taxa = sum(float(f.get("commission") or 0) for f in r.get("fills", []))
    est.setdefault("ordens", []).append({"data": datetime.date.today().isoformat(), "sym": p["sym"], "usdt": gasto, "qtd": qtd, "modo": MODO, "ok": r.get("status") == "FILLED", "id": r.get("orderId")})
    preco = gasto / qtd if qtd else 0
    return f"✅ Comprei {qtd:.8f} {p['sym']} por {gasto:.2f} USDT (preço médio {preco:,.4f}{', taxa ' + f'{taxa:.8f}' if taxa else ''}){' · rede de teste' if MODO != 'real' else ''}.\nLance no Prumo: Investimentos › Carteira."


def riscos_de(sym, pasta):
    S = ler(os.path.join(pasta, "sinais.json"), {}); R = []
    for k, n in (("estaveis", "é moeda estável/embrulhada"), ("liquidez", "pouco volume ou fora da Binance"), ("desbloqueio", "risco de desbloqueio de tokens"), ("pump", "cara de pump and dump"), ("nova", "menos de 1 ano de histórico")):
        if sym in ((S.get("peneira") or {}).get("quem") or {}).get(k, []):
            R.append(f"{sym} saiu na peneira: {n}")
    m = next((x for x in S.get("moedas") or [] if x["s"] == sym), None)
    if m and m.get("tend") == "baixa":
        R.append(f"{sym} está em tendência de baixa")
    if not m and not R:
        R.append(f"{sym} não está entre as 250 maiores analisadas pelo Prumo")
    return R


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    est = ler(ESTADO, {}); alert = ler(os.path.join(pasta, "alertas-estado.json"), {})
    est["chat"] = est.get("chat") or alert.get("chat")
    if not TG or not est.get("chat"):
        print("binance: sem Telegram ligado (precisa dos alertas da 11.0 primeiro)"); return
    if not KEY or not SEC:
        print(f"binance: sem chaves para o modo {MODO} (nada a fazer)"); json.dump(est, open(ESTADO, "w")); return
    up = tg("getUpdates", {"offset": est.get("offset", 0), "timeout": 0}).get("result") or []
    for u in up:
        est["offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        if (msg.get("chat") or {}).get("id") != est["chat"]:
            continue  # só obedece a sua conversa
        txt = (msg.get("text") or "").strip(); low = txt.lower(); resp = None
        try:
            if low.startswith("/parar"):
                est["parado"] = True; est.pop("pendente", None); resp = "⛔ Parado. Nenhuma compra acontece até você mandar /retomar."
            elif low.startswith("/retomar"):
                est["parado"] = False; resp = "▶️ Retomado. Compras só com proposta + SIM."
            elif low.startswith("/cancelar"):
                est.pop("pendente", None); resp = "Proposta cancelada."
            elif low.startswith("/status"):
                p = est.get("pendente")
                resp = (f"Modo: {'rede de teste' if MODO != 'real' else 'CONTA REAL'} · {'PARADO' if est.get('parado') else 'ativo'}\nNo mês: {gasto_mes(est):.0f} de {LIM_MES:.0f} USDT · por ordem até {LIM_ORDEM:.0f}"
                        + (f"\nEsperando SIM para: {p['usdt']:.0f} USDT de {p['sym']}" if p else ""))
            elif low.startswith("/comprar"):
                partes = txt.split()
                if len(partes) != 3:
                    resp = "Use assim: /comprar BTC 50  (50 = dólares, USDT)"
                else:
                    sym = partes[1].upper().replace("USDT", ""); usdt = float(partes[2].replace(",", "."))
                    resp = preparar(est, sym, usdt, riscos_de(sym, pasta))
            elif low.startswith("sim"):
                p = est.get("pendente")
                if not p:
                    resp = "Não há proposta esperando. Mande /comprar MOEDA VALOR."
                elif time.time() > p["ate"]:
                    est.pop("pendente", None); resp = "O código venceu (24 h). Mande /comprar de novo."
                elif est.get("parado"):
                    resp = "⛔ Está parado. Mande /retomar e faça uma proposta nova."
                elif txt.split()[-1] != p["cod"]:
                    resp = "Código errado. Nada foi comprado."
                else:
                    resp = executar(est)
        except Exception as e:
            resp = f"⚠️ Não consegui: {e}"
        if resp:
            falar(est, resp)
    if est.get("pendente") and time.time() > est["pendente"]["ate"]:
        est.pop("pendente", None)
    json.dump(est, open(ESTADO, "w"), ensure_ascii=False)
    print(f"binance: modo {MODO}, {len(up)} mensagens lidas")


if __name__ == "__main__":
    main()
