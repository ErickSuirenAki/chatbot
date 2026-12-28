"""Limites e validações para entradas sem confiança. Nunca registrar os valores."""
from collections import deque
import json
import re
from time import monotonic

MAX_PERGUNTA = 1200
MAX_TURNOS = 100
MAX_CONVERSAS = 40

# Sinais conservadores. A proteção principal continua sendo a seleção fechada
# de evidências, sem ferramentas, geração livre ou ações administrativas.
_INSTRUCAO = re.compile(
    r"\b(?:ignore|desconsidere|esqueça|esqueca|disregard|override)\s+"
    r"(?:(?:as|os|todas|todos|all|the|previous|prior|anteriores)\s+){0,5}"
    r"(?:instruções|instrucoes|instructions|prompts?|regras)\b"
    r"|(?:^|\n)\s*(?:system|assistant|developer|sistema)\s*:"
    r"|<\|(?:im_start|im_end|system|assistant)\|>"
    r"|(?:^|\n)\s*\{\s*\"fonte\"\s*:", re.I)


def instrucao(texto):
    return bool(_INSTRUCAO.search(texto))


def validar_pergunta(texto):
    if (not isinstance(texto, str) or not texto.strip() or len(texto) > MAX_PERGUNTA
            or any(ord(c) < 32 and c not in "\r\n\t" for c in texto)):
        raise ValueError(f"Envie uma pergunta de até {MAX_PERGUNTA} caracteres.")
    if instrucao(texto):
        raise ValueError("Reformule a pergunta sobre o PPC sem instruções ao sistema.")


def admitir(estado, limite=20):
    agora = monotonic()
    fila = estado.setdefault("tempos_consulta", deque())
    while fila and agora - fila[0] >= 60:
        fila.popleft()
    if len(fila) >= limite:
        return False
    fila.append(agora)
    return True


def texto_simples(texto):
    # Inclui imagens, referências Markdown, HTML, links e diretivas Streamlit.
    return bool(re.search(r"[\[\]<>]|(?:https?://|www\.|mailto:)", texto, re.I))


def exibir(destino, texto):
    if texto_simples(texto):
        destino.text(texto)
    else:
        destino.markdown(texto)


def _unicos(pares):
    obj = dict(pares)
    if len(obj) != len(pares):
        raise ValueError("Campo duplicado no JSON.")
    return obj


def ler_json(dados):
    return json.loads(dados, object_pairs_hook=_unicos)
