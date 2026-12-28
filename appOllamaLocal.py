import streamlit as st
import requests
import json
import logging
import os
from rag_ppc import consultar
from seguranca import (MAX_PERGUNTA, MAX_TURNOS, MAX_CONVERSAS, admitir, exibir,
                       texto_simples, validar_pergunta)
from desempenho import classificar, etapa, marcar, medir
from pathlib import Path

from collections import Counter
from publicacoes_ppc import LEGADOS, catalogo, fontes, buscar_individual
from banco_utils import caminho_banco, carregar_embeddings
from busca_ppc import candidatos, ler_ppc, preparar_trechos
from historico import (
    conversas_do_curso,
    criar_nova_conversa,
    deletar_conversa,
    definir_titulo_automatico,
)
from resposta_estruturada import BaseDisciplinas


OLLAMA_URL = os.getenv(
    "OLLAMA_URL",
    "http://localhost:11434/api/generate"
)
MODEL = os.getenv("PPC_OLLAMA_MODEL", "qwen3.5:2b")

st.set_page_config(page_title="Assistente de Cursos - UNIR", page_icon=":material/school:", layout="wide")

CHROMA_PATH = os.getenv("PPC_CHROMA_DIR", "./chroma_db")


logger = logging.getLogger(__name__)


@st.cache_resource(max_entries=12, show_spinner=False)
def carregar_matriz(curso, pasta):
    return BaseDisciplinas.dos_cursos({curso: {"pasta": pasta}})


@st.cache_resource(max_entries=2, show_spinner=False)
def carregar_banco(caminho):
    from langchain_chroma import Chroma

    embeddings = carregar_embeddings(apenas_local=True)
    return Chroma(persist_directory=caminho, embedding_function=embeddings)


@st.cache_resource(max_entries=12, show_spinner=False)
def carregar_indice_textual(pdf, revisao):
    return preparar_trechos(ler_ppc(pdf))


def recuperar_contexto(pergunta, curso_id):
    info = CURSOS[curso_id]
    if "revisao" in info:
        return (candidatos(pergunta, indice_publicado),
                buscar_individual(CHROMA_PATH, curso_id, info, pergunta))
    pdf = Path(info.get("arquivo_pdf") or Path(info["pasta"]) / "ppc.pdf")
    try:
        indice = carregar_indice_textual(str(pdf), pdf.stat().st_mtime_ns)
        textuais = candidatos(pergunta, indice)
    except OSError:
        logger.error("PPC indisponível")
        textuais = []

    semanticos = []
    try:
        caminho = caminho_banco(CHROMA_PATH)
        legado = os.getenv("PPC_LEGADO_DIR")
        if legado:
            replica = caminho_banco(legado)
            if (replica.resolve() == caminho.resolve() or caminho.parent.name != "versoes"
                    or replica.parent.name != "versoes" or replica.name != caminho.name
                    or not (replica / "chroma.sqlite3").is_file()):
                raise ValueError("Réplica global indisponível ou divergente.")
            caminho = replica
        if (caminho / "chroma.sqlite3").is_file():
            db = carregar_banco(str(caminho))
            retriever = db.as_retriever(search_kwargs={"k": 2, "filter": {"curso": curso_id}})
            with etapa("vetorial_legado"):
                documentos = retriever.invoke(pergunta)
            for doc in documentos:
                titulos = [doc.metadata[chave] for chave in ("Header 1", "Header 2", "Header 3") if chave in doc.metadata]
                semanticos.append("\n".join([*titulos, doc.page_content]))
    except Exception:
        logger.warning("Busca semântica legada indisponível")
        marcar("degradacao")
    return textuais, semanticos


try:
    CURSOS = catalogo(CHROMA_PATH)
except Exception:
    logger.error("Falha no catálogo de publicações")
    st.error("Catálogo de cursos indisponível.")
    st.stop()
if not CURSOS:
    st.info("Nenhum curso disponível.")
    st.stop()


# ─────────────────────────────────────────────────────────────────
# Seletor de curso
# ─────────────────────────────────────────────────────────────────
campi = sorted({info.get("campus", "Campus não informado") for info in CURSOS.values()})
if st.session_state.get("campus", "Todos os campi") not in ["Todos os campi", *campi]:
    st.session_state.pop("campus", None)
campus_selecionado = st.sidebar.selectbox(":material/location_on: Campus", ["Todos os campi", *campi], key="campus")
cursos_visiveis = {
    curso_id: info for curso_id, info in CURSOS.items()
    if campus_selecionado == "Todos os campi" or info.get("campus") == campus_selecionado
}
contagem = Counter(info["nome"] for info in cursos_visiveis.values())
nomes_cursos = {
    (info["nome"] if contagem[info["nome"]] == 1 else f"{info['nome']} [{curso}]"): curso
    for curso, info in cursos_visiveis.items()
}
anterior = st.session_state.get("curso_atual")
if st.session_state.get("curso") not in nomes_cursos:
    st.session_state.curso = next((n for n, c in nomes_cursos.items() if c == anterior), next(iter(nomes_cursos)))
nome_selecionado = st.sidebar.selectbox(":material/menu_book: Curso", list(nomes_cursos.keys()), key="curso")
curso_atual = nomes_cursos[nome_selecionado]

info_atual = CURSOS[curso_atual]
publicado = "revisao" in info_atual
conferido = not publicado or (
    not info_atual.get("delimitado") and info_atual["pdf_sha256"] == LEGADOS.get(curso_atual, {}).get("pdf_conferido")
)
if anterior and anterior not in CURSOS:
    st.warning("O curso anteriormente selecionado foi desativado. Confira a seleção atual.")

if anterior != curso_atual:
    st.session_state.curso_atual = curso_atual
    st.session_state.pop("conversa_ativa_id", None)  # troca de curso = troca de espaço de conversas


# ─────────────────────────────────────────────────────────────────
# Histórico privado da sessão, separado por curso
# ─────────────────────────────────────────────────────────────────
if "todas_conversas" not in st.session_state:
    st.session_state.todas_conversas = {}

conversas_curso = conversas_do_curso(st.session_state.todas_conversas, curso_atual)

if "conversa_ativa_id" not in st.session_state or st.session_state.conversa_ativa_id not in conversas_curso:
    if conversas_curso:
        st.session_state.conversa_ativa_id = list(conversas_curso.keys())[0]
    else:
        st.session_state.conversa_ativa_id = criar_nova_conversa(st.session_state.todas_conversas, curso_atual)

st.sidebar.markdown("---")
st.sidebar.subheader(":material/chat: Conversas")

if st.sidebar.button(":material/add: Nova conversa", use_container_width=True):
    if len(conversas_curso) >= MAX_CONVERSAS:
        st.warning("Exporte as conversas e remova uma antes de criar outra.")
        st.stop()
    st.session_state.pop(f"historico_{curso_atual}", None)
    st.session_state.conversa_ativa_id = criar_nova_conversa(st.session_state.todas_conversas, curso_atual)
    st.rerun()

conversas_curso = conversas_do_curso(st.session_state.todas_conversas, curso_atual)
lista_ids = list(conversas_curso.keys())
if lista_ids:
    if st.session_state.pop("reiniciar_historico", False):
        st.session_state.pop(f"historico_{curso_atual}", None)
    titulos = {cid: conversa.get("titulo", f"Conversa {cid}") for cid, conversa in conversas_curso.items()}
    def formatar_titulo(cid, nomes=titulos):
        titulo = nomes.get(cid, f"Conversa {cid}")
        return f"Conversa {cid}" if texto_simples(titulo) else titulo

    index_atual = lista_ids.index(st.session_state.conversa_ativa_id) if st.session_state.conversa_ativa_id in lista_ids else 0
    conversa_selecionada = st.sidebar.radio(":material/history: Histórico:", options=lista_ids, key=f"historico_{curso_atual}", format_func=formatar_titulo, index=index_atual, label_visibility="collapsed")
    st.session_state.conversa_ativa_id = conversa_selecionada

if st.sidebar.button(":material/delete: Excluir conversa atual", use_container_width=True):
    novo_ativo = deletar_conversa(st.session_state.todas_conversas, curso_atual, st.session_state.conversa_ativa_id)
    if novo_ativo is None:
        novo_ativo = criar_nova_conversa(st.session_state.todas_conversas, curso_atual)
    st.session_state.conversa_ativa_id = novo_ativo
    st.session_state.reiniciar_historico = True
    st.rerun()

conversa_atual = conversas_do_curso(st.session_state.todas_conversas, curso_atual)[st.session_state.conversa_ativa_id]
mensagens = conversa_atual["mensagens"]
st.sidebar.caption("Histórico privado desta sessão. Exporte antes de fechar a sessão.")


# ─────────────────────────────────────────────────────────────────
# RAG: retriever filtrado por curso + geração de resposta
# ─────────────────────────────────────────────────────────────────
def get_memoria(limit=6):
    anteriores = mensagens[:-1] if mensagens and mensagens[-1]["role"] == "user" else mensagens
    inicio = conversa_atual.get("inicio_revisao", 0)
    return anteriores[inicio:][-limit:]


def responder_com_ppc(pergunta, curso_id, base):
    mensagem = {"role": "assistant", "content": ""}
    saida = st.empty()
    saida.status("Consultando o PPC do curso...", expanded=False)
    diagnostico = {}
    try:
        texto, _ = consultar(pergunta, get_memoria(), base, curso_id, info_atual.get("revisao"),
                             conferido, lambda p: recuperar_contexto(p, curso_id),
                             OLLAMA_URL, MODEL, diagnostico, nome_curso=info_atual["nome"])
    except Exception as erro:
        resultado = classificar(erro)
        if resultado in ("sobrecarga", "timeout"):
            mensagem["erro_geracao"] = True
            mensagem["content"] = ("O serviço está temporariamente ocupado. Tente novamente em instantes."
                                   if resultado == "sobrecarga" else
                                   "O tempo de espera foi excedido. Tente novamente em instantes.")
            if resultado == "timeout":
                logger.error("Prazo de resposta excedido")
                saida.error(mensagem["content"])
            else:
                saida.warning(mensagem["content"])
        elif "prompt" in diagnostico:
            logger.error("Falha na geração da resposta")
            mensagem["trechos_ppc"] = diagnostico["contexto"]
            mensagem["erro_geracao"] = True
            mensagem["content"] = "Não foi possível concluir sua resposta. Por favor, tente novamente."
            saida.error(mensagem["content"])
        else:
            logger.error("Falha ao consultar o PPC")
            mensagem["content"] = "Não foi possível consultar o PPC. Tente novamente."
            saida.warning(mensagem["content"])
        return mensagem, resultado

    if diagnostico["caminho"] == "extrativo":
        mensagem["trechos_ppc"] = diagnostico["contexto"]
        saida.status("Elaborando resposta...", expanded=False)
        # Só renderizar após validar a resposta completa do seletor.
        for fim in range(120, len(texto), 120):
            exibir(saida, texto[:fim])
    mensagem["content"] = texto
    with etapa("renderizacao_final"):
        exibir(saida, texto)
    return mensagem, diagnostico["caminho"]


# ─────────────────────────────────────────────────────────────────
# Interface principal
# ─────────────────────────────────────────────────────────────────
st.title(":material/school: Assistente de Cursos — UNIR")
st.caption(f"Curso ativo: **{nome_selecionado}**")

for msg in mensagens:
    if msg["role"] == "user":
        avatar = ":material/person:"
    else:
        avatar = ":material/school:"

    with st.chat_message(msg["role"], avatar=avatar):
        if msg.get("erro_geracao"):
            st.error(msg["content"])
        else:
            exibir(st, msg["content"])

if prompt := st.chat_input(f"Pergunte sobre o PPC de {nome_selecionado}...", key="pergunta", max_chars=MAX_PERGUNTA):
    try:
        validar_pergunta(prompt)
    except ValueError as erro:
        st.warning(str(erro))
        st.stop()
    turnos = sum(len(c["mensagens"]) for grupo in st.session_state.todas_conversas.values()
                 for c in grupo.values())
    if turnos >= 2 * MAX_TURNOS:
        st.warning("Limite da sessão atingido. Exporte o histórico e remova uma conversa para continuar.")
        st.stop()
    if not admitir(st.session_state):
        st.warning("Muitas perguntas nesta sessão. Aguarde um minuto e tente novamente.")
        st.stop()
    if anterior and anterior not in CURSOS:
        st.stop()
    if conversa_atual.get("revisao") != info_atual.get("revisao"):
        conversa_atual.update(revisao=info_atual.get("revisao"), inicio_revisao=len(mensagens))
    definir_titulo_automatico(conversa_atual, prompt)

    mensagens.append({"role": "user", "content": prompt})

    with st.chat_message("user"):
        exibir(st, prompt)

    with st.chat_message("assistant", avatar=":material/school:"):
        with medir() as tempos:
            try:
                with etapa("preparar"):
                    if publicado:
                        base, indice_publicado = fontes(CHROMA_PATH, curso_atual, info_atual)
                    else:
                        base = carregar_matriz(curso_atual, info_atual["pasta"])
            except Exception:
                resultado = "falha_tecnica"
                resposta = {"role": "assistant", "content": "O PPC selecionado está indisponível."}
                st.error(resposta["content"])
            else:
                resposta, resultado = responder_com_ppc(prompt, curso_atual, base)
        if os.getenv("PPC_METRICAS") == "1":
            print(json.dumps(dict(resultado=resultado, segundos=tempos)), flush=True)
        elif resultado == "falha_tecnica":
            logger.error("Falha ao consultar as fontes do PPC")

    mensagens.append(resposta)

# Inclui também a resposta concluída nesta execução.
st.sidebar.download_button(
    "Exportar minhas conversas",
    data=json.dumps(st.session_state.todas_conversas, ensure_ascii=False, indent=2),
    file_name="minhas_conversas.json", mime="application/json",
)
