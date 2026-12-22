FROM docker.io/library/python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY osintpeek ./osintpeek
COPY usertrace ./usertrace
RUN pip install --no-cache-dir -c osintpeek/data/constraints.txt '.[photos]' && useradd --create-home app
USER app
# Results are written to /home/app/results; mount a folder there to keep them.
WORKDIR /home/app
ENTRYPOINT ["osintpeek"]
