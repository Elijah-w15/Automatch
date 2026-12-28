# Multi-stage build. Each instruction is a cached layer reused when its inputs
# are unchanged.

# Base image: slim Python on minimal Linux. Named so the advanced stage builds
# on it; compose selects the stage per service.
FROM python:3.12-slim AS base

# Working directory inside the container, created if absent.
WORKDIR /app

# Headless LibreOffice: converts each tailored resume.docx into a resume.pdf
# (some application sites take PDF only). fonts-liberation supplies metric
# clones of Arial/Times/Courier so the PDF matches the .docx faithfully.
# --no-install-recommends skips the Java/GUI bulk. Its own early layer so it
# caches across code and requirements edits. Kept out of requirements.txt on
# purpose: it's an OS dependency, so the Python side stays lean.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-writer fonts-liberation \
 && rm -rf /var/lib/apt/lists/*

# Copy requirements first and install. Isolating deps in their own layer keeps
# code edits from re-running pip install.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the application code.
COPY core/ ./core/

# Default ollama endpoint. host.docker.internal resolves to the host machine;
# docker-compose.yml maps it on Linux.
ENV OLLAMA_HOST=http://host.docker.internal:11434

# Entrypoint runs the core module; CMD args are appended and overridable.
ENTRYPOINT ["python", "-m", "core"]
CMD ["run"]

# Advanced stage: base plus discord.py for the bot. Built only by the compose
# "bot" service.
FROM base AS advanced
RUN pip install --no-cache-dir discord.py==2.7.1
