"""Alertas do Prumo no Telegram.

Roda depois do robô, 2 vezes por dia. Manda UMA mensagem só quando aparece algo novo,
com no máximo 5 itens, e nunca repete o mesmo aviso dentro de 7 dias.

Precisa do segredo TELEGRAM_TOKEN no GitHub (o bot criado no @BotFather). O número da
conversa é descoberto sozinho: basta mandar qualquer mensagem para o bot uma vez.
Os critérios vêm de alertas-config.json (só códigos de ativos e números de critério,
nunca valores ou quantidades da carteira). Sem config, usa os critérios padrão do Prumo.
"""
import datetime, html, json, os, re, sys, time, urllib.parse, urllib.request

PADRAO = {"fii": {"dy": 8, "pvp": 1, "vac": 10, "liq": 1, "seg": ""}, "acao": {"roe": 12, "pl": 15, "dy": 0, "div": 1.5, "liq": 2, "tend": "qualquer"},
          "acompanhar": [], "tipos": {"fii_barato": True, "acao_criterio": False, "tendencia": True, "volume": True, "entrada": True, "espera": True, "datacom": True}, "max": 5, "cripto_sim_ate": None, "esperas": [],
          "porteiro_vence": "2027-12-05"}
NOMES_FONTE = {"acoes": "ações (Fundamentus)", "fiis": "FIIs (Fundamentus)", "tesouro": "Tesouro Direto", "etfus": "ETFs dos EUA", "indices": "índices", "cripto": "cripto (CoinGecko)"}


def ler(p, padrao):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return padrao


def tg(token, metodo, dados=None):
    url = f"https://api.telegram.org/bot{token}/{metodo}"
    corpo = urllib.parse.urlencode(dados).encode() if dados else None
    with urllib.request.urlopen(urllib.request.Request(url, data=corpo), timeout=30) as r:
        return json.loads(r.read())


def valor_br(v):
    """0,02 · 1,10 · 0,0257 (pelo menos 2 casas, no máximo 4)."""
    t = f"{v:.4f}".rstrip("0")
    i, d = t.split(".")
    return f"{i},{d.ljust(2, '0')}"


def passa_fii(d, C):
    if d.get("dy") is None or d.get("pvp") is None:
        return False
    if C.get("seg") and (d.get("seg") or "").lower() != C["seg"].lower():
        return False
    return d["dy"] >= C["dy"] and 0 < d["pvp"] <= C["pvp"] and (d.get("vac") is None or d["vac"] <= C["vac"]) and (d.get("liq") or 0) >= C["liq"]


def passa_acao(d, m, C):
    ok = d.get("roe") is not None and d.get("pl") is not None and d["roe"] >= C["roe"] and 0 < d["pl"] <= C["pl"] and (d.get("liq") or 0) >= C["liq"]
    ok = ok and (d.get("div") is None or d["div"] <= C["div"]) and (not C.get("dy") or (d.get("dy") or 0) >= C["dy"])
    if C.get("tend") == "alta":
        ok = ok and (m or {}).get("tend") == "alta"
    return ok


def montar(pasta, cfg, est):
    D = ler(os.path.join(pasta, "dados.json"), {}); M = ler(os.path.join(pasta, "metricas.json"), {}); S = ler(os.path.join(pasta, "sinais.json"), {})
    itens = []  # (chave, prioridade, texto)
    T = cfg["tipos"]; hoje = datetime.date.today().isoformat()
    # 1) FIIs que ENTRARAM nos critérios desde a última rodada
    fiis = D.get("fiis") or {}
    passam_f = sorted(t for t, d in fiis.items() if passa_fii(d, cfg["fii"]))
    antes_f = set(est.get("passam_fii") or [])
    if T.get("fii_barato") and est.get("passam_fii") is not None:
        for t in [x for x in passam_f if x not in antes_f][:4]:
            d = fiis[t]; itens.append((f"fii+{t}", 1, f"🏢 <b>{t}</b> entrou nos seus critérios (DY {d['dy']:.1f}%, P/VP {d['pvp']:.2f}{', vacância %.1f%%' % d['vac'] if d.get('vac') is not None else ''})".replace(".", ",")))
    est["passam_fii"] = passam_f
    acoes = D.get("acoes") or {}
    passam_a = sorted(t for t, d in acoes.items() if passa_acao(d, (M.get("a") or {}).get(t), cfg["acao"]))
    if T.get("acao_criterio") and est.get("passam_acao") is not None:
        for t in [x for x in passam_a if x not in set(est["passam_acao"])][:3]:
            d = acoes[t]; itens.append((f"acao+{t}", 2, f"📈 <b>{t}</b> entrou nos seus critérios de ações (ROE {d['roe']:.0f}%, P/L {d['pl']:.1f})".replace(".", ",")))
    est["passam_acao"] = passam_a
    # 2) quebra de tendência no que você acompanha
    if T.get("tendencia"):
        for t in cfg.get("acompanhar") or []:
            m = (M.get("a") or {}).get(t) or (M.get("f") or {}).get(t)
            if m and m.get("cruz"):
                txt = "passou para <b>cima</b> da média" if m["cruz"] == "acima" else "caiu para <b>baixo</b> da média"
                itens.append((f"cruz{m['cruz']}-{t}", 2, f"{'🔼' if m['cruz'] == 'acima' else '🔽'} <b>{t}</b> {txt} de {50 if m.get('mm50') else 20} dias"))
        for c in S.get("moedas") or []:
            if c.get("quebra") and (c["s"] in (cfg.get("acompanhar") or []) or (c.get("rank") or 999) <= 10):
                itens.append((f"quebra-{c['s']}", 3, f"📉 <b>{c['s']}</b> {html.escape(c['quebra'])}"))
    # 3) volume fora do normal em cripto
    if T.get("volume"):
        for c in sorted([c for c in S.get("moedas") or [] if (c.get("volx") or 0) >= 3], key=lambda c: -c["volx"])[:2]:
            itens.append((f"vol-{c['s']}", 3, f"🔊 <b>{c['s']}</b> com volume {c['volx']:.1f}× o normal (preço no dia {c.get('d1', 0):+.1f}%)".replace(".", ",")))
    # 4) condição de entrada: só se o teste honesto passou; em simulação vai só para a carteira de mentira
    teste = S.get("teste") or {}
    if T.get("entrada") and teste.get("passou"):
        sim = cfg.get("cripto_sim_ate") and cfg["cripto_sim_ate"] > hoje
        for c in [c for c in S.get("moedas") or [] if c.get("entrada")][:2]:
            itens.append((f"entrada-{c['s']}", 2, f"🎯 <b>{c['s']}</b> na condição de entrada (passou no teste honesto){' · <i>em simulação até ' + cfg['cripto_sim_ate'][8:10] + '/' + cfg['cripto_sim_ate'][5:7] + ': só carteira de mentira</i>' if sim else ''}"))
    # 5) preço de espera (decisão "esperar" da Mesa): avisa quando o preço chega no que você aceitaria
    if T.get("espera"):
        for e in cfg.get("esperas") or []:
            t, tp, alvo = e.get("t"), e.get("tipo"), e.get("alvo")
            if not t or not alvo:
                continue
            if tp in ("acoes", "etfbr"):
                p = ((D.get("acoes") or {}).get(t) or {}).get("cot")
            elif tp == "fiis":
                p = ((D.get("fiis") or {}).get(t) or {}).get("cot")
            elif tp == "etfus":
                p = ((D.get("etfus") or {}).get(t) or {}).get("p")
            elif tp == "cripto":
                p = next((m.get("preco") for m in ((D.get("cripto") or {}).get("moedas") or []) if m.get("s") == t), None)
            else:
                p = None
            if p and p <= alvo:
                us = tp in ("etfus", "cripto")
                f = (lambda v: f"US$ {v:,.2f}") if us else (lambda v: f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
                itens.append((f"espera-{t}-{alvo}", 1, f"🎯 <b>{t}</b> chegou no seu preço de espera ({f(alvo)}; agora {f(p)}). Passe pela Mesa de decisão de novo antes de comprar."))
    # 6) data-com: amanhã (ou hoje) é o último dia para ter direito ao provento
    if T.get("datacom"):
        P = ler(os.path.join(pasta, "proventos.json"), {})
        prox = datetime.date.today() + datetime.timedelta(days=3 if datetime.date.today().weekday() == 4 else 1)
        for t, x in sorted((P.get("t") or {}).items()):
            for pv in x.get("L") or []:
                if pv.get("com") in (hoje, prox.isoformat()):
                    quando = "Hoje" if pv["com"] == hoje else "Amanhã" if (prox - datetime.date.today()).days == 1 else "Segunda"
                    pag = f", paga em {pv['pag'][8:10]}/{pv['pag'][5:7]}" if pv.get("pag") else ""
                    itens.append((f"com-{t}-{pv['com']}", 2, f"📅 {quando} é a data-com de <b>{t}</b>: {pv['tipo'].lower()} de R$ " + valor_br(pv['v']) + f" por {'cota' if x.get('fii') else 'ação'}{pag}"))
    # 6b) avisos de preço criados pelo Telegram (avise CÓDIGO PREÇO): dispara uma vez e sai da lista
    pa = os.path.join(pasta, "avisos-telegram.json"); AV = ler(pa, {}); restam, mudou = [], False
    for a in AV.get("L") or []:
        t = a.get("t"); alvo = a.get("alvo"); p = None
        for k in ("acoes", "fiis"):
            p = p or ((D.get(k) or {}).get(t) or {}).get("cot")
        p = p or ((D.get("etfus") or {}).get(t) or {}).get("p") or next((m.get("preco") for m in ((D.get("cripto") or {}).get("moedas") or []) if m.get("s") == t), None)
        if p and alvo and ((a.get("dir") == "abaixo" and p <= alvo) or (a.get("dir") == "acima" and p >= alvo)):
            us = a.get("moeda") == "US$"
            f = (lambda v: f"US$ {v:,.2f}") if us else (lambda v: f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
            itens.append((f"aviso-{t}-{a.get('dir')}-{alvo}", 0, f"🔔 <b>{t}</b> chegou {'abaixo' if a.get('dir') == 'abaixo' else 'acima'} de {f(alvo)}: agora {f(p)}. Passe pela Mesa de decisão antes de comprar ou vender."))
            mudou = True
        else:
            restam.append(a)
    if mudou:
        json.dump({**AV, "L": restam}, open(pa, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    # 6c) fato relevante dos códigos que você acompanha
    FT = ler(os.path.join(pasta, "fatos.json"), {}).get("t") or {}
    rec = (datetime.date.today() - datetime.timedelta(days=4)).isoformat()
    for t in cfg.get("acompanhar") or []:
        for x in (FT.get(t) or [])[:2]:
            if x.get("d", "") >= rec:
                itens.append((f"fato-{t}-{x['d']}-{(x.get('a') or '')[:30]}", 1, f"📰 <b>{t}</b> publicou {html.escape(x.get('c') or 'comunicado').lower()} em {x['d'][8:10]}/{x['d'][5:7]}: " + (f"<a href=\"{html.escape(x['u'])}\">{html.escape(x.get('a') or 'abrir')}</a>" if x.get("u") else html.escape(x.get("a") or ""))))
    # 7) o próprio robô: fonte falhando há mais de 2 dias (ele segue com o último dado bom, mas é bom saber)
    agora = time.time() * 1000
    for k, f in (D.get("fontes") or {}).items():
        if f.get("ok") is False:
            desde = f.get("em")
            if not desde or agora - desde > 2 * 86400000:
                quando = f"desde {datetime.datetime.fromtimestamp(desde / 1000):%d/%m}" if desde else "faz tempo"
                itens.append((f"fonte-{k}", 0, f"🛠 <b>Robô:</b> a fonte de {NOMES_FONTE.get(k, k)} está falhando {quando}. Sigo com o último dado bom. Se continuar, me avise para corrigir."))
    # 8) chave do porteiro (GitHub) perto de vencer
    try:
        venc = datetime.date.fromisoformat(cfg.get("porteiro_vence") or "")
        falta = (venc - datetime.date.today()).days
        if -7 <= falta <= 30:
            itens.append((f"porteiro-{venc.isoformat()}", 0, f"🔑 <b>A chave do porteiro vence em {venc:%d/%m/%Y}</b>{' (já venceu)' if falta < 0 else f' (faltam {falta} dias)'}. Crie uma nova no GitHub (só Actions: leitura e escrita, no repositório prumo) e troque o GH_TOKEN na Cloudflare. Sem isso, o Telegram para de responder."))
    except ValueError:
        pass
    # não repetir em 7 dias
    lim = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
    env = {k: d for k, d in (est.get("enviados") or {}).items() if d >= lim}
    novos = [(k, p, t) for k, p, t in sorted(itens, key=lambda x: x[1]) if k not in env][: int(cfg.get("max") or 5)]
    return novos, env


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    cfg = {**PADRAO, **ler(os.path.join(pasta, "alertas-config.json"), {})}
    for k in ("fii", "acao", "tipos"):
        cfg[k] = {**PADRAO[k], **(cfg.get(k) or {})}
    pe = os.path.join(pasta, "alertas-estado.json"); est = ler(pe, {})
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    novos, env = montar(pasta, cfg, est)
    est["rodou"] = int(time.time() * 1000); est["config_em"] = cfg.get("em")
    if not token:
        est["status"] = "sem_token"; print("alertas: sem TELEGRAM_TOKEN (pulando o envio)")
    else:
        try:
            if not est.get("chat"):
                up = tg(token, "getUpdates").get("result") or []
                chats = [u["message"]["chat"]["id"] for u in up if u.get("message", {}).get("chat", {}).get("type") == "private"]
                if chats:
                    est["chat"] = chats[-1]
            if not est.get("chat"):
                est["status"] = "sem_conversa"; print("alertas: mande qualquer mensagem para o seu bot no Telegram")
            elif novos:
                br = datetime.datetime.utcnow() - datetime.timedelta(hours=3)
                txt = f"<b>Prumo · resumo de {br:%d/%m} às {br:%H}h{br:%M}</b>\n" + "\n".join(t for _, _, t in novos) + "\n\n<i>Condições, não ordens. Antes de comprar: Mesa de decisão e Diário de 24 h.</i>"
                r = tg(token, "sendMessage", {"chat_id": est["chat"], "text": txt, "parse_mode": "HTML", "disable_web_page_preview": "true"})
                if not r.get("ok"):
                    raise RuntimeError(r.get("description") or "Telegram recusou")
                hoje = datetime.date.today().isoformat()
                for k, _, _ in novos:
                    env[k] = hoje
                est.update({"status": "ok", "ultima": txt, "ultima_em": int(time.time() * 1000), "enviadas": (est.get("enviadas") or 0) + 1})
                print(f"alertas: enviados {len(novos)} itens")
            else:
                est["status"] = "ok"; print("alertas: nada novo")
        except Exception as e:
            est["status"] = "erro"; est["erro"] = str(e)[:200]; print(f"FALHOU alertas: {e}", file=sys.stderr)
    est["enviados"] = env
    json.dump(est, open(pe, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
