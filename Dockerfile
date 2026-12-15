# Minimal image that runs the (unofficial) Capital.com MCP server over stdio.
#
# Credentials are provided at RUNTIME (env vars, or a mounted file referenced by
# CAP_ENV_FILE). The server intentionally starts WITHOUT credentials so MCP
# directories (e.g. Glama) can introspect it (initialize + tools/list). Broker
# calls require CAP_API_KEY / CAP_IDENTIFIER / CAP_API_PASSWORD at call time.
#
# The server runs as the fixed non-root user "app" (uid 10001). A mounted
# credential file must be readable by uid 10001, or pass the credentials as
# environment variables instead.
#
# The base image is pinned by digest (the tag stays in front so the version is
# visible), and the dependencies are exactly the ones uv.lock pins.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_NO_CACHE=1

WORKDIR /app

# uv itself comes from a hash-pinned requirements file.
COPY ci/requirements-uv.txt ci/requirements-build.txt ./ci/
RUN pip install --require-hashes -r ci/requirements-uv.txt

# Install from source so the image always matches this repo (readme is required
# by pyproject's `readme = "README.md"`). `uv sync --locked` fails if uv.lock is
# out of date instead of resolving anything fresh. Bytecode is compiled here,
# because the user the server runs as cannot write it into /app/.venv later.
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY capital_mcp ./capital_mcp
RUN UV_BUILD_CONSTRAINT=/app/ci/requirements-build.txt UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 uv sync --locked --no-dev --no-editable

# Run as a fixed non-root user. The environment in /app/.venv stays root-owned
# (read and execute only); the server's state goes under $HOME/.config/capital-cli.
RUN useradd --create-home --uid 10001 app
USER app
ENV HOME=/home/app \
    PATH="/app/.venv/bin:$PATH"

# Default to stdio (what MCP clients and Glama introspection use). For remote/
# HTTP hosting, override: `docker run ... capitalcom-mcp run --transport http
# --host 0.0.0.0 --port 8000` and publish the port.
ENTRYPOINT ["capitalcom-mcp"]
CMD ["run", "--transport", "stdio"]
