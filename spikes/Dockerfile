# Close to the future worker image. See trial.py.
FROM mcr.microsoft.com/playwright:v1.66.1-noble
COPY --from=ghcr.io/astral-sh/uv:0.9-bookworm-slim /usr/local/bin/uv /usr/local/bin/uv
RUN apt-get update -qq && apt-get install -qqy git >/dev/null && npm install -g --silent @playwright/mcp@0.0.88
COPY template/package.json /opt/template/
RUN cd /opt/template && npm install --silent --no-audit --no-fund
RUN uv venv -q --python 3.12 /opt/venv && VIRTUAL_ENV=/opt/venv uv pip install -q \
    "copilot-agent-manager @ git+https://github.com/TheMaster58/cam.git@v0.1.0"
# 250 MB; otherwise downloaded when the first agent runs
RUN /opt/venv/bin/python -m copilot download-runtime
COPY . /spikes
CMD ["/opt/venv/bin/python", "/spikes/trial.py"]
