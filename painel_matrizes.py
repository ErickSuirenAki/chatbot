"""Editor da matriz de uma ficha documental."""
import json
import uuid

import streamlit as st

import matrizes as mat

NATUREZA = {"obrigatoria": "Obrigatória", "optativa": "Optativa"}


def linhas(itens):
    nomes = {d["id"]: d["nome"] for d in itens}
    return [{"Período": d["periodo"], "Código": d["codigo"], "Disciplina": d["nome"],
             "Natureza": NATUREZA[d["natureza"]], "Total (h)": d["total"], "Teoria (h)": d["teorica"],
             "Prática (h)": d["pratica"], "Créditos": d["creditos"],
             "Pré-requisitos": ", ".join(nomes[i] for i in d["pre"]),
             "Alternativas": " ou ".join(nomes[i] for i in d["alternativas"]),
             "Página": d["pagina"]} for d in itens]


def editor(api, sucesso, ficha, m, visiveis, extracoes):
    mapa = {d["id"]: d for d in m["itens"]}
    rotulo = lambda i: f"{mapa[i]['nome']} · {mapa[i]['codigo'] or i[:8]}"
    escolha = st.selectbox("Adicionar ou editar", [""] + [d["id"] for d in visiveis],
                           format_func=lambda i: rotulo(i) if i else "Nova disciplina")
    d = mapa.get(escolha, {})
    chave = f"{ficha}_{m['id']}_{escolha}"
    if not escolha and extracoes and st.checkbox("Consultar sugestões de tabelas reconhecidas"):
        tarefa = st.selectbox("Extração de referência", extracoes)
        sugestoes = api("sugestoes", tarefa=tarefa)
        if sugestoes:
            indice = st.selectbox("Sugestão para conferência", list(range(len(sugestoes))),
                                   format_func=lambda i: f"Página {sugestoes[i]['pagina']} · {sugestoes[i]['nome']}")
            d = sugestoes[indice]
            chave += f"_{tarefa}_{indice}"
            st.warning("Verifique a linha no original. Somente nome, código e página foram sugeridos.")
        else:
            st.info("Não foram identificadas colunas explícitas de disciplinas nesta extração.")
    with st.form("disciplina_"+chave):
        a,b = st.columns([3,1])
        nome = a.text_input("Nome da disciplina", d.get("nome", ""))
        codigo = b.text_input("Código", d.get("codigo", ""))
        a,b,c = st.columns(3)
        natureza = a.selectbox("Natureza", list(NATUREZA), index=list(NATUREZA).index(d["natureza"]) if d.get("natureza") else None,
                               format_func=NATUREZA.get)
        periodo = b.number_input("Período recomendado", min_value=1, value=d.get("periodo"), step=1)
        pagina = c.number_input("Página original", min_value=1, value=d.get("pagina"), step=1)
        st.caption("Deixe em branco o que o PPC não informar. Zero é um valor explícito.")
        cargas = {}
        for col, k, titulo in zip(st.columns(4), ["total","teorica","pratica","creditos"],
                                  ["Total (h)","Teoria (h)","Prática (h)","Créditos"]):
            cargas[k] = col.text_input(titulo, "" if d.get(k) is None else str(d[k])).replace(",", ".")
        outras = st.text_area("Outras cargas, uma por linha (exemplo: Extensão=30)",
                              "\n".join(f"{k}={v}" for k,v in d.get("outras", {}).items()))
        relacoes = {}
        for k, titulo in zip(mat.RELACOES, ["Pré-requisitos obrigatórios", "Alternativas (cumprir uma delas)",
                                            "Correquisitos", "Equivalências indicadas no PPC"]):
            relacoes[k] = st.multiselect(titulo, [i for i in mapa if i != escolha],
                                         default=d.get(k, []), format_func=rotulo)
        obs = st.text_area("Observações acadêmicas e condições especiais", d.get("observacoes", ""))
        if st.form_submit_button("Salvar como rascunho", type="primary"):
            categorias = {}
            for linha in outras.splitlines():
                if not linha.strip():
                    continue
                categoria, sep, horas = linha.partition("=")
                if not sep or categoria.strip() in categorias:
                    raise ValueError("Informe uma categoria distinta por linha seguida de = e das horas.")
                categorias[categoria.strip()] = horas.strip().replace(",", ".")
            ident = escolha or uuid.uuid4().hex
            mapa[ident] = dict(id=ident, nome=nome, codigo=codigo, natureza=natureza, periodo=periodo,
                               outras=categorias, pagina=pagina, observacoes=obs, **cargas, **relacoes)
            api("salvar_matriz", ficha=ficha, versao=m["id"], itens=list(mapa.values()))
            sucesso("Disciplina salva em nova versão de rascunho.")
    if escolha:
        with st.expander("Remover disciplina"):
            confirmar = st.checkbox(f"Remover {d['nome']} do próximo rascunho?", key="rem_"+chave)
            if st.button("Confirmar remoção", disabled=not confirmar):
                api("salvar_matriz", ficha=ficha, versao=m["id"], confirmar=confirmar,
                    itens=[d for i,d in mapa.items() if i != escolha])
                sucesso("Remoção salva no rascunho.")


def importar(api, sucesso, ficha, m, legado):
    st.download_button("Baixar modelo CSV", mat.exportar([], "csv"), "modelo_matriz.csv", "text/csv")
    st.caption("Arquivo UTF-8 de até 2 MiB. O mesmo ID atualiza uma disciplina. IDs novos acrescentam disciplinas.")
    fonte = st.radio("Origem", ["Arquivo CSV ou JSON"] + (["Matriz legada local"] if legado else []))
    if fonte.startswith("Arquivo"):
        upload = st.file_uploader("Matriz preenchida", type=["csv","json"], max_upload_size=2)
        if not upload:
            return
        dados = dict(formato=upload.name.split(".")[-1].lower(), conteudo=upload.getvalue())
    else:
        dados = dict(formato="legado")
        st.warning("Confira a versão curricular, as horas e as relações do legado. Preencha as páginas antes de aprovar.")
    plano = api("prever_matriz", ficha=ficha, versao=m["id"], **dados)
    st.subheader("Prévia da importação")
    st.dataframe([{"Operação": v["acao"], "ID": v["depois"]["id"],
                   "Disciplina": v["depois"]["nome"], "Código": v["depois"]["codigo"],
                   "Página": v["depois"]["pagina"]} for v in plano["mudancas"]], hide_index=True)
    for v in plano["mudancas"]:
        if v["acao"] == "Alterar":
            with st.expander("Conflito com registro existente · " + v["antes"]["nome"]):
                for k, valor in v["depois"].items():
                    if v["antes"][k] != valor:
                        st.text(f"{k} — {v['antes'][k]} → {valor}")
    st.dataframe(linhas(plano["itens"]), hide_index=True)
    if plano["avisos"]:
        st.warning("\n\n".join(plano["avisos"]))
    confirmar = st.checkbox("Conferi as inserções e alterações.", key="import_"+str(ficha)+plano["selo"])
    if st.button("Importar para rascunho", disabled=not confirmar):
        api("importar_matriz", ficha=ficha, versao=m["id"], previa=plano["selo"], confirmar=confirmar, **dados)
        sucesso("Importação salva como rascunho.")


def exibir(resumo, api, sucesso, tabela):
    from cursos_config import LEGADOS
    fichas = {f["id"]: f for f in resumo["fichas"]}
    if not fichas:
        st.info("Cadastre um PPC antes de criar a matriz.")
        return
    ficha = st.selectbox("Ficha documental", list(fichas),
                         format_func=lambda i: f"#{i} · {json.loads(fichas[i]['dados'])['nome']}")
    f = fichas[ficha]
    m = api("matriz", ficha=ficha)
    st.caption(f"Ficha {ficha} · Versão {m['id']} · {m['estado'].capitalize()} · {len(m['itens'])} disciplinas")
    ativa = resumo["cursos"][f["curso"]]["revisao"]
    publicada = next((t["matriz"] for t in resumo["tarefas"] if ativa and t["revisao"] == ativa and t["ficha"] == ficha), None)
    st.caption(f"Matriz publicada desta ficha · {publicada}" if publicada else "Sem matriz administrativa publicada desta ficha.")
    with st.expander("Páginas de referência e versões anteriores"):
        st.text(f["paginas"])
        tabela(api("versoes_matriz", ficha=ficha))
    a,b,c = st.columns(3)
    busca = a.text_input("Buscar por nome ou código").casefold()
    periodo = b.selectbox("Filtrar por período", ["Todos"] + sorted({d["periodo"] for d in m["itens"] if d["periodo"]}))
    tipo = c.selectbox("Filtrar por natureza", ["Todas", *NATUREZA.values()])
    visiveis = [d for d in m["itens"] if busca in (d["nome"]+" "+d["codigo"]).casefold()
                and periodo in ("Todos", d["periodo"]) and tipo in ("Todas", NATUREZA[d["natureza"]])]
    st.dataframe(linhas(visiveis), hide_index=True, width="stretch")
    if m["avisos"]:
        with st.expander(f"{len(m['avisos'])} avisos para conferência"):
            st.text("\n".join(m["avisos"]))
    operacao = st.radio("Operação da matriz", ["Editar", "Importar", "Exportar", "Aprovar"], horizontal=True)
    if operacao == "Editar":
        extracoes = [t["id"] for t in resumo["tarefas"] if t["ficha"] == ficha
                     and t["tipo"] in ("extrair","refazer","corrigir") and t["estado"] == "concluída"]
        editor(api, sucesso, ficha, m, visiveis, extracoes)
    elif operacao == "Importar":
        importar(api, sucesso, ficha, m, f["curso"] in LEGADOS)
    elif operacao == "Exportar":
        for formato in ("csv","json"):
            st.download_button(f"Baixar {formato.upper()}", api("exportar_matriz", ficha=ficha, formato=formato),
                               f"matriz_{ficha}_{m['id']}.{formato}")
    elif m["estado"] == "rascunho":
        confirmar = st.checkbox("Conferi os dados, os avisos e as páginas do PPC.", key=f"aprov_m_{m['id']}")
        if st.button("Aprovar esta versão", disabled=not confirmar, type="primary"):
            api("aprovar_matriz", ficha=ficha, versao=m["id"], confirmar=confirmar)
            sucesso("Matriz aprovada. Selecione a extração aprovada em Processamentos para gerar a revisão.")
    else:
        st.info("A aprovação exige um rascunho com disciplinas.")
