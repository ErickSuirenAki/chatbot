"""Cursos existentes e descoberta de novos PPCs em cursos/*/curso.json.

Cada pasta nova contém ppc.pdf e curso.json com nome, campus e versao.
A matriz tabela.py é opcional: sem ela, as consultas usam o texto do PPC.
Use uma pasta distinta para cada campus e versão da matriz.
"""

import ast
from types import SimpleNamespace
import json
from pathlib import Path

LEGADOS = json.loads(Path(__file__).with_name("cursos_legados.json").read_text(encoding="utf8"))

CURSOS_EXISTENTES = {
    "ciencia_computacao": {
        "nome": "Ciência da Computação — Bacharelado — Porto Velho — PPC 2014",
        "campus": "Porto Velho",
        "versao": "PPC 2014",
        "pasta": "cursos/ciencia_computacao",
    },
    "pedagogia": {
        "nome": "Pedagogia — Licenciatura — Ji-Paraná — PPC 2018",
        "campus": "Ji-Paraná",
        "versao": "PPC 2018",
        "pasta": "cursos/pedagogia",
    },
}


def carregar_tabela(pasta):
    """Só lê as duas atribuições literais. Não importa nem executa o módulo."""
    arquivo = Path(pasta) / "tabela.py"
    if arquivo.is_symlink() or any(p.is_symlink() for p in arquivo.absolute().parents):
        raise ValueError("Link não permitido na matriz.")
    if not arquivo.is_file():
        return None
    if arquivo.stat().st_size > 2 * 1024**2:
        raise ValueError("Matriz legada acima do limite.")
    dados = {}
    for no in ast.parse(arquivo.read_text(encoding="utf8")).body:
        alvo = no.target if isinstance(no, ast.AnnAssign) else no.targets[0] if isinstance(no, ast.Assign) else None
        if isinstance(alvo, ast.Name) and alvo.id in ("MATRIZ_CURRICULAR", "ELETIVAS"):
            if alvo.id in dados:
                raise ValueError("Atribuição duplicada na matriz.")
            dados[alvo.id] = ast.literal_eval(no.value)
    if not isinstance(dados.get("MATRIZ_CURRICULAR"), dict) or not isinstance(dados.get("ELETIVAS"), list):
        raise ValueError("Matriz legada incompleta.")
    # Reproduz a marcação histórica sem executar o laço do arquivo.
    if arquivo.parent.resolve() == (Path(__file__).parent / LEGADOS["pedagogia"]["pasta"]).resolve():
        for disciplina in dados["ELETIVAS"]:
            disciplina["cr_estimado"] = True
    return SimpleNamespace(**dados)


def carregar_cursos(raiz="cursos", existentes=None):
    cursos = dict(CURSOS_EXISTENTES if existentes is None else existentes)
    raiz = Path(raiz)
    if raiz.is_symlink():
        raise ValueError("A raiz de cursos não pode ser um link.")
    for arquivo in sorted(raiz.glob("*/curso.json")):
        if arquivo.is_symlink() or arquivo.parent.is_symlink():
            raise ValueError("Links não permitidos no cadastro.")
        with arquivo.open(encoding="utf-8") as f:
            dados = json.load(f)
        if not isinstance(dados, dict) or any(
            not isinstance(dados.get(campo), str) or not dados[campo].strip()
            for campo in ("nome", "campus", "versao")
        ):
            raise ValueError(f"Preencha nome, campus e versao em {arquivo}.")
        curso_id = arquivo.parent.name
        if curso_id in cursos:
            raise ValueError(f"Identificador de curso duplicado: {curso_id}.")
        pdf = Path(dados.get("arquivo_pdf", arquivo.parent / "ppc.pdf"))
        if (not pdf.resolve().is_relative_to(raiz.resolve()) or pdf.is_symlink()
                or any(p.is_symlink() for p in pdf.absolute().parents)):
            raise ValueError("PDF fora do diretório de cursos ou com link.")
        if not pdf.is_file():
            raise ValueError(f"PDF não encontrado para {arquivo}: {pdf}.")
        nome = f"{dados['nome'].strip()} — {dados['campus'].strip()} — {dados['versao'].strip()}"
        if any(info['nome'] == nome for info in cursos.values()):
            raise ValueError(f"Curso, campus e versão já cadastrados: {nome}.")
        cursos[curso_id] = {
            "nome": nome, "pasta": str(arquivo.parent),
            "campus": dados['campus'].strip(), "versao": dados['versao'].strip(),
            "arquivo_pdf": str(pdf),
            "pdf_sha256": dados.get("pdf_sha256"),
            "observacoes": dados.get("observacoes", ""),
            "requer_ocr": dados.get("requer_ocr", False),
        }
    return cursos


# A interface não precisa percorrer cadastros em preparação ao importar este módulo.
def __getattr__(nome):
    if nome == "CURSOS":
        return carregar_cursos()
    raise AttributeError(nome)
