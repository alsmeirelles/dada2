ARG BASE_IMAGE=nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04
FROM ${BASE_IMAGE}

ARG PYTHON_VERSION=3.11
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu124
ARG TORCH_VERSION=2.6.0
ARG TORCHVISION_VERSION=0.21.0

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN uv venv /opt/venv --python ${PYTHON_VERSION}

RUN uv pip install --index-url ${TORCH_INDEX} torch==${TORCH_VERSION} torchvision==${TORCHVISION_VERSION}

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv export --locked --extra learning --extra consensus --no-emit-project --no-hashes --prune torch --prune torchvision -o /tmp/locked.txt \
    && uv pip install --no-deps -r /tmp/locked.txt

COPY . .
RUN uv pip install --no-deps -e . && uv pip check

RUN python -c "import os, torch, torchvision; base = os.environ.get('CUDA_VERSION', ''); print('torch', torch.__version__, '| torchvision', torchvision.__version__, '| torch CUDA', torch.version.cuda, '| base CUDA', base); assert base.startswith(str(torch.version.cuda)), 'the base image CUDA and the torch CUDA build differ'"

EXPOSE 8000

CMD ["uvicorn", "dada_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
