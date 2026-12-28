ARG PPC_PYTHON_IMAGE=python:3.12-slim
FROM ${PPC_PYTHON_IMAGE}

WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV ANONYMIZED_TELEMETRY=False
ENV PYTHONDONTWRITEBYTECODE=1
ENV PPC_OCR_MODELOS=/app/cache_ppcs/modelos-rapidocr

RUN apt-get update && apt-get install -y \
    build-essential \
    poppler-utils \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-cpu.txt ./

# Instalar PyTorch para CPU, sem CUDA
RUN pip install --no-cache-dir --only-binary=torch,torchvision -r requirements-cpu.txt \
    --index-url https://download.pytorch.org/whl/cpu

# Instalar as demais dependencias
RUN pip install --no-cache-dir -c requirements-cpu.txt -r requirements.txt

# Verificar o backend final e a extensão nativa após resolver as transitivas.
RUN python -c "import torch, torchvision; assert torch.version.cuda is None; torchvision.ops.nms(torch.empty((0,4)), torch.empty(0), 0.5)"

RUN pip check && groupadd -g 10001 ppc && useradd -m -u 10001 -g ppc ppc \
    && install -d -m 0700 -o ppc -g ppc /dados /app/chroma_db /app/cache_ppcs /app/huggingface /app/legado

# O código pertence ao root e não pode ser reescrito pelo processo da aplicação.
COPY *.py cursos_legados.json ./
COPY cursos/ ./cursos/
COPY scripts/ ./scripts/
COPY avaliacao/referencia.json ./avaliacao/
USER 10001:10001

EXPOSE 8501

CMD ["streamlit", "run", "appOllamaLocal.py", "--server.address=0.0.0.0", "--server.port=8501"]
