"""Arquivos por conteúdo, páginas originais e extrações conferidas."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading

import pypdfium2 as pdfium

from admin_dados import diretorio
from extracao_ppc import sha_pdf, validar_escopo, validar_qualidade, validar_pagina
from indexacao_ppc import caminho_seguro

# PDFium não é reentrante entre threads de diferentes sessões do Streamlit.
_pdf_lock = threading.Lock()


def paginas(texto, total):
    if texto == "todas":
        return list(range(1, total+1))
    itens = []
    for parte in texto.split(","):
        match = re.fullmatch(r"([1-9]\d{0,5})(?:\s*-\s*([1-9]\d{0,5}))?", parte.strip())
        if not match:
            raise ValueError("Use números de páginas ou intervalos como 1-5, 8, 10-12.")
        a, b = int(match[1]), int(match[2] or match[1])
        if not a <= b <= total or len(itens)+b-a+1 > total:
            raise ValueError("Intervalo inválido ou sobreposto.")
        itens.extend(range(a, b+1))
    validar_escopo(itens, total)
    return itens


def arquivo(sha):
    if not re.fullmatch("[a-f0-9]{64}", sha):
        raise ValueError("Identificador de PDF inválido.")
    return caminho_seguro(diretorio(), "pdfs", sha+".pdf")


def validar_pdf(nome, conteudo):
    if (not isinstance(nome, str) or not isinstance(conteudo, bytes)
            or not 1 <= len(nome) <= 255 or not nome.isprintable() or ":" in nome
            or not re.fullmatch(r"[^/\\\x00-\x1f]+\.[pP][dD][fF]", nome)
            or not conteudo.startswith(b"%PDF-") or b"%%EOF" not in conteudo[-4096:]):
        raise ValueError("Envie um arquivo PDF válido, sem caminhos no nome.")
    if len(conteudo) > int(os.getenv("PPC_MAX_MB", "100")) * 1024**2:
        raise ValueError("Arquivo acima do tamanho permitido.")
    sha = hashlib.sha256(conteudo).hexdigest()
    with _pdf_lock, pdfium.PdfDocument(conteudo) as doc:
        total = len(doc)
        if pdfium.raw.FPDF_GetSecurityHandlerRevision(doc) != -1:
            raise ValueError("Envie um PDF sem proteção.")
        if not 1 <= total <= int(os.getenv("PPC_MAX_PAGINAS", "1000")):
            raise ValueError("Quantidade de páginas não permitida.")
        for pagina in doc:
            try:
                validar_pagina(pagina)
            finally:
                pagina.close()
    return sha, total


def guardar(nome, conteudo):
    sha, total = validar_pdf(nome, conteudo)
    destino = arquivo(sha)
    destino.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destino.parent) as tmp:
        tmp.write(conteudo)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.fchmod(tmp.fileno(), 0o400)
        try:
            os.link(tmp.name, destino)
        except FileExistsError:
            if not arquivo(sha).is_file() or sha_pdf(destino) != sha:
                raise ValueError("Arquivo existente inconsistente.")
    return sha, total


def previa(sha, numero):
    caminho = arquivo(sha)
    with caminho.open("rb") as f:
        limite = int(os.getenv("PPC_MAX_MB", "100")) * 1024**2
        if os.fstat(f.fileno()).st_size > limite:
            raise ValueError("Arquivo acima do tamanho permitido.")
        conteudo = f.read(limite+1)
    if hashlib.sha256(conteudo).hexdigest() != sha:
        raise ValueError("O PDF armazenado diverge do cadastro.")
    with _pdf_lock, pdfium.PdfDocument(conteudo) as doc:
        validar_escopo([numero], len(doc))
        pagina = doc[numero-1]
        try:
            w, h, _ = validar_pagina(pagina)
            return pagina.render(scale=1050/max(w, h)).to_pil().copy()
        finally:
            pagina.close()


def conferir(ficha, resultado, selo, *, exigir=True):
    if not resultado or hashlib.sha256(resultado.encode()).hexdigest() != selo:
        raise ValueError("O relatório mudou desde a conferência.")
    r = json.loads(resultado)
    diag = r["diagnostico"]
    autorizadas = json.loads(ficha["paginas"])
    validar_escopo(autorizadas, ficha["total"])
    if (r["sha256"] != ficha["sha"] or r.get("escopo") != autorizadas
            or r["resumo"]["total"] != len(autorizadas) or diag["total"] != ficha["total"]
            or [p["pagina"] for p in diag["paginas"]] != autorizadas
            or hashlib.sha256(r["markdown"].encode()).hexdigest() != r["texto_sha256"]):
        raise ValueError("O relatório não corresponde ao documento e ao escopo.")
    if exigir:
        validar_qualidade(r["resumo"])
        if r.get("sem_fragmentos"):
            raise ValueError("Há páginas sem fragmentos. Confira e corrija a extração.")
        if any(p.get("falha") or (p["tipo"] != "branca" and not texto_pagina(r, p).strip())
               for p in diag["paginas"]):
            raise ValueError("Há páginas sem extração válida.")
    return r


def texto_pagina(r, p):
    a, b = p.get("intervalo_markdown", (0, 0))
    return r["markdown"][a:b]


def fragmentos(curso, r):
    from extracao_ppc import avaliar_texto
    from processar_pdf import fragmentar
    docs = []
    # Recalcular somente os avisos desta etapa ao editar ou restaurar páginas.
    anteriores = r.get("avisos_fragmentacao", [])
    avisos = []
    faltantes = []
    for p in r["diagnostico"]["paginas"]:
        if p["tipo"] == "branca":
            continue
        texto = texto_pagina(r, p)
        lote = (fragmentar(texto, curso, r["sha256"]+".pdf", por_pagina=True)
                if avaliar_texto(texto)["validos"] else [])
        numero = p["pagina"]
        if not lote:
            faltantes.append(numero)
            avisos.append(f"Página {numero} sem conteúdo fragmentável. Confira a extração antes de aprovar.")
        elif lote[0].metadata.get("texto_direto"):
            avisos.append(f"Página {numero} sem corpo Markdown útil. Texto original preservado. Confira os títulos.")
        for doc in lote:
            doc.metadata.update(pagina_original=p["pagina"], metodo=p["metodo"])
        docs.extend(lote)
    r["avisos"] = [a for a in r.get("avisos", []) if a not in anteriores] + avisos
    r["avisos_fragmentacao"] = avisos
    r["sem_fragmentos"] = faltantes
    return docs
