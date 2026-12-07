# Multi-stage build for the antennaknobs web workbench (the live simulator).
#
# Stage 1 builds the React/Vite SPA to src/antennaknobs/web/static.
# Stage 2 is a slim Python runtime that installs the package + its C++ engine
# wheels from PyPI and serves everything from one uvicorn process (API + the /ws
# live-solve WebSocket + the static SPA). The momwire engine installs with the
# core; the optional NEC2 backend pynec-accel is a separate install step.
#
# See docs/deploy.md for the build/run/deploy runbook.

# ---- Stage 1: build the frontend -------------------------------------------
# Node 24 (LTS). vitest 5 and jsdom 30 need Node >=22, so the old 20 pin no
# longer runs the frontend tests. Matches CI's actions/setup-node "24" pin
# deliberately (#738) — CI is the tested configuration, so the shipped bundle
# should be built by the same major it was validated against. Bump this line
# and CI's pin (test.yml, publish.yml, freeze-windows.yml) and Dockerfile.dev
# together, never just one.
FROM node:24-bookworm-slim AS frontend

# Mirror the repo path so vite's outDir ("../static") lands at
# /app/src/antennaknobs/web/static — exactly where server.py looks for it.
WORKDIR /app/src/antennaknobs/web/frontend

# Install deps first (cached unless the lockfile changes).
COPY src/antennaknobs/web/frontend/package.json src/antennaknobs/web/frontend/package-lock.json ./
RUN npm ci

# Then the sources, and build.
COPY src/antennaknobs/web/frontend/ ./
RUN npm run build   # writes /app/src/antennaknobs/web/static


# ---- Stage 2: python runtime -----------------------------------------------
FROM python:3.12-slim-bookworm AS runtime

# libgomp1: the OpenMP runtime the C++ accelerators link against. Both momwire
# (>=0.2.2) and pynec-accel (>=1.7.4.post1) de-vendor libgomp and link THIS
# system copy, so they share one OpenMP runtime — no private-vendored static-TLS
# clash, so no GLIBC_TUNABLES workaround is needed.
# bubblewrap: the jail a visitor's design .py runs in (AK#2149). Opening a .py
# on the hosted app is switched on only when it starts here
# (design_sandbox.jail_available; the server logs the layer at startup).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 bubblewrap \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

# Package metadata + sources (an editable install keeps server.py's
# _FRONTEND_DIR = <module>/static pointing at the bundle we copy in below).
COPY pyproject.toml setup.py README.md ./
COPY src/ ./src/

# The built SPA from stage 1.
COPY --from=frontend /app/src/antennaknobs/web/static ./src/antennaknobs/web/static

# Install momwire (the C++ engine, a declared dependency) first so the editable
# install below sees its requirement already satisfied, then the package with the
# web extra. All from PyPI (the default index).
RUN pip install --upgrade pip \
 && pip install "momwire==0.102.0" \
 && pip install -e ".[web]"

# Optional NEC2 solver (PyNEC) — not a dependency of antennaknobs, installed in
# its own step. antennaknobs runs fully on momwire alone; this adds the NEC2
# engine as an alternative. INCLUDE_PYNEC=1 (default) keeps the historical
# image contents (the Fly deploys build with the default); the public
# docker.io image is built with INCLUDE_PYNEC=0 — pynec-accel wraps nec2++
# (GPLv2), and leaving it out keeps the published image MIT/BSD-only. Users
# who want the NEC2 engine add one layer:
#   FROM <user>/antennaknobs:latest
#   RUN pip install "pynec-accel>=1.7.7"
ARG INCLUDE_PYNEC=1
RUN if [ "$INCLUDE_PYNEC" = "1" ]; then \
      pip install "pynec-accel>=1.7.7"; \
    fi

# Optional OpenNEC solver (pyopennec, MIT) -- not on PyPI, so the pinned v0.2.1
# release wheel is installed by URL (sha256-pinned), as test.yml does. The Linux
# x86_64 abi3 wheel vendors scipy-openblas32 and links the system libgomp1
# installed above. The assertion fails the BUILD if the wheel came without its
# OpenBLAS or OpenMP, rather than shipping a slower engine silently.
# INCLUDE_OPENNEC=0 leaves it out. Served on the hosted app under PyNEC's caps
# (cost.admit); thread counts follow server.py's threadpoolctl policy, which
# covers this wheel's OpenBLAS pool too, so no extra env is set for it.
ARG INCLUDE_OPENNEC=1
RUN if [ "$INCLUDE_OPENNEC" = "1" ]; then \
      pip install "pyopennec @ https://github.com/stevenmburns/pyopennec/releases/download/v0.2.1/pyopennec-0.2.1-cp312-abi3-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl#sha256=db79b4ed6389594a96bb8bb06a31db596972c1606aef809def00455f779abdfe" \
      && python -c "import pyopennec; assert pyopennec.BACKEND == 'scipy-openblas32', pyopennec.BACKEND; assert pyopennec.OPENMP, 'pyopennec built without OpenMP'; print('pyopennec', pyopennec.BACKEND, pyopennec.OPENMP)"; \
    fi

EXPOSE 8000

# One worker: solves are CPU-bound and run in a threadpool, so extra uvicorn
# workers would only contend for the same cores. --host 0.0.0.0 to accept the
# proxy's traffic inside the container. --ws-max-size caps a WebSocket frame
# at 1 MiB (uvicorn's default is 16 MiB): /ws solve requests are a few KB, so
# this bounds what an abusive client can make the reader json.loads per frame.
#
# Both pools busy-spin when idle, and both must be parked from here.
# OMP_WAIT_POLICY/GOMP_SPINCOUNT park idle OMP workers between solves instead
# of busy-spinning through each solve's Python phases. OPENBLAS_THREAD_TIMEOUT
# does the same for OpenBLAS's workers, which otherwise keep spinning after a
# factorization returns and steal cores from the NEXT solve's OpenMP fill —
# measured at +26% to +49% on the swept-ground path and +37% to +39% on
# Sommerfeld, at the thread count server.py actually pins (issue #1050).
# Each library reads its own knob once at load — before any Python code runs —
# so they must live here in the launch env, not in server.py (see its
# thread-policy block / issue #377); threadpoolctl can express thread COUNTS
# only, never a timeout. Counts by contrast are set at runtime by server.py.
# Moot on a 1-vCPU machine (no team to park) but correct if the VM grows.
CMD ["sh", "-c", "OMP_WAIT_POLICY=PASSIVE GOMP_SPINCOUNT=0 OPENBLAS_THREAD_TIMEOUT=1 uvicorn antennaknobs.web.server:app --host 0.0.0.0 --port ${PORT:-8000} --ws-max-size 1048576"]
