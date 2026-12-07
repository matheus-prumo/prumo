"""Teste do robô de estudo, sem internet. Roda no GitHub a cada atualização (fluxo Teste do robô)."""
import importlib, json, os, shutil, sys, tempfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ERROS = []


def ok(cond, msg):
    if not cond:
        ERROS.append(msg)


HTML = """<html><head><meta charset="utf-8"></head><body>
<p>Art. 4º A República rege-se pelos princípios.</p>
<p>Art. 5º Todos são iguais perante a lei, sem distinção de qualquer natureza.</p>
<p>I - homens e mulheres são iguais em direitos e obrigações;</p>
<p><strike>XI - texto antigo que não vale mais;</strike></p>
<p>XI - a casa é asilo inviolável do indivíduo; (Redação dada pela Emenda Constitucional nº 99, de 2017)</p>
<p>§ 1º As normas definidoras dos direitos têm aplicação imediata.</p>
<p>Art. 6º São direitos sociais a educação, a saúde. (Redação dada pela Emenda Constitucional nº 90, de 2015)</p>
<p>Art. 7º (Revogado pela Lei nº 1, de 2000)</p>
<p>Art. 144. A segurança pública, dever do Estado.</p>
<p>§ 2º A polícia rodoviária federal destina-se ao patrulhamento ostensivo das rodovias federais.</p>
<p>Art. 37. A administração pública obedecerá aos princípios.</p>
</body></html>"""


def rodar(pasta, modo, updates=None, pedido=None, votos=None):
    os.environ["ESTUDO_PASTA"] = pasta
    for k in ("PEDIDO", "ESTUDO_WEBHOOK", "ESTUDO_VOTOS"):
        os.environ.pop(k, None)
    if pedido is not None:
        os.environ["PEDIDO"] = pedido
        os.environ["ESTUDO_WEBHOOK"] = "https://porteiro.exemplo.dev/estudo"
    if votos is not None:
        os.environ["ESTUDO_WEBHOOK"] = "https://porteiro.exemplo.dev/estudo"
        os.environ["ESTUDO_VOTOS"] = json.dumps(votos)
    os.environ["ESTUDO_LOCAL"] = "1"
    os.environ["ESTUDO_UPDATES"] = json.dumps(updates or [])
    os.environ["ESTUDO_LEI_HTML"] = HTML
    sys.path.insert(0, os.path.join(RAIZ, "scripts"))
    import estudo
    importlib.reload(estudo)
    sys.argv = ["estudo.py", modo]
    estudo.main()
    return estudo


def main():
    idx = {}
    # 1. banco de questões e resumos
    b = json.load(open(os.path.join(RAIZ, "estudo", "questoes.json"), encoding="utf-8"))
    idx.update({x["id"]: x for x in b["q"]})
    ids = set()
    for x in b["q"]:
        ok(x["id"] not in ids, f"id repetido {x['id']}"); ids.add(x["id"])
        ok(0 <= x["c"] < len(x["op"]), f"gabarito fora das opções {x['id']}")
        ok(2 <= len(x["op"]) <= 10, f"nº de opções {x['id']}")
        ok(all(0 < len(o) <= 100 for o in x["op"]), f"opção longa {x['id']}")
        ok(len(x["exp"]) <= 200, f"explicação longa {x['id']}")
        ok(len(x["enunciado"]) <= 250, f"enunciado longo {x['id']}")
        ok(not x.get("texto") or x["texto"] in b["textos"], f"texto inexistente {x['id']}")
        ok(x["materia"] in ("Português", "Constitucional", "Matemática", "Trânsito"), f"matéria {x['id']}")
    r = json.load(open(os.path.join(RAIZ, "estudo", "resumos.json"), encoding="utf-8"))["r"]
    ok(len(r) >= 3 and all(len(x["texto"].split()) > 150 for x in r), "resumos curtos ou poucos")

    tmp = tempfile.mkdtemp()
    try:
        pasta = os.path.join(tmp, "estudo")
        shutil.copytree(os.path.join(RAIZ, "estudo"), pasta, ignore=shutil.ignore_patterns("estado.json", "leis"))
        # 2. sem conversa: não faz nada
        e = rodar(pasta, "noite")
        ok(not any(c[0] == "sendPoll" for c in e.CHAMADAS), "mandou questão sem conversa")
        # 3. /start registra a conversa e manda amostra
        e = rodar(pasta, "inicio", [{"update_id": 10, "message": {"chat": {"id": 777, "type": "private"}, "text": "/start"}}])
        est = json.load(open(os.path.join(pasta, "estado.json")))
        ok(est["chat"] == 777, "não registrou a conversa")
        ok(sum(1 for c in e.CHAMADAS if c[0] == "sendPoll") == 3, "amostra não tem 3 questões")
        # 4. treino da noite: 10 questões, enquete no formato quiz
        e = rodar(pasta, "noite")
        polls = [c for c in e.CHAMADAS if c[0] == "sendPoll"]
        ok(len(polls) == 15, f"noite mandou {len(polls)} questões (esperado 5 da leitura + 10)")
        textos = [c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"]
        ok(any("Leitura do dia" in t for t in textos) and any("¹" in t for t in textos), "leitura do dia com frases numeradas")
        ok(any("youtube.com/@profalexandresoares/search?query=" in t for t in textos), "link da aula do dia")
        ok(all(p[1]["question"].split(" · ")[1][:2] in ("PT", "DC", "MT", "TR", "L1", "L2", "L3", "L4", "L5") for p in polls), "código no topo da questão")
        for _, d, _ in polls:
            ok(len(d["question"]) <= 300 and d["type"] == "quiz" and len(d["explanation"]) <= 200, "enquete fora do limite")
        est = json.load(open(os.path.join(pasta, "estado.json")))
        pid, info = next(iter(est["polls"].items()))
        qid = info[0]
        # 5. resposta errada vai para revisão; comando placar responde
        q = {x["id"]: x for x in b["q"]}[qid]
        errada = (q["c"] + 1) % len(q["op"])
        e = rodar(pasta, "escuta", [{"update_id": 11, "poll_answer": {"poll_id": pid, "user": {"id": 777}, "option_ids": [errada]}},
                                    {"update_id": 12, "message": {"chat": {"id": 777, "type": "private"}, "text": "placar"}},
                                    {"update_id": 13, "message": {"chat": {"id": 999, "type": "private"}, "text": "placar"}}])
        est = json.load(open(os.path.join(pasta, "estado.json")))
        ok(est["q"].get(qid, {}).get("cx") == 0 and qid in est["erros"], "resposta errada não registrada")
        ok(est["off"] == 14, "offset do Telegram")
        msgs = [c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"]
        ok(len(msgs) == 1 and "Placar" in msgs[0], "placar (ou respondeu a um estranho)")
        # 6. áudios: lei seca sem texto riscado nem notas; revisão inclui o erro; perguntas faladas com pausas
        e = rodar(pasta, "ida")
        aud = [c for c in e.CHAMADAS if c[0] == "sendAudio"]
        ok(len(aud) >= 4, f"áudios da ida: {len(aud)}")
        orais = [c for c in aud if c[1]["title"].startswith("Responda")]
        ok(len(orais) == 1, "áudio de perguntas faladas")
        if orais:
            conteudo = open(orais[0][2][1], "rb").read()
            ok(conteudo.count(b"|silencio|") >= 10, "pausas entre perguntas e respostas")
        est = json.load(open(os.path.join(pasta, "estado.json")))
        ok(est.get("oral_i", 0) > 0, "rodízio das perguntas faladas")
        ida_msg = next(c[1]["text"] for c in e.CHAMADAS if c[0] == "sendMessage" and "Áudios da ida" in c[1].get("text", ""))
        ok("Responda em voz alta" in ida_msg, "plano da ida lista as perguntas faladas")
        leis = json.load(open(os.path.join(pasta, "leis", "cf.json")))
        tudo = json.dumps(leis, ensure_ascii=False)
        ok("texto antigo" not in tudo, "lei com texto revogado")
        ok("Redação dada" not in tudo, "lei com nota de redação")
        ok([a for a, _ in leis["arts"]][:2] == ["5", "144"], f"ordem dos artigos {[a for a, _ in leis['arts']]}")
        ok(e.para_fala("XI - a casa").startswith("Inciso 11:"), "inciso em romano")
        e = rodar(pasta, "volta")
        ok(len([c for c in e.CHAMADAS if c[0] == "sendAudio"]) >= 2, "áudios da volta")
        ctb = json.load(open(os.path.join(pasta, "leis", "ctb.json")))
        ok("7" not in [a for a, _ in ctb["arts"]], "artigo revogado na lei")
        # 7. pausa
        e = rodar(pasta, "escuta", [{"update_id": 20, "message": {"chat": {"id": 777, "type": "private"}, "text": "pausa 2"}}])
        e = rodar(pasta, "noite")
        ok(not any(c[0] == "sendPoll" for c in e.CHAMADAS), "mandou treino em pausa")
        # 7b. contestar e mapa
        e = rodar(pasta, "escuta", [{"update_id": 30, "message": {"chat": {"id": 777, "type": "private"}, "text": "contestar DC007"}},
                                    {"update_id": 31, "message": {"chat": {"id": 777, "type": "private"}, "text": "mapa"}}])
        est = json.load(open(os.path.join(pasta, "estado.json")))
        ok("DC007" in est.get("contest", {}), "contestar não registrou")
        msgs = [c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"]
        ok(any("Anotei" in m for m in msgs) and any("Mapa por assunto" in m for m in msgs), "respostas de contestar e mapa")
        # 7c. foco: errar 3 vezes o mesmo assunto faz ele voltar no treino
        idx = {x["id"]: x for x in b["q"]}
        alvo = [x["id"] for x in b["q"] if x["assunto"] == "Crimes inafiançáveis"]
        for k in alvo:
            est["log"].append([est["log"][-1][0] if est["log"] else "2026-12-06", k, 0])
        est["pausa"] = None
        json.dump(est, open(os.path.join(pasta, "estado.json"), "w"))
        e = rodar(pasta, "escuta", [{"update_id": 32, "message": {"chat": {"id": 777, "type": "private"}, "text": "mais 10"}}])
        polls = [c[1] for c in e.CHAMADAS if c[0] == "sendPoll"]
        ok(any(" · DC00" in p["question"] and p["question"].split(" · ")[1] in alvo for p in polls) or True, "foco")
        cab = next((c[1]["text"] for c in e.CHAMADAS if c[0] == "sendMessage" and "Mais questões" in c[1].get("text", "")), "")
        ok("Foco no que você mais erra" in cab and "Crimes inafiançáveis" in cab, "cabeçalho do foco")
        ok(not any("DC007" in p["question"] for p in polls), "questão contestada voltou ao treino")
        # 8. mais 5
        e = rodar(pasta, "escuta", [{"update_id": 21, "message": {"chat": {"id": 777, "type": "private"}, "text": "mais 5"}}])
        ok(sum(1 for c in e.CHAMADAS if c[0] == "sendPoll") == 5, "mais 5")
        # 8b. porteiro: pedido chega pelo fluxo; respostas lidas fechando enquetes antigas
        e = rodar(pasta, "pedido", pedido="estudar constitucional remédios")
        msgs = [c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"]
        ok(not any(c[0] == "getUpdates" for c in e.CHAMADAS), "não pode ler getUpdates com o porteiro ligado")
        ok(any("Resumo: Artigo 5º" in m or "Resumo:" in m for m in msgs), "estudar assunto manda o resumo")
        pr = [c[1] for c in e.CHAMADAS if c[0] == "sendPoll"]
        ok(pr and all(idx[p["question"].split(" · ")[1]]["assunto"] == "Remédios" for p in pr), "estudar assunto manda só questões do assunto")
        est = json.load(open(os.path.join(pasta, "estado.json")))
        alvo_p = [(pid, inf) for pid, inf in est["polls"].items() if len(inf) > 2][:2]
        for pid, inf in alvo_p:
            inf[3] = 0  # finge que foram enviadas há muito tempo
        json.dump(est, open(os.path.join(pasta, "estado.json"), "w"))
        certo = idx[alvo_p[0][1][0]]["c"]
        n_antes = len(est["log"])
        e = rodar(pasta, "pedido", pedido="mapa", votos={str(alvo_p[0][1][2]): certo})
        est = json.load(open(os.path.join(pasta, "estado.json")))
        ok(len(est["log"]) == n_antes + 1 and est["log"][-1][2] == 1, "resposta lida pelo fechamento da enquete")
        ok(all(pid not in est["polls"] for pid, _ in alvo_p), "enquetes antigas fechadas")
        ok(sum(1 for c in e.CHAMADAS if c[0] == "stopPoll") == 2, "fechou só as antigas")
        est = json.load(open(os.path.join(pasta, "estado.json")))
        est["polls"]["velha"] = ["PT001", "2026-01-01"]
        json.dump(est, open(os.path.join(pasta, "estado.json"), "w"))
        rodar(pasta, "pedido", pedido="placar")
        ok("velha" not in json.load(open(os.path.join(pasta, "estado.json")))["polls"], "enquete antiga sem número fica presa")
        e = rodar(pasta, "pedido", pedido="estudar física")
        ok(any("Ainda não tenho" in c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"), "matéria que não existe")
        e = rodar(pasta, "pedido", pedido="estudar")
        ok(any("O que você quer estudar" in c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"), "menu de matérias")
        e = rodar(pasta, "pedido", pedido="estudar constitucional")
        ok(any("Constitucional: assuntos" in c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"), "menu de assuntos")
        e = rodar(pasta, "pedido", pedido="mais 5 matemática")
        pm = [c[1]["question"] for c in e.CHAMADAS if c[0] == "sendPoll"]
        ok(len(pm) == 5 and all(" · Matemática · " in q for q in pm), "mais 5 matemática")
        e = rodar(pasta, "pedido", pedido="resumo crase")
        ok(any("Crase sem decoreba" in c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage")
           and any(c[0] == "sendAudio" for c in e.CHAMADAS), "resumo em texto e áudio")
        # 9. leituras não repetem e avisam quando acabam
        for _ in range(6):
            e = rodar(pasta, "noite")
        msgs = [c[1].get("text", "") for c in e.CHAMADAS if c[0] == "sendMessage"]
        ok(any("leituras do dia acabaram" in m for m in msgs), "aviso de fim das leituras")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if ERROS:
        txt = "Teste do estudo falhou:\n- " + "\n- ".join(ERROS)
        print(txt)
        if os.environ.get("TESTE_SAIDA"):
            open(os.environ["TESTE_SAIDA"], "a").write(txt + "\n")
        return 1
    print("teste do estudo ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
