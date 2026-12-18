# FinSight hosted demo: Postgres + FastAPI (serving the web UI) in one container (Hugging Face Docker Space).
# Built by scripts/build_demo_space.py, which stages this file with the code and the demo data.
FROM pgvector/pgvector:pg17

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

# Spaces run the container as uid 1000
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/venv/bin:/usr/lib/postgresql/17/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    FINSIGHT_DEMO=1 \
    FINSIGHT_ENV=demo
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN python3 -m venv /home/user/venv && pip install --no-cache-dir -r requirements.txt

COPY --chown=user . .

EXPOSE 7860
ENTRYPOINT []
CMD ["bash", "start.sh"]
