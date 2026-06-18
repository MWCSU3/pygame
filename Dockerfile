# Persona Stream — GPU-Accelerated Streaming Pipeline
# ====================================================
# Build: docker build -t persona-stream .
# Run:   docker-compose up (recommended)
#
# Requires NVIDIA Container Toolkit for GPU passthrough:
#   https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html

FROM nvidia/cuda:12.2.0-runtime-ubuntu22.04

LABEL maintainer="persona-stream"
LABEL description="Real-time virtual identity streaming pipeline with GPU acceleration"

# Prevent interactive prompts during package installation
ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    v4l2loopback-utils \
    pulseaudio \
    portaudio19-dev \
    libgl1-mesa-glx \
    libglib2.0-0 \
    python3 \
    python3-pip \
    python3-dev \
    git \
    wget \
    && rm -rf /var/lib/apt/lists/*

# Set python3 as default
RUN ln -sf /usr/bin/python3 /usr/bin/python

# Set working directory
WORKDIR /app

# Install Python dependencies first (leverages Docker layer caching)
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy full project
COPY . /app

# Create required directories
RUN mkdir -p /app/logs /app/personas/active /app/personas/presets /app/models

# Expose ports
# 8080 - Web control panel
# 1935 - RTMP relay endpoint
EXPOSE 8080
EXPOSE 1935

# Health check via web panel
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/api/status')" || exit 1

# Default entrypoint: run the orchestrator with web panel enabled
# Uses --web-panel-host 0.0.0.0 since Docker port mapping requires
# the container process to listen on all interfaces within the container.
ENTRYPOINT ["python", "scripts/orchestrator.py", "--web-panel", "--web-panel-host", "0.0.0.0"]
